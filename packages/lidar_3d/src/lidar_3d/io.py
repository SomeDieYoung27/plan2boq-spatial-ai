"""Multi-format 3D LiDAR point cloud ingestion (.ply ASCII/binary, .las/.laz, .xyz/.pts)."""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

_PLY_TYPE_MAP: Dict[str, Tuple[str, int]] = {
    "char": ("b", 1),
    "int8": ("b", 1),
    "uchar": ("B", 1),
    "uint8": ("B", 1),
    "short": ("h", 2),
    "int16": ("h", 2),
    "ushort": ("H", 2),
    "uint16": ("H", 2),
    "int": ("i", 4),
    "int32": ("i", 4),
    "uint": ("I", 4),
    "uint32": ("I", 4),
    "float": ("f", 4),
    "float32": ("f", 4),
    "double": ("d", 8),
    "float64": ("d", 8),
}


@dataclass(frozen=True)
class PointCloud:
    """Validated finite 3D point cloud in metres (float64)."""

    points: np.ndarray  # (N, 3) float64
    normals: Optional[np.ndarray] = None  # optional (N, 3) float64
    source_format: str = "array"
    source_path: Optional[str] = None
    unit_scale_to_m: float = 1.0
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def point_count(self) -> int:
        return int(self.points.shape[0])

    @property
    def bounds(self) -> Tuple[np.ndarray, np.ndarray]:
        if len(self.points) == 0:
            z = np.zeros(3, dtype=np.float64)
            return z, z
        return self.points.min(axis=0), self.points.max(axis=0)


