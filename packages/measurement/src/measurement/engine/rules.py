"""
Measurement rules, per trade, as validated configuration.

The defaults in estimating/defaults/is1200_default_rules.json are our reading of
IS 1200 (Part 3 brickwork, Part 12 plastering, Parts 2 and 5 concrete and formwork). Companies interpret these differently,
so every organisation can clone and edit the rule set. Nothing here is hard-coded to a
single interpretation.
"""
from typing import Dict, List, Literal, Optional, Union

from pydantic import BaseModel, Field, field_validator

AREA_EPS = 1e-9


class Rounding(BaseModel):
    dimension: float = 0.01   # lengths, widths and heights in measurement rows (m)
    thickness: float = 0.001  # wall thickness is a spec value (0.115, 0.230), so keep mm
    quantity: float = 0.01    # each measurement row's quantity (m, m2 or m3)


def _validate_bands(bands):
    if not bands:
        raise ValueError("at least one band is required")
    limits = [b.max_area for b in bands]
    if limits[-1] is not None:
        raise ValueError("the last band must have max_area = null (catch-all)")
    finite = [x for x in limits[:-1]]
    if any(x is None for x in finite) or finite != sorted(finite):
        raise ValueError("bands must be in ascending max_area order with only the last one open-ended")
    return bands


def _band_for(bands, area: float):
    for band in bands:
        if band.max_area is None or area <= band.max_area + AREA_EPS:
            return band
    return bands[-1]


class BrickworkBand(BaseModel):
    max_area: Optional[float] = None
    deduct: bool


class LintelDeduction(BaseModel):
    enabled: bool = False
    depth: float = 0.15
    bearing_each_side: float = 0.15


class BrickworkRule(BaseModel):
    trade: Literal["brickwork"] = "brickwork"
    clause: str = "IS 1200 (Part 3)"
    rounding: Rounding = Field(default_factory=Rounding)
    opening_deduction: List[BrickworkBand]
    lintel_deduction: LintelDeduction = Field(default_factory=LintelDeduction)

    @field_validator("opening_deduction")
    @classmethod
    def _check_bands(cls, bands):
        return _validate_bands(bands)

    def band_for(self, area: float) -> BrickworkBand:
        return _band_for(self.opening_deduction, area)


class PlasterBand(BaseModel):
    max_area: Optional[float] = None
    deduct_faces: Literal[0, 1, 2]
    add_reveals: bool = False


class FaceRule(BaseModel):
    """Wall-face finishes measured in m2 with opening bands: plaster, painting, dado tiles."""
    trade: str
    clause: str = ""
    rounding: Rounding = Field(default_factory=Rounding)
    opening_deduction: List[PlasterBand]
    # Where only one face is deducted and the two faces are different items
    # (internal vs external plaster), which face takes the deduction.
    one_face_deduct_from: Literal["internal", "external"] = "internal"
    # Which face's item the jambs, soffit and sill reveals are added to.
    reveals_to: Literal["internal", "external"] = "external"

    @field_validator("opening_deduction")
    @classmethod
    def _check_bands(cls, bands):
        return _validate_bands(bands)

    def band_for(self, area: float) -> PlasterBand:
        return _band_for(self.opening_deduction, area)


class PlasterRule(FaceRule):
    trade: Literal["plaster"] = "plaster"
    clause: str = "IS 1200 (Part 12)"


class PaintingRule(FaceRule):
    trade: Literal["painting"] = "painting"
    clause: str = "IS 1200 (Part 13)"


class DadoRule(FaceRule):
    trade: Literal["dado"] = "dado"
    clause: str = "IS 1200 (Part 11)"


class FlooringRule(BaseModel):
    trade: Literal["flooring"] = "flooring"
    clause: str = "IS 1200 (Part 11)"
    rounding: Rounding = Field(default_factory=Rounding)
    # Columns and openings in the floor up to this area (m2) are not deducted
    no_deduction_up_to: float = 0.1
    # Floor under a doorway (width x wall thickness): this share goes to each room on either side
    threshold_share: float = 0.5
    threshold_types: List[str] = Field(default_factory=lambda: ["door", "opening"])


class CeilingRule(BaseModel):
    trade: Literal["ceiling"] = "ceiling"
    clause: str = "IS 1200 (Parts 12, 13)"
    rounding: Rounding = Field(default_factory=Rounding)
    no_deduction_up_to: float = 0.1


class SkirtingRule(BaseModel):
    trade: Literal["skirting"] = "skirting"
    clause: str = "IS 1200 (Part 11)"
    rounding: Rounding = Field(default_factory=Rounding)
    # Openings whose sill is at or below the skirting height break the skirting and are deducted
    deduct_openings: bool = True


