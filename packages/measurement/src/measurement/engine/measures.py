"""
Named measure functions.

A recipe line names one of these (e.g. "wall.face_area") instead of carrying a free-form
formula, so there is no eval and every measure can be tested with hand calculations.

Each measure returns measurement-sheet rows (Nos x L x B x D = Qty). Deductions are
negative rows. Every row points at the element it came from; a deduction row points at
the opening, so clicking "Less: D1" highlights the door.
"""
import math
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Callable, Dict, List, Optional

from core_bim.legacy.schema import (
    EXTERIOR,
    PLUMBING_ATTR,
    UNKNOWN,
    FaceRoom,
    MepProps,
    OpeningProps,
    Q,
    RoomProps,
    StructuralProps,
    TankProps,
    WallFace,
    WallProps,
)
from core_bim.legacy.view import ElementGraphView, ElementView

from .rounding import product, to_decimal
from .rules import (
    BrickworkRule,
    CeilingRule,
    ConcreteRule,
    DadoRule,
    ElectricalRule,
    FaceRule,
    FlooringRule,
    FormworkRule,
    LintelRule,
    PIPE_TYPES,
    PaintingRule,
    PlumbingRule,
    Rounding,
    RuleSet,
    SkirtingRule,
    SteelRule,
    SunshadeRule,
    TradeRule,
)

EPS = 1e-9


@dataclass
class Row:
    element_uid: str
    description: str
    nos: Decimal
    length: Optional[Decimal]
    breadth: Optional[Decimal]
    depth: Optional[Decimal]
    quantity: Decimal
    is_deduction: bool
    rule_ref: str = ""


@dataclass
class Issue:
    element_uid: str
    severity: str  # info | warning | error
    message: str


class MeasureContext:
    def __init__(self, graph: ElementGraphView, rules: Optional[RuleSet] = None):
        self.graph = graph
        self.rules = rules   # for measures that need another trade's rule (steel uses the concrete volume)
        self.issues: List[Issue] = []
        self._warned = set()
        self.cache: Dict[tuple, object] = {}   # results several recipe lines share (a room's plumbing kit)

    def warn(self, element_uid: str, message: str, severity: str = "warning"):
        self.issues.append(Issue(element_uid, severity, message))

    def warn_once(self, element_uid: str, message: str, severity: str = "warning"):
        """For a measure several recipe lines call on the same element (one per point category)."""
        if (element_uid, message) not in self._warned:
            self._warned.add((element_uid, message))
            self.warn(element_uid, message, severity)


MeasureFn = Callable[[ElementView, dict, TradeRule, MeasureContext], List[Row]]
MEASURES: Dict[str, MeasureFn] = {}


def measure(name: str):
    def register(fn: MeasureFn) -> MeasureFn:
        MEASURES[name] = fn
        return fn
    return register


# --------------------------------------------------------------------------- helpers

class _Dims:
    def __init__(self, rounding: Rounding):
        self.r = rounding

    def dim(self, value: float) -> Decimal:
        return to_decimal(value, self.r.dimension)

    def thk(self, value: float) -> Decimal:
        return to_decimal(value, self.r.thickness)

    def row(self, element_uid, description, nos=1, length=None, breadth=None, depth=None,
            deduction=False, rule_ref="") -> Row:
        nos = nos if isinstance(nos, Decimal) else Decimal(repr(nos))
        qty = to_decimal(float(product(nos, length, breadth, depth)), self.r.quantity)
        if deduction:
            qty = -qty
        return Row(element_uid, description, nos, length, breadth, depth, qty, deduction, rule_ref)

    def area_row(self, element_uid, description, area: float, deduction=False, rule_ref="") -> Row:
        """A row whose quantity is an area with no L x B (a room outline that isn't a rectangle)."""
        qty = to_decimal(area, self.r.quantity)
        return Row(element_uid, description, Decimal(1), None, None, None, -qty if deduction else qty,
                   deduction, rule_ref)

    def volume_row(self, element_uid, description, area: float, depth: Decimal, deduction=False,
                   rule_ref="") -> Row:
        """Area (in the description, no L x B) x D: a slab panel or footing slope that isn't a rectangle."""
        area_d = to_decimal(area, 0.001)
        qty = to_decimal(float(area_d * depth), self.r.quantity)
        return Row(element_uid, f"{description}, area {area_d} m2", Decimal(1), None, None, depth,
                   -qty if deduction else qty, deduction, rule_ref)


def _require(rule: TradeRule, cls, measure_name: str):
    if not isinstance(rule, cls):
        wanted = cls.model_fields["trade"].default if cls is not FaceRule else "plaster', 'painting' or 'dado"
        raise ValueError(f"measure '{measure_name}' needs a '{wanted}' rule, got trade '{rule.trade}'")
    return rule


def _wall_props(wall: ElementView) -> WallProps:
    if not isinstance(wall.props, WallProps):
        raise ValueError(f"{wall.label} is not a wall")
    return wall.props


def _hosted_openings(wall: ElementView, ctx: MeasureContext) -> List[ElementView]:
    return [o for o in ctx.graph.openings_in(wall.uid) if isinstance(o.props, OpeningProps)]


def _opening_label(op: ElementView) -> str:
    p: OpeningProps = op.props
    mark = p.mark or op.name or op.type
    return f"{mark} ({op.type} {p.width.value:.2f} x {p.height.value:.2f})"


def _face_class(face: WallFace) -> str:
    return "external" if face.adjoins == EXTERIOR else "internal"


def _wall_title(wall: ElementView, p: WallProps) -> str:
    return f"{wall.level_name} - {wall.label} ({p.thickness.value * 1000:.0f} mm)"


# --------------------------------------------------------------------------- walls: masonry

def _masonry_deductions(wall, rule: BrickworkRule, d: _Dims, ctx, thickness: Optional[Decimal]):
    """Openings (and lintels) deducted only as far as they lie in the wall: a wall lower than its door (an old
    block's walls measured up to the plinth) loses the door up to the wall's top, and no lintel."""
    rows = []
    wall_h = _wall_props(wall).height.value
    for op in _hosted_openings(wall, ctx):
        p: OpeningProps = op.props
        band = rule.band_for(p.area)
        if not band.deduct:
            continue
        sill = p.sill.value if p.sill else 0.0
        height = min(p.height.value, max(wall_h - sill, 0.0))
        if height <= EPS:
            continue
        ref = f"{rule.clause}: opening {p.area:.2f} m2 > {_prev_limit(rule.opening_deduction, band)} m2, deducted"
        if height < p.height.value - EPS:
            ref += f", up to the wall's top ({height:.2f} of {p.height.value:.2f} m)"
        rows.append(d.row(op.uid, f"Less: {_opening_label(op)}", 1,
                          d.dim(p.width.value), thickness, d.dim(height), deduction=True, rule_ref=ref))
        lintel = rule.lintel_deduction
        lintel_depth = min(lintel.depth, max(wall_h - sill - p.height.value, 0.0))
        if lintel.enabled and lintel_depth > EPS:
            rows.append(d.row(op.uid, f"Less: lintel over {p.mark or op.label}", 1,
                              d.dim(p.width.value + 2 * lintel.bearing_each_side), thickness,
                              d.dim(lintel_depth), deduction=True,
                              rule_ref=f"{rule.clause}: lintel deduction enabled"))
    return rows


def _prev_limit(bands, band) -> str:
    idx = bands.index(band)
    return "0" if idx == 0 else f"{bands[idx - 1].max_area:g}"


