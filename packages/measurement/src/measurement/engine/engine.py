"""
The BOQ engine: ElementGraphView + recipes + measurement rules -> BoqDraft.

Pure and deterministic. No Django, no I/O, and no knowledge of where the elements came
from (2D PDF, DXF or a 3D model).
"""
import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Dict, List, Optional, Sequence, Tuple

from core_bim.legacy.schema import (
    OPENING_TYPES,
    REVIEWED_STATUSES,
    MepProps,
    OpeningProps,
    Q,
    RoomProps,
    StructuralProps,
    WallProps,
)
from core_bim.legacy.view import ElementGraphView

from .measures import MEASURES, Issue, MeasureContext, Row
from .recipes import RecipeSpec, select_recipe
from .rules import RuleSet

DEFAULT_SECTION_ORDER = (
    "Concrete", "Formwork", "Reinforcement", "Masonry", "Plastering", "Flooring", "Skirting", "Dado", "Doors & Windows", "Painting",
    "False Ceiling", "Electrical", "Plumbing", "Septic Tank",
)
# Element types that are measured through other elements (openings via their host wall), or that a recipe
# may skip on purpose (columns found on architectural plans have no height and are only room cuts).
NOT_DIRECTLY_MEASURED = set(OPENING_TYPES) | {"column", "beam", "slab"}


@dataclass
class DraftLine:
    work_item_key: str
    description: str
    unit: str
    section: str
    trade: str
    rate_code: Optional[str]
    rows: List[Row] = field(default_factory=list)
    item_no: str = ""
    source_statuses: Dict[str, str] = field(default_factory=dict)  # element uid -> status
    group: str = ""   # the recipe line's work_item_key; split lines ("doors.count.d1") share it

    @property
    def quantity(self) -> Decimal:
        return sum((r.quantity for r in self.rows), Decimal(0))

    @property
    def has_unreviewed_sources(self) -> bool:
        return any(s not in REVIEWED_STATUSES for s in self.source_statuses.values())


@dataclass
class BoqDraft:
    lines: List[DraftLine]
    issues: List[Issue]

    def line(self, work_item_key: str) -> DraftLine:
        return next(ln for ln in self.lines if ln.work_item_key == work_item_key)


def build_boq(graph: ElementGraphView, recipes: Sequence[RecipeSpec], rules: RuleSet,
              section_order: Sequence[str] = DEFAULT_SECTION_ORDER) -> BoqDraft:
    ctx = MeasureContext(graph, rules)
    statuses = {e.uid: e.status for e in graph.elements}
    lines: Dict[Tuple[str, str], DraftLine] = {}

    _check_openings(graph, ctx)

    for el in graph.elements:
        recipe = select_recipe(list(recipes), el)
        if recipe is None:
            if el.type not in NOT_DIRECTLY_MEASURED:
                ctx.warn(el.uid, f"{el.label}: no recipe matches this {el.type} "
                                 f"(material={el.spec.material!r}); it is not in the BOQ")
            continue
        _note_defaults(el, ctx)
        for spec in recipe.lines:
            if not spec.applies_to(el):
                continue
            rows = MEASURES[spec.measure](el, spec.params, rules.get(spec.trade), ctx)
            if not rows:
                continue
            key_name, description = spec.work_item_key, spec.description
            if spec.split_by:
                value = spec.split_value(el) or "unspecified"
                key_name, description = f"{key_name}.{_slug(value)}", f"{description} - {value.replace('_', ' ')}"
            key = (key_name, spec.unit)
            line = lines.get(key)
            if line is None:
                line = lines[key] = DraftLine(key_name, description, spec.unit,
                                              spec.section, spec.trade, spec.rate_code, group=spec.work_item_key)
            line.rows.extend(rows)
            for r in rows:
                line.source_statuses[r.element_uid] = statuses.get(r.element_uid, "unknown")

    ordered = _number(list(lines.values()), section_order)
    return BoqDraft(lines=ordered, issues=ctx.issues)


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_") or "x"


def _natural(key: str):
    """Sort key where d2 comes before d10."""
    return [(0, int(part), "") if part.isdigit() else (1, 0, part) for part in re.split(r"(\d+)", key)]


def _number(lines: List[DraftLine], section_order: Sequence[str]) -> List[DraftLine]:
    first_seen: Dict[str, int] = {}
    for i, line in enumerate(lines):
        first_seen.setdefault(line.section, i)

    def section_rank(section: str):
        if section in section_order:
            return (0, section_order.index(section))
        return (1, first_seen[section])

    group_seen: Dict[str, int] = {}
    for i, line in enumerate(lines):
        group_seen.setdefault(line.group or line.work_item_key, i)

    sections = sorted(first_seen, key=section_rank)
    ordered = []
    for s_idx, section in enumerate(sections, start=1):
        # split lines stay together (D1, D2 ... counts in mark order), in the order their recipe line first appeared
        in_section = sorted((ln for ln in lines if ln.section == section),
                            key=lambda ln: (group_seen[ln.group or ln.work_item_key], _natural(ln.work_item_key)))
        for l_idx, line in enumerate(in_section, start=1):
            line.item_no = f"{s_idx}.{l_idx}"
            ordered.append(line)
    return ordered


def _check_openings(graph: ElementGraphView, ctx: MeasureContext):
    walls = {e.uid for e in graph.of_type("wall")}
    for op in graph.of_type(*OPENING_TYPES):
        host = op.props.host_wall if isinstance(op.props, OpeningProps) else None
        if host is None:
            ctx.warn(op.uid, f"{op.label}: not hosted in a wall, so it is not deducted anywhere")
        elif host not in walls:
            ctx.warn(op.uid, f"{op.label}: host wall is not in this BOQ (rejected or unreviewed)")
        if isinstance(op.props, OpeningProps):
            defaulted = [name for name in ("width", "height", "sill")
                         if getattr(op.props, name).origin == "project_default"]
            if defaulted:
                ctx.warn(op.uid, f"{op.label}: {', '.join(defaulted)} taken from project defaults", severity="info")


def _note_defaults(el, ctx: MeasureContext):
    props = el.props
    if isinstance(props, WallProps):
        defaulted = [name for name in ("length", "thickness", "height")
                     if getattr(props, name).origin == "project_default"]
        if defaulted:
            ctx.warn(el.uid, f"{el.label}: {', '.join(defaulted)} taken from project defaults", severity="info")
    elif isinstance(props, (StructuralProps, MepProps)):
        defaulted = [name for name in type(props).model_fields
                     if isinstance(getattr(props, name), Q) and getattr(props, name).origin == "project_default"]
        if defaulted:
            ctx.warn(el.uid, f"{el.label}: {', '.join(defaulted)} taken from project defaults", severity="info")
    elif isinstance(props, RoomProps) and el.type == "room" and not ctx.graph.faces_of(el.uid):
        ctx.warn(el.uid, f"{el.label}: no wall faces are linked to this room, so its wall finishes "
                         "(paint, dado) are not measured")
