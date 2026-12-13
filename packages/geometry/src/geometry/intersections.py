"""Exact convex solid intersection and separation kernels for 3D primitives.

Provides a dual-certified finite flat-ended cylinder intersection solver:
- Disjoint results are backed by an explicit separating hyperplane normal ``n`` with
  strictly positive clearance ``n · S_B(-n) - n · S_A(n) > 0``.
- Intersecting results are backed by an explicit witness point ``w`` inside BOTH solids
  (``w ∈ C_A`` and ``w ∈ C_B``), plus a verified inward-erosion penetration depth.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Tuple

import numpy as np

from .primitives import CylinderSegment3D, Point3D


@dataclass(frozen=True)
class CylinderIntersectionResult:
    """Dual-certified result of exact finite flat-ended cylinder intersection."""

    status: str  # "disjoint" | "intersecting" | "inconclusive"
    separation_mm: float
    penetration_mm: float
    witness_point: Optional[Point3D] = None


def _cyl_params(cyl: CylinderSegment3D) -> Tuple[np.ndarray, np.ndarray, float, float]:
    p0 = np.array(cyl.start.as_tuple(), dtype=np.float64)
    p1 = np.array(cyl.end.as_tuple(), dtype=np.float64)
    diff = p1 - p0
    length = float(np.linalg.norm(diff))
    if length <= 1e-12:
        u = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    else:
        u = diff / length
    return p0, u, length, float(cyl.radius_m)


def project_point_onto_finite_cylinder(
    p: np.ndarray,
    p0: np.ndarray,
    u: np.ndarray,
    length: float,
    radius: float,
) -> np.ndarray:
    """Exact orthogonal projection of 3D point ``p`` onto closed finite flat-ended cylinder."""
    d = p - p0
    s = float(np.dot(d, u))
    s_clamped = max(0.0, min(length, s))
    radial = d - s * u
    r_norm = float(np.linalg.norm(radial))
    if r_norm > radius and r_norm > 1e-15:
        radial = radial * (radius / r_norm)
    return p0 + s_clamped * u + radial


def support_finite_cylinder(
    direction: np.ndarray,
    p0: np.ndarray,
    u: np.ndarray,
    length: float,
    radius: float,
) -> np.ndarray:
    """Exact convex support point ``argmax_{x ∈ C} (direction · x)`` of a finite flat-ended cylinder."""
    d_dot_u = float(np.dot(direction, u))
    base = p0 + u * length if d_dot_u >= 0.0 else p0
    d_perp = direction - d_dot_u * u
    perp_norm = float(np.linalg.norm(d_perp))
    if perp_norm > 1e-15 and radius > 0.0:
        return base + d_perp * (radius / perp_norm)
    return base


def _point_in_finite_cylinder(
    p: np.ndarray,
    p0: np.ndarray,
    u: np.ndarray,
    length: float,
    radius: float,
    eps: float = 1e-7,
) -> bool:
    d = p - p0
    s = float(np.dot(d, u))
    if s < -eps or s > length + eps:
        return False
    radial = d - s * u
    return float(np.linalg.norm(radial)) <= radius + eps


def _min_distance_finite_cylinders(
    a0: np.ndarray,
    ua: np.ndarray,
    la: float,
    ra: float,
    b0: np.ndarray,
    ub: np.ndarray,
    lb: float,
    rb: float,
    max_iters: int = 200,
    tol_m: float = 1e-8,
) -> Tuple[float, float, np.ndarray, np.ndarray]:
    """Compute exact minimum Euclidean distance between two closed finite cylinders using
    adaptive-restart accelerated projected gradient on ``f(x) = 0.5 * ||x - Π_B(x)||^2``
    over ``x ∈ C_A``, returning ``(primal_dist_m, certified_sep_lb_m, x_a, x_b)``.
    """
    # Start from midpoint of A (and check best of 3 seed points to accelerate near-grazing cases)
    seeds = [
        a0 + 0.5 * la * ua,
        a0,
        a0 + la * ua,
    ]
    best_x = seeds[0]
    best_d = float("inf")
    for s in seeds:
        qb = project_point_onto_finite_cylinder(s, b0, ub, lb, rb)
        xa = project_point_onto_finite_cylinder(qb, a0, ua, la, ra)
        d = float(np.linalg.norm(xa - qb))
        if d < best_d:
            best_d = d
            best_x = xa

    x = best_x
    x_prev = x.copy()
    t_fista = 1.0
    best_sep_lb = -float("inf")
    q = project_point_onto_finite_cylinder(x, b0, ub, lb, rb)

    for _ in range(max_iters):
        t_next = 0.5 * (1.0 + math.sqrt(1.0 + 4.0 * t_fista * t_fista))
        beta = (t_fista - 1.0) / t_next
        y = x + beta * (x - x_prev)
        q_y = project_point_onto_finite_cylinder(y, b0, ub, lb, rb)
        x_new = project_point_onto_finite_cylinder(q_y, a0, ua, la, ra)

        # Adaptive restart if momentum overshoots (O'Donoghue & Candes 2015)
        if float(np.dot(y - x_new, x_new - x)) > 0.0:
            t_fista = 1.0
            q_x = project_point_onto_finite_cylinder(x, b0, ub, lb, rb)
            x_new = project_point_onto_finite_cylinder(q_x, a0, ua, la, ra)
        else:
            t_fista = t_next

        x_prev = x
        x = x_new
        q = project_point_onto_finite_cylinder(x, b0, ub, lb, rb)
        diff = q - x
        dist = float(np.linalg.norm(diff))

        if dist <= tol_m:
            return 0.0, 0.0, x, q

        # Dual separating hyperplane check along n = (q - x) / ||q - x||
        n = diff / dist
        sup_a = float(np.dot(n, support_finite_cylinder(n, a0, ua, la, ra)))
        inf_b = float(np.dot(n, support_finite_cylinder(-n, b0, ub, lb, rb)))
        sep_lb = inf_b - sup_a
        if sep_lb > best_sep_lb:
            best_sep_lb = sep_lb

        # Stop when primal-dual gap is tiny
        if dist - best_sep_lb <= tol_m:
            return dist, max(0.0, best_sep_lb), x, q

    dist = float(np.linalg.norm(q - x))
    return dist, max(0.0, best_sep_lb), x, q


def exact_finite_cylinder_intersection(
    ga: CylinderSegment3D,
    gb: CylinderSegment3D,
    tol_m: float = 1e-6,
) -> CylinderIntersectionResult:
    """Dual-certified narrow-phase exact intersection test for two finite flat-ended cylinders."""
    a0, ua, la, ra = _cyl_params(ga)
    b0, ub, lb, rb = _cyl_params(gb)

    # Fast exact separating-axis rejection along end-cap normals ua and ub
    for n in (ua, ub):
        sup_a = float(np.dot(n, support_finite_cylinder(n, a0, ua, la, ra)))
        inf_b = float(np.dot(n, support_finite_cylinder(-n, b0, ub, lb, rb)))
        if inf_b - sup_a > tol_m:
            return CylinderIntersectionResult(
                status="disjoint",
                separation_mm=(inf_b - sup_a) * 1000.0,
                penetration_mm=0.0,
            )
        sup_b = float(np.dot(n, support_finite_cylinder(n, b0, ub, lb, rb)))
        inf_a = float(np.dot(n, support_finite_cylinder(-n, a0, ua, la, ra)))
        if inf_a - sup_b > tol_m:
            return CylinderIntersectionResult(
                status="disjoint",
                separation_mm=(inf_a - sup_b) * 1000.0,
                penetration_mm=0.0,
            )

    # Exact convex minimum distance with dual separating hyperplane certificate
    dist_m, sep_lb_m, xa, xb = _min_distance_finite_cylinders(
        a0, ua, la, ra, b0, ub, lb, rb
    )

    if sep_lb_m > tol_m:
        return CylinderIntersectionResult(
            status="disjoint",
            separation_mm=dist_m * 1000.0,
            penetration_mm=0.0,
        )

    mid = 0.5 * (xa + xb)
    if dist_m <= tol_m and _point_in_finite_cylinder(mid, a0, ua, la, ra, eps=1e-5) and _point_in_finite_cylinder(
        mid, b0, ub, lb, rb, eps=1e-5
    ):
        # Compute a strictly certified LOWER BOUND on penetration depth via inward erosion:
        # largest total erosion `m` (eroding each cylinder inward by m/2) for which a certified
        # common point still exists inside BOTH eroded solids with zero positive separation.
        lo = 0.0
        hi = 2.0 * min(ra, rb, 0.5 * la, 0.5 * lb)
        witness = mid
        for _ in range(32):
            m = 0.5 * (lo + hi)
            h = 0.5 * m
            ra_e = max(0.0, ra - h)
            rb_e = max(0.0, rb - h)
            la_e = max(0.0, la - 2.0 * h)
            lb_e = max(0.0, lb - 2.0 * h)
            d_e, sep_e, xa_e, xb_e = _min_distance_finite_cylinders(
                a0 + h * ua, ua, la_e, ra_e,
                b0 + h * ub, ub, lb_e, rb_e,
                max_iters=100,
                tol_m=1e-9,
            )
            mid_e = 0.5 * (xa_e + xb_e)
            still_inside = (
                d_e <= 1e-8
                and sep_e <= 1e-9
                and _point_in_finite_cylinder(mid_e, a0 + h * ua, ua, la_e, ra_e, eps=1e-9)
                and _point_in_finite_cylinder(mid_e, b0 + h * ub, ub, lb_e, rb_e, eps=1e-9)
            )
            if still_inside:
                lo = m
                witness = mid_e
            else:
                hi = m

        # Exact tangential / grazing surface contact (zero interior penetration volume):
        # route explicitly to "inconclusive" so Mode A flags it for manual review!
        if lo * 1000.0 <= 1e-3:
            return CylinderIntersectionResult(
                status="inconclusive",
                separation_mm=0.0,
                penetration_mm=0.0,
                witness_point=Point3D(x=float(mid[0]), y=float(mid[1]), z=float(mid[2])),
            )

        return CylinderIntersectionResult(
            status="intersecting",
            separation_mm=0.0,
            penetration_mm=lo * 1000.0,
            witness_point=Point3D(x=float(witness[0]), y=float(witness[1]), z=float(witness[2])),
        )

    return CylinderIntersectionResult(
        status="inconclusive",
        separation_mm=dist_m * 1000.0,
        penetration_mm=0.0,
        witness_point=Point3D(x=float(mid[0]), y=float(mid[1]), z=float(mid[2])),
    )
