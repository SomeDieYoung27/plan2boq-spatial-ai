"""
A services layout drawn over a copy of the plan (vector PDF), for lining layouts up by their background walls
(B6, DESIGN.md §17.11).

The plan (metres, y up, wall centrelines) is an L-shaped house, deliberately not symmetric:

    outer walls 0.23: (0,0)-(9,0)-(9,6)-(4,6)-(4,8)-(0,8)-(0,0)
    inner walls 0.115: x = 4 from y 0 to 6, y = 3.5 from x 0 to 4, x = 6.5 from y 0 to 3, y = 3 from x 6.5 to 9

The layout draws those walls as grey outlines (two face lines each, the way an architect's plan is greyed out under
a consultant's layout), at its own scale and wherever `Placement` puts the plan on the page: shifted, turned a
quarter, mirrored. Fittings and conduit are drawn in colour on top, as on a real layout; the tests add the fixture
rows themselves (the MEP extractor has its own tests), at the sheet positions `Placement.sheet` gives.
"""
import math
from dataclasses import dataclass, field
from typing import List, Sequence, Tuple

PAGE = (1191.0, 842.0)          # A3 landscape, points
GREY = (0.6, 0.6, 0.6)
GREEN, RED = (19 / 255, 155 / 255, 72 / 255), (237 / 255, 31 / 255, 36 / 255)
OUTER, INNER = 0.23, 0.115

PLAN_WALLS: List[Tuple[float, float, float, float, float]] = [
    (0, 0, 9, 0, OUTER), (9, 0, 9, 6, OUTER), (9, 6, 4, 6, OUTER), (4, 6, 4, 8, OUTER), (4, 8, 0, 8, OUTER),
    (0, 8, 0, 0, OUTER),
    (4, 0, 4, 6, INNER), (0, 3.5, 4, 3.5, INNER), (6.5, 0, 6.5, 3, INNER), (6.5, 3, 9, 3, INNER),
]
# a second building, nothing like the first: a layout drawn over it can't be placed on the house
OTHER_WALLS = [(0, 0, 14, 0, OUTER), (14, 0, 14, 3, OUTER), (14, 3, 0, 3, OUTER), (0, 3, 0, 0, OUTER),
               (3, 0, 3, 3, INNER), (6, 0, 6, 3, INNER), (9, 0, 9, 3, INNER), (12, 0, 12, 3, INNER)]


def mpu(scale: float) -> float:
    return 0.0254 / 72 * scale


@dataclass
class Placement:
    """Where the plan sits on the layout's page: sheet metres = turn (and mirror) of plan metres + shift."""
    scale: float = 75                 # the layout's drawing scale, 1:scale
    turn: int = 0                     # quarter turns anticlockwise
    mirror: bool = False              # mirrored left to right before turning
    shift: Tuple[float, float] = (4.0, 4.0)   # sheet metres
    stretch: float = 1.0              # the plan drawn this much larger than the scale says (a scale read wrong)

    def sheet(self, p: Sequence[float]) -> Tuple[float, float]:
        x, y = p[0] * self.stretch, p[1] * self.stretch
        if self.mirror:
            x = -x
        for _ in range(self.turn % 4):
            x, y = -y, x
        return (x + self.shift[0], y + self.shift[1])

    def box(self, walls=PLAN_WALLS, pad: float = 1.0) -> dict:
        """The plan's box on the page (page points, top-left origin), for `Sheet.plan_region`."""
        pts = [self.sheet(w[:2]) for w in walls] + [self.sheet(w[2:4]) for w in walls]
        k = 1 / mpu(self.scale)
        x0, x1 = min(p[0] for p in pts) - pad, max(p[0] for p in pts) + pad
        y0, y1 = min(p[1] for p in pts) - pad, max(p[1] for p in pts) + pad
        return {"x0": round(x0 * k, 2), "top": round(PAGE[1] - y1 * k, 2), "x1": round(x1 * k, 2),
                "bottom": round(PAGE[1] - y0 * k, 2)}


def render_services_layout(path: str, place: Placement = None, walls=PLAN_WALLS, skip: Sequence[int] = (),
                           extra: Sequence[Tuple[float, float, float, float, float]] = ()) -> str:
    """
    Draw the layout: the plan's walls (less those numbered in `skip`, plus `extra`) as grey face lines, and a few
    coloured runs and a light symbol over them. `extra` walls are in plan metres too.
    """
    from reportlab.pdfgen import canvas

    place = place or Placement()
    k = 1 / mpu(place.scale)
    c = canvas.Canvas(path, pagesize=PAGE)

    def line(a, b, color, width):
        c.setStrokeColorRGB(*color)
        c.setLineWidth(width)
        p, q = place.sheet(a), place.sheet(b)
        c.line(p[0] * k, p[1] * k, q[0] * k, q[1] * k)

    for i, (ax, ay, bx, by, t) in enumerate(list(walls) + list(extra)):
        if i in skip:
            continue
        t *= place.stretch
        length = math.hypot(bx - ax, by - ay)
        dx, dy = (bx - ax) / length, (by - ay) / length
        nx, ny = -dy * t / 2, dx * t / 2
        # faces run on past the ends by half the wall, so corners close the way CAD outlines do
        sx, sy, ex, ey = ax - dx * t / 2, ay - dy * t / 2, bx + dx * t / 2, by + dy * t / 2
        for side in (1, -1):
            line((sx + side * nx, sy + side * ny), (ex + side * nx, ey + side * ny), GREY, 0.5)
    # conduit and a light, in colour, over the background (not read as walls)
    line((1.0, 1.0), (3.0, 1.0), GREEN, 1.2)
    line((3.0, 1.0), (3.0, 2.5), GREEN, 1.2)
    line((5.0, 1.5), (8.0, 1.5), RED, 1.2)
    for a, b in (((1.9, 1.9), (2.1, 2.1)), ((1.9, 2.1), (2.1, 1.9))):
        line(a, b, GREY, 0.5)
    # title block border, well clear of the plan
    c.setStrokeColorRGB(0, 0, 0)
    c.setLineWidth(1)
    c.rect(20, 20, PAGE[0] - 40, PAGE[1] - 40)
    c.save()
    return path
