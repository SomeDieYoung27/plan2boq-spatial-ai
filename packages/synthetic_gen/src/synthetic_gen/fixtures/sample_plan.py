"""
A small single-storey floor plan with known dimensions, used in two ways:

1. `expected_graph()` is the Element Graph a perfect extractor would produce.
   The BOQ engine tests run on it, independent of any extractor.
2. `render_pdf()` draws the same plan as a vector PDF at 1:100, the way CAD exports do.
   The extractor tests read it back and compare with (1).

Plan (metres, y up):
    Outer walls 230 mm, outside 10.00 x 8.00. Partition 115 mm at x = 5.000..5.115.
    W1  south wall, x 2.0..3.5   (1.50 wide), window, sill 0.90, height 1.20
    D2  north wall, x 7.0..8.0   (1.00 wide), door, height 2.10
    W2  east wall,  y 2.0..4.4   (2.40 wide), window, sill 0.75, height 1.50
    D1  partition,  y 3.0..4.0   (1.00 wide), door, height 2.10
    Level GF: floor to floor 3.00, slab 0.15, no beam depth, so wall clear height 2.85.

    Rooms: BEDROOM x 0.23..5.000, y 0.23..7.77 (4.77 x 7.54); LIVING x 5.115..9.77 (4.655 x 7.54).

Hand-calculated BOQ with the IS 1200 default rules. Every row is rounded to 0.01.

  Brickwork 230 (m3), lintels deducted: (width + 2x0.15) x 0.23 x 0.15
    S 10.00x0.23x2.85 = 6.56, less W1 1.50x0.23x1.20 = 0.41, less lintel 1.80x0.23x0.15 = 0.06
    N 6.56, less D2 1.00x0.23x2.10 = 0.48, less lintel 1.30x0.23x0.15 = 0.04
    W 7.54x0.23x2.85 = 4.94
    E 4.94, less W2 2.40x0.23x1.50 = 0.83, less lintel 2.70x0.23x0.15 = 0.09
    Total 23.00 - 1.72 - 0.19 = 21.09

  Half brick 115 (m2)
    P 7.54x2.85 = 21.49, less D1 1.00x2.10 = 2.10, less lintel 1.30x0.15 = 0.195 -> 0.20
    Total 19.19

  Internal plaster (m2)
    Faces: S and N inner 9.425 (9.54 less 0.115 partition junction) -> 9.43x2.85 = 26.88 each
           W and E inner 7.54x2.85 = 21.49 each
           P both faces 21.49 each
    Gross 139.72
    Less W1 1.80, D2 2.10 (0.5-3 m2 band: one face, taken from the internal face)
    Less W2 3.60 (>3 m2 band: both faces)
    Less D1 2.10
    Total 139.72 - 9.60 = 130.12

  External plaster (m2)
    S and N 10.00x2.85 = 28.50 each; W and E 8.00x2.85 = 22.80 each
    Gross 102.60
    Less W2 3.60
    Add W2 reveals (2x1.50 + 2.40 + 2.40) x 0.23 = 7.80x0.23 = 1.79
    Total 100.79

  Exterior paint (m2): same faces and deductions as external plaster = 100.79

  RCC lintels (m3): W1 1.80x0.23x0.15 = 0.06, D2 1.30x0.23x0.15 = 0.04, W2 2.70x0.23x0.15 = 0.09,
    D1 1.30x0.115x0.15 = 0.02. Total 0.21

  Doors (flush_door): shutters D1 + D2 = 2 x 1.00x2.10 = 4.20 m2; frames 2 x (2x2.10 + 1.00) = 10.40 m;
    one count line each for D1 and D2
  Windows (upvc_window): W1 1.50x1.20 = 1.80 + W2 2.40x1.50 = 3.60 = 5.40 m2;
    frames 2x(1.50+1.20) = 5.40 + 2x(2.40+1.50) = 7.80 = 13.20 m; one count line each

  Flooring, vitrified (m2): clear area + half of each doorway (width x wall thickness)
    BEDROOM 4.77x7.54 = 35.97, add D1 0.5x1.00x0.115 = 0.06                     -> 36.03
    LIVING 4.66x7.54 = 35.14, add D1 0.06, add D2 0.5x1.00x0.23 = 0.12          -> 35.32
    Total 71.35
  Skirting, vitrified (m): perimeter less doors
    BEDROOM 2x(4.77+7.54) = 24.62 - D1 1.00 = 23.62; LIVING 2x(4.655+7.54) = 24.39 - D1 - D2 = 22.39
    Total 46.01
  Ceiling plaster = ceiling paint (m2): 35.97 + 35.14 = 71.11
  Interior paint (m2): each room's stretch of internal face x 2.85, deductions as plaster
    BEDROOM S 4.77x2.85 = 13.59, N 13.59, W 7.54x2.85 = 21.49, P face a 21.49,
            less W1 1.80 (one-face band, taken on S's internal face), less D1 2.10 (face a) -> 66.26
    LIVING  S 4.66x2.85 = 13.28, N 13.28, E 21.49, P face b 21.49,
            less D2 2.10 (N's internal face), less W2 3.60 (both faces; reveals go external)  -> 63.84
    Total 130.10 (internal plaster is 130.12: S and N inner faces round as one 9.43 there)
"""
from typing import Dict, List