class LintelRule(BaseModel):
    trade: Literal["lintel"] = "lintel"
    clause: str = "IS 1200 (Part 2)"
    rounding: Rounding = Field(default_factory=Rounding)
    bearing_each_side: float = 0.15
    depth: float = 0.15


class SunshadeRule(BaseModel):
    trade: Literal["sunshade"] = "sunshade"
    clause: str = "IS 1200 (Part 2)"
    rounding: Rounding = Field(default_factory=Rounding)
    extra_each_side: float = 0.15
    projection: float = 0.45
    average_thickness: float = 0.075


class ConcreteRule(BaseModel):
    """RCC and PCC concrete in m3 (columns, beams, slabs, footings, PCC beds)."""
    trade: Literal["concrete"] = "concrete"
    clause: str = "IS 1200 (Part 2)"
    rounding: Rounding = Field(default_factory=Rounding)
    # True: a beam under a slab is measured below the slab (the slab runs over it, full panel area).
    # False: the beam is measured full depth and the slab less the area over beams.
    beams_below_slab: bool = True
    # Openings in slabs up to this area (m2) are not deducted
    slab_opening_no_deduction_up_to: float = 0.1
    # PCC bed under a footing: the footing plan plus this offset on every side, this thick
    pcc_offset_each_side: float = 0.075
    pcc_thickness: float = 0.075


class FormworkRule(BaseModel):
    """Centering and shuttering in m2 of the formed concrete faces."""
    trade: Literal["formwork"] = "formwork"
    clause: str = "IS 1200 (Part 5)"
    rounding: Rounding = Field(default_factory=Rounding)
    # Column faces covered by the ends of beams framing in are not formed
    column_deduct_beam_ends: bool = True
    # Openings in slabs up to this area (m2) are not deducted and their edges are not added
    opening_no_deduction_up_to: float = 0.4
    # A footing's sloped top is formed only when it is steeper than this (rise / run; 1.0 = 1:1)
    footing_slope_formed_above: float = 1.0


class SteelRule(BaseModel):
    """Reinforcement in kg, estimated from the concrete volume until bar bending schedules are read."""
    trade: Literal["steel"] = "steel"
    clause: str = "Estimate: kg per m3 of concrete (no bar bending schedule)"
    rounding: Rounding = Field(default_factory=lambda: Rounding(quantity=0.1))
    # kg of steel per m3 of concrete, by role (pedestal, plinth_beam ...) and then by element type
    kg_per_m3: Dict[str, float] = Field(default_factory=lambda: {
        "footing": 80, "column": 180, "beam": 150, "slab": 90, "plinth_beam": 120, "tie_beam": 120, "stair": 100})

    def rate_for(self, role: Optional[str], element_type: str) -> Optional[float]:
        if role and role in self.kg_per_m3:
            return self.kg_per_m3[role]
        return self.kg_per_m3.get(element_type)


class ElectricalRule(BaseModel):
    """
    Internal electrical work (DESIGN.md §16.3; IS 1200 has no part for it, so CPWD's specification): point wiring
    counted in points by category, circuit wiring in m along the runs whose type the rule names.
    """
    trade: Literal["electrical"] = "electrical"
    clause: str = "CPWD General Specifications for Electrical Works, Part I (Internal)"
    rounding: Rounding = Field(default_factory=Rounding)
    # Point wiring categories: which fixture kinds are a point of each (light points include fans and exhausts)
    point_categories: Dict[str, List[str]] = Field(default_factory=lambda: {
        "light": ["light", "wall_light", "fan", "wall_fan", "exhaust", "bell"],
        "socket_5a": ["socket_5a"],
        "power_15a": ["socket_15a", "ac", "geyser", "pump"]})
    # How each run type (the legend's label as a slug) is measured: a circuit category in m, or "point" when it is
    # part of point wiring (switch board to point) and not measured on its own
    run_categories: Dict[str, str] = Field(default_factory=lambda: {
        "main_to_db": "main", "db_to_jb": "circuit", "db_to_15a_sockets": "power", "db_to_15a": "power",
        "jb_to_switch": "point", "jb_to_points": "point"})
    # Kinds counted from a switch board's schedule row (where it has one) instead of its fixtures on the drawing.
    # 5 A sockets and appliance points are rarely drawn as symbols; lights and fans are, and a schedule's "lights"
    # may be switched groups rather than fittings (Dr Kisku: "2 lights" for six fittings), so they come from the
    # drawing and the schedule only checks them. Exhausts are drawn (as wall fans), so they come from the drawing.
    schedule_kinds: List[str] = Field(default_factory=lambda: ["socket_5a", "ac", "geyser", "pump", "bell"])
    # Add each run's vertical drops (to boards and sockets, from the ceiling) to its plan length
    include_vertical: bool = True

    def category_of(self, kind: str) -> Optional[str]:
        return next((cat for cat, kinds in self.point_categories.items() if kind in kinds), None)

    def run_category(self, kind: str) -> Optional[str]:
        return self.run_categories.get(kind)


