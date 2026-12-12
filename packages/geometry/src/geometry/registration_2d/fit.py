"""
Services layouts placed by the walls drawn behind them (block B, item B6, DESIGN.md §17.11).

An electrical or plumbing layout shares nothing with the other drawings that `frames.py` can vote on (no columns,
walls or slabs, only fittings and conduit), so it used to be placed approximately. But it is drawn over a copy of the
plan of its floor. Those background walls are read off the sheet (`extractors/pdf_vector/background.py`, kept in
`sheet.analysis["background"]`) and lined up with the walls of a plan of the same floor:

1. **Which way round.** The walls' main direction on each drawing (mod 90 degrees) gives the rotation up to a
   quarter turn; each quarter turn is tried as drawn and mirrored, at the sheet's scale (and at the scale the two
   outlines' sizes suggest, when that differs: a scale read wrong).
2. **Where.** Square to the main direction, walls running across vote for the shift up and down and walls running
   along for the shift sideways (each pair of walls, weighted by the shorter); the best few shifts each way are
   tried together.
3. **Exact.** Each try is scored by how much of either drawing's wall length lies on the other's walls, then refined
   by least squares on the distances from the layout's walls to the plan's (shift, a small turn and the scale).
4. **How good.** The fit is good when at least half the layout's walls and 40% of the plan's lie on each other within
   5 cm, there are walls both ways, and no other way round or place fits almost as well (a symmetric plan).

Nothing is stored except the walls read off the sheet; the fit is worked out when the model is built.
"""
import hashlib
import json
import math
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

Point = Tuple[float, float]
Wall = Sequence[float]          # ax, ay, bx, by, thickness (m)

STEP = 0.1                      # m between samples along a wall
COARSE_REACH = 0.15             # m, a sample this close to a parallel wall's axis lies on it (first tries)
FINE_REACH = 0.06               # m, ... once lined up
PARALLEL_COS = math.cos(math.radians(4))
AXIS_DEG = 5.0                  # a wall this close to the main direction (or square to it) votes
VOTE_BIN = 0.05                 # m
PEAKS = 5                       # shifts tried each way
SUPPRESS = 0.3                  # m between two shifts tried
SAME_PLACE = 0.5                # m: two fits farther apart than this (or another way round) are different fits
TIE = 0.97                      # fits this close to the best count as a tie: the one drawn the plan's way round wins
AMBIGUOUS = 0.9                 # a different fit scoring this share of the best makes the best doubtful
GOOD_RESIDUAL = 0.05            # m
GOOD_SHARE = 0.5                # of the layout's background wall length on the plan's walls
GOOD_PLAN_SHARE = 0.4           # of the plan's wall length on the layout's
MIN_MATCHED_M = 4.0
MIN_DIRECTION_M = 1.5           # matched wall length each way, or a shift along one way is a guess
STANDARD_SCALES = (10, 20, 25, 50, 75, 100, 125, 150, 200, 250, 500)
MISSING_MIN_M = 1.0             # walls shorter than this aren't listed as missing
MISSING_SHARE = 0.2             # a wall with less than this share on the other drawing is missing from it
INSIDE_MARGIN = 0.03            # m inside a wall's faces before a fitting is "inside the wall"


@dataclass
class Transform:
    """x' = a x + b y + tx, y' = c x + d y + ty."""
    m: Tuple[float, float, float, float] = (1.0, 0.0, 0.0, 1.0)
    t: Tuple[float, float] = (0.0, 0.0)

    def apply(self, p) -> Point:
        a, b, c, d = self.m
        return (a * p[0] + b * p[1] + self.t[0], c * p[0] + d * p[1] + self.t[1])

    def array(self, pts: np.ndarray) -> np.ndarray:
        a, b, c, d = self.m
        return pts @ np.array([[a, c], [b, d]]) + np.array(self.t)

    def then(self, other: "Transform") -> "Transform":
        """This transform followed by `other`."""
        a, b, c, d = self.m
        e, f, g, h = other.m
        return Transform((e * a + f * c, e * b + f * d, g * a + h * c, g * b + h * d), other.apply(self.t))

    @property
    def mirrored(self) -> bool:
        a, b, c, d = self.m
        return a * d - b * c < 0

    @property
    def scale(self) -> float:
        a, b, c, d = self.m
        return math.sqrt(abs(a * d - b * c))

    @property
    def rotation(self) -> float:
        """Degrees, after mirroring x when the transform mirrors (-180, 180]."""
        a, b, c, d = self.m
        if self.mirrored:
            a, c = -a, -c
        return math.degrees(math.atan2(c, a))