from core_bim.legacy.schema import (
    EXTERIOR,
    INTERIOR,
    Element,
    ElementGraph,
    FaceRoom,
    Level,
    OpeningProps,
    Q,
    RoomProps,
    Spec,
    WallFace,
    WallProps,
)
from core_bim.legacy.project_settings import ProjectSettings

LEVEL = Level(uid="L-GF", name="GF", floor_to_floor=3.0, slab_thickness=0.15, typical_beam_depth=0.0)
H = LEVEL.default_wall_height  # 2.85

EXPECTED_QUANTITIES = {
    "masonry.brick.full.cm16": "21.09",
    "masonry.brick.half.cm14": "19.19",
    "plaster.internal.12mm.cm16": "130.12",
    "plaster.external.18mm.cm14": "100.79",
    "paint.exterior.acrylic": "100.79",
    "concrete.lintel.rcc": "0.21",
    "doors.shutter.flush_door": "4.20",
    "doors.frame": "10.40",
    "doors.count.d1": "1",
    "doors.count.d2": "1",
    "windows.unit.upvc_window": "5.40",
    "windows.frame": "13.20",
    "windows.count.w1": "1",
    "windows.count.w2": "1",
    "flooring.vitrified": "71.35",
    "skirting.vitrified": "46.01",
    "plaster.ceiling.6mm.cm13": "71.11",
    "paint.ceiling.emulsion": "71.11",
    "paint.interior.emulsion": "130.10",
}

# Door/window schedule, in the format stored in TakeoffProject.settings["opening_schedule"]
SCHEDULE = {
    "D1": {"type": "door", "width": 1.0, "height": 2.1, "material": "flush_door"},
    "D2": {"type": "door", "width": 1.0, "height": 2.1, "material": "flush_door"},
    "W1": {"type": "window", "width": 1.5, "height": 1.2, "sill": 0.9, "material": "upvc_window"},
    "W2": {"type": "window", "width": 2.4, "height": 1.5, "sill": 0.75, "material": "upvc_window"},
}

# (name, start, end, thickness, {side: (adjoins, face length)})
WALLS = [
    ("S", (0.0, 0.115), (10.0, 0.115), 0.23, {"a": (INTERIOR, 9.425), "b": (EXTERIOR, 10.0)}),
    ("N", (0.0, 7.885), (10.0, 7.885), 0.23, {"a": (EXTERIOR, 10.0), "b": (INTERIOR, 9.425)}),
    ("W", (0.115, 0.23), (0.115, 7.77), 0.23, {"a": (EXTERIOR, 8.0), "b": (INTERIOR, 7.54)}),
    ("E", (9.885, 0.23), (9.885, 7.77), 0.23, {"a": (INTERIOR, 7.54), "b": (EXTERIOR, 8.0)}),
    ("P", (5.0575, 0.23), (5.0575, 7.77), 0.115, {"a": (INTERIOR, 7.54), "b": (INTERIOR, 7.54)}),
]

