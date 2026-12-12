"""
Element Graph: the source-agnostic intermediate model.

Every extractor (vector PDF, scanned PDF, DXF, IFC ...) produces an ElementGraph,
and the BOQ engine consumes it through `ElementGraphView` (see view.py), which hides
geometry and source references so the engine can never depend on where data came from.

Conventions:
- SI units only: metres, square metres, cubic metres.
- World coordinates are metres in a per-level frame, x to the right and y up.
- Every numeric property is a `Q`, which carries its origin and confidence.
- Physical, as-built dimensions belong to the extractor: clear length between columns,
  clear height below the beam, and the visible length of each wall face.
  Measurement conventions (IS 1200 deductions) belong to the BOQ engine.
"""
from typing import Any, Dict, List, Literal, Optional, Tuple, Union
import uuid

from pydantic import BaseModel, Field, model_validator

ElementType = Literal["wall", "door", "window", "opening", "room", "column", "beam", "slab", "stair", "footing",
                      "fixture", "run", "tank"]
OPENING_TYPES = ("door", "window", "opening")
STRUCTURAL_TYPES = ("column", "beam", "slab", "footing", "stair")
MEP_TYPES = ("fixture", "run")
TANK_TYPES = ("tank",)
# A room's sanitary fittings are spec attrs "fix_<kind>" (fix_wc = 1), copied from its room type; "kit_own" is set when
# the reviewer changes them for that room (a typical detail then no longer replaces them)
PLUMBING_ATTR = "fix_"
PLUMBING_OWN = "kit_own"
Origin = Literal["measured", "derived", "schedule", "project_default", "user"]
Status = Literal["detected", "needs_review", "accepted", "edited", "rejected", "manual"]
REVIEWED_STATUSES = ("accepted", "edited", "manual")
UNREVIEWED_STATUSES = ("detected", "needs_review")

# Face adjacency values. Rooms are referenced as "room:<uid>".
EXTERIOR = "exterior"
INTERIOR = "interior"
UNKNOWN = "unknown"


def new_uid() -> str:
    return str(uuid.uuid4())


class Q(BaseModel):
    """A quantity with provenance."""
    value: float
    origin: Origin = "measured"
    confidence: float = 1.0


class SourceRef(BaseModel):
    kind: Literal["pdf", "dxf", "ifc", "rvt", "manual"]
    document_id: Optional[str] = None
    sheet_id: Optional[str] = None
    page: Optional[int] = None
    # Source-space coordinates for overlays. For PDFs these are PDF points with the
    # origin at the top-left of the page (pdf.js viewport convention).
    bbox: Optional[Tuple[float, float, float, float]] = None
    path: Optional[List[Tuple[float, float]]] = None
    guid: Optional[str] = None
    layer: Optional[str] = None


class FaceRoom(BaseModel):
    """The part of a wall face that looks onto one room (a long wall's face can serve several rooms)."""
    room: str                         # room uid
    length: float                     # m of the face along this room
    openings: List[str] = Field(default_factory=list)   # uids of the openings in this part


class WallFace(BaseModel):
    side: Literal["a", "b"]           # a = left of start->end, b = right
    adjoins: str = UNKNOWN            # "exterior" | "interior" | "unknown": which plaster/paint item the face gets
    length: Q                         # visible face length, gross of openings (m)
    # The rooms this face looks onto. Separate from `adjoins` because a balcony's faces are
    # exterior (external plaster and paint) but still belong to the balcony.
    rooms: List[FaceRoom] = Field(default_factory=list)

    @property
    def is_exterior(self) -> bool:
        return self.adjoins == EXTERIOR


class WallProps(BaseModel):
    length: Q                         # clear length along the axis (m)
    thickness: Q                      # m
    height: Q                         # clear height to soffit of beam/slab (m)
    faces: List[WallFace] = Field(default_factory=list)
    is_external: Optional[bool] = None


class OpeningProps(BaseModel):
    width: Q
    height: Q
    sill: Q = Field(default_factory=lambda: Q(value=0.0, origin="project_default"))
    mark: Optional[str] = None        # "D1", "W2"
    host_wall: Optional[str] = None   # wall uid

    @property
    def area(self) -> float:
        return self.width.value * self.height.value


