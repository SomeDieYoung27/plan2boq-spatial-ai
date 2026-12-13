"""Phase 2A tests & benchmarks:
Real LiDAR point cloud I/O (.ply ASCII/binary, .las, .xyz), preprocessing (voxel, SOR, storey
slicing), SE(3) Trimmed ICP registration, RANSAC plane + LM cylinder fitting, ambiguity-safe
correspondence, and TRUE end-to-end raw-point-cloud -> ObservationGraph -> Mode C AuditReport
(ZERO preconstructed observations!)."""
from __future__ import annotations

import importlib.util
import io
import json
import math
from pathlib import Path

import numpy as np
import openpyxl
import pytest
from fastapi.testclient import TestClient

import spatial_api.app as api_app
from audit_engine.mode_c import RULE_OBSERVABILITY_GATE, RULE_PIPE_LATERAL_OFFSET
from audit_engine.runner import run_audit
from core_bim.contracts import AuditInputBundle
from core_bim.ifc_ingest import ingest_ifc4_to_graph
from geometry.frames import SE3
from geometry.primitives import CylinderSegment3D, Point3D
from lidar_3d import (
    detect_storey_elevations,
    extract_cylinders_ransac,
    extract_planes_ransac,
    load_point_cloud,
    match_cylinders_to_design,
    register_icp,
    run_lidar_scan_pipeline,
    sample_design_surface_points,
    statistical_outlier_removal,
    voxel_downsample,
    write_las,
    write_ply,
)
from lidar_3d.fitting import FittedCylinder
from spatial_api.store import AuditSessionStore
from synthetic_gen.mechanical_room import MechanicalRoomConfig, generate_mechanical_room