# (name, x0, y0, x1, y1): the clear rectangle between wall faces
ROOMS = [("BEDROOM", 0.23, 0.23, 5.0, 7.77), ("LIVING", 5.115, 0.23, 9.77, 7.77)]

# (wall, side) -> [(room, length of the face along that room, marks of the openings in that stretch)]
FACE_ROOMS = {
    ("S", "a"): [("BEDROOM", 4.77, ["W1"]), ("LIVING", 4.655, [])],
    ("N", "b"): [("BEDROOM", 4.77, []), ("LIVING", 4.655, ["D2"])],
    ("W", "b"): [("BEDROOM", 7.54, [])],
    ("E", "a"): [("LIVING", 7.54, ["W2"])],
    ("P", "a"): [("BEDROOM", 7.54, ["D1"])],
    ("P", "b"): [("LIVING", 7.54, ["D1"])],
}

# (mark, host wall, position of the opening's centre along the wall axis from its start, width)
OPENINGS = [
    ("W1", "S", 2.75, 1.5),
    ("D2", "N", 7.5, 1.0),
    ("W2", "E", 3.2 - 0.23, 2.4),
    ("D1", "P", 3.5 - 0.23, 1.0),
]


def _length(start, end) -> float:
    return round(((end[0] - start[0]) ** 2 + (end[1] - start[1]) ** 2) ** 0.5, 6)


def wall_element(name, start, end, thickness, faces, height=H, status="accepted") -> Element:
    return Element(
        uid=f"wall-{name}", type="wall", level=LEVEL.uid, name=f"Wall {name}",
        geometry={"kind": "segment", "start": list(start), "end": list(end)},
        props=WallProps(
            length=Q(value=_length(start, end)),
            thickness=Q(value=thickness),
            height=Q(value=height, origin="project_default"),
            faces=[WallFace(side=s, adjoins=adj, length=Q(value=ln),
                            rooms=[FaceRoom(room=f"room-{r}", length=rl, openings=[f"op-{m}" for m in marks])
                                   for r, rl, marks in FACE_ROOMS.get((name, s), [])])
                   for s, (adj, ln) in faces.items()],
            is_external=any(adj == EXTERIOR for adj, _ in faces.values()),
        ),
        spec=Spec(material="brick"),
        status=status,
    )


def opening_element(mark, host, width=None, status="accepted") -> Element:
    sched = SCHEDULE[mark]
    return Element(
        uid=f"op-{mark}", type=sched["type"], level=LEVEL.uid, name=mark,
        props=OpeningProps(
            width=Q(value=width or sched["width"]),
            height=Q(value=sched["height"], origin="schedule"),
            sill=Q(value=sched.get("sill", 0.0), origin="schedule"),
            mark=mark,
            host_wall=f"wall-{host}",
        ),
        spec=Spec(material=sched["material"]),
        status=status,
    )


def room_element(name, x0, y0, x1, y1, status="accepted") -> Element:
    room_type, _ = ProjectSettings().room_type_for(name)
    length, breadth = round(x1 - x0, 6), round(y1 - y0, 6)
    walls = sorted({f"wall-{w}" for (w, _), parts in FACE_ROOMS.items() for r, _, _ in parts if r == name})
    return Element(
        uid=f"room-{name}", type="room", level=LEVEL.uid, name=name,
        geometry={"kind": "polygon", "points": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]},
        props=RoomProps(name=name, area=Q(value=round(length * breadth, 6)),
                        perimeter=Q(value=round(2 * (length + breadth), 6)),
                        length=Q(value=length), breadth=Q(value=breadth),
                        ceiling_height=Q(value=H, origin="project_default"), bounding_walls=walls),
        spec=Spec(attrs=room_type.attrs()),
        status=status,
    )


def expected_graph(status="accepted") -> ElementGraph:
    elements: List[Element] = [wall_element(*w, status=status) for w in WALLS]
    elements += [opening_element(mark, host, width, status=status) for mark, host, _, width in OPENINGS]
    elements += [room_element(*r, status=status) for r in ROOMS]
    return ElementGraph(project="sample", levels=[LEVEL], elements=elements)


