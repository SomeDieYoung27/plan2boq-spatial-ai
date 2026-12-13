"""Additional acceptance probes for 9f138bc. Run from the repository root.

See the accompanying review for the proposed sign-off and scoring policies.
All point sets are synthetic. No weights, customer data or network needed.
"""
from pathlib import Path
import runpy

import numpy as np
import pytest

import benchmarks.perception.lidar_benchmark as bm
import spatial_api.app as api
from audit_engine.mode_c import run_mode_c
from geometry.frames import SE3
from geometry.primitives import CylinderSegment3D, Point3D
from lidar_3d.pipeline import run_lidar_scan_pipeline
from lidar_3d.registration import (
    check_pose_observability, evaluate_surface_residual, register_icp,
)
from spatial_api.store import AuditSessionStore

old = runpy.run_path(str(Path("docs/reviews/phase-1.3-and-2a/test_phase2a_independent.py")))


def corner():
    pts = bm._sample_analytical_room_planes(10, 6, 4, np.random.default_rng(412))
    normals = np.repeat([[0., 0., 1.], [1., 0., 0.], [0., 1., 0.]], [900, 500, 500], axis=0)
    return pts, normals


@pytest.mark.parametrize("shape", ["floor", "parallel", "corridor", "closed_cylinder", "corner"])
def test_pose_null_spaces(shape):
    pts, n = corner()
    if shape == "floor":
        pts, n = pts[:900], n[:900]
    elif shape == "parallel":
        pts, n = pts[:900].copy(), n[:900].copy()
        pts[450:, 2] += 3.
        n[450:] *= -1
    elif shape == "corridor":
        pts, n = pts[:1400], n[:1400]
    elif shape == "closed_cylinder":
        # End caps constrain z. Rotation around z remains unconstrained even
        # with a full-rank translation normal matrix.
        t = np.linspace(0., 2*np.pi, 120, endpoint=False)
        radial = np.column_stack([np.cos(t), np.sin(t), np.zeros_like(t)])
        pts = np.vstack([radial+[0,0,z] for z in (-1., 0., 1.)] +
                        [.7*radial+[0,0,z] for z in (-1., 1.)])
        n = np.vstack([radial]*3 + [np.tile([0,0,z], (120,1)) for z in (-1,1)])
        assert np.linalg.matrix_rank(n.T @ n) == 3
    ok, ratio = check_pose_observability(pts, n)
    assert bool(ok) == (shape == "corner"), ratio


@pytest.mark.parametrize("method", ["probe", "icp"])
def test_no_compatible_normals(method):
    # Isolate normal filtering. Point locations coincide but every supplied
    # source normal is orthogonal to the paired target normal.
    pts, target = corner()
    src = np.roll(target, 1, axis=1)
    assert np.allclose((src * target).sum(axis=1), 0.)
    if method == "probe":
        rmse, _, _, count, observable, _ = evaluate_surface_residual(
            pts, pts, target, source_normals=src)
        assert rmse is None and count == 0 and not observable
    else:
        r = register_icp(pts, pts, source_normals=src, target_normals=target)
        assert not r.pose_observable, (r.inlier_count, r.rmse_mm, r.fitness)


def cylinder(y, radius=.1, start=1., end=9.):
    return CylinderSegment3D(start=Point3D(x=start, y=y, z=2.8),
                             end=Point3D(x=end, y=y, z=2.8), radius_m=radius)


@pytest.mark.parametrize("seeded", [True, False])
def test_symmetric_room_requires_global_orientation_evidence(seeded):
    # Rectangular room has two equally valid local optima 180 degrees apart.
    design = bm._make_site_graph("rot", 10, 6, 4, [("p", cylinder(2.985))])
    world = np.vstack([corner()[0], old["pipe"](3.015)])
    truth = SE3.from_translation_yaw(10, 6, 0, np.pi)
    rotation, translation = truth.as_numpy()
    scan = (world - translation) @ rotation
    r = run_lidar_scan_pipeline(design, scan, init_transform=truth if seeded else None)
    finding, = run_mode_c(r.graph)
    if seeded:
        assert finding.disposition == "fail" and abs(finding.observed_value - 30.) < 2.
    else:
        assert finding.disposition != "pass", (r.summary_dict(), finding.summary)


def rack(swapped=False, shift=0., spacing=.08, collinear=False):
    rng = np.random.default_rng(1734)
    design = ([cylinder(2.4, .03, 1, 4), cylinder(2.4, .03, 6, 9)] if collinear
              else [cylinder(2.4, .03), cylinder(2.4 + spacing, .03)])
    installed = [cylinder(c.start.y + shift, .03, c.start.x, c.end.x) for c in design]
    graph = bm._make_site_graph("TEST", 10, 6, 4, list(zip(["a", "b"], design)))
    raw = np.vstack([bm._sample_analytical_room_planes(10, 6, 4, rng, False)] +
                    [bm._sample_analytical_cyl(c, 800, 1., 360., rng) for c in installed])
    # Change the reference identity only. An ID-blind geometric fit receives the
    # same XYZ. This specifically tests scoring against known identities.
    if swapped:
        installed.reverse()
    truth = [bm.InstalledPipeTruth(a, c, v, abs(c.start.y-v.start.y)*1000, True)
             for a, c, v in zip(["a", "b"], design, installed)]
    return bm.SiteScenario("control", "eval", "control", graph, raw, SE3.identity(),
                           truth, True, 1.)


