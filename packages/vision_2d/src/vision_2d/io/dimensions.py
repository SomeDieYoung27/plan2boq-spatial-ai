"""
Find dimension annotations on a plan: the text ("3000", "10'-6\""), the dimension line it labels,
and the stops (ticks / extension lines / chain breaks) either side of the text.

The distance between the two stops is what the text measures, so text value / stop distance gives
metres per point. This works for chained dimensions (one long line with many ticks) and for text in
any orientation: horizontal text on a horizontal line, vertical text on a vertical line, or horizontal
text written beside a vertical line (common on rotated sheets).

The same hits tell the wall detector which lines are dimension lines, extension lines and ticks,
so they aren't mistaken for wall faces.
"""
import bisect
import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from core_bim.units.units import parse_dimension

from .loader import PageVectors, Word

AXIS_TOL = 0.3          # pt, how far from exactly horizontal/vertical a line may be
MIN_VALUE_M = 0.1
DIM_OVERSHOOT = 6.0     # pt, a dimension line may run on this far past its end ticks
TWIN_GAP_PT = (3.0, 30.0)   # pt, a wall's thickness at 1:50-1:100: a frame line's twin is this far away ...
TWIN_END_TOL = 0.3          # pt, ... starting and ending where it does
TWIN_MIN_PT = 10.0          # pt, shorter pieces aren't checked (ticks, stubs)
HEAVY_PEN = 2.0         # line width at least this, and over twice the dimension line's: a wall/column edge


@dataclass
class DimensionHit:
    text: str
    value_m: float
    orientation: str                 # "h" or "v": direction of the dimension line
    line: int                        # index in page.segments
    offset: float                    # y of a horizontal line / x of a vertical one
    start: Optional[float] = None    # stop positions along the line (pt)
    end: Optional[float] = None
    segments: Set[int] = field(default_factory=set)   # dimension line chain and ticks (safe to drop)
    quality: int = 0                 # 3: between ticks, 2: ticks/extension lines, 1: line ends, 0: no stops
    word: Optional[Word] = None

    @property
    def span_pt(self) -> Optional[float]:
        return None if self.start is None or self.end is None else self.end - self.start

    @property
    def implied_mpu(self) -> Optional[float]:
        span = self.span_pt
        return self.value_m / span if span and span > 0 else None


class _AxisLines:
    """Axis-aligned segments of one orientation, sorted by offset for fast window queries."""

    def __init__(self, page: PageVectors, orientation: str):
        self.items = []  # (offset, lo, hi, index)
        for i, s in enumerate(page.segments):
            (x0, y0), (x1, y1) = s.a, s.b
            if orientation == "h" and abs(y0 - y1) <= AXIS_TOL and abs(x1 - x0) > 1.0:
                self.items.append(((y0 + y1) / 2, min(x0, x1), max(x0, x1), i))
            elif orientation == "v" and abs(x0 - x1) <= AXIS_TOL and abs(y1 - y0) > 1.0:
                self.items.append(((x0 + x1) / 2, min(y0, y1), max(y0, y1), i))
        self.items.sort()
        self.offsets = [it[0] for it in self.items]

    def window(self, lo: float, hi: float):
        a = bisect.bisect_left(self.offsets, lo)
        b = bisect.bisect_right(self.offsets, hi)
        return self.items[a:b]


def _value(word: Word, unit: str) -> Optional[float]:
    value = parse_dimension(word.text, unit)
    if value is None and not word.upright:
        value = parse_dimension(word.text[::-1], unit)  # vertical text read the wrong way round
    return value if value is not None and value >= MIN_VALUE_M else None