def expected_by_name() -> Dict[str, Element]:
    return {e.name: e for e in expected_graph().elements}


# --------------------------------------------------------------------------- PDF rendering

SCALE = 100                        # 1:100
PT_PER_M = 72 / 0.0254 / SCALE     # 28.3465 pt per metre of building at 1:100
ORIGIN_PT = (150.0, 200.0)         # where world (0, 0) sits on the page, PDF user space (y up)

# Wall face lines as CAD draws them: broken at openings, closed with jamb lines.
# The south/north inner faces run through the partition junction, as un-cleaned CAD often does.
FACE_LINES = [
    # south: outer y=0, inner y=0.23, window W1 gap x 2.0..3.5
    ((0, 0), (2.0, 0)), ((3.5, 0), (10, 0)),
    ((0.23, 0.23), (2.0, 0.23)), ((3.5, 0.23), (9.77, 0.23)),
    # north: outer y=8, inner y=7.77, door D2 gap x 7.0..8.0
    ((0, 8), (7.0, 8)), ((8.0, 8), (10, 8)),
    ((0.23, 7.77), (7.0, 7.77)), ((8.0, 7.77), (9.77, 7.77)),
    # west: outer x=0, inner x=0.23
    ((0, 0), (0, 8)), ((0.23, 0.23), (0.23, 7.77)),
    # east: outer x=10, inner x=9.77, window W2 gap y 2.0..4.4
    ((10, 0), (10, 2.0)), ((10, 4.4), (10, 8)),
    ((9.77, 0.23), (9.77, 2.0)), ((9.77, 4.4), (9.77, 7.77)),
    # partition 115: x=5.0 and x=5.115, door D1 gap y 3.0..4.0
    ((5.0, 0.23), (5.0, 3.0)), ((5.0, 4.0), (5.0, 7.77)),
    ((5.115, 0.23), (5.115, 3.0)), ((5.115, 4.0), (5.115, 7.77)),
]
JAMB_LINES = [
    ((2.0, 0), (2.0, 0.23)), ((3.5, 0), (3.5, 0.23)),
    ((7.0, 7.77), (7.0, 8)), ((8.0, 7.77), (8.0, 8)),
    ((9.77, 2.0), (10, 2.0)), ((9.77, 4.4), (10, 4.4)),
    ((5.0, 3.0), (5.115, 3.0)), ((5.0, 4.0), (5.115, 4.0)),
]
GLASS_LINES = [
    ((2.0, 0.08), (3.5, 0.08)), ((2.0, 0.15), (3.5, 0.15)),
    ((9.85, 2.0), (9.85, 4.4)), ((9.92, 2.0), (9.92, 4.4)),
]
# (hinge, leaf end, arc start angle deg, sweep deg) with radius = door width
DOORS = [
    ((7.0, 7.77), (7.0, 6.77), 270, 90),     # D2 opens inward (down), arc to (8.0, 7.77)
    ((5.115, 3.0), (6.115, 3.0), 0, 90),     # D1 opens east, arc to (5.115, 4.0)
]
TAGS = [("W1", (2.6, -0.6)), ("D2", (7.35, 8.4)), ("W2", (10.35, 3.1)), ("D1", (5.5, 3.4))]
ROOM_LABELS = [("BEDROOM", (1.8, 4.0)), ("LIVING", (7.0, 4.5))]
DIMENSIONS = [((0, 9.0), (10, 9.0), "10000"), ((0, -1.4), (5.0, -1.4), "5000"), ((5.0, -1.4), (10, -1.4), "5000")]
FURNITURE_RECTS = [((0.8, 5.0), (2.6, 7.0))]  # a bed, as noise


def to_pdf(x: float, y: float):
    return ORIGIN_PT[0] + x * PT_PER_M, ORIGIN_PT[1] + y * PT_PER_M


