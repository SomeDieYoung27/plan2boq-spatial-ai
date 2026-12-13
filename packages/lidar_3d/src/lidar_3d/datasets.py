"""Real public & external LiDAR dataset ingestion harness with strict site-split hygiene,
metadata capture, and capability-gated metric enforcement.

Ensures every external dataset (e.g., S3DIS, ScanNet++, open industrial terrestrial scans)
records units, CRS/coordinate-system metadata, acquisition sensor, survey control status,
and license, and is ONLY used for metrics its ground truth actually supports.
"""
from __future__ import annotations

import argparse
import json
import math
import time
import tracemalloc
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, List, Literal, Optional, Tuple

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .fitting import extract_cylinders_ransac, extract_planes_ransac
from .io import PointCloud, load_point_cloud
from .preprocess import (
    detect_storey_elevations,
    estimate_normals,
    statistical_outlier_removal,
    voxel_downsample,
)

DISALLOWED_LICENSES = ("agpl", "gpl")


class PublicScanSiteRecord(BaseModel):
    """Strict metadata contract for one external/public LiDAR site scan."""

    model_config = ConfigDict(extra="forbid")

    site_id: str = Field(min_length=1)
    dataset_name: str = Field(min_length=1)
    split: Literal["dev", "eval"]
    scan_path: str = Field(min_length=1)
    source_format: Literal["ply", "las", "xyz", "s3dis_txt"]
    unit_scale_to_m: float = 1.0
    coordinate_system: str = Field(min_length=1)
    acquisition_sensor: str = Field(min_length=1)
    sensor_tier: Literal["visual", "calibrated", "survey_controlled"]
    has_survey_control: bool = False
    survey_control_residual_mm: Optional[float] = None
    design_ifc_path: Optional[str] = None
    has_ground_truth_deviations: bool = False
    has_asset_identity_labels: bool = False
    license: str = Field(min_length=1)
    notes: str = ""

    @field_validator("unit_scale_to_m")
    @classmethod
    def _validate_scale(cls, v: float) -> float:
        if not math.isfinite(v) or v <= 0.0:
            raise ValueError(f"unit_scale_to_m must be finite and positive, got {v}")
        return float(v)

    @field_validator("survey_control_residual_mm")
    @classmethod
    def _validate_residual(cls, v: Optional[float]) -> Optional[float]:
        if v is not None and (not math.isfinite(v) or v < 0.0):
            raise ValueError(f"survey_control_residual_mm must be finite and >= 0, got {v}")
        return v

    @field_validator("license")
    @classmethod
    def _validate_license(cls, v: str) -> str:
        low = v.lower()
        if any(bad in low for bad in DISALLOWED_LICENSES) and "lgpl" not in low:
            raise ValueError(f"Disallowed copyleft dataset license: {v!r}")
        return v

    @model_validator(mode="after")
    def _validate_control_consistency(self) -> "PublicScanSiteRecord":
        if self.survey_control_residual_mm is not None and not self.has_survey_control:
            raise ValueError("survey_control_residual_mm cannot be supplied when has_survey_control is False")
        return self

    def metric_capabilities(self) -> Tuple[List[str], Dict[str, str]]:
        """Return `(supported_metrics, blocked_metrics_with_reasons)` for honest reporting."""
        supported = [
            "plane_geometry_extraction",
            "cylinder_geometry_extraction",
            "storey_elevation_detection",
            "runtime_and_memory",
        ]
        blocked: Dict[str, str] = {}

        if self.design_ifc_path is not None and self.has_survey_control:
            supported.append("design_registration_accuracy")
        else:
            blocked["design_registration_accuracy"] = (
                "Requires both a matched design_ifc_path and independent survey_control."
            )

        if (
            self.design_ifc_path is not None
            and self.has_ground_truth_deviations
            and self.has_survey_control
            and self.sensor_tier == "survey_controlled"
        ):
            supported.append("installation_deviation_recall")
        else:
            blocked["installation_deviation_recall"] = (
                "Requires matched design_ifc_path, survey_controlled sensor tier, survey control, "
                "and independently measured ground-truth installation deviations."
            )

        if self.design_ifc_path is not None and self.has_asset_identity_labels:
            supported.append("asset_identity_assignment_accuracy")
        else:
            blocked["asset_identity_assignment_accuracy"] = (
                "Requires matched design_ifc_path and ground-truth asset_identity_labels."
            )

        return supported, blocked


class PublicScanDatasetManifest(BaseModel):
    """Collection of external/public LiDAR sites with strict site-level split isolation."""

    model_config = ConfigDict(extra="forbid")

    manifest_version: str = "1.0"
    description: str = ""
    sites: List[PublicScanSiteRecord] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_disjoint_sites(self) -> "PublicScanDatasetManifest":
        seen_ids: Dict[str, str] = {}
        seen_paths: Dict[str, str] = {}
        for site in self.sites:
            if site.site_id in seen_ids:
                raise ValueError(
                    f"Duplicate site_id {site.site_id!r} across splits ({seen_ids[site.site_id]} vs {site.split}); "
                    "sites must remain strictly disjoint across dev and eval splits."
                )
            seen_ids[site.site_id] = site.split
            norm_path = str(Path(site.scan_path).as_posix()).lower()
            if norm_path in seen_paths:
                raise ValueError(
                    f"Duplicate scan_path {site.scan_path!r} reused across sites; "
                    "never leak the same physical scan across dev and eval splits."
                )
            seen_paths[norm_path] = site.site_id
        return self


