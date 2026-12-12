"""
Per-project defaults, stored in TakeoffProject.settings and validated here.
Anything the drawings can't tell us (heights, what a 230 mm wall is made of) comes from here,
and every value taken from here is marked origin="project_default" in the Element Graph.
"""
import re
from typing import Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, Field

from core_bim.legacy.schema import PLUMBING_ATTR, PLUMBING_OWN


class WallType(BaseModel):
    """
    `thickness` is the masonry thickness the BOQ measures (IS 1200 measures brickwork without plaster).
    `drawn_thicknesses` are other thicknesses a drawing may show for the same wall, matched to this type:
    feet-inch drawings show finished walls, 10" (254 mm = 230 brick + plaster both faces) and 5" (127 mm).
    """
    thickness: float          # m
    material: str             # "brick", "aac_block" ...
    label: str = ""
    drawn_thicknesses: List[float] = Field(default_factory=list)   # m


class OpeningDefault(BaseModel):
    height: float
    sill: float = 0.0


class ScheduleEntry(BaseModel):
    """One row of a door/window schedule, keyed by mark ("D1", "W2")."""
    type: Literal["door", "window", "opening"]
    width: Optional[float] = None
    height: Optional[float] = None
    sill: Optional[float] = None
    material: Optional[str] = None
    description: str = ""


class SectionEntry(BaseModel):
    """A beam or column schedule row, keyed by mark ("FB1", "C3"): its section in m."""
    width: Optional[float] = None
    depth: Optional[float] = None
    description: str = ""     # where it came from: "(from the schedule on ..., page 2)", or the user's note


class FootingEntry(BaseModel):
    """A foundation schedule row, keyed by mark ("F1"): L x B (None when "shown in drawing") and thickness, m."""
    length: Optional[float] = None
    width: Optional[float] = None
    depth: Optional[float] = None
    description: str = ""


class RoomType(BaseModel):
    """
    What a room's name means for its finishes. `names` are matched as whole words in the room label
    ("MASTER BEDROOM 2" -> bedroom). The finish fields are copied onto each room's spec.attrs at
    extraction, where the reviewer can change them for one room; the "Room finishes" recipe reads them.
    Heights are metres above the floor.
    """
    key: str
    label: str = ""
    names: List[str] = Field(default_factory=list)
    floor: str = "vitrified"            # "vitrified" | "anti_skid" | "none" (recipe lines decide the item)
    skirting: bool = True
    skirting_height: float = 0.1
    dado_from: float = 0.0
    dado_to: float = 0.0                # 0 = no dado
    wall_paint: Literal["interior", "none"] = "interior"
    paint_from: float = 0.0             # walls are painted from this height up (above a dado)
    ceiling: bool = True                # ceiling plaster + paint
    false_ceiling: bool = False
    # Sanitary fittings in every room of this type (kind -> count), when no plumbing detail or plan draws them
    # (DESIGN.md §16.5d). Copied onto the room as `fix_<kind>` attrs, which the reviewer can change for one room.
    plumbing: Dict[str, int] = Field(default_factory=dict)

    def attrs(self) -> Dict[str, object]:
        return {"room_type": self.key, "floor": self.floor, "skirting": self.skirting,
                "skirting_height": self.skirting_height, "dado_from": self.dado_from, "dado_to": self.dado_to,
                "wall_paint": self.wall_paint, "paint_from": self.paint_from, "ceiling": self.ceiling,
                "false_ceiling": self.false_ceiling,
                **{f"{PLUMBING_ATTR}{kind}": int(n) for kind, n in self.plumbing.items()}}


ROOM_FINISH_ATTRS = tuple(RoomType(key="x").attrs())


def is_room_type_attr(name: str) -> bool:
    """Attrs a room gets from its room type (reset when the type changes)."""
    return name in ROOM_FINISH_ATTRS or name.startswith(PLUMBING_ATTR) or name == PLUMBING_OWN
UNKNOWN_ROOM_TYPE = "bedroom"   # unknown names get the bedroom set, flagged for review
TANK_ROOM_TYPE = "septic"       # a "room" that is a septic tank or soak pit