PIPE_TYPES = ("cold_water", "hot_water", "waste", "soil")


class PlumbingRule(BaseModel):
    """
    Water supply and drainage inside the building (DESIGN.md §16.5d): sanitary fittings in nos, pipes in m by type.
    Pipes come from the drawing where a layout or typical detail draws them, else an allowance per fitting.
    """
    trade: Literal["plumbing"] = "plumbing"
    clause: str = "IS 1200 (Part 19) / CPWD Specifications (water supply and sanitary installations)"
    rounding: Rounding = Field(default_factory=Rounding)
    # Allowance per fitting where no pipes are drawn: fitting kind -> pipe type -> m (QS defaults, 2026-10-26)
    fixture_pipes: Dict[str, Dict[str, float]] = Field(default_factory=lambda: {
        "wc": {"cold_water": 3.0, "soil": 2.5},
        "basin": {"cold_water": 3.0, "waste": 2.0},
        "sink": {"cold_water": 3.0, "waste": 2.0},
        "wall_mixer": {"cold_water": 3.0, "hot_water": 3.0},
        "shower": {"cold_water": 3.0},
        "health_faucet": {"cold_water": 3.0},
        "tap": {"cold_water": 3.0},
        "geyser": {"cold_water": 3.0, "hot_water": 3.0},
        "floor_trap": {"waste": 2.0}})
    # Pipes measured on a plan run along the floor or wall; each outlet adds this much going up to the fitting (m)
    rise_per_outlet: Dict[str, float] = Field(default_factory=lambda: {
        "cold_water": 0.5, "hot_water": 0.5, "waste": 0.3, "soil": 0.0})

    @field_validator("fixture_pipes")
    @classmethod
    def _known_pipes(cls, table):
        for kind, pipes in table.items():
            unknown = set(pipes) - set(PIPE_TYPES)
            if unknown:
                raise ValueError(f"{kind}: unknown pipe type(s) {sorted(unknown)}; known: {list(PIPE_TYPES)}")
        return table

    def kinds(self) -> List[str]:
        return list(self.fixture_pipes)

    def outlets(self, kind: str, pipe: str) -> bool:
        return pipe in self.fixture_pipes.get(kind, {})


class GenericRule(BaseModel):
    """Rounding-only rule for trades whose measures take no deduction config."""
    model_config = {"extra": "allow"}
    trade: str
    rounding: Rounding = Field(default_factory=Rounding)


TradeRule = Union[BrickworkRule, PlasterRule, PaintingRule, DadoRule, FlooringRule, CeilingRule, SkirtingRule,
                  LintelRule, SunshadeRule, ConcreteRule, FormworkRule, SteelRule, ElectricalRule, PlumbingRule,
                  GenericRule]
RULE_MODELS = {"brickwork": BrickworkRule, "plaster": PlasterRule, "painting": PaintingRule, "dado": DadoRule,
               "flooring": FlooringRule, "ceiling": CeilingRule, "skirting": SkirtingRule, "lintel": LintelRule,
               "sunshade": SunshadeRule, "concrete": ConcreteRule, "formwork": FormworkRule, "steel": SteelRule,
               "electrical": ElectricalRule, "plumbing": PlumbingRule}


def parse_rule(config: dict) -> TradeRule:
    trade = config.get("trade")
    if not trade:
        raise ValueError("rule config needs a 'trade'")
    return RULE_MODELS.get(trade, GenericRule).model_validate(config)


class RuleSet:
    def __init__(self, rules: Dict[str, TradeRule]):
        self._rules = rules

    @classmethod
    def from_configs(cls, configs: List[dict], fallback: Optional[List[dict]] = None) -> "RuleSet":
        """`fallback` configs fill in trades `configs` lacks (a rule set cloned before the trade existed)."""
        parsed = {r.trade: r for r in (parse_rule(c) for c in configs)}
        for cfg in fallback or []:
            if cfg.get("trade") not in parsed:
                rule = parse_rule(cfg)
                parsed[rule.trade] = rule
        return cls(parsed)

    def get(self, trade: str) -> TradeRule:
        if trade not in self._rules:
            return GenericRule(trade=trade)
        return self._rules[trade]

    def trades(self) -> List[str]:
        return sorted(self._rules)