@pytest.mark.parametrize("case", ["parallel", "collinear", "shifted"])
def test_planted_identity_swaps(case):
    scenario = rack(True, .03, .35) if case == "shifted" else rack(True, collinear=case == "collinear")
    result = bm.evaluate_scenario(scenario)
    assert result.matched_pipes == 2
    assert result.wrong_asset_assignments == 2, result
    assert result.cylinder_recall_scanned == 0.
    assert result.caught_violations == 0, result


@pytest.mark.parametrize("spacing", [.08, .35])
def test_both_rack_neighbors_visible(spacing):
    result = bm.evaluate_scenario(rack(spacing=spacing))
    assert result.wrong_asset_assignments == 0 and result.matched_pipes == 2
    # Apply the existing automatic-site quality targets to the rack.
    assert result.axis_offset_mae_mm < 3 and result.radius_mae_mm < 2.5, (
        result.cylinders_fitted, result.axis_offset_mae_mm, result.radius_mae_mm)


@pytest.fixture
def upload(tmp_path, monkeypatch):
    return old["upload"].__wrapped__(tmp_path, monkeypatch)


@pytest.mark.parametrize("field,value", [
    ("unit_scale_to_m", "nan"), ("unit_scale_to_m", "0"),
    ("allowed_offset_mm", "0.999"), ("allowed_offset_mm", "100.01"),
    ("registration_residual_mm", "-0.1"), ("registration_residual_mm", "inf"),
    ("voxel_size_m", "-0.01"), ("voxel_size_m", "nan"),
])
def test_invalid_metadata_precedes_parse(upload, field, value):
    client, _, _ = upload
    r = client.post("/api/v1/audit/ifc-scan", files={
        "ifc_file": ("invalid.ifc", b"not IFC"), "scan_file": ("invalid.ply", b"not PLY")},
        data={field: value})
    assert r.status_code == 422 and field in r.text, r.text


@pytest.mark.parametrize("ext,tol", [("ply", "1"), ("las", "100")])
def test_boundaries_and_scale_after_restart(upload, monkeypatch, ext, tol):
    client, post, db = upload
    raw = np.vstack([old["floor"](), old["pipe"](2.03, z=3.)]) * 1000
    resp = post(raw, ext, unit_scale_to_m=".001", assume_registered="true",
                registration_residual_mm="1", voxel_size_m="0", allowed_offset_mm=tol)
    assert resp.status_code == 200, resp.text
    result = resp.json()
    summary = result["lidar_report"]
    assert summary["unit_scale_to_m"] == .001 and summary["registration_status"] == "assumed_external"
    monkeypatch.setattr(api, "SESSION_STORE", AuditSessionStore(db))
    path = "/api/v1/runs/" + result["run_id"]
    assert client.get(path).json()["lidar_report"] == summary
    rerun = client.post(path + "/rerun", params={"allowed_offset_mm": 15}).json()
    assert rerun["lidar_report"] == summary and rerun["run_id"] != result["run_id"]


@pytest.mark.parametrize("stage", ["upload", "reload", "rerun", "project", "poor_external"])
def test_api_blocks_decisions_on_unverified_measurement(upload, monkeypatch, stage):
    client, post, db = upload
    opts = {"registration_residual_mm": "12"} if stage == "poor_external" else {}
    response = post(np.vstack([old["floor"](), old["pipe"](2.03, z=3.)]),
                    assume_registered="true", **opts)
    assert response.status_code == 200, response.text
    result = response.json()
    if stage in ("reload", "rerun"):
        monkeypatch.setattr(api, "SESSION_STORE", AuditSessionStore(db))
        path = "/api/v1/runs/" + result["run_id"]
        result = (client.get(path) if stage == "reload" else
                  client.post(path + "/rerun", params={"allowed_offset_mm": 25})).json()
    summary = result["lidar_report"]
    if stage != "poor_external":
        assert summary["registration_status"] in {"underdetermined", "no_independent_reference"}
    else:
        assert summary["registration_status"] == "assumed_external"
    f, = [f for f in result["audit_report"]["findings"] if f["mode"] == "mode_c"]
    assert f["disposition"] == "review", f
    path = ("/api/v1/projects/" + result["project_id"] if stage == "project"
            else "/api/v1/runs/" + result["run_id"])
    decision = client.post(path + "/decisions", json={
        "finding_id": f["finding_id"], "decision": "accepted", "reviewer_id": "test"})
    saved = AuditSessionStore(db).get_run(result["run_id"]).report.reviewer_decisions
    assert decision.status_code in {403, 409, 422} and not saved, (
        summary["registration_status"], f["summary"], decision.status_code, len(saved))
