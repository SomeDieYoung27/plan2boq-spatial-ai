"""
Scale detection for a PDF sheet.

1. Title block: "SCALE 1:100" style text gives a ratio.
2. Dimension strings: each "3000" / "10'-6\"" is measured between the ticks either side of it
   (see dimensions.py), giving one metres-per-point reading. Readings vote; the biggest cluster
   wins and is snapped to a standard ratio when it is within 1.5% of one. Where every span is read
   short (or long) by the same few points (ticks drawn inside the dimension's ends), short dimensions
   read a larger ratio than long ones; a straight-line fit of span against value finds that offset and
   the readings are corrected before voting.
3. Room labels ("BEDROOM 12'-0\" X 10'-0\"") as a weaker fallback: the label's numbers are compared
   with the clear distance between the lines either side of it.
4. Manual: the user clicks two points and types the real distance.

Title-block scales are often wrong for the printed size (drawn for A1, printed on A3), which is
why we cross-check against dimensions and always let the user override. Whatever the source,
`needs_calibration` is set when confidence is low, and `wall_thickness_check` reports the wall
thicknesses the scale implies, so a person can sanity-check it ("most walls 230 mm": fine).
"""
import math
import re
import statistics
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from core_bim.units.units import parse_dimension

from .dimensions import find_dimensions
from .loader import PageVectors, Word
from .region import PlanRegion, detect_plan_region

METRES_PER_POINT_AT_1_1 = 0.0254 / 72  # one PDF point on paper, in metres

_SCALE_WITH_KEYWORD = re.compile(r"scale\s*[:=\-]?\s*1\s*[:/]\s*(\d{1,4})", re.IGNORECASE)
_BARE_RATIO = re.compile(r"(?<![\d.])1\s*:\s*(\d{2,4})(?![\d.])")
_NTS = re.compile(r"\bN\.?\s*T\.?\s*S\.?\b|not\s+to\s+scale", re.IGNORECASE)
AGREEMENT_TOLERANCE = 0.02
SNAP_TOLERANCE = 0.015
# metric ratios plus the imperial ones (1/8" = 1'-0" is 1:96, 1/4" is 1:48, 3/16" is 1:64)
STANDARD_RATIOS = (20, 25, 30, 40, 48, 50, 60, 64, 75, 80, 96, 100, 120, 125, 150, 192, 200, 250, 300, 500)
PLAUSIBLE_RATIOS = (5, 1000)   # building drawings outside 1:5 .. 1:1000 don't exist; such readings are noise
# Drawn wall thicknesses that are plausible for the sanity check besides the project's wall types:
# feet-inch drawings show finished walls, 10" (brick 230 + plaster) and 5" (115 + plaster), and 12".
COMMON_DRAWN_MM = (127, 254, 305)
MIN_DIMENSION_VOTES = 3
MIN_ROOM_VOTES = 3
CALIBRATION_THRESHOLD = 0.6


def ratio_to_mpu(ratio: float) -> float:
    return ratio * METRES_PER_POINT_AT_1_1


def mpu_to_ratio(mpu: float) -> float:
    return mpu / METRES_PER_POINT_AT_1_1


def calibrate(p1: Tuple[float, float], p2: Tuple[float, float], distance_m: float) -> float:
    """Two clicked points (PDF points) and their real distance -> metres per point."""
    dist_pt = math.dist(p1, p2)
    if dist_pt <= 0 or distance_m <= 0:
        raise ValueError("calibration points must differ and the distance must be positive")
    return distance_m / dist_pt


def snap_ratio(ratio: float) -> Tuple[float, bool]:
    best = min(STANDARD_RATIOS, key=lambda r: abs(r - ratio) / r)
    if abs(best - ratio) / best <= SNAP_TOLERANCE:
        return float(best), True
    return round(ratio, 2), False


@dataclass
class DimensionCheck:
    text: str
    value_m: float
    length_pt: float
    implied_mpu: float
    kind: str = "dimension"          # dimension | room_label