def _clean_finite(
    pts: np.ndarray, normals: Optional[np.ndarray] = None
) -> Tuple[np.ndarray, Optional[np.ndarray]]:
    arr = np.asarray(pts, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[1] != 3:
        raise ValueError(f"Point cloud must have shape (N, 3); got {arr.shape}")
    mask = np.all(np.isfinite(arr), axis=1)
    clean_pts = arr[mask]
    clean_n = None
    if normals is not None:
        n_arr = np.asarray(normals, dtype=np.float64)
        if n_arr.shape == arr.shape:
            clean_n = n_arr[mask]
    return clean_pts, clean_n


def _read_ply(path: Path, unit_scale_to_m: float = 1.0) -> PointCloud:
    raw = path.read_bytes()
    end_marker = b"end_header"
    idx = raw.find(end_marker)
    if idx < 0:
        raise ValueError(f"Invalid PLY file (missing end_header): {path}")
    # Advance past newline after end_header
    nl = raw.find(b"\n", idx)
    header_end = nl + 1 if nl >= 0 else idx + len(end_marker)
    header_lines = raw[:header_end].decode("ascii", errors="strict").splitlines()
    if not header_lines or header_lines[0].strip() != "ply":
        raise ValueError(f"Invalid PLY header magic in {path}")

    fmt: Optional[str] = None
    vertex_count = 0
    in_vertex = False
    vertex_props: List[Tuple[str, str]] = []

    for line in header_lines[1:]:
        parts = line.strip().split()
        if not parts or parts[0] == "comment":
            continue
        if parts[0] == "format" and len(parts) >= 2:
            fmt = parts[1]
        elif parts[0] == "element":
            in_vertex = parts[1] == "vertex"
            if in_vertex:
                vertex_count = int(parts[2])
        elif parts[0] == "property" and in_vertex:
            if parts[1] == "list":
                raise ValueError("List properties on PLY vertex element are not supported")
            vertex_props.append((parts[1], parts[2]))

    if fmt is None:
        raise ValueError(f"PLY format line missing in {path}")
    prop_names = [name for _, name in vertex_props]
    for axis in ("x", "y", "z"):
        if axis not in prop_names:
            raise ValueError(f"PLY vertex missing required property {axis!r}")

    ix, iy, iz = prop_names.index("x"), prop_names.index("y"), prop_names.index("z")
    has_normals = all(k in prop_names for k in ("nx", "ny", "nz"))
    inx = prop_names.index("nx") if has_normals else -1
    iny = prop_names.index("ny") if has_normals else -1
    inz = prop_names.index("nz") if has_normals else -1

    body = raw[header_end:]
    normals: Optional[np.ndarray] = None

    if fmt == "ascii":
        text_lines = [ln.strip() for ln in body.decode("ascii", errors="replace").splitlines() if ln.strip()]
        if len(text_lines) < vertex_count:
            raise ValueError(f"PLY truncated: expected {vertex_count} vertices, got {len(text_lines)}")
        pts = np.empty((vertex_count, 3), dtype=np.float64)
        if has_normals:
            normals = np.empty((vertex_count, 3), dtype=np.float64)
        for i in range(vertex_count):
            toks = text_lines[i].split()
            pts[i, 0] = float(toks[ix])
            pts[i, 1] = float(toks[iy])
            pts[i, 2] = float(toks[iz])
            if normals is not None:
                normals[i, 0] = float(toks[inx])
                normals[i, 1] = float(toks[iny])
                normals[i, 2] = float(toks[inz])
    elif fmt in ("binary_little_endian", "binary_big_endian"):
        endian = "<" if fmt == "binary_little_endian" else ">"
        dt_fields = []
        for ptype, pname in vertex_props:
            if ptype not in _PLY_TYPE_MAP:
                raise ValueError(f"Unsupported PLY scalar type: {ptype!r}")
            code, _ = _PLY_TYPE_MAP[ptype]
            dt_fields.append((pname, endian + code))
        dtype = np.dtype(dt_fields)
        needed_bytes = vertex_count * dtype.itemsize
        if len(body) < needed_bytes:
            raise ValueError(f"Binary PLY truncated: expected {needed_bytes} bytes, got {len(body)}")
        arr = np.frombuffer(body[:needed_bytes], dtype=dtype, count=vertex_count)
        pts = np.column_stack(
            [arr["x"].astype(np.float64), arr["y"].astype(np.float64), arr["z"].astype(np.float64)]
        )
        if has_normals:
            normals = np.column_stack(
                [arr["nx"].astype(np.float64), arr["ny"].astype(np.float64), arr["nz"].astype(np.float64)]
            )
    else:
        raise ValueError(f"Unsupported PLY format: {fmt!r}")

    pts = pts * float(unit_scale_to_m)
    clean_pts, clean_n = _clean_finite(pts, normals)
    return PointCloud(
        points=clean_pts,
        normals=clean_n,
        source_format=f"ply:{fmt}",
        source_path=str(path),
        unit_scale_to_m=float(unit_scale_to_m),
        metadata={"vertex_count_raw": vertex_count, "properties": prop_names},
    )


def _read_las(path: Path, unit_scale_to_m: float = 1.0) -> PointCloud:
    import laspy

    las = laspy.read(str(path))
    pts = np.column_stack(
        [
            np.asarray(las.x, dtype=np.float64),
            np.asarray(las.y, dtype=np.float64),
            np.asarray(las.z, dtype=np.float64),
        ]
    ) * float(unit_scale_to_m)
    clean_pts, _ = _clean_finite(pts)
    return PointCloud(
        points=clean_pts,
        source_format="las",
        source_path=str(path),
        unit_scale_to_m=float(unit_scale_to_m),
        metadata={
            "point_format": int(las.header.point_format.id),
            "version": f"{las.header.version.major}.{las.header.version.minor}",
            "scales": [float(s) for s in las.header.scales],
            "offsets": [float(o) for o in las.header.offsets],
        },
    )


def _read_xyz(path: Path, unit_scale_to_m: float = 1.0) -> PointCloud:
    rows: List[Tuple[float, float, float]] = []
    for ln in path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = ln.strip()
        if not s or s.startswith("#") or s.startswith("//"):
            continue
        toks = s.replace(",", " ").split()
        if len(toks) < 3:
            continue
        try:
            rows.append((float(toks[0]), float(toks[1]), float(toks[2])))
        except ValueError:
            continue  # skip header row
    if not rows:
        raise ValueError(f"No valid 3D coordinates found in {path}")
    pts = np.asarray(rows, dtype=np.float64) * float(unit_scale_to_m)
    clean_pts, _ = _clean_finite(pts)
    return PointCloud(
        points=clean_pts,
        source_format="xyz",
        source_path=str(path),
        unit_scale_to_m=float(unit_scale_to_m),
    )


def load_point_cloud(path: Path | str, unit_scale_to_m: float = 1.0) -> PointCloud:
    """Load a 3D point cloud from `.ply` (ASCII/binary), `.las`/`.laz`, or `.xyz`/`.pts`."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Point cloud file not found: {p}")
    ext = p.suffix.lower()
    if ext == ".ply":
        return _read_ply(p, unit_scale_to_m=unit_scale_to_m)
    if ext in (".las", ".laz"):
        return _read_las(p, unit_scale_to_m=unit_scale_to_m)
    if ext in (".xyz", ".pts", ".csv", ".txt"):
        return _read_xyz(p, unit_scale_to_m=unit_scale_to_m)
    if ext == ".e57":
        try:
            import pye57  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "E57 ingestion requires optional `pye57` package; convert to .ply/.las or install pye57."
            ) from exc
        e57 = pye57.E57(str(p))
        data = e57.read_scan(0, ignore_missing_fields=True)
        pts = np.column_stack([data["cartesianX"], data["cartesianY"], data["cartesianZ"]]) * float(
            unit_scale_to_m
        )
        clean_pts, _ = _clean_finite(pts)
        return PointCloud(
            points=clean_pts,
            source_format="e57",
            source_path=str(p),
            unit_scale_to_m=float(unit_scale_to_m),
        )
    raise ValueError(f"Unsupported point cloud extension: {ext!r}")


def write_ply(points_xyz: np.ndarray, out_path: Path | str, binary: bool = False) -> Path:
    """Write a float64/float32 `.ply` point cloud (ASCII or binary little-endian)."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    pts, _ = _clean_finite(points_xyz)
    if not binary:
        lines = [
            "ply",
            "format ascii 1.0",
            f"element vertex {len(pts)}",
            "property float x",
            "property float y",
            "property float z",
            "end_header",
        ]
        for p in pts:
            lines.append(f"{p[0]:.6f} {p[1]:.6f} {p[2]:.6f}")
        out.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return out

    header = (
        "ply\n"
        "format binary_little_endian 1.0\n"
        f"element vertex {len(pts)}\n"
        "property double x\n"
        "property double y\n"
        "property double z\n"
        "end_header\n"
    ).encode("ascii")
    payload = b"".join(struct.pack("<ddd", float(p[0]), float(p[1]), float(p[2])) for p in pts)
    out.write_bytes(header + payload)
    return out


def write_las(points_xyz: np.ndarray, out_path: Path | str) -> Path:
    """Write a standard LAS 1.2 point cloud using `laspy` (BSD-2-Clause)."""
    import laspy

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    pts, _ = _clean_finite(points_xyz)
    header = laspy.LasHeader(point_format=0, version="1.2")
    header.scales = np.array([0.0001, 0.0001, 0.0001], dtype=np.float64)
    header.offsets = pts.min(axis=0) if len(pts) else np.zeros(3, dtype=np.float64)
    las = laspy.LasData(header)
    las.x = pts[:, 0]
    las.y = pts[:, 1]
    las.z = pts[:, 2]
    las.write(str(out))
    return out