@dataclass(frozen=True)
class PublicSiteDiagnosticReport:
    site_id: str
    dataset_name: str
    split: str
    coordinate_system: str
    acquisition_sensor: str
    sensor_tier: str
    unit_scale_to_m: float
    raw_point_count: int
    cleaned_point_count: int
    storey_elevations_m: List[float]
    planes_extracted: int
    cylinders_fitted: int
    supported_metrics: List[str]
    blocked_metrics: Dict[str, str]
    runtime_ms: float
    peak_memory_mb: float


def load_s3dis_txt(path: Path, unit_scale_to_m: float = 1.0) -> PointCloud:
    """Load an S3DIS-style space-delimited ASCII point cloud (`X Y Z [R G B]`)."""
    raw = np.loadtxt(str(path), dtype=np.float64)
    if raw.ndim == 1:
        raw = raw.reshape(1, -1)
    if raw.shape[1] < 3:
        raise ValueError(f"S3DIS/ASCII point cloud {path} must have at least 3 columns (X Y Z)")
    pts = raw[:, :3] * float(unit_scale_to_m)
    has_rgb = raw.shape[1] >= 6
    return PointCloud(
        points=pts,
        source_format="s3dis_txt",
        source_path=str(path),
        unit_scale_to_m=float(unit_scale_to_m),
        metadata={"has_rgb": has_rgb, "columns": int(raw.shape[1])},
    )


def load_public_site_cloud(record: PublicScanSiteRecord, base_dir: Path) -> PointCloud:
    """Load a public site scan respecting its declared format and unit scale."""
    scan_file = Path(record.scan_path)
    if not scan_file.is_absolute():
        scan_file = (base_dir / scan_file).resolve()
    if not scan_file.exists():
        raise FileNotFoundError(f"Public scan file not found: {scan_file}")
    if record.source_format == "s3dis_txt":
        return load_s3dis_txt(scan_file, unit_scale_to_m=record.unit_scale_to_m)
    return load_point_cloud(scan_file, unit_scale_to_m=record.unit_scale_to_m)


def evaluate_public_site_geometry(
    record: PublicScanSiteRecord,
    base_dir: Path,
    voxel_size_m: float = 0.02,
    seed: int = 42,
) -> PublicSiteDiagnosticReport:
    """Run capability-gated geometric perception diagnostics on a public/external LiDAR site."""
    supported, blocked = record.metric_capabilities()
    tracemalloc.start()
    t0 = time.perf_counter()

    cloud = load_public_site_cloud(record, base_dir)
    pts = cloud.points
    if voxel_size_m > 0.0 and len(pts) > 500:
        pts = voxel_downsample(pts, voxel_size_m=voxel_size_m)
    if len(pts) >= 24:
        pts, _ = statistical_outlier_removal(pts, nb_neighbors=min(16, len(pts) - 1), std_ratio=2.0)

    nrm = estimate_normals(pts, k=min(16, max(3, len(pts) - 1)))
    eff_plane_min = min(120, max(35, len(pts) // 60))
    planes, rem_idx = extract_planes_ransac(pts, normals=nrm, min_inliers=eff_plane_min, seed=seed)
    cyls, _ = extract_cylinders_ransac(pts[rem_idx], normals=None, min_inliers=50, seed=seed)
    elevs = detect_storey_elevations(pts)

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    return PublicSiteDiagnosticReport(
        site_id=record.site_id,
        dataset_name=record.dataset_name,
        split=record.split,
        coordinate_system=record.coordinate_system,
        acquisition_sensor=record.acquisition_sensor,
        sensor_tier=record.sensor_tier,
        unit_scale_to_m=record.unit_scale_to_m,
        raw_point_count=cloud.point_count,
        cleaned_point_count=len(pts),
        storey_elevations_m=elevs,
        planes_extracted=len(planes),
        cylinders_fitted=len(cyls),
        supported_metrics=supported,
        blocked_metrics=blocked,
        runtime_ms=round(elapsed_ms, 2),
        peak_memory_mb=round(peak_bytes / (1024.0 * 1024.0), 3),
    )


def run_public_dataset_manifest(
    manifest_path: Path,
    out_dir: Optional[Path] = None,
    voxel_size_m: float = 0.02,
) -> Dict[str, object]:
    """Load, validate, and run capability-gated diagnostics across a public LiDAR manifest."""
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest = PublicScanDatasetManifest.model_validate(raw)
    base_dir = manifest_path.parent
    reports = [
        evaluate_public_site_geometry(site, base_dir=base_dir, voxel_size_m=voxel_size_m)
        for site in manifest.sites
    ]
    payload = {
        "manifest_version": manifest.manifest_version,
        "description": manifest.description,
        "dev_sites": [asdict(r) for r in reports if r.split == "dev"],
        "eval_sites": [asdict(r) for r in reports if r.split == "eval"],
    }
    if out_dir is not None:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "public_lidar_report.json").write_text(
            json.dumps(payload, indent=2) + "\n", encoding="utf-8"
        )
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest and evaluate a public LiDAR dataset manifest")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=Path("outputs/benchmarks/public_lidar"))
    parser.add_argument("--voxel-size-m", type=float, default=0.02)
    args = parser.parse_args()
    summary = run_public_dataset_manifest(args.manifest, out_dir=args.out, voxel_size_m=args.voxel_size_m)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
