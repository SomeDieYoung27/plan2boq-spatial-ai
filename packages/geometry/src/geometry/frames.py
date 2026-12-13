"""Named 3D coordinate frames and explicit SE(3) / Sim(3) transformations."""
from __future__ import annotations

import math
from typing import Dict, List, Optional, Tuple

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .primitives import Point3D, Vector3D


def _check_rotation_matrix(rot: Tuple[Tuple[float, float, float], ...]) -> np.ndarray:
    arr = np.asarray(rot, dtype=np.float64)
    if arr.shape != (3, 3):
        raise ValueError(f"Rotation must be 3x3, got {arr.shape}")
    if not np.all(np.isfinite(arr)):
        raise ValueError("Rotation matrix contains non-finite values")
    ortho_err = float(np.max(np.abs(arr.T @ arr - np.eye(3))))
    if ortho_err > 1e-4:
        raise ValueError(f"Rotation matrix is not orthonormal (max error {ortho_err:.2e})")
    det = float(np.linalg.det(arr))
    if abs(det - 1.0) > 1e-4:
        raise ValueError(f"Rotation matrix must be right-handed (det=+1), got det={det:.4f}")
    return arr


class SE3(BaseModel):
    """Rigid 3D transformation (rotation R in SO(3), translation t in R^3, metres)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    rotation: Tuple[
        Tuple[float, float, float],
        Tuple[float, float, float],
        Tuple[float, float, float],
    ] = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    translation: Tuple[float, float, float] = (0.0, 0.0, 0.0)

    @model_validator(mode="after")
    def _validate(self) -> "SE3":
        _check_rotation_matrix(self.rotation)
        if not all(math.isfinite(x) for x in self.translation):
            raise ValueError("Translation contains non-finite values")
        return self

    @classmethod
    def identity(cls) -> "SE3":
        return cls()

    @classmethod
    def from_translation_yaw(cls, tx: float, ty: float, tz: float, yaw_rad: float = 0.0) -> "SE3":
        c, s = math.cos(yaw_rad), math.sin(yaw_rad)
        return cls(
            rotation=((c, -s, 0.0), (s, c, 0.0), (0.0, 0.0, 1.0)),
            translation=(float(tx), float(ty), float(tz)),
        )

    @classmethod
    def from_numpy(cls, rotation: np.ndarray, translation: np.ndarray) -> "SE3":
        r = np.asarray(rotation, dtype=np.float64)
        t = np.asarray(translation, dtype=np.float64).reshape(3)
        return cls(
            rotation=(
                (float(r[0, 0]), float(r[0, 1]), float(r[0, 2])),
                (float(r[1, 0]), float(r[1, 1]), float(r[1, 2])),
                (float(r[2, 0]), float(r[2, 1]), float(r[2, 2])),
            ),
            translation=(float(t[0]), float(t[1]), float(t[2])),
        )

    def as_numpy(self) -> Tuple[np.ndarray, np.ndarray]:
        return (
            np.asarray(self.rotation, dtype=np.float64),
            np.asarray(self.translation, dtype=np.float64),
        )

    def as_matrix(self) -> np.ndarray:
        m = np.eye(4, dtype=np.float64)
        m[:3, :3] = np.asarray(self.rotation, dtype=np.float64)
        m[:3, 3] = np.asarray(self.translation, dtype=np.float64)
        return m

    def apply_point(self, pt: Point3D) -> Point3D:
        r = np.asarray(self.rotation, dtype=np.float64)
        t = np.asarray(self.translation, dtype=np.float64)
        p = r @ np.array([pt.x, pt.y, pt.z], dtype=np.float64) + t
        return Point3D(x=float(p[0]), y=float(p[1]), z=float(p[2]))

    def apply_vector(self, vec: Vector3D) -> Vector3D:
        r = np.asarray(self.rotation, dtype=np.float64)
        v = r @ np.array([vec.x, vec.y, vec.z], dtype=np.float64)
        return Vector3D(x=float(v[0]), y=float(v[1]), z=float(v[2]))

    def compose(self, other: "SE3") -> "SE3":
        """Returns self o other (apply other first, then self)."""
        m = self.as_matrix() @ other.as_matrix()
        rot = tuple(tuple(float(x) for x in row) for row in m[:3, :3])
        trans = tuple(float(x) for x in m[:3, 3])
        return SE3(rotation=rot, translation=trans)

    def inverse(self) -> "SE3":
        r = np.asarray(self.rotation, dtype=np.float64)
        t = np.asarray(self.translation, dtype=np.float64)
        r_inv = r.T
        t_inv = -(r_inv @ t)
        rot = tuple(tuple(float(x) for x in row) for row in r_inv)
        trans = tuple(float(x) for x in t_inv)
        return SE3(rotation=rot, translation=trans)


class Sim3(BaseModel):
    """3D similarity transform (positive scale s, rotation R in SO(3), translation t).
    NEVER apply Sim3 scale silently to a metric survey without explicit calibration approval."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    scale: float = 1.0
    rotation: Tuple[
        Tuple[float, float, float],
        Tuple[float, float, float],
        Tuple[float, float, float],
    ] = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    translation: Tuple[float, float, float] = (0.0, 0.0, 0.0)

    @field_validator("scale")
    @classmethod
    def _positive_scale(cls, v: float) -> float:
        if not math.isfinite(v) or v <= 0.0:
            raise ValueError(f"Sim3 scale must be finite and positive, got {v}")
        return float(v)

    @model_validator(mode="after")
    def _validate(self) -> "Sim3":
        _check_rotation_matrix(self.rotation)
        if not all(math.isfinite(x) for x in self.translation):
            raise ValueError("Translation contains non-finite values")
        return self

    def apply_point(self, pt: Point3D) -> Point3D:
        r = np.asarray(self.rotation, dtype=np.float64)
        t = np.asarray(self.translation, dtype=np.float64)
        p = self.scale * (r @ np.array([pt.x, pt.y, pt.z], dtype=np.float64)) + t
        return Point3D(x=float(p[0]), y=float(p[1]), z=float(p[2]))


