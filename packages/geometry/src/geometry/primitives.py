"""Typed 3D geometric primitives (SI units: metres everywhere; finite floats strictly enforced)."""
from __future__ import annotations

import math
from typing import Annotated, Literal, Tuple, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def _require_finite(v: float, name: str = "value") -> float:
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(float(v)):
        raise ValueError(f"{name} must be a finite number, got {v!r}")
    return float(v)


class Point3D(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["point3d"] = "point3d"
    x: float
    y: float
    z: float

    @field_validator("x", "y", "z")
    @classmethod
    def _finite(cls, v: float) -> float:
        return _require_finite(v)

    def as_tuple(self) -> Tuple[float, float, float]:
        return (self.x, self.y, self.z)

    def distance_to(self, other: "Point3D") -> float:
        return math.sqrt(
            (self.x - other.x) ** 2 + (self.y - other.y) ** 2 + (self.z - other.z) ** 2
        )


class Vector3D(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    x: float
    y: float
    z: float

    @field_validator("x", "y", "z")
    @classmethod
    def _finite(cls, v: float) -> float:
        return _require_finite(v)

    def norm(self) -> float:
        return math.sqrt(self.x * self.x + self.y * self.y + self.z * self.z)

    def unit(self) -> "Vector3D":
        n = self.norm()
        if n <= 1e-12:
            raise ValueError("Zero-length vector cannot be normalized")
        return Vector3D(x=self.x / n, y=self.y / n, z=self.z / n)

    def dot(self, other: "Vector3D") -> float:
        return self.x * other.x + self.y * other.y + self.z * other.z

    def cross(self, other: "Vector3D") -> "Vector3D":
        return Vector3D(
            x=self.y * other.z - self.z * other.y,
            y=self.z * other.x - self.x * other.z,
            z=self.x * other.y - self.y * other.x,
        )


class AABB3D(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["aabb3d"] = "aabb3d"
    min_pt: Point3D
    max_pt: Point3D

    @model_validator(mode="after")
    def _ordered(self) -> "AABB3D":
        if (
            self.min_pt.x > self.max_pt.x
            or self.min_pt.y > self.max_pt.y
            or self.min_pt.z > self.max_pt.z
        ):
            raise ValueError("AABB3D requires min_pt <= max_pt on all axes")
        return self

    def volume(self) -> float:
        return (
            (self.max_pt.x - self.min_pt.x)
            * (self.max_pt.y - self.min_pt.y)
            * (self.max_pt.z - self.min_pt.z)
        )

    def center(self) -> Point3D:
        return Point3D(
            x=0.5 * (self.min_pt.x + self.max_pt.x),
            y=0.5 * (self.min_pt.y + self.max_pt.y),
            z=0.5 * (self.min_pt.z + self.max_pt.z),
        )

    def intersects(self, other: "AABB3D", eps: float = 0.0) -> bool:
        return (
            self.min_pt.x <= other.max_pt.x + eps
            and self.max_pt.x + eps >= other.min_pt.x
            and self.min_pt.y <= other.max_pt.y + eps
            and self.max_pt.y + eps >= other.min_pt.y
            and self.min_pt.z <= other.max_pt.z + eps
            and self.max_pt.z + eps >= other.min_pt.z
        )


class BoxSolid3D(BaseModel):
    """Axis-aligned or yaw-rotated rectangular solid (slabs, walls, valves, pumps, equipment)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["box3d"] = "box3d"
    center: Point3D
    size_x: float
    size_y: float
    size_z: float
    yaw_rad: float = 0.0

    @field_validator("size_x", "size_y", "size_z")
    @classmethod
    def _positive(cls, v: float) -> float:
        val = _require_finite(v)
        if val <= 0.0:
            raise ValueError(f"Box dimensions must be strictly positive, got {val}")
        return val

    @field_validator("yaw_rad")
    @classmethod
    def _finite_yaw(cls, v: float) -> float:
        return _require_finite(v, "yaw_rad")

    def volume(self) -> float:
        return self.size_x * self.size_y * self.size_z

    def aabb(self) -> AABB3D:
        hx, hy, hz = 0.5 * self.size_x, 0.5 * self.size_y, 0.5 * self.size_z
        c, s = abs(math.cos(self.yaw_rad)), abs(math.sin(self.yaw_rad))
        rx = c * hx + s * hy
        ry = s * hx + c * hy
        return AABB3D(
            min_pt=Point3D(x=self.center.x - rx, y=self.center.y - ry, z=self.center.z - hz),
            max_pt=Point3D(x=self.center.x + rx, y=self.center.y + ry, z=self.center.z + hz),
        )


class CylinderSegment3D(BaseModel):
    """Straight circular cylinder segment (chilled-water pipes, conduits, circular columns)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["cylinder3d"] = "cylinder3d"
    start: Point3D
    end: Point3D
    radius_m: float

    @field_validator("radius_m")
    @classmethod
    def _positive_radius(cls, v: float) -> float:
        val = _require_finite(v, "radius_m")
        if val <= 0.0:
            raise ValueError(f"Cylinder radius_m must be strictly positive, got {val}")
        return val

    @model_validator(mode="after")
    def _nonzero_length(self) -> "CylinderSegment3D":
        if self.length_m <= 1e-6:
            raise ValueError("CylinderSegment3D requires distinct start and end points (length > 1e-6 m)")
        return self

    @property
    def length_m(self) -> float:
        return self.start.distance_to(self.end)

    @property
    def diameter_mm(self) -> float:
        return 2000.0 * self.radius_m

    def axis_unit(self) -> Vector3D:
        return Vector3D(
            x=self.end.x - self.start.x,
            y=self.end.y - self.start.y,
            z=self.end.z - self.start.z,
        ).unit()

    def midpoint(self) -> Point3D:
        return Point3D(
            x=0.5 * (self.start.x + self.end.x),
            y=0.5 * (self.start.y + self.end.y),
            z=0.5 * (self.start.z + self.end.z),
        )

    def aabb(self) -> AABB3D:
        r = self.radius_m
        return AABB3D(
            min_pt=Point3D(
                x=min(self.start.x, self.end.x) - r,
                y=min(self.start.y, self.end.y) - r,
                z=min(self.start.z, self.end.z) - r,
            ),
            max_pt=Point3D(
                x=max(self.start.x, self.end.x) + r,
                y=max(self.start.y, self.end.y) + r,
                z=max(self.start.z, self.end.z) + r,
            ),
        )


class Plane3D(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["plane3d"] = "plane3d"
    origin: Point3D
    normal: Vector3D

    @model_validator(mode="after")
    def _valid_normal(self) -> "Plane3D":
        if self.normal.norm() <= 1e-9:
            raise ValueError("Plane3D normal must be non-zero")
        return self

    def signed_distance(self, pt: Point3D) -> float:
        n = self.normal.unit()
        return (
            (pt.x - self.origin.x) * n.x
            + (pt.y - self.origin.y) * n.y
            + (pt.z - self.origin.z) * n.z
        )


Geometry3D = Annotated[
    Union[BoxSolid3D, CylinderSegment3D, AABB3D, Point3D],
    Field(discriminator="kind"),
]
