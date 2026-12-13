"""Tests for Phase 2B public LiDAR dataset ingestion harness, split hygiene, S3DIS ASCII
loading, and honest metric capability gating."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from lidar_3d.datasets import (
    PublicScanDatasetManifest,
    PublicScanSiteRecord,
    run_public_dataset_manifest,
)
from lidar_3d.io import write_ply


def _write_s3dis_sample(path: Path) -> Path:
    rng = np.random.default_rng(77)
    floor = np.column_stack(
        [rng.uniform(0.0, 6.0, 700), rng.uniform(0.0, 4.0, 700), rng.normal(0.0, 0.002, 700)]
    )
    wall = np.column_stack(
        [rng.normal(0.0, 0.002, 500), rng.uniform(0.0, 4.0, 500), rng.uniform(0.2, 3.0, 500)]
    )
    t = rng.uniform(0.0, 2.0 * np.pi, 650)
    pipe = np.column_stack(
        [rng.uniform(0.8, 5.2, 650), 2.0 + 0.08 * np.cos(t), 2.4 + 0.08 * np.sin(t)]
    ) + rng.normal(0.0, 0.0015, (650, 3))
    xyz = np.vstack([floor, wall, pipe])
    rgb = np.full_like(xyz, 160.0)
    np.savetxt(str(path), np.hstack([xyz, rgb]), fmt="%.5f %.5f %.5f %.0f %.0f %.0f")
    return path


def test_public_manifest_rejects_site_leakage_and_copyleft_licenses():
    rec = PublicScanSiteRecord(
        site_id="s3dis_area1_office1",
        dataset_name="s3dis",
        split="dev",
        scan_path="area1/office1.txt",
        source_format="s3dis_txt",
        unit_scale_to_m=1.0,
        coordinate_system="local_s3dis_metric",
        acquisition_sensor="Matterport Camera",
        sensor_tier="calibrated",
        has_survey_control=False,
        license="Stanford Academic / Research",
    )
    supported, blocked = rec.metric_capabilities()
    assert "plane_geometry_extraction" in supported
    assert "cylinder_geometry_extraction" in supported
    assert "installation_deviation_recall" in blocked
    assert "design_registration_accuracy" in blocked

    # Duplicate site across dev & eval must fail validation immediately
    dup = rec.model_copy(update={"split": "eval", "scan_path": "area1/office2.txt"})
    with pytest.raises(ValidationError, match="disjoint"):
        PublicScanDatasetManifest(sites=[rec, dup])

    # AGPL/GPL dataset license rejected
    with pytest.raises(ValidationError, match="license"):
        PublicScanSiteRecord(**{**rec.model_dump(), "license": "AGPL-3.0"})


def test_public_lidar_manifest_runs_s3dis_and_ply_with_gated_metrics(tmp_path: Path):
    s3dis_path = _write_s3dis_sample(tmp_path / "area1_mech.txt")
    # Second disjoint eval site in mm PLY format
    rng = np.random.default_rng(88)
    floor_mm = np.column_stack(
        [rng.uniform(0.0, 5.0, 600), rng.uniform(0.0, 5.0, 600), rng.normal(0.0, 0.002, 600)]
    ) * 1000.0
    ply_path = write_ply(floor_mm, tmp_path / "area5_hall_mm.ply", binary=True)

    manifest_data = {
        "manifest_version": "1.0",
        "description": "Public LiDAR ingestion smoke manifest (dev vs eval disjoint sites)",
        "sites": [
            {
                "site_id": "s3dis_area1_mech",
                "dataset_name": "s3dis",
                "split": "dev",
                "scan_path": s3dis_path.name,
                "source_format": "s3dis_txt",
                "unit_scale_to_m": 1.0,
                "coordinate_system": "local_site_metric",
                "acquisition_sensor": "Matterport Pro",
                "sensor_tier": "calibrated",
                "has_survey_control": False,
                "license": "MIT",
            },
            {
                "site_id": "open_area5_hall",
                "dataset_name": "open_terrestrial",
                "split": "eval",
                "scan_path": ply_path.name,
                "source_format": "ply",
                "unit_scale_to_m": 0.001,
                "coordinate_system": "local_site_mm",
                "acquisition_sensor": "Leica BLK360",
                "sensor_tier": "survey_controlled",
                "has_survey_control": True,
                "survey_control_residual_mm": 2.0,
                "license": "CC-BY-4.0",
            },
        ],
    }
    manifest_file = tmp_path / "manifest.json"
    manifest_file.write_text(json.dumps(manifest_data), encoding="utf-8")

    out = run_public_dataset_manifest(manifest_file, out_dir=tmp_path / "out", voxel_size_m=0.015)
    assert (tmp_path / "out" / "public_lidar_report.json").exists()
    assert len(out["dev_sites"]) == 1
    assert len(out["eval_sites"]) == 1

    dev0 = out["dev_sites"][0]
    assert dev0["planes_extracted"] >= 2
    assert dev0["cylinders_fitted"] >= 1
    assert "installation_deviation_recall" in dev0["blocked_metrics"]

    eval0 = out["eval_sites"][0]
    assert eval0["planes_extracted"] >= 1
    assert "installation_deviation_recall" in eval0["blocked_metrics"]  # no design_ifc_path!