@dataclass
class ScaleResult:
    ratio: Optional[float] = None
    metres_per_unit: Optional[float] = None
    source: str = "none"            # title_block | dimension | room_label | none
    confidence: float = 0.0
    title_block_ratios: List[float] = field(default_factory=list)
    not_to_scale: bool = False
    dimension_checks: List[DimensionCheck] = field(default_factory=list)
    dimension_mpu: Optional[float] = None
    agreement: Optional[float] = None  # share of dimensions agreeing with the chosen scale
    votes: int = 0                     # dimension readings agreeing with the chosen scale
    snapped: bool = False
    competing_ratio: Optional[float] = None   # a second group of dimensions nearly as large, at another scale
    span_offset: Optional[float] = None       # pt every dimension span was read off by, corrected for
    room_checks: List[DimensionCheck] = field(default_factory=list)
    thickness_check: Optional[dict] = None

    @property
    def needs_calibration(self) -> bool:
        return self.metres_per_unit is None or self.confidence < CALIBRATION_THRESHOLD

    def as_dict(self) -> dict:
        return {
            "ratio": self.ratio, "metres_per_unit": self.metres_per_unit, "source": self.source,
            "confidence": round(self.confidence, 3), "title_block_ratios": self.title_block_ratios,
            "not_to_scale": self.not_to_scale, "dimension_mpu": self.dimension_mpu,
            "agreement": self.agreement, "votes": self.votes, "snapped": self.snapped,
            "competing_ratio": self.competing_ratio, "span_offset": self.span_offset,
            "needs_calibration": self.needs_calibration,
            "dimension_checks": [c.__dict__ for c in self.dimension_checks[:50]],
            "room_checks": [c.__dict__ for c in self.room_checks[:20]],
            "thickness_check": self.thickness_check,
        }


def title_block_ratios(text: str) -> List[float]:
    found = [float(m) for m in _SCALE_WITH_KEYWORD.findall(text)]
    if not found:
        found = [float(m) for m in _BARE_RATIO.findall(text)]
    return found


# --------------------------------------------------------------------------- room labels

def _rows(words: Sequence[Word]) -> List[List[Word]]:
    rows: List[List[Word]] = []
    for w in sorted((w for w in words if w.upright), key=lambda w: (round(w.top), w.x0)):
        h = w.bottom - w.top
        if rows and abs(rows[-1][-1].top - w.top) <= 0.4 * h and w.x0 - rows[-1][-1].x1 < 2 * h:
            rows[-1].append(w)
        else:
            rows.append([w])
    return rows


def room_labels(words: Sequence[Word], unit: str = "auto") -> List[Tuple[float, float, Word, Word]]:
    """"12'-0\" X 10'-0\"" style labels: (first value m, second value m, first word, second word)."""
    out = []
    for row in _rows(words):
        for i in range(1, len(row) - 1):
            if row[i].text.strip().lower() in ("x", "×"):
                a, b = parse_dimension(row[i - 1].text, unit), parse_dimension(row[i + 1].text, unit)
                if a and b and 0.8 <= a <= 30 and 0.8 <= b <= 30:
                    out.append((a, b, row[i - 1], row[i + 1]))
    return out


