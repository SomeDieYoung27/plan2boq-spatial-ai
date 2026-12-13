"""Phase 2A independent probes. Run from repo root. See report for policy assumptions."""
import runpy
from dataclasses import replace

import numpy as np
import pytest
from fastapi.testclient import TestClient

import spatial_api.app as api
from audit_engine.mode_c import run_mode_c
from geometry.frames import SE3
from lidar_3d.correspondence import match_cylinders_to_design
from lidar_3d.fitting import extract_cylinders_ransac
from lidar_3d.io import load_point_cloud, write_ply, write_las
from lidar_3d.pipeline import run_lidar_scan_pipeline
from spatial_api.store import AuditSessionStore
from synthetic_gen.mechanical_room import generate_mechanical_room, MechanicalRoomConfig


def room():
    return generate_mechanical_room(MechanicalRoomConfig(include_observations=False))[0].graph


def pipe(y=2.4, arc=360, z=2.8):
    # Independent 8 m circular cylinder in metres. 1 mm Gaussian coordinate noise.
    rng = np.random.default_rng(441)
    t = rng.uniform(0, np.deg2rad(arc), 950)
    return np.column_stack([rng.uniform(1, 9, len(t)), y + .1*np.cos(t),
                            z + .1*np.sin(t)]) + rng.normal(0, .001, (len(t), 3))


def floor():
    rng = np.random.default_rng(51)
    return np.column_stack([rng.uniform(1, 10, 1200), rng.uniform(1, 7, 1200),
                            rng.normal(0, .0007, 1200)])


def just_pipes(spacing=None):
    g = room()
    d = g.model_dump()
    design = d["design_revisions"][0]
    pipes = [a for a in design["assets"] if a["asset_type"] == "pipe_run"]
    for p in pipes:
        p["contained_in_asset_id"] = None
    if spacing is not None:
        for key in ["start", "end"]:
            pipes[1]["geometry"][key]["y"] = 2.4 + spacing
    design.update(assets=pipes if spacing is not None else pipes[:1], logical_connections=[])
    return type(g).model_validate(d)


@pytest.mark.parametrize("arc", [360, 90])
def test_direct_fit_on_independent_cloud(arc):
    fits, _ = extract_cylinders_ransac(pipe(2.44, arc))
    fit, = fits
    assert fit.geometry.radius_m == pytest.approx(.100, abs=.002)
    assert fit.geometry.midpoint().y == pytest.approx(2.44, abs=.002)
    assert fit.inlier_count > 900 and fit.radial_rmse_mm < 2


def test_plane_peeling_retains_identifiable_pipe():
    # The direct fitter above resolves this identical single-sided pipe.
    result = run_lidar_scan_pipeline(room(), pipe(2.44, 90), assume_registered=True,
                                     known_registration_residual_mm=1.)
    assert result.cylinders_world, result.summary_dict()


@pytest.mark.parametrize("offset", [.030, .300])
def test_no_independent_registration_anchor(offset):
    # The only design surface is the pipe under test. Scan pose and installation
    # error are indistinguishable. Safe to decline registration or require review.
    try:
        result = run_lidar_scan_pipeline(just_pipes(), pipe(2.4 + offset))
    except ValueError as exc:
        assert any(s in str(exc).lower() for s in ("registration", "anchor", "reference"))
        return
    assert not any(f.disposition in ("pass", "fail") for f in run_mode_c(result.graph)), (
        result.summary_dict(), [f.summary for f in run_mode_c(result.graph)])


@pytest.mark.parametrize("residual,expected", [(1., "pass"), (12., "review")])
def test_known_residual_propagates(residual, expected):
    r = run_lidar_scan_pipeline(room(), np.vstack([floor(), pipe()]),
        assume_registered=True, known_registration_residual_mm=residual)
    f, = run_mode_c(r.graph)
    assert f.disposition == expected
    obs, = r.graph.observations[-1].observations
    assert obs.uncertainty_mm >= residual


def test_failed_registration_probe_cannot_invent_precision():
    r = run_lidar_scan_pipeline(just_pipes(), np.vstack([floor(), pipe(2.7)]),
                                assume_registered=True)
    assert not any(f.disposition in ("fail", "pass") for f in run_mode_c(r.graph)), (
        r.summary_dict(), [f.summary for f in run_mode_c(r.graph)])


def test_symmetric_correspondence_reaches_review():
    # Two non-intersecting DN200 designs 300 mm apart. One fit at their midpoint.
    r = run_lidar_scan_pipeline(just_pipes(.30), np.vstack([floor(), pipe(2.55)]),
                                assume_registered=True, known_registration_residual_mm=1.)
    assert len(r.correspondence.ambiguous) == 1, r.summary_dict()
    obs, = r.graph.observations[-1].observations
    assert obs.is_ambiguous and len(obs.candidate_asset_ids) == 2
    assert [f.disposition for f in run_mode_c(r.graph)] == ["review"]


def test_two_fragments_do_not_force_a_second_asset():
    # Two fragments on one centreline separated by a gap. A parallel pipe 300 mm
    # away is in range but has no supporting scan. Merging or deferral is safe.
    original, = extract_cylinders_ransac(pipe())[0]
    pieces = []
    for x0, x1 in [(1., 4.), (6., 9.)]:
        c = original.geometry
        geometry = c.model_copy(update={
            "start": c.start.model_copy(update={"x": x0}),
            "end": c.end.model_copy(update={"x": x1}),
        })
        pieces.append(replace(original, geometry=geometry))
    result = match_cylinders_to_design(pieces, just_pipes(.30))
    assert not any(m.lateral_offset_mm > 250 for m in result.matches), result