def _default_room_types():
    # QS defaults of 2026-10-21 (docs/drawings-to-boq/DESIGN.md section 10)
    return [
        RoomType(key="bedroom", label="Bedroom, living and similar",
                 names=["BEDROOM", "BED ROOM", "BED", "LIVING", "DINING", "DRAWING", "STUDY", "HALL", "LOBBY", "PUJA",
                        "POOJA", "MASTER", "GUEST", "FAMILY", "PASSAGE", "CORRIDOR", "FOYER", "STORE", "DRESS",
                        "UTILITY", "OFFICE"]),
        RoomType(key="kitchen", label="Kitchen", names=["KITCHEN", "KIT", "PANTRY"],
                 skirting=False, dado_from=0.9, dado_to=1.5, paint_from=1.5, plumbing={"sink": 1}),
        # plumbing kits: agreed 2026-10-26 (DESIGN.md §16.5d)
        RoomType(key="toilet", label="Toilet / bath / WC",
                 names=["TOILET", "BATH", "BATHROOM", "WC", "LAVATORY", "POWDER", "WASH"],
                 floor="anti_skid", skirting=False, dado_from=0.0, dado_to=2.1, paint_from=2.1,
                 plumbing={"wc": 1, "basin": 1, "wall_mixer": 1, "health_faucet": 1, "tap": 1, "floor_trap": 1,
                           "geyser": 1}),
        RoomType(key="balcony", label="Balcony", names=["BALCONY", "SIT OUT", "SITOUT", "VERANDAH", "VARANDAH"],
                 floor="anti_skid", wall_paint="none", ceiling=False),
        RoomType(key="terrace", label="Open terrace", names=["TERRACE", "OPEN TERRACE", "ROOF", "DECK", "COURTYARD"],
                 floor="none", skirting=False, wall_paint="none", ceiling=False),
        RoomType(key="staircase", label="Staircase", names=["STAIRCASE", "STAIR", "STAIRS"]),
        RoomType(key="shaft", label="Shaft / duct (no finishes)",
                 names=["SHAFT", "DUCT", "LIFT", "OTS", "CUTOUT", "VOID"],
                 floor="none", skirting=False, wall_paint="none", ceiling=False),
        # not a room: its walls are the tank's (DESIGN.md §16.5d)
        RoomType(key=TANK_ROOM_TYPE, label="Septic tank / soak pit (measured as a tank)",
                 names=["SEPTIC", "SEPTIC TANK", "SOAK", "SOAK PIT", "SOAKPIT"],
                 floor="none", skirting=False, wall_paint="none", ceiling=False),
    ]


def _words(text: str) -> List[str]:
    return re.findall(r"[A-Z]+", text.upper().replace(".", ""))


def _default_wall_types():
    return [
        WallType(thickness=0.230, material="brick", label="Full brick 230", drawn_thicknesses=[0.254]),
        WallType(thickness=0.115, material="brick", label="Half brick 115", drawn_thicknesses=[0.127]),
        WallType(thickness=0.200, material="aac_block", label="AAC 200"),
        WallType(thickness=0.150, material="aac_block", label="AAC 150"),
        WallType(thickness=0.100, material="aac_block", label="AAC 100"),
    ]


def _default_openings():
    return {
        "door": OpeningDefault(height=2.1, sill=0.0),
        "window": OpeningDefault(height=1.2, sill=0.9),
        "opening": OpeningDefault(height=2.1, sill=0.0),
    }