def rotation(deg: float, scale: float = 1.0, mirror: bool = False) -> Transform:
    r = math.radians(deg)
    cs, sn = math.cos(r) * scale, math.sin(r) * scale
    m = (cs, -sn, sn, cs)
    if mirror:   # mirror x first
        m = (-m[0], m[1], -m[2], m[3])
    return Transform(m)


@dataclass
class WallFit:
    transform: Transform
    score: float = 0.0
    matched_m: float = 0.0
    share: float = 0.0                  # of the layout's background walls on the plan
    plan_share: float = 0.0             # of the plan's walls on the layout
    residual: Optional[float] = None
    across_m: float = 0.0               # matched length each way
    along_m: float = 0.0
    walls_matched: int = 0
    walls_of: int = 0
    runner_up: float = 0.0              # the best different fit's score, as a share of this one's
    tie_broken: bool = False            # another way round fitted as well: the plan's way round was taken
    ok: bool = False
    reason: str = ""

    def as_dict(self) -> dict:
        t = self.transform
        return {"rotation": round(t.rotation, 2), "mirrored": t.mirrored, "scale": round(t.scale, 4),
                "matched_m": round(self.matched_m, 2), "share": round(self.share, 3),
                "plan_share": round(self.plan_share, 3),
                "residual": None if self.residual is None else round(self.residual, 4),
                "walls_matched": self.walls_matched, "walls_of": self.walls_of, "runner_up": round(self.runner_up, 3),
                "ok": self.ok, "reason": self.reason}


# ---------------------------------------------------------------------- geometry


class Lines:
    """Walls as arrays, with samples along them."""

    def __init__(self, walls: Sequence[Wall]):
        w = np.array([list(x[:5]) for x in walls], dtype=float).reshape(-1, 5)
        self.a, self.b, self.t = w[:, 0:2], w[:, 2:4], w[:, 4]
        v = self.b - self.a
        self.length = np.hypot(v[:, 0], v[:, 1])
        keep = self.length > 1e-6
        self.a, self.b, self.t, self.length, v = self.a[keep], self.b[keep], self.t[keep], self.length[keep], v[keep]
        self.d = v / self.length[:, None] if len(v) else v
        self.n = np.stack([-self.d[:, 1], self.d[:, 0]], axis=1) if len(v) else v
        pts, dirs, wts, idx = [], [], [], []
        for i in range(len(self.a)):
            k = max(1, int(math.ceil(self.length[i] / STEP)))
            s = (np.arange(k) + 0.5) / k
            pts.append(self.a[i] + s[:, None] * (self.b[i] - self.a[i]))
            dirs.append(np.repeat(self.d[i][None, :], k, axis=0))
            wts.append(np.full(k, self.length[i] / k))
            idx.append(np.full(k, i))
        self.p = np.concatenate(pts) if pts else np.zeros((0, 2))
        self.u = np.concatenate(dirs) if dirs else np.zeros((0, 2))
        self.w = np.concatenate(wts) if wts else np.zeros(0)
        self.i = np.concatenate(idx) if idx else np.zeros(0, dtype=int)

    def __len__(self):
        return len(self.a)

    @property
    def total(self) -> float:
        return float(self.length.sum())

    def moved(self, tf: Transform) -> "Lines":
        out = Lines.__new__(Lines)
        out.a, out.b, out.t = tf.array(self.a), tf.array(self.b), self.t * tf.scale
        v = out.b - out.a
        out.length = np.hypot(v[:, 0], v[:, 1])
        out.d = v / np.maximum(out.length, 1e-9)[:, None]
        out.n = np.stack([-out.d[:, 1], out.d[:, 0]], axis=1)
        m = np.array(tf.m).reshape(2, 2)
        out.p = tf.array(self.p)
        u = self.u @ m.T
        out.u = u / np.maximum(np.hypot(u[:, 0], u[:, 1]), 1e-9)[:, None]
        out.w, out.i = self.w * tf.scale, self.i
        return out


