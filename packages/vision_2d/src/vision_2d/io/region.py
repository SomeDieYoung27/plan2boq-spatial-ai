"""
Where on the sheet the plan is.

A drawing sheet is mostly not plan: there's a border, a title block, notes, schedules and
legends. Lines there pair up into fake "walls". We keep only the plan area:

  * user crop box: if the user dragged a box around the plan, that's the region;
  * automatic: the inner border frame, minus title-block strips. A title-block strip is cut off
    by a straight line that runs the full height (or width) of the frame, from one frame edge
    to the other. Building walls never touch the frame, so they are never mistaken for one.

Tables and notes inside the plan area are dealt with later by the wall checks (lines cutting
through a band at regular spacing, empty band interiors).
"""
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from .loader import PageVectors

BBox = Tuple[float, float, float, float]   # x0, top, x1, bottom (page points)

FRAME_ZONE = 0.15          # frame lines sit within this share of the page from each edge
FRAME_MIN_SPAN = 0.6       # ... and span at least this share of the page in one unbroken line
DOUBLE_BORDER = 0.02       # lines this close (share of the page) to the outer border belong to it
STRIP_MAX = {"right": 0.4, "left": 0.25, "bottom": 0.35, "top": 0.2}
DIVIDER_COVER = 0.95       # a strip divider covers this share of the frame edge to edge
AXIS_TOL = 0.5


@dataclass
class PlanRegion:
    bbox: BBox
    source: str = "auto"              # auto | user | page
    frame: Optional[BBox] = None
    strips: List[Tuple[str, BBox]] = field(default_factory=list)

    def contains(self, x: float, y: float, pad: float = 0.0) -> bool:
        x0, t, x1, b = self.bbox
        return x0 - pad <= x <= x1 + pad and t - pad <= y <= b + pad

    def clip(self, a, b) -> Optional[Tuple[Tuple[float, float], Tuple[float, float]]]:
        """Liang-Barsky clip of segment a->b to the region; None if it lies outside."""
        x0, t, x1, bt = self.bbox
        dx, dy = b[0] - a[0], b[1] - a[1]
        lo, hi = 0.0, 1.0
        for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - t), (dy, bt - a[1])):
            if abs(p) < 1e-12:
                if q < 0:
                    return None
                continue
            r = q / p
            if p < 0:
                lo = max(lo, r)
            else:
                hi = min(hi, r)
            if lo > hi:
                return None
        if lo == 0.0 and hi == 1.0:
            return a, b
        return (a[0] + dx * lo, a[1] + dy * lo), (a[0] + dx * hi, a[1] + dy * hi)

    def as_dict(self) -> dict:
        return {"bbox": [round(v, 2) for v in self.bbox], "source": self.source,
                "frame": [round(v, 2) for v in self.frame] if self.frame else None,
                "strips": [{"side": side, "bbox": [round(v, 2) for v in box]} for side, box in self.strips]}


class _Lines:
    """Axis-aligned lines of one orientation, grouped by offset (rounded to 0.5 pt)."""

    def __init__(self):
        self.by_key = {}

    def add(self, offset: float, lo: float, hi: float):
        self.by_key.setdefault(round(offset * 2), []).append((lo, hi))

    def offsets(self) -> List[float]:
        return sorted(k / 2 for k in self.by_key)

    def _runs(self, offset: float, lo: float, hi: float) -> List[Tuple[float, float]]:
        k = round(offset * 2)
        spans = sorted((max(l, lo), min(h, hi)) for kk in (k - 1, k, k + 1) for l, h in self.by_key.get(kk, ())
                       if h > lo and l < hi)
        runs: List[List[float]] = []
        for l, h in spans:
            if not runs or l > runs[-1][1] + 1.0:
                runs.append([l, h])
            else:
                runs[-1][1] = max(runs[-1][1], h)
        return [(a, b) for a, b in runs]

    def coverage(self, offset: float, lo: float, hi: float) -> float:
        """Share of [lo, hi] covered by lines at `offset`."""
        return sum(b - a for a, b in self._runs(offset, lo, hi)) / max(hi - lo, 1e-9)

    def longest(self, offset: float, lo: float, hi: float) -> float:
        """Share of [lo, hi] covered by the longest unbroken run of lines at `offset`."""
        return max((b - a for a, b in self._runs(offset, lo, hi)), default=0.0) / max(hi - lo, 1e-9)


def _axis_lines(page: PageVectors) -> Tuple[_Lines, _Lines]:
    horiz, vert = _Lines(), _Lines()
    for s in page.segments:
        (ax, ay), (bx, by) = s.a, s.b
        if abs(ay - by) <= AXIS_TOL and abs(ax - bx) > 2:
            horiz.add((ay + by) / 2, min(ax, bx), max(ax, bx))
        elif abs(ax - bx) <= AXIS_TOL and abs(ay - by) > 2:
            vert.add((ax + bx) / 2, min(ay, by), max(ay, by))
    return horiz, vert