class DimensionFinder:
    def __init__(self, page: PageVectors, unit: str = "auto"):
        self.page = page
        self.unit = unit
        self.lines = {"h": _AxisLines(page, "h"), "v": _AxisLines(page, "v")}
        self.ticks = self._ticks()

    def _ticks(self) -> List[Tuple[float, float, float, Optional[int]]]:
        """Short oblique strokes and small filled marks: (x, y, size, segment index or None)."""
        ticks = []
        for i, s in enumerate(self.page.segments):
            dx, dy = s.b[0] - s.a[0], s.b[1] - s.a[1]
            length = math.hypot(dx, dy)
            if 2.0 <= length < 12 and abs(dx) > AXIS_TOL and abs(dy) > AXIS_TOL:
                ticks.append(((s.a[0] + s.b[0]) / 2, (s.a[1] + s.b[1]) / 2, length, i))
        if self.page.source == "scan":
            # a scan's small blobs are line crossings and arrowheads traced by their fat middle: its arrows give
            # their tips instead (scan.py)
            return ticks
        for poly in self.page.polygons:
            x0, y0, x1, y1 = poly.bbox
            if max(x1 - x0, y1 - y0) < 8:
                ticks.append(((x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, y1 - y0), None))
        for box in self.page.boxes:
            if box.filled and max(box.x1 - box.x0, box.bottom - box.top) < 8:
                ticks.append(((box.x0 + box.x1) / 2, (box.top + box.bottom) / 2,
                              max(box.x1 - box.x0, box.bottom - box.top), None))
        return ticks

    def find(self) -> List[DimensionHit]:
        hits = []
        for word in self.page.words:
            if word.ocr and self.page.source != "scan":
                continue   # OCR boxes are too rough to measure a scale from (on a scan they are all there is)
            value = _value(word, self.unit)
            if value is None:
                continue
            hit = self._match(word, value)
            if hit:
                hit.word = word
                hits.append(hit)
        return hits

    # ------------------------------------------------------------------ matching

    def _match(self, word: Word, value: float) -> Optional[DimensionHit]:
        cx, cy = word.center
        w, h = word.x1 - word.x0, word.bottom - word.top
        text_h = h if word.upright else w        # height of the glyphs
        text_len = w if word.upright else h      # length of the text along its baseline
        options = []
        # 1. line parallel to the text, just above/below (or left/right of) it, not through it
        par = "h" if word.upright else "v"
        c_along, c_across = (cx, cy) if par == "h" else (cy, cx)
        body = 0.35 * text_h
        reach = text_len / 2 + text_h
        for off, lo, hi, idx in self.lines[par].window(c_across - 2.5 * text_h, c_across + 2.5 * text_h):
            under = lo - 1 <= c_along <= hi + 1
            if under and abs(off - c_across) <= body:
                continue      # runs straight through the text: not its dimension line
            if under or min(abs(c_along - lo), abs(c_along - hi)) <= reach:   # or broken around the text
                options.append((abs(off - c_across), par, idx, off, lo, hi,
                                (c_along - text_len / 2, c_along + text_len / 2)))
        # 2. upright text written beside a vertical dimension line (rotated sheets)
        if word.upright:
            half_h = (word.bottom - word.top) / 2
            for off, lo, hi, idx in self.lines["v"].window(word.x0 - 2.0 * text_h, word.x1 + 2.0 * text_h):
                under = lo - 1 <= cy <= hi + 1
                across = word.x0 - 0.5 < off < word.x1 + 0.5
                if under and across:
                    continue      # runs straight through the text
                if under or (across and min(abs(cy - lo), abs(cy - hi)) <= half_h + text_h):
                    gap = 0.0 if across else min(abs(off - word.x0), abs(off - word.x1))
                    options.append((gap + text_h, "v", idx, off, lo, hi, (word.top, word.bottom)))
        options.sort(key=lambda o: o[0])
        best = None
        for rank, (_, orient, idx, off, lo, hi, text_span) in enumerate(options[:4]):
            hit = self._stops(word.text, value, orient, idx, off, lo, hi, text_span, text_h)
            if best is None or hit.quality > best.quality:
                best = hit
        return best

    def _stops(self, text, value, orient, idx, off, lo, hi, text_span, text_h) -> DimensionHit:
        hit = DimensionHit(text, value, orient, idx, off)
        tol = max(1.5, 0.6 * text_h)
        lines = self.lines[orient]
        join = (text_span[1] - text_span[0]) + 2 * text_h   # the line may be broken around the text
        lo, hi = min(lo, text_span[0]), max(hi, text_span[1])

        # the dimension line chain: collinear pieces touching each other
        chain = sorted((l, h_, i) for o, l, h_, i in lines.window(off - 0.5, off + 0.5))
        c_lo, c_hi = lo, hi
        members = {idx}
        changed = True
        while changed:
            changed = False
            for l, h_, i in chain:
                if i not in members and l <= c_hi + join and h_ >= c_lo - join:
                    members.add(i)
                    c_lo, c_hi = min(c_lo, l), max(c_hi, h_)
                    changed = True
        # Stops, best first: tick marks, then extension lines (perpendicular lines that end at the
        # dimension line), then the ends of the dimension line pieces (which often stop a little
        # short of the tick). Lines that merely cross the dimension line are not stops.
        ticks, extensions, ends = [], [], []
        for l, h_, i in chain:
            if i in members:
                ends += [l, h_]
        other = self.lines["v" if orient == "h" else "h"]
        for o, l, h_, i in other.window(c_lo - tol, c_hi + tol):
            if l - tol <= off <= h_ + tol and min(abs(l - off), abs(h_ - off)) <= tol:
                extensions.append(o)
        tick_segments = set()
        # a scan's ticks are traced on the line itself (arrow tips, slashes through it); its OCR'd text boxes are loose,
        # so the text height would let stray strokes a few points off the line in
        tick_tol = 2.0 if self.page.source == "scan" else tol
        # an arrow tip ends only a line running its way (a tip touching a crossing wall face isn't that face's tick)
        tips = [(x, y, 2.0, None) for x, y, way in self.page.tips if way == orient]
        for x, y, size, i in self.ticks + tips:
            along, across = (x, y) if orient == "h" else (y, x)
            if abs(across - off) <= tick_tol + size / 2 and c_lo - tol <= along <= c_hi + tol:
                ticks.append(along)
                if i is not None:
                    tick_segments.add(i)

        t0, t1 = text_span
        for quality, stops in ((3, ticks), (2, ticks + extensions), (1, ticks + extensions + ends)):
            before = [s for s in stops if s <= t0 + 0.5]
            after = [s for s in stops if s >= t1 - 0.5]
            if before and after and min(after) - max(before) >= 1.0:
                hit.start, hit.end, hit.quality = max(before), min(after), quality
                break
        if hit.quality == 3:
            # Only a line with ticks at both ends is surely a dimension line. Extension lines are kept:
            # on many drawings the wall faces themselves serve as extension lines. Pieces running on past
            # the outermost ticks are kept too: a dimension written along a wall face (Darbhanga's 850 on
            # the bedroom wall) shares its line, and dropping the whole chain took the wall's face with it.
            # Lines drawn with a much heavier pen than the dimension line itself are wall or column edges
            # it runs along (Darbhanga's 3825 on column C10's edge), not part of it.
            # A piece with a twin (a parallel line a wall's thickness away, starting and ending where it does)
            # is a window frame or wall face lying on the dimension line, not part of it (Darbhanga's W3 inner
            # frame on Toilet 1's "1200").
            slack = max(tol, DIM_OVERSHOOT)
            first, last = min(ticks), max(ticks)
            pen = self.page.segments[idx].width
            hit.segments |= {i for l, h_, i in chain
                             if i in members and l >= first - slack and h_ <= last + slack
                             and not _heavier(self.page.segments[i].width, pen)
                             and not self._twinned(orient, off, l, h_, members)
                             and not self._scan_face(orient, off, l, h_, members, hit)} | tick_segments
        return hit

    def _scan_face(self, orient: str, off: float, lo: float, hi: float, members: Set[int], hit) -> bool:
        """
        On a scan every pen traces alike and arrows of other dimensions end on wall faces, so a dimension written along
        a wall face can't be told by pen or ticks: a piece much longer than the dimension with a parallel line a wall's
        thickness away along most of it is the face (Darbhanga's 1100 on the west wall).
        """
        if self.page.source != "scan" or hit.span_pt is None or hi - lo < 1.5 * hit.span_pt:
            return False
        for o, l, h_, i in self.lines[orient].window(off - TWIN_GAP_PT[1], off + TWIN_GAP_PT[1]):
            if i not in members and TWIN_GAP_PT[0] <= abs(o - off) and min(h_, hi) - max(l, lo) >= 0.8 * (hi - lo):
                return True
        return False

    def _twinned(self, orient: str, off: float, lo: float, hi: float, members: Set[int]) -> bool:
        if hi - lo < TWIN_MIN_PT:
            return False
        return any(i not in members and TWIN_GAP_PT[0] <= abs(o - off) <= TWIN_GAP_PT[1]
                   and abs(l - lo) <= TWIN_END_TOL and abs(h_ - hi) <= TWIN_END_TOL
                   for o, l, h_, i in self.lines[orient].window(off - TWIN_GAP_PT[1], off + TWIN_GAP_PT[1]))


def _heavier(width: float, pen: float) -> bool:
    return width >= HEAVY_PEN and width > 2 * max(pen, 0.5)


def find_dimensions(page: PageVectors, unit: str = "auto") -> List[DimensionHit]:
    return DimensionFinder(page, unit).find()


def dimension_segments(hits: List[DimensionHit]) -> Set[int]:
    out: Set[int] = set()
    for h in hits:
        out |= h.segments
    return out


def summarize(hits: List[DimensionHit]) -> Dict[str, int]:
    return {"dimension_texts": len(hits), "with_stops": sum(1 for h in hits if h.span_pt)}
