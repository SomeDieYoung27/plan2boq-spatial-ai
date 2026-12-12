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