def _frame(page: PageVectors, horiz: _Lines, vert: _Lines) -> Optional[BBox]:
    """
    The border: an unbroken line near each page edge spanning most of the page. The outermost one
    wins, then the innermost line close to it (double borders). Building walls near the edge of a
    tightly framed sheet are broken by openings, so they don't qualify.
    """
    W, H = page.width, page.height
    band = DOUBLE_BORDER * max(W, H)
    left = [o for o in vert.offsets() if o < FRAME_ZONE * W and vert.longest(o, 0, H) >= FRAME_MIN_SPAN]
    right = [o for o in vert.offsets() if o > (1 - FRAME_ZONE) * W and vert.longest(o, 0, H) >= FRAME_MIN_SPAN]
    top = [o for o in horiz.offsets() if o < FRAME_ZONE * H and horiz.longest(o, 0, W) >= FRAME_MIN_SPAN]
    bottom = [o for o in horiz.offsets() if o > (1 - FRAME_ZONE) * H and horiz.longest(o, 0, W) >= FRAME_MIN_SPAN]
    if not (left or right or top or bottom):
        return None
    x0 = max(o for o in left if o <= min(left) + band) if left else 0.0
    t = max(o for o in top if o <= min(top) + band) if top else 0.0
    x1 = min(o for o in right if o >= max(right) - band) if right else W
    b = min(o for o in bottom if o >= max(bottom) - band) if bottom else H
    return x0, t, x1, b


def _strip_dividers(horiz: _Lines, vert: _Lines, frame: BBox):
    """Lines running the full height/width of the frame, splitting off a title-block strip."""
    x0, t, x1, b = frame
    fw, fh = x1 - x0, b - t
    margin = 0.01 * max(fw, fh)
    found = {}
    for o in vert.offsets():
        if not (x0 + margin < o < x1 - margin) or vert.longest(o, t, b) < DIVIDER_COVER:
            continue
        if o > x1 - STRIP_MAX["right"] * fw:
            found["right"] = min(found.get("right", x1), o)
        elif o < x0 + STRIP_MAX["left"] * fw:
            found["left"] = max(found.get("left", x0), o)
    for o in horiz.offsets():
        if not (t + margin < o < b - margin) or horiz.longest(o, x0, x1) < DIVIDER_COVER:
            continue
        if o > b - STRIP_MAX["bottom"] * fh:
            found["bottom"] = min(found.get("bottom", b), o)
        elif o < t + STRIP_MAX["top"] * fh:
            found["top"] = max(found.get("top", t), o)
    return found


def detect_plan_region(page: PageVectors) -> PlanRegion:
    horiz, vert = _axis_lines(page)
    frame = _frame(page, horiz, vert)
    if frame is None:
        return PlanRegion((0.0, 0.0, page.width, page.height), source="page")
    x0, t, x1, b = frame
    strips = []
    for side, o in _strip_dividers(horiz, vert, frame).items():
        if side == "right":
            strips.append((side, (o, t, x1, b)))
        elif side == "left":
            strips.append((side, (x0, t, o, b)))
        elif side == "bottom":
            strips.append((side, (x0, o, x1, b)))
        else:
            strips.append((side, (x0, t, x1, o)))
    bx0, bt, bx1, bb = frame
    for side, (sx0, st, sx1, sb) in strips:
        if side == "right":
            bx1 = min(bx1, sx0)
        elif side == "left":
            bx0 = max(bx0, sx1)
        elif side == "bottom":
            bb = min(bb, st)
        else:
            bt = max(bt, sb)
    # stay a hair inside the frame so the frame lines themselves are dropped
    inset = 1.0
    return PlanRegion((bx0 + inset, bt + inset, bx1 - inset, bb - inset), source="auto", frame=frame, strips=strips)


def region_from_user(page: PageVectors, raw: Optional[dict]) -> Optional[PlanRegion]:
    """`raw` is {"x0", "top", "x1", "bottom"} in page points, as stored on Sheet.plan_region."""
    if not raw:
        return None
    try:
        x0, t, x1, b = (float(raw[k]) for k in ("x0", "top", "x1", "bottom"))
    except (KeyError, TypeError, ValueError):
        return None
    x0, x1 = sorted((max(0.0, x0), min(page.width, x1)))
    t, b = sorted((max(0.0, t), min(page.height, b)))
    if x1 - x0 < 10 or b - t < 10:
        return None
    return PlanRegion((x0, t, x1, b), source="user")


def plan_region(page: PageVectors, user_region: Optional[dict] = None) -> PlanRegion:
    return region_from_user(page, user_region) or detect_plan_region(page)