class RoomCut(BaseModel):
    """Something standing in the room's floor area, e.g. the part of a column inside the room."""
    element: Optional[str] = None     # uid of the column etc., when it is an element
    kind: str = "column"
    area: float                       # m2 inside the room


class RoomGap(BaseModel):
    """
    An edge of the room with no wall: "doorway" where a wall stops short of another wall or column (no door
    element), "open" where the reviewer split an open-plan space. Skirting stops at both; flooring adds a
    share of a doorway's threshold (thickness 0 for an open edge).
    """
    width: float                      # m
    thickness: float                  # m, of the wall it continues
    kind: Literal["doorway", "open"] = "doorway"


class RoomProps(BaseModel):
    """
    `area` is the clear area between the wall faces with columns ignored (IS 1200 deducts them only
    above a size, so they are listed in `cuts`). `perimeter` runs along the wall and column faces.
    `length` x `breadth` are set when the room is a rectangle, for the measurement sheet.
    """
    name: Optional[str] = None
    area: Q
    perimeter: Q
    length: Optional[Q] = None
    breadth: Optional[Q] = None
    ceiling_height: Optional[Q] = None
    bounding_walls: List[str] = Field(default_factory=list)
    cuts: List[RoomCut] = Field(default_factory=list)
    gaps: List[RoomGap] = Field(default_factory=list)


class GenericProps(BaseModel):
    """Props for element types the engine does not measure."""
    model_config = {"extra": "allow"}


class SlabOpening(BaseModel):
    """A cut-out in a slab (stair well, shaft, OTS): concrete and formwork deduct it above a size."""
    element: Optional[str] = None     # uid, when the opening is an element
    kind: str = "opening"
    area: float                       # m2
    perimeter: float = 0.0            # m, for the edge formwork round it