def _room_checks(page: PageVectors, labels, region: Optional[PlanRegion]) -> List[DimensionCheck]:
    """Clear width/depth around each label: nearest long line left/right and above/below its centre."""
    vert, horiz = [], []
    for s in page.segments:
        (ax, ay), (bx, by) = s.a, s.b
        if abs(ax - bx) <= 0.3 and abs(ay - by) > 10:
            vert.append((ax, min(ay, by), max(ay, by)))
        elif abs(ay - by) <= 0.3 and abs(ax - bx) > 10:
            horiz.append((ay, min(ax, bx), max(ax, bx)))
    checks = []
    for a, b, w1, w2 in labels:
        cx, cy = (w1.x0 + w2.x1) / 2, (w1.top + w2.bottom) / 2
        if region is not None and not region.contains(cx, cy):
            continue
        left = max((x for x, lo, hi in vert if x < w1.x0 and lo <= cy <= hi), default=None)
        right = min((x for x, lo, hi in vert if x > w2.x1 and lo <= cy <= hi), default=None)
        up = max((y for y, lo, hi in horiz if y < w1.top - 0.5 and lo <= cx <= hi), default=None)
        down = min((y for y, lo, hi in horiz if y > w2.bottom + 0.5 and lo <= cx <= hi), default=None)
        # Furniture often blocks one direction, and the label doesn't say which number runs across
        # the page, so every pairing is a reading; only the true scale is consistent across rooms.
        text = f"{w1.text} X {w2.text}"
        for span in (right - left if left is not None and right is not None else None,
                     down - up if up is not None and down is not None else None):
            if span and span > 5:
                for value in {a, b}:
                    checks.append(DimensionCheck(text, value, span, value / span, kind="room_label"))
    return checks


# --------------------------------------------------------------------------- voting

def _vote(implied: Sequence[float], tol: float = AGREEMENT_TOLERANCE) -> Tuple[Optional[float], int]:
    """The reading most others agree with (within `tol`), refined to its inliers' median."""
    if not implied:
        return None, 0
    best, best_n = None, 0
    for v in implied:
        n = sum(1 for x in implied if abs(x - v) / v <= tol)
        if n > best_n:
            best, best_n = v, n
    inliers = [x for x in implied if abs(x - best) / best <= tol]
    return statistics.median(inliers), len(inliers)


MAX_SPAN_OFFSET = 12.0     # pt: a larger constant offset isn't a tick effect
MIN_FIT_READINGS = 6
SCAN_TOLERANCE = 2.0       # a scan's spans are read off pixels and OCR boxes: twice the vector tolerance
SCAN_CLUSTER_VOTES = 8     # on a scan, this many readings agreeing is the scale (to confirm) however many scatter
SCAN_SCALE_CONFIDENCE = 0.55   # below CALIBRATION_THRESHOLD: a scan's scale is always confirmed


def span_offset(checks: Sequence["DimensionCheck"], tol: float = AGREEMENT_TOLERANCE) -> Optional[float]:
    """
    The constant amount (pt) every dimension span is read off by: the intercept of a straight-line fit of
    span against value. None when there's too little to fit, the values don't vary enough, the fit is poor,
    or the offset is too small to matter or too large to be a tick effect.
    """
    if len(checks) < MIN_FIT_READINGS:
        return None
    med = statistics.median(c.implied_mpu for c in checks)
    pts = [(c.value_m, c.length_pt) for c in checks if abs(c.implied_mpu - med) / med <= 0.25]
    for _ in range(3):
        if len(pts) < MIN_FIT_READINGS:
            return None
        xs = [p[0] for p in pts]
        if max(xs) < 2 * min(xs):
            return None
        mx, my = sum(xs) / len(xs), sum(p[1] for p in pts) / len(pts)
        sxx = sum((x - mx) ** 2 for x in xs)
        slope = sum((x - mx) * (y - my) for x, y in pts) / sxx
        if slope <= 0:
            return None
        icpt = my - slope * mx
        res = sorted(pts, key=lambda p: abs(p[1] - (icpt + slope * p[0])))
        pts = res[: max(MIN_FIT_READINGS, int(0.8 * len(res)))]
    worst = max(abs(y - (icpt + slope * x)) / y for x, y in pts)
    if worst > tol or not 1.5 <= abs(icpt) <= MAX_SPAN_OFFSET:
        return None
    return icpt


def _agreement(implied: Sequence[float], mpu: float) -> float:
    if not implied:
        return 0.0
    return sum(1 for x in implied if abs(x - mpu) / mpu <= AGREEMENT_TOLERANCE) / len(implied)