class ProjectSettings(BaseModel):
    # How to read bare numbers in dimension strings: "3000" is mm, "3.00" is m in auto mode
    dimension_unit: Literal["auto", "mm", "m", "ft_in"] = "auto"
    wall_types: List[WallType] = Field(default_factory=_default_wall_types)
    wall_thickness_tolerance: float = 0.015
    # A wall whose thickness matches no type within the tolerance is taken as the nearest type if it is within
    # this (a 150 mm piece as 125, 275 as 250), flagged for review; further off it stays out of the BOQ.
    # On Darbhanga such walls were short pieces at junctions and window frames, not walls of another type.
    wall_snap_tolerance: float = 0.03
    min_wall_thickness: float = 0.075
    max_wall_thickness: float = 0.45
    min_opening_width: float = 0.4
    max_opening_width: float = 3.6
    opening_defaults: Dict[str, OpeningDefault] = Field(default_factory=_default_openings)
    opening_schedule: Dict[str, ScheduleEntry] = Field(default_factory=dict)
    # Structural schedules (Setup): read from the drawings at upload like the door schedule; entries here are used
    # before a layout's own table, so a correction typed here wins
    beam_schedule: Dict[str, SectionEntry] = Field(default_factory=dict)
    column_schedule: Dict[str, SectionEntry] = Field(default_factory=dict)
    footing_schedule: Dict[str, FootingEntry] = Field(default_factory=dict)
    room_types: List[RoomType] = Field(default_factory=_default_room_types)
    # Walls between an open terrace/balcony and the outside are parapets of this height (m), not full storey
    parapet_height: float = 1.0
    # Walls drawn as a single line: off by default. On the real test drawings every line it offered was a
    # door threshold, counter edge or shower line, so it's for sheets known to draw partitions that way.
    # They have no thickness on the drawing; this one is assumed (and flagged for review).
    detect_single_line_walls: bool = False
    single_line_thickness: float = 0.115
    # Elements below this confidence are created as "needs_review" instead of "detected"
    review_threshold: float = 0.75
    # Concrete grade for structural members when the drawings don't say (notes such as "GRADE OF CONCRETE M20")
    concrete_grade: str = "M20"
    # Publishing to the site BOQ: our single rate covers material and labour; this share of each amount goes to
    # the site item's labour estimate, the rest to its material estimate (0 = all material)
    publish_labour_percent: float = Field(default=0.0, ge=0, le=100)
    # Electrical mounting heights (m above the floor) when a layout's legend doesn't give them: run drops are
    # worked out from these and the level's ceiling height
    mep_heights: Dict[str, float] = Field(default_factory=lambda: {
        "switch_board": 1.5, "board_15a": 2.1, "db": 1.8, "wall_light": 2.4, "wall_fan": 2.4})

    def wall_type_for(self, thickness: float) -> Optional[WallType]:
        """The wall type whose masonry or drawn thickness is nearest, within the tolerance."""
        candidates = [(abs(t - thickness), w) for w in self.wall_types for t in [w.thickness, *w.drawn_thicknesses]]
        if not candidates:
            return None
        gap, best = min(candidates, key=lambda c: c[0])
        return best if gap <= self.wall_thickness_tolerance else None

    def wall_type_near(self, thickness: float) -> Tuple[Optional[WallType], bool]:
        """(wall type, snapped): a match within the tolerance, else the nearest type within the snap tolerance
        (snapped = True, to be reviewed), else (None, False)."""
        exact = self.wall_type_for(thickness)
        if exact is not None:
            return exact, False
        candidates = [(abs(t - thickness), w) for w in self.wall_types for t in [w.thickness, *w.drawn_thicknesses]]
        if not candidates:
            return None, False
        gap, best = min(candidates, key=lambda c: c[0])
        return (best, True) if gap <= self.wall_snap_tolerance else (None, False)

    def room_type(self, key: str) -> Optional[RoomType]:
        return next((t for t in self.room_types if t.key == key), None)

    def room_type_for(self, name: Optional[str]) -> Tuple[RoomType, bool]:
        """
        The room type for a room label, and whether the name matched one. Where several types match
        ("MASTER BEDROOM TOILET"), the one named last wins: in English the last word names the room.
        Unknown names get the bedroom set (or the first type).
        """
        words = _words(name or "")
        best, best_pos = None, -1
        for rt in self.room_types:
            for n in rt.names:
                nw = _words(n)
                for i in range(len(words) - len(nw) + 1):
                    if nw and words[i:i + len(nw)] == nw and i + len(nw) > best_pos:
                        best, best_pos = rt, i + len(nw)
        if best is None:
            # OCR often runs words together ("MASTERBEDROOM"): look for longer names inside the letters
            letters = "".join(words)
            for rt in self.room_types:
                for n in rt.names:
                    key = "".join(_words(n))
                    pos = letters.rfind(key) if len(key) >= 4 else -1
                    if pos >= 0 and pos + len(key) > best_pos:
                        best, best_pos = rt, pos + len(key)
        if best:
            return best, True
        fallback = self.room_type(UNKNOWN_ROOM_TYPE) or (self.room_types[0] if self.room_types else RoomType(key="room"))
        return fallback, False

    @classmethod
    def load(cls, raw: Optional[dict]) -> "ProjectSettings":
        return cls.model_validate(raw or {})