class StructuralProps(BaseModel):
    """
    RCC and PCC members. Which fields are used depends on the type; all lengths are physical, as-built sizes
    (the extractor trims members at junctions, column first, then beam, then slab):
    - column: width x depth section (or `diameter`), `height` from the top of the footing or floor to the
      underside of the slab above (through the beams, which stop at the column faces).
    - beam: width, `depth` overall (top of slab to soffit), `length` = clear span between column (or main
      beam) faces, `slab_thickness` of the slab cast over it (None or 0 = none: plinth and tie beams),
      `slab_sides` = sides the slab continues on (2 inside, 1 on an outer edge, 0 none; None = 2 under a slab),
      `supports` = uids of the columns or beams it frames into.
    - slab: `area` = the panel's whole plan area including over beams, `thickness`, `over_beams` and
      `over_supports` = the plan area resting on beams and on columns / walls (not formed underneath),
      `free_edge` = edge length with nothing under it (formed), `openings`.
    - footing: `length` x `width` x `depth`; a sloped top when `edge_depth` < `depth`, rising to
      `top_length` x `top_width`. A footing that isn't a rectangle (a combined footing) has `area` and
      `perimeter` instead of length and width.
    - stair (one flight, added by hand): `width` of the flight, `length` = its going on plan, `height` = its
      rise, `thickness` = the waist slab, `risers` = number of risers. Landings are slabs.
    Old column rows stored width and depth as plain numbers; they are read as measured values.
    """
    model_config = {"extra": "allow"}

    mark: Optional[str] = None        # "C1", "FB2", "F3"
    role: Optional[str] = None        # column | pedestal; beam | plinth_beam | tie_beam
    shape: Literal["rect", "round"] = "rect"
    width: Optional[Q] = None
    depth: Optional[Q] = None
    diameter: Optional[Q] = None
    length: Optional[Q] = None
    height: Optional[Q] = None
    thickness: Optional[Q] = None
    area: Optional[Q] = None
    perimeter: Optional[Q] = None
    slab_thickness: Optional[Q] = None
    slab_sides: Optional[int] = None
    supports: List[str] = Field(default_factory=list)
    over_beams: Optional[Q] = None
    over_supports: Optional[Q] = None
    free_edge: Optional[Q] = None
    openings: List[SlabOpening] = Field(default_factory=list)
    edge_depth: Optional[Q] = None
    top_length: Optional[Q] = None
    top_width: Optional[Q] = None
    grade: Optional[str] = None       # "M20"
    steel_kg_per_m3: Optional[float] = None   # overrides the rule's table for this element
    risers: Optional[int] = None      # stairs

    @model_validator(mode="before")
    @classmethod
    def _numbers_as_q(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = {k: ({"value": v} if isinstance(v, (int, float)) and not isinstance(v, bool)
                        and k in _STRUCTURAL_Q_FIELDS else v) for k, v in data.items()}
        return data


_STRUCTURAL_Q_FIELDS = {name for name, f in StructuralProps.model_fields.items() if f.annotation == Optional[Q]}


class MepProps(BaseModel):
    """
    Electrical and plumbing (DESIGN.md §16). `kind` says what the element is:
    - fixture: a point (light, wall_light, fan, wall_fan, exhaust, bell, socket_5a, socket_15a, ac, geyser, pump), a
      board or box (switch_board, board_15a, db, jb, meter), or a sanitary fitting (system plumbing: wc, basin, sink,
      wall_mixer, shower, health_faucet, tap, floor_trap, geyser).
    - run: the run type from the sheet's legend as a slug ("db_to_jb", "jb_to_points"), or a pipe type (cold_water,
      hot_water, waste, soil).
    A run's `length` is its plan length along the drawn path; `vertical` is what its ends add going up or down (to a
    switch board at 1.5 m, from the ceiling), worked out by the extractor from the mounting heights and the floor height.
    A switch board read from a schedule has `points` (counts by fixture kind: {"light": 6, "socket_5a": 2}),
    `switches` ({"switch": 7, "socket_3pin": 2, "regulator": 1}) and `modules` (its size). Fixtures and runs on a
    board's circuits name it in `board` (uid). A distribution board has `ways`.
    Plumbing (DESIGN.md §16.5d): a fixture drawn in a room of a plan names the room in `room_uid`, and the room's kit
    is then not counted. Fixtures and pipes on a typical detail (one toilet or kitchen drawn large) have `typical` =
    the room type they show and `typical_rooms` = how many rooms that view draws (two toilets side by side: 2); they
    aren't counted themselves but give every room of that type its kit and pipe lengths. `view` groups one view's
    elements ("<sheet>:<n>").
    """
    model_config = {"extra": "allow"}

    system: Literal["electrical", "plumbing"] = "electrical"
    kind: str = ""
    mark: Optional[str] = None        # "SB3", "DB", "JB2"
    room: Optional[str] = None        # the room label it is in, as the sheet names it
    board: Optional[str] = None       # uid of the switch board / DB it hangs off
    mount_height: Optional[Q] = None  # m above the floor
    length: Optional[Q] = None
    vertical: Optional[Q] = None
    points: Dict[str, int] = Field(default_factory=dict)
    switches: Dict[str, int] = Field(default_factory=dict)
    modules: Optional[int] = None
    ways: Optional[int] = None
    room_uid: Optional[str] = None    # plumbing: the room it is in
    typical: Optional[str] = None     # plumbing: on a typical detail of this room type ("toilet")
    typical_rooms: Optional[int] = None
    view: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def _numbers_as_q(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = {k: ({"value": v} if isinstance(v, (int, float)) and not isinstance(v, bool)
                        and k in _MEP_Q_FIELDS else v) for k, v in data.items()}
        return data


_MEP_Q_FIELDS = {name for name, f in MepProps.model_fields.items() if f.annotation == Optional[Q]}


class TankProps(BaseModel):
    """
    A septic tank or soak pit built in brick (DESIGN.md §16.5d). Sizes are inside the walls: `length` x `breadth`, and
    `depth` from the top of the base to the underside of the cover. The base (PCC) runs `base_offset` past the walls
    all round; the RCC cover sits on the walls and has `manholes` openings of `manhole_size` square.
    - septic_tank: a `baffle` wall across the breadth, `baffle_thickness` thick and `baffle_height` high (its solid
      parts; the gap for the flow left out); plastered inside.
    - soak_pit: the bottom `honeycomb_height` of its walls is honeycomb brickwork; it is filled with stone to
      `filling_depth`; `pipe_length` is the pipe from the septic tank to it.
    """
    model_config = {"extra": "allow"}

    kind: Literal["septic_tank", "soak_pit"] = "septic_tank"
    length: Optional[Q] = None
    breadth: Optional[Q] = None
    depth: Optional[Q] = None
    wall_thickness: Optional[Q] = None
    base_thickness: Optional[Q] = None
    base_offset: Optional[Q] = None
    cover_thickness: Optional[Q] = None
    manholes: int = 1
    manhole_size: Optional[Q] = None
    baffle_thickness: Optional[Q] = None
    baffle_height: Optional[Q] = None
    honeycomb_height: Optional[Q] = None
    filling_depth: Optional[Q] = None
    pipe_length: Optional[Q] = None

    @model_validator(mode="before")
    @classmethod
    def _numbers_as_q(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = {k: ({"value": v} if isinstance(v, (int, float)) and not isinstance(v, bool)
                        and k in _TANK_Q_FIELDS else v) for k, v in data.items()}
        return data


_TANK_Q_FIELDS = {name for name, f in TankProps.model_fields.items() if f.annotation == Optional[Q]}


PROPS_BY_TYPE = {
    "wall": WallProps,
    "door": OpeningProps,
    "window": OpeningProps,
    "opening": OpeningProps,
    "room": RoomProps,
    **{t: StructuralProps for t in STRUCTURAL_TYPES},
    **{t: MepProps for t in MEP_TYPES},
    "tank": TankProps,
}


class Spec(BaseModel):
    material: Optional[str] = None    # "brick", "aac_block", "flush_door" ...
    attrs: Dict[str, Union[str, float, int, bool]] = Field(default_factory=dict)


class Element(BaseModel):
    uid: str = Field(default_factory=new_uid)
    type: ElementType
    level: str
    name: Optional[str] = None        # human label shown in measurement sheets, e.g. "W-12"
    geometry: Dict[str, Any] = Field(default_factory=dict)
    props: Union[WallProps, OpeningProps, RoomProps, StructuralProps, MepProps, TankProps, GenericProps]
    spec: Spec = Field(default_factory=Spec)
    source: List[SourceRef] = Field(default_factory=list)
    confidence: float = 1.0
    status: Status = "detected"
    notes: List[str] = Field(default_factory=list)   # hints for the reviewer

    @model_validator(mode="before")
    @classmethod
    def _typed_props(cls, data: Any) -> Any:
        # Pick the props model from the element type, so JSON from the DB round-trips.
        if isinstance(data, dict) and isinstance(data.get("props"), dict):
            model = PROPS_BY_TYPE.get(data.get("type"), GenericProps)
            data = {**data, "props": model.model_validate(data["props"])}
        return data


class Level(BaseModel):
    uid: str
    name: str
    elevation: float = 0.0
    floor_to_floor: float = 3.0
    slab_thickness: float = 0.15
    typical_beam_depth: float = 0.0
    heights_from: Optional[str] = None   # the drawings the heights were read from; None = typed or defaults
    # read off sections / elevations (door_head, window_sill, window_head, parapet_height, floor_slab ...), metres
    heights: Dict[str, float] = Field(default_factory=dict)

    @property
    def default_wall_height(self) -> float:
        """Clear height below the beam, or below the slab where no beam depth is set."""
        deduction = self.typical_beam_depth if self.typical_beam_depth > 0 else self.slab_thickness
        return round(self.floor_to_floor - deduction, 4)


class ElementGraph(BaseModel):
    project: str
    levels: List[Level] = Field(default_factory=list)
    elements: List[Element] = Field(default_factory=list)

    def by_uid(self) -> Dict[str, Element]:
        return {e.uid: e for e in self.elements}