class CoordinateFrame(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    frame_id: str = Field(min_length=1)
    parent_frame_id: Optional[str] = None
    transform_to_parent: SE3 = Field(default_factory=SE3.identity)
    description: str = ""


class FrameRegistry(BaseModel):
    """Acyclic tree of named 3D coordinate frames rooted at world/project datum."""

    model_config = ConfigDict(extra="forbid")

    frames: List[CoordinateFrame] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_tree(self) -> "FrameRegistry":
        by_id: Dict[str, CoordinateFrame] = {}
        for f in self.frames:
            if f.frame_id in by_id:
                raise ValueError(f"Duplicate coordinate frame_id: {f.frame_id!r}")
            by_id[f.frame_id] = f
        for f in self.frames:
            if f.parent_frame_id is not None and f.parent_frame_id not in by_id:
                raise ValueError(
                    f"Frame {f.frame_id!r} references nonexistent parent frame {f.parent_frame_id!r}"
                )
        # Cycle check
        for fid in by_id:
            seen = set()
            cur: Optional[str] = fid
            while cur is not None:
                if cur in seen:
                    raise ValueError(f"Cycle detected in coordinate frames involving {cur!r}")
                seen.add(cur)
                cur = by_id[cur].parent_frame_id
        return self

    def has_frame(self, frame_id: str) -> bool:
        return any(f.frame_id == frame_id for f in self.frames)

    def _by_id(self) -> Dict[str, CoordinateFrame]:
        return {f.frame_id: f for f in self.frames}

    def transform_to_root(self, frame_id: str) -> Tuple[str, SE3]:
        by_id = self._by_id()
        if frame_id not in by_id:
            raise KeyError(f"Unknown coordinate frame: {frame_id!r}")
        tf = SE3.identity()
        cur = by_id[frame_id]
        while cur.parent_frame_id is not None:
            tf = cur.transform_to_parent.compose(tf)
            cur = by_id[cur.parent_frame_id]
        return cur.frame_id, tf

    def transform_point(self, pt: Point3D, from_frame: str, to_frame: str) -> Point3D:
        if from_frame == to_frame:
            if not self.has_frame(from_frame):
                raise KeyError(f"Unknown coordinate frame: {from_frame!r}")
            return pt
        root_a, tf_a = self.transform_to_root(from_frame)
        root_b, tf_b = self.transform_to_root(to_frame)
        if root_a != root_b:
            raise ValueError(f"Frames {from_frame!r} and {to_frame!r} do not share a common root")
        world_pt = tf_a.apply_point(pt)
        return tf_b.inverse().apply_point(world_pt)