def render_pdf(path: str, title_scale_text: str = "SCALE 1:100", columns=()) -> str:
    """Draw the sample plan as a vector PDF (A3 landscape). `columns` are ((x0, y0), (x1, y1)) filled rects."""
    from reportlab.lib.pagesizes import A3, landscape
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(path, pagesize=landscape(A3))
    c.setLineWidth(0.7)
    for a, b in FACE_LINES + JAMB_LINES:
        c.line(*to_pdf(*a), *to_pdf(*b))
    c.setLineWidth(0.25)
    for a, b in GLASS_LINES:
        c.line(*to_pdf(*a), *to_pdf(*b))
    for hinge, leaf, start, sweep in DOORS:
        c.line(*to_pdf(*hinge), *to_pdf(*leaf))
        r = ((leaf[0] - hinge[0]) ** 2 + (leaf[1] - hinge[1]) ** 2) ** 0.5
        x1, y1 = to_pdf(hinge[0] - r, hinge[1] - r)
        x2, y2 = to_pdf(hinge[0] + r, hinge[1] + r)
        c.arc(x1, y1, x2, y2, startAng=start, extent=sweep)
    for (x0, y0), (x1, y1) in FURNITURE_RECTS:
        px0, py0 = to_pdf(x0, y0)
        px1, py1 = to_pdf(x1, y1)
        c.rect(px0, py0, px1 - px0, py1 - py0, stroke=1, fill=0)
    for (x0, y0), (x1, y1) in columns:
        px0, py0 = to_pdf(x0, y0)
        px1, py1 = to_pdf(x1, y1)
        c.rect(px0, py0, px1 - px0, py1 - py0, stroke=1, fill=1)
    for a, b, text in DIMENSIONS:
        c.line(*to_pdf(*a), *to_pdf(*b))
        for end in (a, b):
            ex, ey = to_pdf(*end)
            c.line(ex, ey - 4, ex, ey + 4)
        mx, my = to_pdf((a[0] + b[0]) / 2, a[1])
        c.setFont("Helvetica", 7)
        c.drawCentredString(mx, my + 2.5, text)
    c.setFont("Helvetica-Bold", 8)
    for text, (x, y) in TAGS:
        c.drawString(*to_pdf(x, y), text)
    c.setFont("Helvetica", 9)
    for text, (x, y) in ROOM_LABELS:
        c.drawString(*to_pdf(x, y), text)
    # title block
    c.setFont("Helvetica-Bold", 12)
    c.drawString(900, 120, "GROUND FLOOR PLAN")
    c.setFont("Helvetica", 9)
    c.drawString(900, 100, title_scale_text)
    c.drawString(900, 85, "DRG NO: A-101")
    c.showPage()
    c.save()
    return path


SCHEDULE_TABLE = [
    # feet-inch block, like the Masonry drawing: blank sills, lintel levels
    ["DOOR & WINDOW SCHEDULE"],
    ["MARK", "WIDTH", "HEIGHT", "SILL", "LINTEL", "QUANTITY"],
    ["D1", "6'", "7'", "-", "7'", "1"],
    ["D2", "3'", "7'", "-", "7'", "3"],
    ["W1", "3'", "5'6\"", "3'", "8'6\"", "3"],
    ["W3", "2'", "2'", "", "7'", "2"],
    [],
    # metric block with a combined size column
    ["CODE", "SIZE", "SILL", "DESCRIPTION"],
    ["W5", "1200 X 1500", "900", "UPVC SLIDING"],
    ["V1", "600 X 450", "1800", "LOUVRED"],
]
SCHEDULE_COLUMNS = [0, 60, 130, 200, 260, 320]


def render_schedule_pdf(path: str) -> str:
    """A sheet with a door/window schedule as real text (plus filler lines so it counts as vector)."""
    from reportlab.lib.pagesizes import A3, landscape
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(path, pagesize=landscape(A3))
    c.setFont("Helvetica", 8)
    y = 700
    for row in SCHEDULE_TABLE:
        for x, cell in zip(SCHEDULE_COLUMNS, row):
            if cell:
                c.drawString(200 + x, y, cell)
        y -= 14
    for i in range(25):
        c.line(100, 100 + i * 10, 400, 100 + i * 10)
    c.save()
    return path