def test_second_epoch_cannot_rewrite_first():
    first = run_lidar_scan_pipeline(room(), np.vstack([floor(), pipe()]), source_id="T1.ply",
        capture_id="T1", assume_registered=True, known_registration_residual_mm=1.)
    before, = run_mode_c(first.graph)
    assert before.disposition == "pass"
    try:
        second = run_lidar_scan_pipeline(first.graph, np.vstack([floor(), pipe()]),
            capture_id="T2", source_id="T2.ply", assume_registered=True,
            init_transform=SE3.from_translation_yaw(0, .04, 0), known_registration_residual_mm=1.)
    except ValueError as exc:
        assert any(s in str(exc).lower() for s in ("frame", "evidence", "duplicate"))
        return
    after, = [f for f in run_mode_c(second.graph) if f.finding_id == before.finding_id]
    assert (before.disposition, before.observed_value) == (after.disposition, after.observed_value), (
        before.summary, after.summary)
    assert second.graph.evidence_store.get(first.evidence_id).source_id == "T1.ply"


@pytest.mark.parametrize("ext", ["xyz", "pts"])
def test_finite_cleaning_and_scaling(tmp_path, ext):
    path = tmp_path / ("metric." + ext)
    path.write_text("4\n1000 0 0\n0 2000 0\n0 0 3000\nnan 0 0\n", encoding="ascii")
    cloud = load_point_cloud(path, unit_scale_to_m=.001)
    np.testing.assert_allclose(cloud.points, np.diag([1., 2., 3.]))


@pytest.fixture
def upload(tmp_path, monkeypatch):
    author = runpy.run_path("tests/phase1/test_ifc_ingest_mode_a_and_api.py")
    path = author["_author_independent_mm_mep_ifc4"](tmp_path / "site.ifc")
    db = tmp_path / "site.sqlite"
    monkeypatch.setattr(api, "SESSION_STORE", AuditSessionStore(db))
    client = TestClient(api.app, raise_server_exceptions=False)

    def post(points, ext="ply", **fields):
        file = tmp_path / ("site." + ext)
        if ext == "las":
            write_las(points, file)
        else:
            write_ply(points, file, binary=True)
        return client.post("/api/v1/audit/ifc-scan", data=fields, files={
            "ifc_file": (path.name, path.read_bytes(), "application/octet-stream"),
            "scan_file": (file.name, file.read_bytes(), "application/octet-stream")})
    return client, post, db


@pytest.mark.parametrize("ext", ["ply", "las"])
def test_registered_raw_upload(upload, ext):
    client, post, _ = upload
    response = post(np.vstack([floor(), pipe(2.03, z=3.)]), ext,
                    assume_registered="true", registration_residual_mm="1")
    assert response.status_code == 200, response.text
    body = response.json()
    findings = [f for f in body["audit_report"]["findings"] if f["mode"] == "mode_c"]
    assert len(findings) == 1, body["lidar_report"]
    f, = findings
    assert f["disposition"] == "fail" and abs(f["observed_value"] - 30.) < 2.
    assert client.get("/api/v1/runs/" + body["run_id"] + "/excel").content.startswith(b"PK")


def test_no_overlap_response_is_actionable(upload):
    _, post, _ = upload
    response = post(floor() + 100.)
    assert response.status_code in (200, 422), response.text
    if response.status_code == 200:
        body = response.json()
        assert not body["lidar_report"]["registration_converged"]
        assert not any(f["mode"] == "mode_c" and f["disposition"] == "pass"
                       for f in body["audit_report"]["findings"])


def test_empty_capture_does_not_enable_observation_controls(upload):
    _, post, _ = upload
    response = post(floor() + 100.)
    if response.status_code == 422:
        return
    body = response.json()
    assert not body["has_observations"], body["lidar_report"]


def test_loader_roundtrip_error_and_isolated_fit(tmp_path):
    pts = np.vstack([floor(), pipe(2.03, z=3.)])
    for suffix, write in [("las", write_las), ("ply", write_ply)]:
        loaded = load_point_cloud(write(pts, tmp_path / ("cloud." + suffix))).points
        assert abs(loaded - pts).max() < .000051
        fit, = extract_cylinders_ransac(loaded[-950:])[0]
        assert fit.geometry.midpoint().y == pytest.approx(2.03, abs=.002)


def test_lidar_diagnostics_survive_restore_and_rerun(upload, monkeypatch):
    client, post, db = upload
    response = post(np.vstack([floor(), pipe(2., z=3.)]), assume_registered="true",
                    registration_residual_mm="1")
    assert response.status_code == 200, response.text
    body = response.json()
    path = "/api/v1/runs/" + body["run_id"]
    monkeypatch.setattr(api, "SESSION_STORE", AuditSessionStore(db))
    restored = client.get(path).json()
    rerun = client.post(path + "/rerun", params={"allowed_offset_mm": 20}).json()
    assert [p.get("lidar_report") for p in (restored, rerun)] == [body["lidar_report"]]*2