def _dimension_checks(page: PageVectors, unit: str, region: Optional[PlanRegion]) -> List[DimensionCheck]:
    room_words = {id(w) for _, _, w1, w2 in room_labels(page.words, unit) for w in (w1, w2)}
    checks = []
    for hit in find_dimensions(page, unit):
        if hit.implied_mpu is None or id(hit.word) in room_words:
            continue
        cx, cy = hit.word.center
        if region is not None and not region.contains(cx, cy, pad=20):
            continue
        if not PLAUSIBLE_RATIOS[0] <= mpu_to_ratio(hit.implied_mpu) <= PLAUSIBLE_RATIOS[1]:
            continue   # a phone number or table figure paired with some line
        checks.append(DimensionCheck(hit.text, hit.value_m, hit.span_pt, hit.implied_mpu))
    return checks


def detect_scale(page: PageVectors, unit: str = "auto", region: Optional[PlanRegion] = None,
                 settings=None) -> ScaleResult:
    result = ScaleResult()
    region = region or detect_plan_region(page)
    text = page.text
    result.title_block_ratios = title_block_ratios(text)
    result.not_to_scale = bool(_NTS.search(text))
    result.dimension_checks = _dimension_checks(page, unit, region)
    implied = [c.implied_mpu for c in result.dimension_checks]
    tol = AGREEMENT_TOLERANCE * (SCAN_TOLERANCE if page.source == "scan" else 1.0)
    mpu, votes = _vote(implied, tol)
    offset = span_offset(result.dimension_checks, tol)
    if offset is not None:
        corrected = [c.value_m / (c.length_pt - offset) for c in result.dimension_checks if c.length_pt - offset > 1]
        c_mpu, c_votes = _vote(corrected, tol)
        if c_votes >= votes + 2 and c_votes >= 1.25 * votes:   # only when it clearly explains more readings
            implied, mpu, votes = corrected, c_mpu, c_votes
            result.span_offset = round(offset, 2)
    loose = False

    def enough(n):
        return n >= MIN_DIMENSION_VOTES and n / len(implied) >= 0.35

    if implied and not enough(votes):
        # Some drawings' dimension text doesn't match the linework to 2% (typed-over dimensions,
        # rounding). Accept a looser cluster, flagged for calibration.
        loose_mpu, loose_votes = _vote(implied, 2 * tol)
        if enough(loose_votes):
            mpu, votes, loose = loose_mpu, loose_votes, True
        elif page.source == "scan" and votes >= SCAN_CLUSTER_VOTES:
            # a low-resolution scan pairs many numbers with the wrong span (ticks of two or three pixels); those
            # scatter, while the right ones agree: a tight cluster this big is the scale, flagged for calibration
            loose = True
    result.dimension_mpu = mpu
    dims_ok = mpu is not None and (enough(votes) or loose)
    if dims_ok:
        # Dimensions that disagree with the winner: if they agree among themselves nearly as well, the
        # drawing is inconsistent (e.g. some dimensions to wall faces, some to centre lines) and the
        # scale is a coin toss, whatever its vote count.
        rival_tol = (2 if loose else 1) * tol
        others = [x for x in implied if abs(x - mpu) / mpu > rival_tol]
        rival, rival_votes = _vote(others, tol)
        if rival is not None and rival_votes >= max(2, 0.5 * votes):
            result.competing_ratio = round(mpu_to_ratio(rival), 2)

    def use(mpu_value: float, source: str):
        # room labels are too rough (often +/-5-10%) to justify snapping to a standard ratio
        if source == "room_label":
            ratio, snapped = round(mpu_to_ratio(mpu_value), 2), False
        else:
            ratio, snapped = snap_ratio(mpu_to_ratio(mpu_value))
        result.ratio, result.snapped, result.source = ratio, snapped, source
        result.metres_per_unit = ratio_to_mpu(ratio) if snapped else mpu_value
        result.votes = votes if source == "dimension" else result.votes

    if result.title_block_ratios:
        ratio = statistics.mode(result.title_block_ratios)
        tb_mpu = ratio_to_mpu(ratio)
        result.agreement = _agreement(implied, tb_mpu) if implied else None
        if dims_ok and abs(mpu - tb_mpu) / tb_mpu > tol:
            # Title block disagrees with the dimensions (e.g. printed at a different size): trust dimensions.
            use(mpu, "dimension")
            result.agreement = _agreement(implied, mpu)
            result.confidence = min(0.7, 0.3 + 0.4 * result.agreement)
        else:
            result.ratio, result.metres_per_unit, result.source = ratio, tb_mpu, "title_block"
            result.votes = sum(1 for x in implied if abs(x - tb_mpu) / tb_mpu <= tol)
            if result.votes >= MIN_DIMENSION_VOTES or (implied and result.agreement >= 0.5):
                result.confidence = 0.95
            else:
                result.confidence = 0.6
    elif dims_ok:
        use(mpu, "dimension")
        result.agreement = _agreement(implied, mpu)
        result.confidence = min(0.9, 0.35 + 0.35 * result.agreement + 0.04 * min(votes, 6)
                                + (0.05 if result.snapped else 0.0))
        if loose:
            result.agreement = votes / len(implied)
            result.confidence = min(0.55, result.confidence)
    else:
        result.room_checks = _room_checks(page, room_labels(page.words, unit), region)
        room_mpu, room_votes = _vote([c.implied_mpu for c in result.room_checks])
        agreeing = {c.text for c in result.room_checks if room_mpu and abs(c.implied_mpu - room_mpu) / room_mpu
                    <= AGREEMENT_TOLERANCE}
        if room_mpu is not None and room_votes >= MIN_ROOM_VOTES and len(agreeing) >= 2 and (
                PLAUSIBLE_RATIOS[0] <= mpu_to_ratio(room_mpu) <= PLAUSIBLE_RATIOS[1]):
            use(room_mpu, "room_label")
            result.votes = room_votes
            result.agreement = round(len(agreeing) / len({c.text for c in result.room_checks}), 3)
            result.confidence = min(0.5, 0.2 + 0.3 * result.agreement + (0.05 if result.snapped else 0.0))
        elif implied:
            result.agreement = _agreement(implied, mpu)
    if result.competing_ratio and result.source == "dimension":
        result.confidence = min(result.confidence, 0.5)
    if result.not_to_scale:
        result.confidence = min(result.confidence, 0.3)
    if page.source == "scan":
        # a scale read off a scan is always confirmed by the user (calibrate, or type the ratio): its spans are pixels
        result.confidence = min(result.confidence, SCAN_SCALE_CONFIDENCE)
    if result.metres_per_unit:
        result.thickness_check = wall_thickness_check(page, result.metres_per_unit, settings, region)
        check = result.thickness_check
        if result.source != "title_block" and check and check["dominant_matches"] is False:
            result.confidence = min(result.confidence, 0.5)
        if result.source in ("dimension", "room_label") and result.confidence <= 0.5 and check                 and check["dominant_matches"] is False:
            # the walls fit no wall type at this scale: a nearby standard ratio where they do is the drawing's own
            # sizes speaking (Darbhanga's kitchen detail: its few 350 / 450 dimensions say 1:22.9, its 125 and 250
            # walls say 1:20)
            walls = ratio_from_walls(page, result.ratio, settings, region)
            if walls:
                result.ratio, result.metres_per_unit = walls[0], ratio_to_mpu(walls[0])
                result.source, result.snapped, result.confidence = "wall_thickness", True, 0.5
                result.thickness_check = walls[1]
    return result


