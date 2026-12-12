"""Unit tests for packages/geometry: primitives, SE3/Sim3 frames, distances, and 3-state metrology."""
from __future__ import annotations

import math

import numpy as np
import pytest
from pydantic import ValidationError

from geometry.distances import lateral_offset_between_cylinders_mm, point_cloud_radial_rmse_mm
from geometry.frames import CoordinateFrame, FrameRegistry, SE3, Sim3
from geometry.primitives import AABB3D, BoxSolid3D, CylinderSegment3D, Point3D
from geometry.uncertainty import evaluate_inclusive_tolerance


def test_primitives_reject_invalid_values():
    with pytest.raises(ValidationError):
        Point3D(x=float("nan"), y=0.0, z=0.0)
    with pytest.raises(ValidationError):
        Point3D(x=float("inf"), y=0.0, z=0.0)
    with pytest.raises(ValidationError):
        BoxSolid3D(center=Point3D(x=0, y=0, z=0), size_x=-1.0, size_y=1.0, size_z=1.0)
    with pytest.raises(ValidationError):
        CylinderSegment3D(start=Point3D(x=0, y=0, z=0), end=Point3D(x=1, y=0, z=0), radius_m=0.0)
    with pytest.raises(ValidationError):
        CylinderSegment3D(start=Point3D(x=1, y=1, z=1), end=Point3D(x=1, y=1, z=1), radius_m=0.1)
    with pytest.raises(ValidationError):
        AABB3D(min_pt=Point3D(x=2, y=0, z=0), max_pt=Point3D(x=1, y=1, z=1))


def test_se3_validation_composition_and_frames():
    # Reject left-handed reflection (det = -1)
    with pytest.raises(ValidationError):
        SE3(rotation=((-1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)))
    # Reject non-positive Sim3 scale
    with pytest.raises(ValidationError):
        Sim3(scale=0.0)

    tf = SE3.from_translation_yaw(2.0, 3.0, 1.0, math.pi / 2.0)
    p = Point3D(x=1.0, y=0.0, z=0.5)
    p_world = tf.apply_point(p)
    assert math.isclose(p_world.x, 2.0, abs_tol=1e-9)
    assert math.isclose(p_world.y, 4.0, abs_tol=1e-9)
    assert math.isclose(p_world.z, 1.5, abs_tol=1e-9)

    p_back = tf.inverse().apply_point(p_world)
    assert p_back.distance_to(p) < 1e-9

    reg = FrameRegistry(
        frames=[
            CoordinateFrame(frame_id="world"),
            CoordinateFrame(frame_id="scan", parent_frame_id="world", transform_to_parent=tf),
        ]
    )
    transformed = reg.transform_point(p, "scan", "world")
    assert transformed.distance_to(p_world) < 1e-9

    # Reject dangling parent & cycles
    with pytest.raises(ValidationError):
        FrameRegistry(frames=[CoordinateFrame(frame_id="orphan", parent_frame_id="missing")])
    with pytest.raises(ValidationError):
        FrameRegistry(
            frames=[
                CoordinateFrame(frame_id="a", parent_frame_id="b"),
                CoordinateFrame(frame_id="b", parent_frame_id="a"),
            ]
        )


def test_cylinder_lateral_offset_and_point_cloud_rmse():
    design = CylinderSegment3D(start=Point3D(x=0, y=2.400, z=2.8), end=Point3D(x=10, y=2.400, z=2.8), radius_m=0.10)
    obs = CylinderSegment3D(start=Point3D(x=0, y=2.424, z=2.8), end=Point3D(x=10, y=2.424, z=2.8), radius_m=0.10)
    assert math.isclose(lateral_offset_between_cylinders_mm(design, obs), 24.0, abs_tol=1e-6)

    # Points lying exactly on surface have ~0 mm radial RMSE
    pts = np.array([[2.0, 2.500, 2.8], [5.0, 2.300, 2.8], [8.0, 2.400, 2.9]])
    assert point_cloud_radial_rmse_mm(pts, design) < 1e-9


@pytest.mark.parametrize(
    ("observed", "uncertainty", "limit", "expected"),
    [
        (8.0, 2.0, 15.0, "pass"),
        (15.0, 0.0, 15.0, "pass"),    # inclusive limit
        (14.0, 4.0, 15.0, "review"),  # [10, 18] crosses 15
        (18.0, 5.0, 15.0, "review"),  # [13, 23] crosses 15
        (24.0, 3.0, 15.0, "fail"),    # [21, 27] > 15
    ],
)
def test_inclusive_metrology_tolerance_matrix(observed, uncertainty, limit, expected):
    disposition, _ = evaluate_inclusive_tolerance(observed, uncertainty, limit)
    assert disposition == expected