def match(p: np.ndarray, u: np.ndarray, to: Lines, reach: float) -> Tuple[np.ndarray, np.ndarray]:
    """For each sample, the parallel wall of `to` whose axis it lies on (-1: none) and the signed distance across."""
    if not len(p) or not len(to):
        return np.full(len(p), -1), np.zeros(len(p))
    rel = p[:, None, :] - to.a[None, :, :]
    along = np.einsum("nmk,mk->nm", rel, to.d)
    across = np.einsum("nmk,mk->nm", rel, to.n)
    parallel = np.abs(u @ to.d.T) >= PARALLEL_COS
    ok = parallel & (along >= -reach) & (along <= to.length[None, :] + reach) & (np.abs(across) <= reach)
    cost = np.where(ok, np.abs(across), np.inf)
    j = np.argmin(cost, axis=1)
    hit = np.isfinite(cost[np.arange(len(p)), j])
    j = np.where(hit, j, -1)
    return j, across[np.arange(len(p)), np.maximum(j, 0)]


def main_direction(lines: Lines) -> float:
    """The walls' main direction mod 90 degrees (a length-weighted mean of four times the angle)."""
    if not len(lines):
        return 0.0
    ang = np.arctan2(lines.d[:, 1], lines.d[:, 0])
    z = (lines.length * np.exp(4j * ang)).sum()
    return math.degrees(np.angle(z) / 4) if abs(z) > 1e-9 else 0.0


def _peaks(values: np.ndarray, weights: np.ndarray) -> List[float]:
    """The best few shifts from votes (each a difference of two walls' positions)."""
    if not len(values):
        return []
    lo = values.min()
    bins = np.floor((values - lo) / VOTE_BIN).astype(int)
    hist = np.bincount(bins, weights=weights)
    smooth = np.convolve(hist, [1.0, 2.0, 1.0], mode="same")
    out = []
    order = np.argsort(-smooth)
    gap = int(round(SUPPRESS / VOTE_BIN))
    taken = []
    for b in order:
        if smooth[b] <= 0 or len(out) >= PEAKS:
            break
        if any(abs(b - t) <= gap for t in taken):
            continue
        taken.append(b)
        near = np.abs(bins - b) <= 1
        out.append(float((values[near] * weights[near]).sum() / weights[near].sum()))
    return out


def _shifts(src: Lines, dst: Lines, theta: float) -> List[Tuple[float, float]]:
    """Shifts (in the plan's coordinates) that line up the walls across and along the main direction."""
    r = rotation(-theta)
    s, d = src.moved(r), dst.moved(r)

    def axis(lines, vertical):
        ang = np.degrees(np.arctan2(lines.d[:, 1], lines.d[:, 0])) % 180
        off = np.abs(ang - 90) if vertical else np.minimum(ang, 180 - ang)
        pick = off <= AXIS_DEG
        mid = (lines.a[pick] + lines.b[pick]) / 2
        return (mid[:, 0] if vertical else mid[:, 1]), lines.length[pick]

    out = []
    per_axis = []
    for vertical in (True, False):
        sv, sl = axis(s, vertical)
        dv, dl = axis(d, vertical)
        if not len(sv) or not len(dv):
            return []
        diff = (dv[None, :] - sv[:, None]).ravel()
        w = np.minimum(sl[:, None], dl[None, :]).ravel()
        per_axis.append(_peaks(diff, w))
    back = rotation(theta)
    for dx in per_axis[0]:
        for dy in per_axis[1]:
            out.append(back.apply((dx, dy)))
    return out


def _measure(src: Lines, dst: Lines, tf: Transform, reach: float):
    moved = src.moved(tf)
    j, across = match(moved.p, moved.u, dst, reach)
    hit = j >= 0
    back, _ = match(dst.p, dst.u, moved, reach)
    return moved, j, across, hit, back >= 0


def _refine(src: Lines, dst: Lines, tf: Transform, scale_free: bool) -> Transform:
    """Least squares on the distances across from the layout's wall samples to the plan walls they lie on."""
    for reach in (COARSE_REACH, 0.1, FINE_REACH, FINE_REACH):
        moved = src.moved(tf)
        j, across = match(moved.p, moved.u, dst, reach)
        hit = j >= 0
        if hit.sum() < 6:
            return tf
        p, n, r, w = moved.p[hit], dst.n[j[hit]], across[hit], np.sqrt(moved.w[hit])
        g = (p * moved.w[hit][:, None]).sum(0) / moved.w[hit].sum()
        q = p - g
        cols = [n[:, 0], n[:, 1], n[:, 0] * -q[:, 1] + n[:, 1] * q[:, 0]]
        if scale_free:
            cols.append((n * q).sum(1))
        A = np.stack(cols, axis=1) * w[:, None]
        x, *_ = np.linalg.lstsq(A, -r * w, rcond=None)
        om = float(x[2])
        sc = 1.0 + (float(x[3]) if scale_free else 0.0)
        step = rotation(math.degrees(om), sc)
        # q -> step(q - g) + g + t
        shift = (g[0] + x[0] - step.apply(g)[0], g[1] + x[1] - step.apply(g)[1])
        tf = tf.then(Transform(step.m, shift))
    return tf


