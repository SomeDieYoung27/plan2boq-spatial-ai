"""Deterministic 3D spatial distance and offset kernels (metres & millimetres)."""
from __future__ import annotations

import math
from typing import Tuple

import numpy as np

from .primitives import CylinderSegment3D, Point3D


def point_to_segment_distance_m(pt: Point3D, start: Point3D, end: Point3D) -> float:
    """Euclidean distance (metres) from a 3D point to a finite line segment."""
    a = np.array([start.x, start.y, start.z], dtype=np.float64)
    b = np.array([end.x, end.y, end.z], dtype=np.float64)
    p = np.array([pt.x, pt.y, pt.z], dtype=np.float64)
    ab = b - a
    denom = float(np.dot(ab, ab))
    if denom <= 1e-12:
        return float(np.linalg.norm(p - a))
    t = max(0.0, min(1.0, float(np.dot(p - a, ab)) / denom))
    proj = a + t * ab
    return float(np.linalg.norm(p - proj))


def cylinder_axial_overlap(
    design: CylinderSegment3D,
    observed: CylinderSegment3D,
) -> Tuple[float, float, float, float]:
    """Compute finite longitudinal correspondence between a design cylinder and an observed cylinder.

    Returns ``(overlap_m, design_coverage, observed_coverage, axis_alignment_cos)``:
    - ``overlap_m``: length (m) of the observed projection overlapping the design interval ``[0, L_d]``.
    - ``design_coverage``: fraction of the design cylinder covered (in ``[0, 1]``).
    - ``observed_coverage``: fraction of the observed projection overlapping the design span (in ``[0, 1]``).
    - ``axis_alignment_cos``: ``|dot(u_design, u_observed)|`` in ``[0, 1]``.
    """
    a = np.array([design.start.x, design.start.y, design.start.z], dtype=np.float64)
    u_d = np.array(
        [design.axis_unit().x, design.axis_unit().y, design.axis_unit().z],
        dtype=np.float64,
    )
    u_o = np.array(
        [observed.axis_unit().x, observed.axis_unit().y, observed.axis_unit().z],
        dtype=np.float64,
    )
    p0 = np.array([observed.start.x, observed.start.y, observed.start.z], dtype=np.float64)
    p1 = np.array([observed.end.x, observed.end.y, observed.end.z], dtype=np.float64)

    s0 = float(np.dot(p0 - a, u_d))
    s1 = float(np.dot(p1 - a, u_d))
    lo, hi = (s0, s1) if s0 <= s1 else (s1, s0)

    design_len = max(design.length_m, 1e-9)
    overlap_m = max(0.0, min(hi, design_len) - max(lo, 0.0))
    design_cov = overlap_m / design_len
    obs_proj_len = hi - lo
    obs_cov = (overlap_m / obs_proj_len) if obs_proj_len > 1e-9 else (1.0 if 0.0 <= lo <= design_len else 0.0)
    axis_cos = abs(float(np.dot(u_d, u_o)))
    return overlap_m, design_cov, obs_cov, axis_cos


def lateral_offset_between_cylinders_mm(
    design: CylinderSegment3D,
    observed: CylinderSegment3D,
) -> float:
    """Maximum perpendicular (lateral) offset in millimetres between observed endpoints
    and the design cylinder's infinite axis line (worst-case lateral drift across the run)."""
    a = np.array([design.start.x, design.start.y, design.start.z], dtype=np.float64)
    u = np.array(
        [design.axis_unit().x, design.axis_unit().y, design.axis_unit().z],
        dtype=np.float64,
    )
    max_perp_m = 0.0
    for pt in (observed.start, observed.end, observed.midpoint()):
        p = np.array([pt.x, pt.y, pt.z], dtype=np.float64)
        diff = p - a
        perp = diff - float(np.dot(diff, u)) * u
        max_perp_m = max(max_perp_m, float(np.linalg.norm(perp)))
    return max_perp_m * 1000.0


def lateral_offset_on_overlap_mm(
    design: CylinderSegment3D,
    observed: CylinderSegment3D,
) -> Tuple[float, float, Point3D]:
    """Maximum perpendicular (lateral) offset in millimetres evaluated strictly over the
    observed subsegment overlapping the design cylinder's finite axial span ``[0, L_d]``.

    Returns ``(offset_mm, overhang_m, overlap_midpoint)`` so extensions beyond the design
    pipe ends never inflate lateral offset on the shared run.
    """
    a = np.array([design.start.x, design.start.y, design.start.z], dtype=np.float64)
    u = np.array(
        [design.axis_unit().x, design.axis_unit().y, design.axis_unit().z],
        dtype=np.float64,
    )
    p0 = np.array([observed.start.x, observed.start.y, observed.start.z], dtype=np.float64)
    p1 = np.array([observed.end.x, observed.end.y, observed.end.z], dtype=np.float64)

    s0 = float(np.dot(p0 - a, u))
    s1 = float(np.dot(p1 - a, u))
    lo_obs, hi_obs = (s0, s1) if s0 <= s1 else (s1, s0)
    design_len = max(design.length_m, 1e-9)

    lo_ov = max(0.0, lo_obs)
    hi_ov = min(design_len, hi_obs)
    overhang_m = max(0.0, hi_obs - design_len) + max(0.0, -lo_obs)

    ds = s1 - s0
    if abs(ds) > 1e-12:
        t_lo = max(0.0, min(1.0, (lo_ov - s0) / ds))
        t_hi = max(0.0, min(1.0, (hi_ov - s0) / ds))
        q0 = p0 + t_lo * (p1 - p0)
        q1 = p0 + t_hi * (p1 - p0)
    else:
        q0, q1 = p0, p1
    q_mid = 0.5 * (q0 + q1)

    max_perp_m = 0.0
    for q in (q0, q1, q_mid):
        diff = q - a
        perp = diff - float(np.dot(diff, u)) * u
        max_perp_m = max(max_perp_m, float(np.linalg.norm(perp)))

    mid_pt = Point3D(x=float(q_mid[0]), y=float(q_mid[1]), z=float(q_mid[2]))
    return max_perp_m * 1000.0, overhang_m, mid_pt


def cylinder_axis_delta_mm(
    design: CylinderSegment3D,
    observed: CylinderSegment3D,
) -> Tuple[float, float, float]:
    """Signed (dx, dy, dz) in millimetres from design midpoint to observed midpoint."""
    dm = design.midpoint()
    om = observed.midpoint()
    return (
        (om.x - dm.x) * 1000.0,
        (om.y - dm.y) * 1000.0,
        (om.z - dm.z) * 1000.0,
    )


def point_cloud_radial_rmse_mm(points_xyz: np.ndarray, cyl: CylinderSegment3D) -> float:
    """Root-mean-square radial residual (mm) of 3D points against a cylinder surface."""
    pts = np.asarray(points_xyz, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[1] != 3 or len(pts) == 0:
        raise ValueError("points_xyz must be a non-empty (N, 3) array")
    a = np.array([cyl.start.x, cyl.start.y, cyl.start.z], dtype=np.float64)
    u = np.array([cyl.axis_unit().x, cyl.axis_unit().y, cyl.axis_unit().z], dtype=np.float64)
    diff = pts - a
    proj_len = diff @ u
    perp = diff - np.outer(proj_len, u)
    radial_dist = np.linalg.norm(perp, axis=1)
    residual_m = radial_dist - cyl.radius_m
    return float(math.sqrt(float(np.mean(residual_m ** 2)))) * 1000.0