@measure("wall.volume")
def wall_volume(wall: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """Masonry in m3: L x T x H, less openings per the brickwork deduction bands."""
    rule = _require(rule, BrickworkRule, "wall.volume")
    p = _wall_props(wall)
    d = _Dims(rule.rounding)
    t = d.thk(p.thickness.value)
    rows = [d.row(wall.uid, _wall_title(wall, p), 1, d.dim(p.length.value), t, d.dim(p.height.value))]
    return rows + _masonry_deductions(wall, rule, d, ctx, t)


@measure("wall.area")
def wall_area(wall: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """Masonry in m2 (e.g. half-brick walls): L x H, less openings per the brickwork bands."""
    rule = _require(rule, BrickworkRule, "wall.area")
    p = _wall_props(wall)
    d = _Dims(rule.rounding)
    rows = [d.row(wall.uid, _wall_title(wall, p), 1, d.dim(p.length.value), None, d.dim(p.height.value))]
    return rows + _masonry_deductions(wall, rule, d, ctx, None)


@measure("wall.length")
def wall_length(wall: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    p = _wall_props(wall)
    d = _Dims(rule.rounding)
    return [d.row(wall.uid, _wall_title(wall, p), 1, d.dim(p.length.value))]


# --------------------------------------------------------------------------- walls: plaster

def _faces(wall: ElementView, p: WallProps, ctx: MeasureContext) -> List[WallFace]:
    faces = list(p.faces)
    if not faces:
        ctx.warn(wall.uid, f"{wall.label}: no face data, assuming two internal faces of the wall length")
        faces = [WallFace(side="a", adjoins=UNKNOWN, length=p.length), WallFace(side="b", adjoins=UNKNOWN, length=p.length)]
    if any(f.adjoins == UNKNOWN for f in faces):
        ctx.warn(wall.uid, f"{wall.label}: face adjacency unknown, treated as internal", severity="info")
    return faces


def _pick_face(faces: List[WallFace], preferred_class: str) -> WallFace:
    for f in faces:
        if _face_class(f) == preferred_class:
            return f
    return faces[0]


def _face_rows(wall: ElementView, p: WallProps, faces: List[WallFace], selected: set, rule: FaceRule,
               d: _Dims, ctx: MeasureContext, band: Optional[tuple] = None, part: Optional[FaceRoom] = None,
               room_name: str = "") -> List[Row]:
    """
    Rows for the faces in `selected` (sides "a"/"b") of one wall, between heights band = (lo, hi) above the
    floor (None = the full height), with openings deducted and reveals added per the rule's area bands.
    The band an opening falls in goes by the whole opening's area; only its part inside (lo, hi) is deducted.
    With `part`, only that room's stretch of the face is measured, with the openings in it.
    """
    full = band is None
    lo, hi = (0.0, p.height.value) if full else (max(0.0, band[0]), min(p.height.value, band[1]))
    if hi - lo <= EPS or not selected:
        return []
    title = _wall_title(wall, p)
    band_text = ("" if full else f", {lo:.2f}-{hi:.2f} m") + (f", in {room_name}" if part and room_name else "")
    rows = [
        d.row(wall.uid, f"{title}, face {f.side} ({_face_class(f)}){band_text}", 1,
              d.dim(part.length if part else f.length.value), None, d.dim(hi - lo))
        for f in faces if f.side in selected
    ]

    openings = _hosted_openings(wall, ctx)
    if part is not None:
        openings = [op for op in openings if op.uid in part.openings]
    for op in openings:
        op_p: OpeningProps = op.props
        bottom, top = op_p.sill.value, op_p.sill.value + op_p.height.value
        overlap = op_p.height.value if full else min(hi, top) - max(lo, bottom)
        if overlap <= EPS:
            continue
        ob = rule.band_for(op_p.area)
        if ob.deduct_faces == 2:
            sides = [f.side for f in faces]
        elif ob.deduct_faces == 1:
            sides = [_pick_face(faces, rule.one_face_deduct_from).side]
        else:
            sides = []
        ref = f"{rule.clause}: opening {op_p.area:.2f} m2, deduct {ob.deduct_faces} face(s)" + \
              (", add reveals" if ob.add_reveals else "")
        for side in sides:
            if side in selected:
                rows.append(d.row(op.uid, f"Less: {_opening_label(op)}, face {side}", 1,
                                  d.dim(op_p.width.value), None, d.dim(overlap), deduction=True, rule_ref=ref))
        if ob.add_reveals and _pick_face(faces, rule.reveals_to).side in selected:
            soffit = full or lo < top <= hi + EPS
            sill = bottom > 0 and (full or lo - EPS <= bottom < hi)
            parts = ["jambs"] + (["soffit"] if soffit else []) + (["sill"] if sill else [])
            perimeter = 2 * overlap + (op_p.width.value if soffit else 0.0) + (op_p.width.value if sill else 0.0)
            rows.append(d.row(op.uid, f"Add: {', '.join(parts)} of {op_p.mark or op.label}",
                              1, d.dim(perimeter), d.thk(p.thickness.value), None, rule_ref=ref))
    return rows


@measure("wall.face_area")
def wall_face_area(wall: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """
    Face finishes (plaster, paint) in m2 for the faces selected by params["faces"]:
    "internal", "external" or "both". Opening deductions and reveal additions follow
    the rule's area bands.
    """
    rule = _require(rule, FaceRule, "wall.face_area")
    wanted = params.get("faces", "both")
    p = _wall_props(wall)
    d = _Dims(rule.rounding)
    faces = _faces(wall, p, ctx)
    selected = {f.side for f in faces if wanted == "both" or _face_class(f) == wanted}
    return _face_rows(wall, p, faces, selected, rule, d, ctx)


# --------------------------------------------------------------------------- rooms

def _room_props(room: ElementView) -> RoomProps:
    if not isinstance(room.props, RoomProps):
        raise ValueError(f"{room.label} is not a room")
    return room.props


def _attr(room: ElementView, name: str, default: float = 0.0) -> float:
    try:
        return float(room.spec.attrs.get(name, default))
    except (TypeError, ValueError):
        return default


def _room_title(room: ElementView, p: RoomProps) -> str:
    name = p.name or room.label
    return f"{room.level_name} - {name}" if name == room.label else f"{room.level_name} - {room.label} ({name})"


def _room_openings(room: ElementView, ctx: MeasureContext) -> List[tuple]:
    """(opening, host wall) for every opening in the room's stretches of wall face, each once."""
    seen, found = set(), []
    for wall, _, part in ctx.graph.faces_of(room.uid):
        for op in _hosted_openings(wall, ctx):
            if op.uid in part.openings and op.uid not in seen:
                seen.add(op.uid)
                found.append((op, wall))
    return found


def _clear_area_rows(room: ElementView, p: RoomProps, d: _Dims, limit: float, clause: str) -> List[Row]:
    title = _room_title(room, p)
    if p.length and p.breadth:
        rows = [d.row(room.uid, title, 1, d.dim(p.length.value), d.dim(p.breadth.value))]
    else:
        rows = [d.area_row(room.uid, f"{title}, area of outline", p.area.value)]
    for cut in p.cuts:
        if cut.area > limit + EPS:
            rows.append(d.area_row(cut.element or room.uid, f"Less: {cut.kind} {cut.area:.2f} m2", cut.area,
                                   deduction=True, rule_ref=f"{clause}: over {limit:g} m2, deducted"))
    return rows


@measure("room.floor_area")
def room_floor_area(room: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """
    Flooring in m2: clear area between wall faces, less columns/cuts over the rule's limit, plus a share of
    the floor under each doorway (width x wall thickness) in the room's walls.
    """
    rule = _require(rule, FlooringRule, "room.floor_area")
    p = _room_props(room)
    d = _Dims(rule.rounding)
    rows = _clear_area_rows(room, p, d, rule.no_deduction_up_to, rule.clause)
    share = Decimal(repr(rule.threshold_share))
    if share > 0:
        for op, wall in _room_openings(room, ctx):
            if op.type not in rule.threshold_types:
                continue
            op_p: OpeningProps = op.props
            rows.append(d.row(op.uid, f"Add: floor in doorway {op_p.mark or op.label}", share,
                              d.dim(op_p.width.value), d.thk(_wall_props(wall).thickness.value),
                              rule_ref=f"{rule.clause}: {rule.threshold_share:g} of the doorway to each room"))
        for gap in (g for g in p.gaps if g.kind == "doorway" and g.thickness > 0):
            rows.append(d.row(room.uid, f"Add: floor in doorway gap {gap.width:.2f} m (no door drawn)", share,
                              d.dim(gap.width), d.thk(gap.thickness),
                              rule_ref=f"{rule.clause}: {rule.threshold_share:g} of the doorway to each room"))
    return rows


@measure("room.ceiling_area")
def room_ceiling_area(room: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """Ceiling plaster, paint or false ceiling in m2: the room's clear area, less cuts over the rule's limit."""
    rule = _require(rule, CeilingRule, "room.ceiling_area")
    p = _room_props(room)
    return _clear_area_rows(room, p, _Dims(rule.rounding), rule.no_deduction_up_to, rule.clause)


@measure("room.skirting")
def room_skirting(room: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """Skirting in running metres: the room perimeter less openings at floor level (sill <= skirting height)."""
    rule = _require(rule, SkirtingRule, "room.skirting")
    p = _room_props(room)
    d = _Dims(rule.rounding)
    if _attr(room, "dado_from") <= EPS < _attr(room, "dado_to"):
        ctx.warn(room.uid, f"{room.label}: dado starts at the floor, so no skirting", severity="info")
        return []
    height = _attr(room, "skirting_height", 0.1)
    rows = [d.row(room.uid, f"{_room_title(room, p)}, perimeter", 1, d.dim(p.perimeter.value))]
    if rule.deduct_openings:
        for op, _ in _room_openings(room, ctx):
            op_p: OpeningProps = op.props
            if op_p.sill.value <= height + EPS:
                rows.append(d.row(op.uid, f"Less: {_opening_label(op)}", 1, d.dim(op_p.width.value),
                                  deduction=True, rule_ref=f"{rule.clause}: opening at floor level"))
        for gap in p.gaps:
            what = "doorway gap" if gap.kind == "doorway" else "open edge"
            rows.append(d.row(room.uid, f"Less: {what} {gap.width:.2f} m (no wall drawn)", 1, d.dim(gap.width),
                              deduction=True, rule_ref=f"{rule.clause}: opening at floor level"))
    return rows


@measure("room.dado_area")
def room_dado_area(room: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """Dado tiles in m2 on the room's wall faces between spec.attrs dado_from and dado_to (m above floor)."""
    rule = _require(rule, DadoRule, "room.dado_area")
    lo, hi = _attr(room, "dado_from"), _attr(room, "dado_to")
    if hi - lo <= EPS:
        return []
    d = _Dims(rule.rounding)
    rows = []
    for wall, face, part in ctx.graph.faces_of(room.uid):
        p = _wall_props(wall)
        rows += _face_rows(wall, p, p.faces, {face.side}, rule, d, ctx, band=(lo, hi), part=part,
                           room_name=room.label)
    return rows


@measure("room.wall_paint")
def room_wall_paint(room: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """
    Interior paint in m2 on the room's internal wall faces, measured like plaster (same deductions), from
    spec.attrs paint_from (m above floor, the top of a dado) to the wall's clear height. External faces are
    painted by the wall items.
    """
    rule = _require(rule, PaintingRule, "room.wall_paint")
    start = _attr(room, "paint_from")
    d = _Dims(rule.rounding)
    rows = []
    for wall, face, part in ctx.graph.faces_of(room.uid):
        if face.adjoins == EXTERIOR:
            continue
        p = _wall_props(wall)
        rows += _face_rows(wall, p, p.faces, {face.side}, rule, d, ctx,
                           band=None if start <= EPS else (start, float("inf")), part=part, room_name=room.label)
    return rows


# --------------------------------------------------------------------------- doors and windows

def _opening_props(op: ElementView) -> OpeningProps:
    if not isinstance(op.props, OpeningProps):
        raise ValueError(f"{op.label} is not a door, window or opening")
    return op.props


@measure("opening.area")
def opening_area(op: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """Door shutters and windows in m2: width x height."""
    p = _opening_props(op)
    d = _Dims(rule.rounding)
    return [d.row(op.uid, f"{op.level_name} - {_opening_label(op)}", 1, d.dim(p.width.value), None,
                  d.dim(p.height.value))]


@measure("opening.frame_length")
def opening_frame_length(op: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """Frames in running metres: params["shape"] "door" = 2 x height + width, "window" = the perimeter."""
    p = _opening_props(op)
    d = _Dims(rule.rounding)
    w, h = p.width.value, p.height.value
    if params.get("shape", "door") == "window":
        length, how = 2 * (w + h), f"2 x ({w:.2f} + {h:.2f})"
    else:
        length, how = 2 * h + w, f"2 x {h:.2f} + {w:.2f}"
    return [d.row(op.uid, f"{op.level_name} - {p.mark or op.label} frame, {how}", 1, d.dim(length))]


@measure("opening.lintel")
def opening_lintel(op: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """RCC lintel in m3: (width + bearing both sides) x host wall thickness x depth."""
    rule = _require(rule, LintelRule, "opening.lintel")
    p = _opening_props(op)
    wall = ctx.graph.get(p.host_wall)
    if wall is None or not isinstance(wall.props, WallProps):
        ctx.warn(op.uid, f"{op.label}: no host wall in this BOQ, so its lintel is not measured")
        return []
    d = _Dims(rule.rounding)
    return [d.row(op.uid, f"{op.level_name} - lintel over {_opening_label(op)}", 1,
                  d.dim(p.width.value + 2 * rule.bearing_each_side), d.thk(wall.props.thickness.value),
                  d.dim(rule.depth), rule_ref=f"{rule.clause}: {rule.bearing_each_side:g} m bearing each side")]


@measure("opening.sunshade")
def opening_sunshade(op: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """RCC sunshade (chajja) in m3: (width + extra both sides) x projection x average thickness."""
    rule = _require(rule, SunshadeRule, "opening.sunshade")
    p = _opening_props(op)
    d = _Dims(rule.rounding)
    return [d.row(op.uid, f"{op.level_name} - sunshade over {_opening_label(op)}", 1,
                  d.dim(p.width.value + 2 * rule.extra_each_side), d.dim(rule.projection),
                  d.thk(rule.average_thickness))]


# --------------------------------------------------------------------------- structure (RCC and PCC)
#
# Sizes are physical and already trimmed at junctions by the extractor (column first, then beam, then slab):
# a column runs to the underside of the slab through the beams, a beam's length is its clear span between
# column faces, a slab panel's area includes the strip over its beams. See StructuralProps.

def _struct_props(el: ElementView) -> StructuralProps:
    if not isinstance(el.props, StructuralProps):
        raise ValueError(f"{el.label} has no structural sizes")
    return el.props


def _has(el: ElementView, p: StructuralProps, ctx: MeasureContext, *names: str) -> bool:
    missing = [n for n in names if getattr(p, n) is None or getattr(p, n).value <= EPS]
    if missing:
        ctx.warn(el.uid, f"{el.label}: no {', '.join(missing)}, so this {el.type} is not measured")
    return not missing


def _struct_title(el: ElementView, p: StructuralProps) -> str:
    mark = f" ({p.mark})" if p.mark and p.mark != el.label else ""
    return f"{el.level_name} - {el.label}{mark}"


def _column_section(p: StructuralProps):
    """(area, perimeter, text) of a column's cross-section."""
    if p.shape == "round":
        dia = p.diameter.value
        return math.pi * dia * dia / 4, math.pi * dia, f"dia {dia:.3f}"
    w, dp = p.width.value, p.depth.value
    return w * dp, 2 * (w + dp), f"{w:.3f} x {dp:.3f}"


def _column_ok(el, p, ctx) -> bool:
    return _has(el, p, ctx, "height", *(("diameter",) if p.shape == "round" else ("width", "depth")))


@measure("column.volume")
def column_volume(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """Column concrete in m3: section x height (top of footing or floor to the underside of the slab above)."""
    rule = _require(rule, ConcreteRule, "column.volume")
    p = _struct_props(el)
    if not _column_ok(el, p, ctx):
        return []
    d = _Dims(rule.rounding)
    title = _struct_title(el, p)
    ref = f"{rule.clause}: to the underside of the slab"
    if p.shape == "round":
        area, _, text = _column_section(p)
        return [d.volume_row(el.uid, f"{title}, {text}, pi/4 x dia2", area, d.dim(p.height.value), rule_ref=ref)]
    return [d.row(el.uid, title, 1, d.thk(p.width.value), d.thk(p.depth.value), d.dim(p.height.value),
                  rule_ref=ref)]


def _beam_slab(p: StructuralProps):
    """(slab thickness over the beam, number of sides the slab continues on)."""
    slab = p.slab_thickness.value if p.slab_thickness else 0.0
    if slab <= EPS:
        return 0.0, 0
    sides = 2 if p.slab_sides is None else max(0, min(2, p.slab_sides))
    return slab, sides


def _beam_depth_below_slab(p: StructuralProps) -> float:
    """0 for a hidden beam (no deeper than the slab over it: HB1 400 x 125 under a 126 slab)."""
    slab, sides = _beam_slab(p)
    return max(p.depth.value - slab, 0.0) if sides else p.depth.value


@measure("column.formwork")
def column_formwork(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """Column formwork in m2: perimeter x height, less the ends of beams framing in (rule)."""
    rule = _require(rule, FormworkRule, "column.formwork")
    p = _struct_props(el)
    if not _column_ok(el, p, ctx):
        return []
    d = _Dims(rule.rounding)
    _, perimeter, text = _column_section(p)
    how = "pi x dia" if p.shape == "round" else "2 x (w + d)"
    rows = [d.row(el.uid, f"{_struct_title(el, p)}, perimeter {how} ({text})", 1, d.dim(perimeter), None,
                  d.dim(p.height.value))]
    if rule.column_deduct_beam_ends:
        for beam in ctx.graph.framing_into(el.uid):
            bp = beam.props
            if bp.width is None or bp.depth is None or _beam_depth_below_slab(bp) <= EPS:
                continue
            mark = f" ({bp.mark})" if bp.mark else ""
            rows.append(d.row(beam.uid, f"Less: end of {beam.label}{mark}", 1, d.thk(bp.width.value), None,
                              d.thk(_beam_depth_below_slab(bp)), deduction=True,
                              rule_ref=f"{rule.clause}: beam ends framing in are not formed"))
    return rows


@measure("beam.volume")
def beam_volume(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """
    Beam concrete in m3: width x depth x clear span. Under a slab the depth is measured below the slab
    (the slab is measured over the beam) unless the rule's beams_below_slab is off; a hidden beam no deeper than
    the slab is then all in the slab and gives no row.
    """
    rule = _require(rule, ConcreteRule, "beam.volume")
    p = _struct_props(el)
    if not _has(el, p, ctx, "width", "depth", "length"):
        return []
    d = _Dims(rule.rounding)
    slab, sides = _beam_slab(p)
    title = _struct_title(el, p)
    if rule.beams_below_slab and sides:
        if p.depth.value - slab <= EPS:
            return []
        depth, ref = p.depth.value - slab, f"{rule.clause}: below the slab ({p.depth.value:.3f} - {slab:.3f})"
        title += ", below the slab"
    else:
        depth, ref = p.depth.value, f"{rule.clause}: full depth"
    return [d.row(el.uid, title, 1, d.dim(p.length.value), d.thk(p.width.value), d.thk(depth), rule_ref=ref)]


@measure("beam.formwork")
def beam_formwork(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """
    Beam formwork in m2: clear span x (both sides + soffit). A side under the slab is formed below the slab;
    an outer side (no slab beyond it) to the slab top. params["soffit"] False: the beam sits on PCC or
    masonry (plinth and tie beams), sides only.
    """
    rule = _require(rule, FormworkRule, "beam.formwork")
    p = _struct_props(el)
    if not _has(el, p, ctx, "width", "depth", "length"):
        return []
    d = _Dims(rule.rounding)
    slab, sides = _beam_slab(p)
    side_depths = [max(p.depth.value - slab, 0.0)] * sides + [p.depth.value] * (2 - sides)
    soffit = params.get("soffit", True)
    girth = sum(side_depths) + (p.width.value if soffit else 0.0)
    how = " + ".join(f"{x:.3f}" for x in side_depths) + (f" + soffit {p.width.value:.3f}" if soffit else "")
    return [d.row(el.uid, f"{_struct_title(el, p)}, sides {how}", 1, d.dim(p.length.value), d.thk(girth),
                  rule_ref=f"{rule.clause}: sides" + (" and soffit" if soffit else " only"))]


def _slab_gross(el, p: StructuralProps, d: _Dims, depth: Optional[Decimal]) -> Row:
    title = _struct_title(el, p)
    if p.length and p.width:
        return d.row(el.uid, title, 1, d.dim(p.length.value), d.dim(p.width.value), depth)
    if depth is None:
        return d.area_row(el.uid, f"{title}, area of outline", p.area.value)
    return d.volume_row(el.uid, f"{title}, outline", p.area.value, depth)


@measure("slab.volume")
def slab_volume(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """Slab concrete in m3: panel area (over the beams too) x thickness, less openings over the rule's limit."""
    rule = _require(rule, ConcreteRule, "slab.volume")
    p = _struct_props(el)
    if not _has(el, p, ctx, "area", "thickness"):
        return []
    d = _Dims(rule.rounding)
    t = d.thk(p.thickness.value)
    rows = [_slab_gross(el, p, d, t)]
    if not rule.beams_below_slab and p.over_beams and p.over_beams.value > EPS:
        rows.append(d.volume_row(el.uid, "Less: over beams (measured full depth)", p.over_beams.value, t,
                                 deduction=True, rule_ref=f"{rule.clause}: beams measured full depth"))
    limit = rule.slab_opening_no_deduction_up_to
    for op in p.openings:
        if op.area > limit + EPS:
            rows.append(d.volume_row(op.element or el.uid, f"Less: {op.kind}", op.area, t, deduction=True,
                                     rule_ref=f"{rule.clause}: opening over {limit:g} m2, deducted"))
    return rows


@measure("slab.formwork")
def slab_formwork(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """
    Slab formwork in m2: the soffit (panel area less what rests on beams, columns and walls, less openings
    over the rule's limit) plus the free edges and those openings' edges x thickness.
    """
    rule = _require(rule, FormworkRule, "slab.formwork")
    p = _struct_props(el)
    if not _has(el, p, ctx, "area", "thickness"):
        return []
    d = _Dims(rule.rounding)
    t = d.thk(p.thickness.value)
    rows = [_slab_gross(el, p, d, None)]
    if p.over_beams is None and p.over_supports is None:
        ctx.warn(el.uid, f"{el.label}: no area over beams or walls given, so the whole panel is taken as soffit",
                 severity="info")
    no_form = f"{rule.clause}: no formwork where concrete meets concrete or masonry"
    for q, what in ((p.over_beams, "resting on beams"), (p.over_supports, "resting on columns and walls")):
        if q and q.value > EPS:
            rows.append(d.area_row(el.uid, f"Less: {what}", q.value, deduction=True, rule_ref=no_form))
    limit = rule.opening_no_deduction_up_to
    for op in p.openings:
        if op.area > limit + EPS:
            ref = f"{rule.clause}: opening over {limit:g} m2"
            rows.append(d.area_row(op.element or el.uid, f"Less: {op.kind}", op.area, deduction=True, rule_ref=ref))
            if op.perimeter > EPS:
                rows.append(d.row(op.element or el.uid, f"Add: edges of {op.kind}", 1, d.dim(op.perimeter),
                                  None, t, rule_ref=ref))
    if p.free_edge and p.free_edge.value > EPS:
        rows.append(d.row(el.uid, "Add: free edges", 1, d.dim(p.free_edge.value), None, t,
                          rule_ref=f"{rule.clause}: slab edges with no beam"))
    return rows


def _footing_slope(el, p: StructuralProps, ctx: MeasureContext):
    """(edge depth, top length, top width) of a sloped footing, or None when it is flat."""
    if p.edge_depth is None or p.edge_depth.value >= p.depth.value - EPS:
        return None
    if not (p.top_length and p.top_width):
        ctx.warn(el.uid, f"{el.label}: sloped footing with no top size, measured flat")
        return None
    return p.edge_depth.value, p.top_length.value, p.top_width.value


def _footing_outline(p: StructuralProps) -> bool:
    """A footing given by its outline's area and perimeter (not a rectangle) rather than L x B."""
    return not (p.length and p.width) and bool(p.area and p.perimeter)


@measure("footing.volume")
def footing_volume(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """
    Footing concrete in m3: L x B x D, or for a sloped top L x B x edge depth plus the frustum
    (A1 + A2 + 4 Am) / 6 x h up to the top size (prismoidal formula). A footing that isn't a rectangle:
    its area x D.
    """
    rule = _require(rule, ConcreteRule, "footing.volume")
    p = _struct_props(el)
    d = _Dims(rule.rounding)
    title = _struct_title(el, p)
    if _footing_outline(p):
        if not _has(el, p, ctx, "depth"):
            return []
        return [d.volume_row(el.uid, f"{title}, outline", p.area.value, d.thk(p.depth.value))]
    if not _has(el, p, ctx, "length", "width", "depth"):
        return []
    L, B = d.dim(p.length.value), d.dim(p.width.value)
    slope = _footing_slope(el, p, ctx)
    if slope is None:
        return [d.row(el.uid, title, 1, L, B, d.thk(p.depth.value))]
    edge, top_l, top_b = slope
    a, b = float(d.dim(top_l)), float(d.dim(top_b))
    h = d.thk(p.depth.value - edge)
    a1, a2, am = float(L) * float(B), a * b, (float(L) + a) / 2 * (float(B) + b) / 2
    return [d.row(el.uid, f"{title}, base", 1, L, B, d.thk(edge)),
            d.volume_row(el.uid, f"{title}, sloped top to {a:.2f} x {b:.2f}: (A1 + A2 + 4 Am) / 6",
                         (a1 + a2 + 4 * am) / 6, h, rule_ref=f"{rule.clause}: prismoidal formula")]


@measure("footing.formwork")
def footing_formwork(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """Footing formwork in m2: the vertical sides; a sloped top only when steeper than the rule's limit."""
    rule = _require(rule, FormworkRule, "footing.formwork")
    p = _struct_props(el)
    d = _Dims(rule.rounding)
    if _footing_outline(p):
        if not _has(el, p, ctx, "depth"):
            return []
        return [d.row(el.uid, f"{_struct_title(el, p)}, sides along the outline", 1, d.dim(p.perimeter.value), None,
                      d.thk(p.depth.value), rule_ref=f"{rule.clause}: vertical sides")]
    if not _has(el, p, ctx, "length", "width", "depth"):
        return []
    L, B = p.length.value, p.width.value
    slope = _footing_slope(el, p, ctx)
    vertical = slope[0] if slope else p.depth.value
    rows = [d.row(el.uid, f"{_struct_title(el, p)}, sides 2 x ({L:.2f} + {B:.2f})", 1, d.dim(2 * (L + B)), None,
                  d.thk(vertical), rule_ref=f"{rule.clause}: vertical sides")]
    if slope:
        edge, a, b = slope
        rise = p.depth.value - edge
        # the two faces rising across B (bottom edge L, top edge a), then the two rising across L
        for bottom, top, run in ((L, a, (B - b) / 2), (B, b, (L - a) / 2)):
            if run > EPS and rise / run > rule.footing_slope_formed_above + EPS:
                rows.append(d.row(el.uid, f"Sloped faces, ({bottom:.2f} + {top:.2f}) / 2 x slant height", 2,
                                  d.dim((bottom + top) / 2), None, d.dim(math.hypot(rise, run)),
                                  rule_ref=f"{rule.clause}: slope steeper than "
                                           f"{rule.footing_slope_formed_above:g}:1 is formed"))
    return rows


@measure("pcc.volume")
def pcc_volume(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """
    PCC bed under a footing in m3: (L + 2 x offset) x (B + 2 x offset) x the rule's thickness. Under a footing
    that isn't a rectangle: (area + perimeter x offset + 4 x offset2) x thickness (exact for square corners).
    """
    rule = _require(rule, ConcreteRule, "pcc.volume")
    p = _struct_props(el)
    d = _Dims(rule.rounding)
    off = rule.pcc_offset_each_side
    if _footing_outline(p):
        area = p.area.value + p.perimeter.value * off + 4 * off * off
        return [d.volume_row(el.uid, f"{_struct_title(el, p)}, PCC bed {off:g} m wider all round", area,
                             d.thk(rule.pcc_thickness), rule_ref=f"{rule.clause}: PCC bed")]
    if not _has(el, p, ctx, "length", "width"):
        return []
    return [d.row(el.uid, f"{_struct_title(el, p)}, PCC bed {off:g} m wider each side", 1,
                  d.dim(p.length.value + 2 * off), d.dim(p.width.value + 2 * off), d.thk(rule.pcc_thickness),
                  rule_ref=f"{rule.clause}: PCC bed")]


@measure("stair.volume")
def stair_volume(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """
    Stair flight concrete in m3: the waist slab along the slope (sqrt(going2 + rise2) x width x waist) plus the
    steps on it (risers x width x tread x riser / 2).
    """
    rule = _require(rule, ConcreteRule, "stair.volume")
    p = _struct_props(el)
    if not _has(el, p, ctx, "width", "length", "height", "thickness"):
        return []
    d = _Dims(rule.rounding)
    title = _struct_title(el, p)
    slope = math.hypot(p.length.value, p.height.value)
    rows = [d.row(el.uid, f"{title}, waist slab along the slope", 1, d.dim(slope), d.dim(p.width.value),
                  d.thk(p.thickness.value), rule_ref=f"{rule.clause}: waist slab")]
    if p.risers:
        tread, riser = p.length.value / p.risers, p.height.value / p.risers
        rows.append(d.row(el.uid, f"{title}, steps: tread {tread:.3f} x riser {riser:.3f} / 2", p.risers,
                          d.dim(p.width.value), d.thk(tread), d.thk(riser / 2), rule_ref=f"{rule.clause}: steps"))
    else:
        ctx.warn(el.uid, f"{el.label}: no number of risers, so the steps on the waist slab aren't measured")
    return rows


@measure("stair.formwork")
def stair_formwork(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """Stair flight formwork in m2: the soffit along the slope and the riser faces (sides between walls: none)."""
    rule = _require(rule, FormworkRule, "stair.formwork")
    p = _struct_props(el)
    if not _has(el, p, ctx, "width", "length", "height"):
        return []
    d = _Dims(rule.rounding)
    title = _struct_title(el, p)
    rows = [d.row(el.uid, f"{title}, soffit along the slope", 1,
                  d.dim(math.hypot(p.length.value, p.height.value)), d.dim(p.width.value),
                  rule_ref=f"{rule.clause}: soffit")]
    if p.risers:
        rows.append(d.row(el.uid, f"{title}, risers", p.risers, d.dim(p.width.value), None,
                          d.thk(p.height.value / p.risers), rule_ref=f"{rule.clause}: riser faces"))
    return rows


VOLUME_MEASURES = {"column": column_volume, "beam": beam_volume, "slab": slab_volume, "footing": footing_volume,
                   "stair": stair_volume}


@measure("rcc.steel")
def rcc_steel(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """Reinforcement in kg: the element's concrete (as measured) x kg per m3 (its own, else the rule's table)."""
    rule = _require(rule, SteelRule, "rcc.steel")
    p = _struct_props(el)
    volume_fn = VOLUME_MEASURES.get(el.type)
    if volume_fn is None:
        return []
    concrete = ctx.rules.get("concrete") if ctx.rules else None
    if not isinstance(concrete, ConcreteRule):
        concrete = ConcreteRule()
    quiet = MeasureContext(ctx.graph, ctx.rules)   # the concrete line already reports missing sizes
    volume = sum((r.quantity for r in volume_fn(el, {}, concrete, quiet)), Decimal(0))
    if volume <= 0:
        return []
    kg, ref = p.steel_kg_per_m3, "this element's kg/m3"
    if kg is None:
        kg, ref = rule.rate_for(p.role, el.type), rule.clause
    if kg is None:
        ctx.warn(el.uid, f"{el.label}: no kg/m3 for {p.role or el.type} in the steel rule, so no steel is measured")
        return []
    qty = to_decimal(float(volume) * kg, rule.rounding.quantity)
    return [Row(el.uid, f"{_struct_title(el, p)}: {volume} m3 x {kg:g} kg/m3", Decimal(1), None, None, None,
                qty, False, ref)]


# --------------------------------------------------------------------------- electrical (DESIGN.md §16.3)

def _mep_props(el: ElementView) -> MepProps:
    if not isinstance(el.props, MepProps):
        raise ValueError(f"{el.label} is not an MEP element")
    return el.props


def _mep_title(el: ElementView, p: MepProps) -> str:
    mark = f" {p.mark}" if p.mark and p.mark != el.label else ""
    room = f" ({p.room})" if p.room else ""
    return f"{el.level_name} - {el.label}{mark}{room}"


def _kind_text(kind: str) -> str:
    return kind.replace("_", " ")


def _counted_by_schedule(p: MepProps, rule: ElectricalRule, ctx: MeasureContext) -> bool:
    """A fixture of a schedule kind on a switch board that has a schedule row: the row is counted instead."""
    if p.kind not in rule.schedule_kinds or not p.board:
        return False
    board = ctx.graph.get(p.board)
    return board is not None and isinstance(board.props, MepProps) and bool(board.props.points)


@measure("mep.point")
def mep_point(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """
    Point wiring in points: one for a fixture whose kind is in the rule's point category params["category"], unless
    its kind is counted from schedules (rule `schedule_kinds`) and its switch board has a row.
    """
    rule = _require(rule, ElectricalRule, "mep.point")
    p = _mep_props(el)
    category = rule.category_of(p.kind)
    if category is None:
        ctx.warn_once(el.uid, f"{el.label}: a {_kind_text(p.kind) or 'fixture of no kind'} is in no point category "
                              "of the electrical rule, so it is not measured")
        return []
    if category != params.get("category") or _counted_by_schedule(p, rule, ctx):
        return []
    return [Row(el.uid, f"{_mep_title(el, p)}: {_kind_text(p.kind)}", Decimal(1), None, None, None, Decimal(1),
                False, rule.clause)]


@measure("mep.board_points")
def mep_board_points(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """
    Point wiring in points from a switch board's schedule row: its points in the category params["category"] whose
    kind is counted from schedules (rule `schedule_kinds`); the other kinds are counted on the drawing.
    """
    rule = _require(rule, ElectricalRule, "mep.board_points")
    p = _mep_props(el)
    if not p.points:
        return []
    unknown = sorted(k for k, n in p.points.items() if n and rule.category_of(k) is None)
    if unknown:
        ctx.warn_once(el.uid, f"{el.label}: points in its schedule row that are in no point category of the "
                              f"electrical rule, so not measured: {', '.join(map(_kind_text, unknown))}")
    counted = [(k, n) for k, n in p.points.items()
               if n and k in rule.schedule_kinds and rule.category_of(k) == params.get("category")]
    total = sum(n for _, n in counted)
    if not total:
        return []
    text = ", ".join(f"{n} {_kind_text(k)}" for k, n in counted)
    # points of this category drawn at this board and counted on the drawing are those schedule items (Darbhanga's
    # 15 A boards are the AC, geyser and pump points its schedule lists): counted once
    drawn = sum(1 for f in ctx.graph.of_type("fixture")
                if isinstance(f.props, MepProps) and f.props.board == el.uid
                and f.props.kind not in rule.schedule_kinds and rule.category_of(f.props.kind) == params.get("category"))
    if drawn:
        total = max(0, total - drawn)
        text += f", less {drawn} drawn at this board and counted there"
        if not total:
            return []
    return [Row(el.uid, f"{_mep_title(el, p)}: {text} (switch board schedule)", Decimal(total), None, None, None,
                Decimal(total), False, rule.clause)]


@measure("mep.board")
def mep_board(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """A switch board (box and plate) in nos; split by its module size, which comes from the schedule."""
    rule = _require(rule, ElectricalRule, "mep.board")
    p = _mep_props(el)
    if not p.modules:
        ctx.warn(el.uid, f"{el.label}: no module size (from the switch board schedule, or type it in)")
    size = f", {p.modules} modules" if p.modules else ""
    return [Row(el.uid, f"{_mep_title(el, p)}{size}", Decimal(1), None, None, None, Decimal(1), False, rule.clause)]


@measure("mep.run_length")
def mep_run_length(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """
    Circuit wiring in m along a run whose type the rule puts in the category params["circuit"]: its plan length,
    plus the vertical drops at its ends (rule `include_vertical`).
    """
    rule = _require(rule, ElectricalRule, "mep.run_length")
    p = _mep_props(el)
    category = rule.run_category(p.kind)
    if category is None:
        ctx.warn_once(el.uid, f"{el.label}: run type {_kind_text(p.kind) or '(none)'} is not in the electrical rule's "
                              "run types, so it is not measured")
        return []
    if category != params.get("circuit"):
        return []
    if p.length is None or p.length.value <= EPS:
        ctx.warn(el.uid, f"{el.label}: no length, so this run is not measured")
        return []
    d = _Dims(rule.rounding)
    title = _mep_title(el, p)
    rows = [d.row(el.uid, f"{title}: {_kind_text(p.kind)}, along the run", 1, d.dim(p.length.value),
                  rule_ref=rule.clause)]
    if rule.include_vertical and p.vertical is not None and p.vertical.value > EPS:
        rows.append(d.row(el.uid, f"{title}: drops at the ends", 1, d.dim(p.vertical.value), rule_ref=rule.clause))
    return rows


# --------------------------------------------------------------------------- plumbing (DESIGN.md §16.5d)

def _half_up(x: float) -> int:
    return int(Decimal(repr(x)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


@dataclass
class _Typical:
    """What the typical details of one room type give each room: fittings, and pipes drawn (m per room)."""
    counts: Dict[str, int]
    drawn: Dict[str, float]
    rooms: int
    text: str


def _typical_kit(room_type: str, ctx: MeasureContext) -> Optional[_Typical]:
    key = ("typical", room_type)
    if key not in ctx.cache:
        elements = ctx.graph.typical_plumbing(room_type)
        views: Dict[str, int] = {}
        for e in elements:
            v = e.props.view or e.uid
            views[v] = max(views.get(v, 1), e.props.typical_rooms or 1)
        rooms = sum(views.values())
        found: Dict[str, int] = {}
        drawn: Dict[str, float] = {}
        for e in elements:
            if e.type == "fixture" and e.props.kind:
                found[e.props.kind] = found.get(e.props.kind, 0) + 1
            elif e.type == "run" and e.props.length is not None:
                vertical = e.props.vertical.value if e.props.vertical is not None else 0.0
                drawn[e.props.kind] = drawn.get(e.props.kind, 0.0) + e.props.length.value + vertical
        counts = {k: _half_up(n / rooms) for k, n in found.items()} if rooms else {}
        text = f"typical detail: {', '.join(f'{n} {_kind_text(k)}' for k, n in sorted(found.items()))} " \
               f"for {rooms} room{'s' if rooms != 1 else ''}"
        ctx.cache[key] = _Typical({k: n for k, n in counts.items() if n}, {p: m / rooms for p, m in drawn.items()},
                                  rooms, text) if elements and rooms else None
    return ctx.cache[key]


def _room_kit(room: ElementView, ctx: MeasureContext):
    """
    (counts by kind, typical detail or None, where the counts come from), or None when the room's fittings are drawn in
    it (they are counted themselves). A room the reviewer changed (`kit_own`) keeps its own kit; otherwise a typical
    detail of its room type gives the kit; otherwise the kit its room type copied onto it.
    """
    key = ("kit", room.uid)
    if key not in ctx.cache:
        attrs = room.spec.attrs
        own = {k[len(PLUMBING_ATTR):]: int(v) for k, v in attrs.items()
               if k.startswith(PLUMBING_ATTR) and isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0}
        typical = None if attrs.get("kit_own") else _typical_kit(str(attrs.get("room_type") or ""), ctx)
        if ctx.graph.plumbing_in_room(room.uid):
            ctx.warn(room.uid, f"{room.label}: its sanitary fittings are drawn in it, so they are counted instead of "
                               "its kit", severity="info")
            result = None
        elif typical is not None:
            result = (typical.counts, typical, typical.text)
        else:
            result = (own, None, "its own kit" if attrs.get("kit_own") else "room type kit")
        ctx.cache[key] = result
    return ctx.cache[key]


@measure("room.plumbing_count")
def room_plumbing_count(room: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """Sanitary fittings of kind params["kind"] in nos from the room's kit (its own, a typical detail's, its type's)."""
    rule = _require(rule, PlumbingRule, "room.plumbing_count")
    kit = _room_kit(room, ctx)
    if kit is None:
        return []
    counts, _, source = kit
    n = counts.get(params.get("kind"), 0)
    if not n:
        return []
    title = _room_title(room, _room_props(room))
    return [Row(room.uid, f"{title}: {n} {_kind_text(params['kind'])} ({source})", Decimal(n), None, None, None,
                Decimal(n), False, rule.clause)]


def _allowance_rows(uid: str, title: str, counts: Dict[str, int], pipe: str, rule: PlumbingRule, d: _Dims,
                    ctx: MeasureContext) -> List[Row]:
    rows = []
    for kind, n in sorted(counts.items()):
        if kind not in rule.fixture_pipes:
            ctx.warn_once(uid, f"{title}: a {_kind_text(kind)} is not in the plumbing rule's fittings, so no pipe "
                               "allowance is made for it")
            continue
        metres = rule.fixture_pipes[kind].get(pipe)
        if metres:
            rows.append(d.row(uid, f"{title}: allowance for {n} {_kind_text(kind)}", n, d.dim(metres),
                              rule_ref=f"{rule.clause}: allowance per fitting where no pipes are drawn"))
    return rows


@measure("room.pipe_length")
def room_pipe_length(room: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """
    Pipes of type params["pipe"] in m for the room's kit: where a typical detail of its type draws that pipe, the length
    drawn per room plus a rise to each outlet (rule `rise_per_outlet`); otherwise the rule's allowance per fitting.
    """
    rule = _require(rule, PlumbingRule, "room.pipe_length")
    kit = _room_kit(room, ctx)
    if kit is None:
        return []
    counts, typical, _ = kit
    pipe = params.get("pipe")
    d = _Dims(rule.rounding)
    title = _room_title(room, _room_props(room))
    if typical is not None and pipe in typical.drawn:
        rows = [d.row(room.uid, f"{title}: {_kind_text(pipe)} pipe drawn on the typical detail, per room "
                                f"({typical.rooms} room{'s' if typical.rooms != 1 else ''})", 1,
                      d.dim(typical.drawn[pipe]), rule_ref=rule.clause)]
        outlets = sum(n for k, n in counts.items() if rule.outlets(k, pipe))
        rise = rule.rise_per_outlet.get(pipe, 0.0)
        if outlets and rise > EPS:
            rows.append(d.row(room.uid, f"{title}: rise to {outlets} outlet{'s' if outlets != 1 else ''}", outlets,
                              d.dim(rise), rule_ref=f"{rule.clause}: rise per outlet"))
        return rows
    return _allowance_rows(room.uid, title, counts, pipe, rule, d, ctx)


def _pipes_drawn_on(level: str, pipe: str, ctx: MeasureContext) -> bool:
    key = ("drawn", level, pipe)
    if key not in ctx.cache:
        ctx.cache[key] = any(e.level == level and isinstance(e.props, MepProps) and e.props.system == "plumbing"
                             and not e.props.typical and e.props.kind == pipe for e in ctx.graph.of_type("run"))
    return ctx.cache[key]


@measure("plumbing.pipe_allowance")
def plumbing_pipe_allowance(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """A fitting drawn on a plan: the rule's allowance of pipe params["pipe"], unless its level's layout draws that pipe."""
    rule = _require(rule, PlumbingRule, "plumbing.pipe_allowance")
    p = _mep_props(el)
    pipe = params.get("pipe")
    if _pipes_drawn_on(el.level, pipe, ctx):
        return []
    return _allowance_rows(el.uid, _mep_title(el, p), {p.kind: 1}, pipe, rule, _Dims(rule.rounding), ctx)


@measure("plumbing.pipe_length")
def plumbing_pipe_length(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """A pipe run of type params["pipe"] drawn on a layout, in m: its plan length plus its vertical length."""
    rule = _require(rule, PlumbingRule, "plumbing.pipe_length")
    p = _mep_props(el)
    if p.kind not in PIPE_TYPES:
        ctx.warn_once(el.uid, f"{el.label}: pipe type {_kind_text(p.kind) or '(none)'} is not one the plumbing rule "
                              f"measures ({', '.join(map(_kind_text, PIPE_TYPES))}), so it is not measured")
        return []
    if p.kind != params.get("pipe"):
        return []
    if p.length is None or p.length.value <= EPS:
        ctx.warn(el.uid, f"{el.label}: no length, so this pipe is not measured")
        return []
    d = _Dims(rule.rounding)
    title = _mep_title(el, p)
    rows = [d.row(el.uid, f"{title}: {_kind_text(p.kind)}, along the run", 1, d.dim(p.length.value), rule_ref=rule.clause)]
    if p.vertical is not None and p.vertical.value > EPS:
        rows.append(d.row(el.uid, f"{title}: vertical", 1, d.dim(p.vertical.value), rule_ref=rule.clause))
    return rows


# --------------------------------------------------------------------------- septic tank and soak pit

def _tank_props(el: ElementView) -> TankProps:
    if not isinstance(el.props, TankProps):
        raise ValueError(f"{el.label} is not a septic tank or soak pit")
    return el.props


_TANK_SIZES = [n for n, f in TankProps.model_fields.items() if f.annotation == Optional[Q]]


def _tank(el: ElementView, ctx: MeasureContext):
    """(props, sizes as floats with the missing optional ones 0), or None when a required size is missing (warned once)."""
    p = _tank_props(el)
    required = ("length", "breadth", "depth", "wall_thickness")
    missing = [n for n in required if getattr(p, n) is None or getattr(p, n).value <= EPS]
    if missing:
        ctx.warn_once(el.uid, f"{el.label}: no {', '.join(m.replace('_', ' ') for m in missing)}, so it is not measured")
        return None
    v = {n: getattr(p, n).value if getattr(p, n) is not None else 0.0 for n in _TANK_SIZES}
    v["outer_l"] = v["length"] + 2 * v["wall_thickness"]
    v["outer_b"] = v["breadth"] + 2 * v["wall_thickness"]
    return p, v


def _tank_title(el: ElementView, p: TankProps) -> str:
    return f"{el.level_name} - {el.label}"


@measure("tank.excavation")
def tank_excavation(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """Earth work in excavation in m3: the base's plan (outside the walls plus its offset) x base + depth + cover."""
    t = _tank(el, ctx)
    if t is None:
        return []
    p, v = t
    d = _Dims(rule.rounding)
    off = v["base_offset"]
    deep = v["base_thickness"] + v["depth"] + v["cover_thickness"]
    return [d.row(el.uid, f"{_tank_title(el, p)}: base {v['outer_l'] + 2 * off:.2f} x {v['outer_b'] + 2 * off:.2f}, "
                          f"down to the bottom of the base", 1, d.dim(v["outer_l"] + 2 * off),
                  d.dim(v["outer_b"] + 2 * off), d.dim(deep), rule_ref="IS 1200 (Part 1): to the outline of the base")]


@measure("tank.base")
def tank_base(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """PCC base in m3: the plan outside the walls plus the offset all round x its thickness."""
    t = _tank(el, ctx)
    if t is None:
        return []
    p, v = t
    if v["base_thickness"] <= EPS:
        ctx.warn_once(el.uid, f"{el.label}: no base thickness, so its base is not measured")
        return []
    d = _Dims(rule.rounding)
    off = v["base_offset"]
    return [d.row(el.uid, f"{_tank_title(el, p)}: base, {off:g} m past the walls all round", 1,
                  d.dim(v["outer_l"] + 2 * off), d.dim(v["outer_b"] + 2 * off), d.thk(v["base_thickness"]),
                  rule_ref="IS 1200 (Part 2)")]


def _wall_rows(el, p, v, d: _Dims, height: float, text: str) -> List[Row]:
    """The four walls on their centre line (2 x (L + B + 2 x thickness)) x thickness x height."""
    centre = 2 * (v["length"] + v["breadth"] + 2 * v["wall_thickness"])
    return [d.row(el.uid, f"{_tank_title(el, p)}: walls{text}, centre line 2 x ({v['length']:.2f} + {v['breadth']:.2f} "
                          f"+ 2 x {v['wall_thickness']:g})", 1, d.dim(centre), d.thk(v["wall_thickness"]), d.dim(height),
                  rule_ref="IS 1200 (Part 3)")]


@measure("tank.brickwork")
def tank_brickwork(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """
    Brickwork in m3: the walls (a soak pit's honeycomb part left out) and a septic tank's baffle wall across its breadth.
    """
    t = _tank(el, ctx)
    if t is None:
        return []
    p, v = t
    d = _Dims(rule.rounding)
    height = v["depth"] - (v["honeycomb_height"] if p.kind == "soak_pit" else 0.0)
    rows = _wall_rows(el, p, v, d, height, " above the honeycomb part" if p.kind == "soak_pit" and
                      v["honeycomb_height"] > EPS else "") if height > EPS else []
    if p.kind == "septic_tank" and v["baffle_thickness"] > EPS and v["baffle_height"] > EPS:
        rows.append(d.row(el.uid, f"{_tank_title(el, p)}: baffle wall", 1, d.dim(v["breadth"]),
                          d.thk(v["baffle_thickness"]), d.dim(v["baffle_height"]), rule_ref="IS 1200 (Part 3)"))
    return rows


@measure("tank.honeycomb")
def tank_honeycomb(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """Honeycomb brickwork in m3: the bottom part of a soak pit's walls (gross, the open joints not deducted)."""
    t = _tank(el, ctx)
    if t is None:
        return []
    p, v = t
    if p.kind != "soak_pit" or v["honeycomb_height"] <= EPS:
        return []
    return _wall_rows(el, p, v, _Dims(rule.rounding), min(v["honeycomb_height"], v["depth"]), ", honeycomb part")


@measure("tank.plaster")
def tank_plaster(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """Plaster inside a septic tank in m2: the walls' inner faces, the floor and both faces of the baffle wall."""
    t = _tank(el, ctx)
    if t is None:
        return []
    p, v = t
    if p.kind != "septic_tank":
        return []
    d = _Dims(rule.rounding)
    title = _tank_title(el, p)
    rows = [d.row(el.uid, f"{title}: inner faces of the walls, 2 x ({v['length']:.2f} + {v['breadth']:.2f})", 1,
                  d.dim(2 * (v["length"] + v["breadth"])), None, d.dim(v["depth"]), rule_ref="IS 1200 (Part 12)"),
            d.row(el.uid, f"{title}: floor", 1, d.dim(v["length"]), d.dim(v["breadth"]), rule_ref="IS 1200 (Part 12)")]
    if v["baffle_thickness"] > EPS and v["baffle_height"] > EPS:
        rows.append(d.row(el.uid, f"{title}: baffle wall, both faces", 2, d.dim(v["breadth"]), None,
                          d.dim(v["baffle_height"]), rule_ref="IS 1200 (Part 12)"))
    return rows


def _manhole_area(p: TankProps, v) -> float:
    return p.manholes * v["manhole_size"] ** 2 if p.manholes and v["manhole_size"] > EPS else 0.0


@measure("tank.cover")
def tank_cover(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """RCC cover slab in m3: over the walls (outside sizes) x thickness, less the manhole openings."""
    t = _tank(el, ctx)
    if t is None:
        return []
    p, v = t
    if v["cover_thickness"] <= EPS:
        ctx.warn_once(el.uid, f"{el.label}: no cover thickness, so its cover slab is not measured")
        return []
    d = _Dims(rule.rounding)
    title = _tank_title(el, p)
    rows = [d.row(el.uid, f"{title}: cover slab", 1, d.dim(v["outer_l"]), d.dim(v["outer_b"]),
                  d.thk(v["cover_thickness"]), rule_ref="IS 1200 (Part 2)")]
    if _manhole_area(p, v) > EPS:
        rows.append(d.row(el.uid, f"{title}: less manhole opening{'s' if p.manholes != 1 else ''}", p.manholes,
                          d.dim(v["manhole_size"]), d.dim(v["manhole_size"]), d.thk(v["cover_thickness"]),
                          deduction=True, rule_ref="IS 1200 (Part 2)"))
    return rows


@measure("tank.cover_formwork")
def tank_cover_formwork(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """Cover slab formwork in m2: the soffit inside the walls, less the manholes, and the slab's outer edges."""
    t = _tank(el, ctx)
    if t is None:
        return []
    p, v = t
    if v["cover_thickness"] <= EPS:
        return []
    d = _Dims(rule.rounding)
    title = _tank_title(el, p)
    rows = [d.row(el.uid, f"{title}: soffit inside the walls", 1, d.dim(v["length"]), d.dim(v["breadth"]),
                  rule_ref="IS 1200 (Part 5)")]
    if _manhole_area(p, v) > EPS:
        rows.append(d.row(el.uid, f"{title}: less manhole opening{'s' if p.manholes != 1 else ''}", p.manholes,
                          d.dim(v["manhole_size"]), d.dim(v["manhole_size"]), deduction=True,
                          rule_ref="IS 1200 (Part 5)"))
    rows.append(d.row(el.uid, f"{title}: edges of the slab", 1, d.dim(2 * (v["outer_l"] + v["outer_b"])), None,
                      d.thk(v["cover_thickness"]), rule_ref="IS 1200 (Part 5)"))
    return rows


@measure("tank.cover_steel")
def tank_cover_steel(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """Cover slab steel in kg: its concrete x the steel rule's kg per m3 for slabs."""
    rule = _require(rule, SteelRule, "tank.cover_steel")
    concrete = ctx.rules.get("concrete") if ctx.rules else None
    if not isinstance(concrete, ConcreteRule):
        concrete = ConcreteRule()
    volume = sum((r.quantity for r in tank_cover(el, {}, concrete, MeasureContext(ctx.graph, ctx.rules))), Decimal(0))
    kg = rule.rate_for("slab", "slab")
    if volume <= 0 or not kg:
        return []
    qty = to_decimal(float(volume) * kg, rule.rounding.quantity)
    return [Row(el.uid, f"{_tank_title(el, _tank_props(el))}: cover slab {volume} m3 x {kg:g} kg/m3", Decimal(1), None,
                None, None, qty, False, rule.clause)]


@measure("tank.manholes")
def tank_manholes(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """Manhole covers in nos (none for a tank whose sizes are missing: it isn't measured at all)."""
    p = _tank_props(el)
    if not p.manholes or _tank(el, ctx) is None:
        return []
    size = f", {p.manhole_size.value * 1000:.0f} x {p.manhole_size.value * 1000:.0f} mm" if p.manhole_size else ""
    return [Row(el.uid, f"{_tank_title(el, p)}: manhole cover{size}", Decimal(p.manholes), None, None, None,
                Decimal(p.manholes), False)]


@measure("tank.filling")
def tank_filling(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """Stone filling in a soak pit in m3: inside the walls x the filling depth (else its full depth)."""
    t = _tank(el, ctx)
    if t is None:
        return []
    p, v = t
    if p.kind != "soak_pit":
        return []
    depth = v["filling_depth"] if v["filling_depth"] > EPS else v["depth"]
    d = _Dims(rule.rounding)
    return [d.row(el.uid, f"{_tank_title(el, p)}: stone filling", 1, d.dim(v["length"]), d.dim(v["breadth"]),
                  d.dim(depth))]


@measure("tank.pipe")
def tank_pipe(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    """The pipe from the septic tank to a soak pit, in m."""
    p = _tank_props(el)
    if p.pipe_length is None or p.pipe_length.value <= EPS or _tank(el, ctx) is None:
        return []
    d = _Dims(rule.rounding)
    return [d.row(el.uid, f"{_tank_title(el, p)}: pipe from the septic tank", 1, d.dim(p.pipe_length.value))]


# --------------------------------------------------------------------------- generic

@measure("element.count")
def element_count(el: ElementView, params: dict, rule: TradeRule, ctx: MeasureContext) -> List[Row]:
    return [Row(el.uid, f"{el.level_name} - {el.label}", Decimal(1), None, None, None, Decimal(1), False)]