def _score(src: Lines, dst: Lines, tf: Transform, reach: float) -> float:
    moved, j, _, hit, back = _measure(src, dst, tf, reach)
    return float(moved.w[hit].sum() + dst.w[back].sum())


def _scales(src: Lines, dst: Lines, theta_s: float, theta_d: float) -> List[float]:
    """1, and the scale the two outlines' sizes suggest when it isn't 1 (the sheet's scale read wrong)."""
    def size(lines, theta):
        if not len(lines):
            return None
        m = lines.moved(rotation(-theta))
        pts = np.concatenate([m.a, m.b])
        return pts.max(0) - pts.min(0)
    a, b = size(src, theta_s), size(dst, theta_d)
    out = [1.0]
    if a is None or b is None or min(a.min(), b.min()) < 1.0:
        return out
    for pair in ((b[0] / a[0], b[1] / a[1]), (b[0] / a[1], b[1] / a[0])):
        s = (pair[0] + pair[1]) / 2
        if abs(pair[0] / pair[1] - 1) > 0.1 or abs(s - 1) < 0.05 or not 0.2 <= s <= 5:
            continue
        ratios = [x / y for x in STANDARD_SCALES for y in STANDARD_SCALES]
        near = min(ratios, key=lambda r: abs(r / s - 1))
        out.append(near if abs(near / s - 1) <= 0.05 else s)
    return sorted(set(round(s, 6) for s in out))


def _plain(tf: Transform) -> bool:
    return not tf.mirrored and abs(tf.rotation) < 2 and abs(tf.scale - 1) < 0.02


def _different(a: Transform, b: Transform, centre: Point) -> bool:
    if a.mirrored != b.mirrored or abs((a.rotation - b.rotation + 180) % 360 - 180) > 2:
        return True
    return math.dist(a.apply(centre), b.apply(centre)) > SAME_PLACE


_CACHE: "OrderedDict[str, Optional[WallFit]]" = OrderedDict()


def fit_walls(src_walls: Sequence[Wall], dst_walls: Sequence[Wall]) -> Optional[WallFit]:
    """
    The transform that puts the layout's background walls (`src_walls`) on the plan's (`dst_walls`), and how
    good it is. None when either drawing has no walls both ways.
    """
    key = hashlib.sha1(json.dumps([[round(v, 3) for v in w[:5]] for w in src_walls] + ["|"] +
                                  [[round(v, 3) for v in w[:5]] for w in dst_walls]).encode()).hexdigest()
    if key in _CACHE:
        _CACHE.move_to_end(key)
        return _CACHE[key]
    found = _fit(Lines(src_walls), Lines(dst_walls))
    _CACHE[key] = found
    while len(_CACHE) > 64:
        _CACHE.popitem(last=False)
    return found


def _fit(src: Lines, dst: Lines) -> Optional[WallFit]:
    if len(src) < 2 or len(dst) < 2:
        return None
    theta_d = main_direction(dst)
    centre = tuple(((src.a + src.b) / 2).mean(0))
    tried: List[Tuple[float, Transform]] = []
    for mirror in (False, True):
        theta_s = -main_direction(src) if mirror else main_direction(src)
        for scale in _scales(src, dst, theta_s, theta_d):
            for quarter in range(4):
                lin = rotation(theta_d - theta_s + 90 * quarter, scale, mirror)
                coarse = []
                for t in _shifts(src.moved(lin), dst, theta_d):
                    tf = Transform(lin.m, t)
                    coarse.append((_score(src, dst, tf, COARSE_REACH), tf))
                coarse.sort(key=lambda x: -x[0])
                for _, tf in coarse[:3]:
                    tf = _refine(src, dst, tf, scale_free=True)
                    tried.append((_score(src, dst, tf, FINE_REACH), tf))
    if not tried:
        return None
    tried.sort(key=lambda x: -x[0])
    best_score, best = tried[0]
    if not _plain(best):
        # services layouts are drawn the plan's way round: on a nearly symmetric plan that one is taken
        plain = next(((s, tf) for s, tf in tried if _plain(tf) and s >= TIE * best_score), None)
        if plain is not None:
            best_score, best = plain
    if best_score <= 0:
        return _assess(src, dst, best, best_score, 0.0, False)
    if _plain(best):
        # another way round almost as good is noted; the same way round in another place makes the fit doubtful
        turned = max((s for s, tf in tried if not _plain(tf)), default=0.0) / best_score
        runner = max((s for s, tf in tried if _plain(tf) and _different(tf, best, centre)), default=0.0) / best_score
        return _assess(src, dst, best, best_score, runner, turned >= AMBIGUOUS)
    runner = max((s for s, tf in tried if _different(tf, best, centre)), default=0.0) / best_score
    return _assess(src, dst, best, best_score, runner, False)