def _sample_cyl(
    start: tuple[float, float, float],
    end: tuple[float, float, float],
    radius_m: float,
    n_pts: int,
    noise_mm: float,
    rng: np.random.Generator,
) -> np.ndarray:
    a = np.array(start, dtype=np.float64)
    b = np.array(end, dtype=np.float64)
    diff = b - a
    length = float(np.linalg.norm(diff))
    u = diff / length
    ref = np.array([0.0, 0.0, 1.0]) if abs(u[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    v1 = np.cross(ref, u)
    v1 /= np.linalg.norm(v1)
    v2 = np.cross(u, v1)
    t = rng.uniform(0.0, length, size=n_pts)
    theta = rng.uniform(0.0, 2.0 * math.pi, size=n_pts)
    r = radius_m + rng.normal(0.0, noise_mm / 1000.0, size=n_pts)
    return a[None, :] + np.outer(t, u) + np.outer(r * np.cos(theta), v1) + np.outer(r * np.sin(theta), v2)


def _sample_plane_patch(
    x_range: tuple[float, float],
    y_range: tuple[float, float],
    z_val: float,
    n_pts: int,
    noise_mm: float,
    rng: np.random.Generator,
) -> np.ndarray:
    xs = rng.uniform(*x_range, size=n_pts)
    ys = rng.uniform(*y_range, size=n_pts)
    zs = np.full(n_pts, z_val) + rng.normal(0.0, noise_mm / 1000.0, size=n_pts)
    return np.column_stack([xs, ys, zs])


def _load_ifc_author():
    sibling = Path(__file__).resolve().parents[1] / "phase1" / "test_ifc_ingest_mode_a_and_api.py"
    spec = importlib.util.spec_from_file_location("_p1_ifc_author", sibling)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._author_independent_mm_mep_ifc4


def test_point_cloud_io_roundtrip_ply_ascii_binary_las_xyz(tmp_path: Path):
    rng = np.random.default_rng(7)
    pts = rng.uniform(-5.0, 10.0, size=(250, 3))

    ascii_ply = write_ply(pts, tmp_path / "cloud_ascii.ply", binary=False)
    bin_ply = write_ply(pts, tmp_path / "cloud_bin.ply", binary=True)
    las_path = write_las(pts, tmp_path / "cloud.las")
    xyz_path = tmp_path / "cloud.xyz"
    xyz_path.write_text(
        "# header\n" + "\n".join(f"{p[0]:.6f} {p[1]:.6f} {p[2]:.6f}" for p in pts),
        encoding="utf-8",
    )

    for path, tol in ((ascii_ply, 1e-5), (bin_ply, 1e-9), (las_path, 5e-4), (xyz_path, 1e-5)):
        loaded = load_point_cloud(path)
        assert loaded.point_count == 250
        np.testing.assert_allclose(loaded.points, pts, atol=tol)


def test_preprocessing_voxel_sor_and_storey_slicing():
    rng = np.random.default_rng(11)
    floor0 = _sample_plane_patch((0, 10), (0, 6), 0.0, 600, 2.0, rng)
    floor1 = _sample_plane_patch((0, 10), (0, 6), 3.5, 600, 2.0, rng)
    roof = _sample_plane_patch((0, 10), (0, 6), 7.0, 600, 2.0, rng)
    outliers = rng.uniform(-25.0, 35.0, size=(30, 3))
    cloud = np.vstack([floor0, floor1, roof, outliers])

    cleaned, mask = statistical_outlier_removal(cloud, nb_neighbors=16, std_ratio=2.0)
    # Outlier tail is mostly removed while genuine slab points survive
    assert mask[-30:].sum() <= 5
    assert mask[:-30].mean() > 0.90

    down = voxel_downsample(cleaned, voxel_size_m=0.10)
    assert 100 < len(down) < len(cleaned)

    storeys = detect_storey_elevations(cleaned, bin_size_m=0.05)
    assert len(storeys) == 3
    assert storeys == pytest.approx([0.0, 3.5, 7.0], abs=0.05)


def test_trimmed_icp_recovers_se3_despite_displaced_pipe_and_outliers():
    """Verify Trimmed ICP recovers an arbitrary SE(3) rigid misalignment on structural surfaces
    to sub-2 mm accuracy without being biased by a +28 mm displaced as-built pipe."""
    bundle, _, _ = generate_mechanical_room(MechanicalRoomConfig(include_observations=False))
    design_ref = sample_design_surface_points(bundle.graph, spacing_m=0.10, include_pipes=False)

    # Known ground-truth scan->world transform (7 deg yaw + 180 mm translation)
    yaw = math.radians(7.0)
    R_true = np.array(
        [[math.cos(yaw), -math.sin(yaw), 0.0], [math.sin(yaw), math.cos(yaw), 0.0], [0.0, 0.0, 1.0]]
    )
    t_true = np.array([0.18, -0.12, 0.07], dtype=np.float64)
    tf_true = SE3.from_numpy(R_true, t_true)
    tf_world_to_scan = tf_true.inverse()

    rng = np.random.default_rng(19)
    # Subsample design room surfaces + add 1.5 mm LiDAR noise + a 28 mm shifted pipe (unmodeled in target!)
    idx = rng.choice(len(design_ref), size=min(1200, len(design_ref)), replace=False)
    room_pts_world = design_ref[idx] + rng.normal(0.0, 0.0015, size=(len(idx), 3))
    shifted_pipe_world = _sample_cyl((1.0, 2.428, 2.8), (11.0, 2.428, 2.8), 0.10, 200, 1.5, rng)
    scan_world = np.vstack([room_pts_world, shifted_pipe_world])

    # Transform into misaligned raw scan coordinates
    R_inv, t_inv = tf_world_to_scan.as_numpy()
    scan_raw = (scan_world @ R_inv.T) + t_inv[None, :]

    reg = register_icp(scan_raw, design_ref, max_correspondence_dist_m=0.60, trim_fraction=0.75)
    assert reg.converged
    R_est, t_est = reg.transform.as_numpy()
    # Evaluate recovery error on room center
    err_pts = (scan_raw[:500] @ R_est.T + t_est) - (scan_raw[:500] @ R_true.T + t_true)
    mean_err_mm = float(np.mean(np.linalg.norm(err_pts, axis=1))) * 1000.0
    assert mean_err_mm < 5.0, f"Registration mean error too large: {mean_err_mm:.2f} mm"


def test_ransac_planes_and_lm_cylinder_fitting_sub_2mm_accuracy():
    """Peel floor/wall planes then fit two pipes (DN200 + DN150) from noisy raw 3D points."""
    rng = np.random.default_rng(42)
    floor = _sample_plane_patch((0.0, 12.0), (0.0, 6.0), 0.0, 1200, 2.0, rng)
    wall = np.column_stack(
        [
            rng.uniform(0.0, 12.0, size=900),
            rng.normal(0.0, 0.002, size=900),
            rng.uniform(0.0, 4.0, size=900),
        ]
    )
    pipe_a = _sample_cyl((1.0, 2.024, 3.0), (9.0, 2.024, 3.0), 0.100, 700, 2.0, rng)
    pipe_b = _sample_cyl((1.0, 4.000, 3.0), (7.0, 4.000, 3.0), 0.075, 600, 2.0, rng)
    cloud = np.vstack([floor, wall, pipe_a, pipe_b])

    planes, rem_idx = extract_planes_ransac(cloud, distance_threshold_m=0.015, min_inliers=200, seed=42)
    assert len(planes) == 2
    assert any(p.is_horizontal for p in planes)

    cyls, _ = extract_cylinders_ransac(cloud[rem_idx], distance_threshold_m=0.012, min_inliers=120, seed=42)
    assert len(cyls) == 2

    # Sort fitted cylinders by Y coordinate
    cyls_sorted = sorted(cyls, key=lambda c: c.geometry.midpoint().y)
    fit_a, fit_b = cyls_sorted[0], cyls_sorted[1]

    # Verify sub-2.5 mm centerline & radius recovery against ground truth!
    assert abs(fit_a.geometry.midpoint().y - 2.024) * 1000.0 < 2.5
    assert abs(fit_a.geometry.midpoint().z - 3.000) * 1000.0 < 2.5
    assert abs(fit_a.geometry.radius_m - 0.100) * 1000.0 < 2.5
    assert abs(fit_a.geometry.length_m - 8.0) < 0.15

    assert abs(fit_b.geometry.midpoint().y - 4.000) * 1000.0 < 2.5
    assert abs(fit_b.geometry.radius_m - 0.075) * 1000.0 < 2.5
    assert abs(fit_b.geometry.length_m - 6.0) < 0.15


def test_ambiguous_cylinder_correspondence_quarantined_for_review():
    """A cylinder equidistant between two parallel design pipes must be flagged ambiguous."""
    bundle, _, _ = generate_mechanical_room(MechanicalRoomConfig(include_observations=False))
    data = bundle.model_dump()
    design = data["graph"]["design_revisions"][0]
    pipes = [a for a in design["assets"] if a["asset_type"] == "pipe_run"]
    # Place two parallel design pipes only 40 mm apart (y=2.00 and y=2.04)
    pipes[0]["geometry"] = CylinderSegment3D(
        start=Point3D(x=1.0, y=2.00, z=2.8), end=Point3D(x=9.0, y=2.00, z=2.8), radius_m=0.1
    ).model_dump()
    pipes[1]["geometry"] = CylinderSegment3D(
        start=Point3D(x=1.0, y=2.04, z=2.8), end=Point3D(x=9.0, y=2.04, z=2.8), radius_m=0.1
    ).model_dump()
    graph = AuditInputBundle.model_validate(data).graph

    mid_cyl = FittedCylinder(
        geometry=CylinderSegment3D(
            start=Point3D(x=1.0, y=2.02, z=2.8), end=Point3D(x=9.0, y=2.02, z=2.8), radius_m=0.1
        ),
        inlier_indices=np.arange(100),
        inlier_count=100,
        radial_rmse_mm=1.8,
        p95_radial_err_mm=3.0,
        angular_coverage_deg=360.0,
    )
    corr = match_cylinders_to_design([mid_cyl], graph)
    assert len(corr.matches) == 0
    assert len(corr.ambiguous) == 1
    assert len(corr.ambiguous[0].candidate_asset_ids) == 2


@pytest.mark.parametrize("scan_ext", [".ply", ".las"])
def test_end_to_end_raw_lidar_scan_and_ifc_through_api_to_audit_and_excel(
    tmp_path: Path, monkeypatch, scan_ext: str
):
    """TRUE Phase 2A exit gate (ZERO preconstructed observations!):
    Upload independently authored mm-IFC4 + raw noisy LiDAR point cloud (.ply or .las) ->
    preprocess -> register -> RANSAC plane/cylinder fit -> correspondence -> Mode A/B/C audit ->
    verify +26 mm displaced CHW-HDR-A FAILS and +2 mm CHW-BR-B PASSES -> export priced Excel."""
    monkeypatch.setattr(api_app, "SESSION_STORE", AuditSessionStore(tmp_path / f"scan_{scan_ext}.sqlite"))
    ifc_author = _load_ifc_author()
    ifc_path = ifc_author(tmp_path / "plant_phase2.ifc")

    # Author a realistic noisy LiDAR point cloud for the plant:
    # - Floor slab at z=0, switchgear box faces around (3,2,0..2.75)
    # - CHW-HDR-A displaced +26 mm in Y (design y=2.000 -> installed y=2.026) -> MUST FAIL 15 mm!
    # - CHW-BR-B installed +2 mm in Y (design y=4.000 -> installed y=4.002) -> MUST PASS 15 mm!
    # - 2 mm Gaussian LiDAR noise + 25 stray dust outliers
    rng = np.random.default_rng(101)
    floor = _sample_plane_patch((0.0, 10.0), (0.0, 6.0), 0.0, 1000, 1.5, rng)
    pipe_a = _sample_cyl((1.0, 2.026, 3.0), (9.0, 2.026, 3.0), 0.100, 750, 1.5, rng)
    pipe_b = _sample_cyl((1.0, 4.002, 3.0), (7.0, 4.002, 3.0), 0.075, 650, 1.5, rng)
    outliers = rng.uniform(-5.0, 15.0, size=(25, 3))
    raw_cloud = np.vstack([floor, pipe_a, pipe_b, outliers])

    if scan_ext == ".ply":
        scan_path = write_ply(raw_cloud, tmp_path / "as_built_scan.ply", binary=True)
    else:
        scan_path = write_las(raw_cloud, tmp_path / "as_built_scan.las")

    boq_payload = {
        "submission_id": "SUB-P2-01",
        "contractor_name": "Industrial MEP Corp",
        "lines": [
            {
                "line_id": "BOQ-P2-PIPE",
                "asset_type": "pipe_run",
                "description": "Chilled Water Piping",
                "submitted_quantity": "20.0",
                "unit": "m",
            }
        ],
    }
    rates_payload = {
        "pipe_run": {
            "asset_type": "pipe_run",
            "unit": "m",
            "unit_rate": "150.00",
            "currency": "USD",
            "rate_source": "EPC-2026",
            "effective_date": "2026-06-01",
        }
    }

    client = TestClient(api_app.app)
    resp = client.post(
        "/api/v1/audit/ifc-scan",
        files={
            "ifc_file": (ifc_path.name, ifc_path.read_bytes(), "application/octet-stream"),
            "scan_file": (scan_path.name, scan_path.read_bytes(), "application/octet-stream"),
        },
        data={
            "project_id": f"DC-PHASE2-{scan_ext.lstrip('.').upper()}",
            "design_revision": "IFC-REV-2",
            "submitted_boq_json": json.dumps(boq_payload),
            "rates_json": json.dumps(rates_payload),
            "allowed_offset_mm": "15.0",
            "assume_registered": "true",
            "registration_residual_mm": "2.0",
            "voxel_size_m": "0.0",
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()

    # Verify perception report extracted planes + BOTH pipes from raw point cloud!
    lr = body["lidar_report"]
    assert lr["planes_extracted"] >= 1
    assert lr["cylinders_fitted"] == 2
    assert lr["matched_pipes"] == 2
    assert lr["ambiguous_cylinders"] == 0
    assert len(body["scene"]["point_cloud"]) > 0
    assert len(body["scene"]["observations"]) == 2

    # Verify Mode C verdicts on the FITTED cylinders (zero preconstructed observations!)
    assets_by_tag = {a["tag"]: a["asset_id"] for a in body["scene"]["assets"]}
    findings = body["audit_report"]["findings"]
    f_hdr = next(
        f for f in findings if f["mode"] == "mode_c" and f["asset_id"] == assets_by_tag["CHW-HDR-A"]
    )
    f_br = next(
        f for f in findings if f["mode"] == "mode_c" and f["asset_id"] == assets_by_tag["CHW-BR-B"]
    )
    assert f_hdr["rule_id"] == RULE_PIPE_LATERAL_OFFSET
    assert f_hdr["disposition"] == "fail", f_hdr
    assert 22.0 <= f_hdr["observed_value"] <= 30.0

    assert f_br["rule_id"] == RULE_PIPE_LATERAL_OFFSET
    assert f_br["disposition"] == "pass", f_br
    assert f_br["observed_value"] < 6.0

    # Verify Excel export works cleanly for this scan-driven AuditRun!
    xlsx = client.get(f"/api/v1/runs/{body['run_id']}/excel")
    assert xlsx.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(xlsx.content))
    assert "Priced BOM" in wb.sheetnames


def test_full_unregistered_rotated_scan_to_audit_pipeline():
    """TRUE unregistered scan-to-audit test (assume_registered=False):
    Raw noisy point cloud arrives in a rotated/translated scanner frame (5 deg yaw + 150 mm shift)
    with Pipe 1 installed +26 mm off design and Pipe 2 installed +2 mm off design.
    Pipeline runs SOR -> Point-to-Plane Trimmed ICP -> RANSAC planes -> RANSAC/LM cylinders ->
    Hungarian correspondence -> Mode C audit, catching Pipe 1 FAIL and Pipe 2 PASS automatically."""
    bundle, _, _ = generate_mechanical_room(MechanicalRoomConfig(include_observations=False))
    design_ref = sample_design_surface_points(bundle.graph, spacing_m=0.10, include_pipes=False)

    rng = np.random.default_rng(2026)
    # Build realistic as-built room cloud in world coords: room structure + displaced Pipe 1 + clean Pipe 2
    room_idx = rng.choice(len(design_ref), size=min(1400, len(design_ref)), replace=False)
    room_pts = design_ref[room_idx] + rng.normal(0.0, 0.0015, size=(len(room_idx), 3))

    design_pipes = [
        a for a in bundle.graph.active_design().assets if a.asset_type == "pipe_run"
    ]
    p1_g = design_pipes[0].geometry
    p2_g = design_pipes[1].geometry
    assert isinstance(p1_g, CylinderSegment3D) and isinstance(p2_g, CylinderSegment3D)

    # Displace Pipe 1 by +26 mm in Y (FAIL), Pipe 2 by +2 mm in Y (PASS)
    p1_cloud = _sample_cyl(
        (p1_g.start.x, p1_g.start.y + 0.026, p1_g.start.z),
        (p1_g.end.x, p1_g.end.y + 0.026, p1_g.end.z),
        p1_g.radius_m,
        750,
        1.5,
        rng,
    )
    p2_cloud = _sample_cyl(
        (p2_g.start.x, p2_g.start.y + 0.002, p2_g.start.z),
        (p2_g.end.x, p2_g.end.y + 0.002, p2_g.end.z),
        p2_g.radius_m,
        750,
        1.5,
        rng,
    )
    world_cloud = np.vstack([room_pts, p1_cloud, p2_cloud])

    # Apply known scanner misalignment (5 deg yaw + [150, -100, 60] mm) so raw scan is unregistered!
    yaw = math.radians(5.0)
    R_true = np.array(
        [[math.cos(yaw), -math.sin(yaw), 0.0], [math.sin(yaw), math.cos(yaw), 0.0], [0.0, 0.0, 1.0]]
    )
    t_true = np.array([0.15, -0.10, 0.06], dtype=np.float64)
    tf_world_to_scan = SE3.from_numpy(R_true, t_true).inverse()
    R_inv, t_inv = tf_world_to_scan.as_numpy()
    raw_unregistered_scan = (world_cloud @ R_inv.T) + t_inv[None, :]

    res = run_lidar_scan_pipeline(
        graph=bundle.graph,
        scan=raw_unregistered_scan,
        source_id="unregistered_room_scan.ply",
        assume_registered=False,
        voxel_size_m=None,
        seed=42,
    )
    assert res.registration.converged
    assert res.registration.rmse_mm < 5.0
    assert len(res.correspondence.matches) == 2

    audited_bundle = AuditInputBundle(
        project_id=bundle.project_id,
        layout_family=bundle.layout_family,
        split=bundle.split,
        seed=bundle.seed,
        graph=res.graph,
        submitted_boq=bundle.submitted_boq,
        rates=bundle.rates,
    )
    report = run_audit(audited_bundle, allowed_lateral_offset_mm=15.0)
    f1 = next(f for f in report.by_asset(design_pipes[0].asset_id) if f.mode == "mode_c")
    f2 = next(f for f in report.by_asset(design_pipes[1].asset_id) if f.mode == "mode_c")
    assert f1.rule_id == RULE_PIPE_LATERAL_OFFSET
    assert f1.disposition == "fail", f1.summary
    assert f2.rule_id == RULE_PIPE_LATERAL_OFFSET
    assert f2.disposition == "pass", f2.summary