WALL_RATIO_REACH = 0.25   # standard ratios this far (relative) from the read one are tried against the walls


def ratio_from_walls(page: PageVectors, ratio: float, settings=None,
                     region: Optional[PlanRegion] = None) -> Optional[Tuple[float, dict]]:
    """
    The standard ratio nearest `ratio` (within WALL_RATIO_REACH) at which the two commonest drawn wall thicknesses are
    both the project's wall types (within 10 mm), with its thickness check; None when there is none.
    """
    from core_bim.legacy.project_settings import ProjectSettings

    settings = settings or ProjectSettings()
    best = None
    for r in STANDARD_RATIOS:
        if abs(r - ratio) / ratio > WALL_RATIO_REACH:
            continue
        check = wall_thickness_check(page, ratio_to_mpu(r), settings, region)
        if not check or len(check["top"]) < 2:
            continue
        types = [settings.wall_type_for(row["thickness_mm"] / 1000) for row in check["top"][:2]]
        if all(t is not None and abs(row["thickness_mm"] / 1000 - t.thickness) <= 0.01
               for t, row in zip(types, check["top"][:2])):
            if best is None or abs(r - ratio) < abs(best[0] - ratio):
                best = (float(r), check)
    return best


# --------------------------------------------------------------------------- sanity check