def _assess(src: Lines, dst: Lines, tf: Transform, score: float, runner: float, tie_broken: bool) -> WallFit:
    moved, j, across, hit, back = _measure(src, dst, tf, FINE_REACH)
    fit = WallFit(transform=tf, score=score, runner_up=runner, tie_broken=tie_broken)
    fit.matched_m = float(moved.w[hit].sum())
    fit.share = fit.matched_m / max(float(moved.w.sum()), 1e-9)
    fit.plan_share = float(dst.w[back].sum()) / max(dst.total, 1e-9)
    if hit.any():
        fit.residual = float(math.sqrt((moved.w[hit] * across[hit] ** 2).sum() / moved.w[hit].sum()))
    theta = math.radians(main_direction(dst))
    axis = np.array([math.cos(theta), math.sin(theta)])
    along = np.abs(moved.u[hit] @ axis) >= 0.7
    fit.along_m = float(moved.w[hit][along].sum())
    fit.across_m = float(moved.w[hit][~along].sum())
    for i in range(len(src)):
        mine = moved.i == i
        if mine.any() and moved.w[mine & hit].sum() >= 0.5 * moved.w[mine].sum():
            fit.walls_matched += 1
    fit.walls_of = len(src)
    if fit.matched_m < MIN_MATCHED_M:
        fit.reason = f"only {fit.matched_m:.1f} m of its walls lie on the plan's (needs {MIN_MATCHED_M:.0f} m)"
    elif min(fit.along_m, fit.across_m) < MIN_DIRECTION_M:
        fit.reason = "its walls that line up all run one way, so the position along them is a guess"
    elif fit.share < GOOD_SHARE:
        fit.reason = f"only {fit.share:.0%} of the walls drawn behind it lie on the plan's walls"
    elif fit.plan_share < GOOD_PLAN_SHARE:
        fit.reason = f"only {fit.plan_share:.0%} of the plan's walls are drawn behind it"
    elif fit.residual is None or fit.residual > GOOD_RESIDUAL:
        fit.reason = f"its walls are {fit.residual or 0:.2f} m off the plan's on average"
    elif runner >= AMBIGUOUS:
        fit.reason = ("it fits another way round or in another place almost as well "
                      f"({runner:.0%} as well): the plan is nearly symmetric")
    else:
        fit.ok = True
    return fit


# ---------------------------------------------------------------------- what disagrees


def missing(on: Sequence[Wall], other: Sequence[Wall], min_length: float = MISSING_MIN_M) -> List[int]:
    """Walls of `on` (both in the same coordinates) with almost none of their length on `other`'s walls."""
    a, b = Lines(on), Lines(other)
    if not len(a):
        return []
    j, _ = match(a.p, a.u, b, 0.1)
    out = []
    for i in range(len(a)):
        mine = a.i == i
        if a.length[i] >= min_length and a.w[mine & (j >= 0)].sum() < MISSING_SHARE * a.length[i]:
            out.append(i)
    return out


def inside_wall(p: Point, walls: Sequence[Wall]) -> Optional[int]:
    """The wall a point is inside (between its faces, clear of its ends), if any."""
    for k, (ax, ay, bx, by, t) in enumerate(walls):
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy)
        if length < 1e-6:
            continue
        along = ((p[0] - ax) * dx + (p[1] - ay) * dy) / length
        across = abs((p[0] - ax) * -dy + (p[1] - ay) * dx) / length
        if INSIDE_MARGIN < along < length - INSIDE_MARGIN and across < t / 2 - INSIDE_MARGIN:
            return k
    return None


def moved_walls(walls: Sequence[Wall], tf: Transform) -> List[List[float]]:
    out = []
    for ax, ay, bx, by, t in (w[:5] for w in walls):
        a, b = tf.apply((ax, ay)), tf.apply((bx, by))
        out.append([a[0], a[1], b[0], b[1], t * tf.scale])
    return out