def wall_thickness_check(page: PageVectors, mpu: float, settings=None,
                         region: Optional[PlanRegion] = None) -> Optional[dict]:
    """
    The thicknesses that pairs of parallel lines would have at this scale, weighted by length.
    On a real plan at the right scale the top one is a standard wall (230 / 115 mm ...).
    Only horizontal/vertical lines are used, so diagonal hatching doesn't count.
    """
    from core_bim.legacy.project_settings import ProjectSettings

    settings = settings or ProjectSettings()
    tmin, tmax = settings.min_wall_thickness / mpu, settings.max_wall_thickness / mpu
    min_overlap = 0.3 / mpu
    groups: Dict[str, List[Tuple[float, float, float]]] = {"h": [], "v": []}
    for s in page.segments:
        (ax, ay), (bx, by) = s.a, s.b
        if region is not None and not (region.contains(ax, ay) and region.contains(bx, by)):
            continue
        if abs(ay - by) <= 0.3 and abs(ax - bx) >= min_overlap:
            groups["h"].append(((ay + by) / 2, min(ax, bx), max(ax, bx)))
        elif abs(ax - bx) <= 0.3 and abs(ay - by) >= min_overlap:
            groups["v"].append(((ax + bx) / 2, min(ay, by), max(ay, by)))
    bins: Dict[int, float] = {}
    for lines in groups.values():
        lines.sort()
        for i, (oi, li, hi_) in enumerate(lines):
            for j in range(i + 1, len(lines)):
                oj, lj, hj = lines[j]
                gap = oj - oi
                if gap > tmax:
                    break
                if gap < tmin:
                    continue
                overlap = min(hi_, hj) - max(li, lj)
                if overlap >= min_overlap:
                    mm = int(round(gap * mpu * 1000 / 5.0) * 5)
                    bins[mm] = bins.get(mm, 0.0) + overlap * mpu
    if not bins:
        return None
    total = sum(bins.values())
    top = sorted(bins.items(), key=lambda kv: -kv[1])[:3]
    rows = []
    for mm, length in top:
        wall_type = settings.wall_type_for(mm / 1000)
        label = wall_type.label if wall_type else None
        if wall_type and abs(mm / 1000 - wall_type.thickness) > settings.wall_thickness_tolerance:
            label = f"{label or wall_type.material}, drawn with plaster"
        if label is None and any(abs(mm - c) <= settings.wall_thickness_tolerance * 1000 for c in COMMON_DRAWN_MM):
            label = f"{round(mm / 25.4)}\" finished wall"
        rows.append({"thickness_mm": mm, "share": round(length / total, 3), "wall_type": label})
    return {"top": rows, "dominant_matches": rows[0]["wall_type"] is not None}
