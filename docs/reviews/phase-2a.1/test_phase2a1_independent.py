"""Independent ca5e959 acceptance probes. Run pytest from the repository root.

Reuses the previous review's IFC authoring and synthetic point helpers. No
design samples are used to generate the new registration scenes.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import runpy
import sqlite3
from threading import Event

import numpy as np
import pytest
from fastapi.testclient import TestClient

import spatial_api.app as api
from audit_engine.mode_b import RULE_BOQ_RECON
from audit_engine.mode_c import run_mode_c
from audit_engine.runner import run_audit
from core_bim.contracts import AuditInputBundle
from geometry.frames import SE3
from lidar_3d.pipeline import run_lidar_scan_pipeline
from lidar_3d.correspondence import match_cylinders_to_design
from lidar_3d.fitting import extract_cylinders_ransac
from spatial_api.store import AuditSessionStore


REVIEW = Path("docs/reviews/phase-1.3-and-2a")
prior = runpy.run_path(str(REVIEW / "test_phase2a_independent.py"))
priced = runpy.run_path(str(REVIEW / "test_phase1_3_independent.py"))["priced"]
room, pipe, floor = prior["room"], prior["pipe"], prior["floor"]


def test_real_writer_contention(tmp_path, monkeypatch):
    """Use a scheduling hook only. Both writes use the actual SQLite store."""
    path = tmp_path / "race.sqlite"
    reader, writer = AuditSessionStore(path), AuditSessionStore(path)
    monkeypatch.setattr(api, "SESSION_STORE", reader)
    client = TestClient(api.app)
    a = priced()
    original = reader.save_run(a, run_audit(a), 15)
    f = original.report.by_rule(RULE_BOQ_RECON)[0]
    data = a.model_dump()
    data["rates"]["pipe_run"]["unit_rate"] *= 2
    b = AuditInputBundle.model_validate(data)
    report = run_audit(b)
    assert f.cost_impact.amount == 1850
    assert report.by_rule(RULE_BOQ_RECON)[0].cost_impact.amount == 3700
    url = f"/api/v1/projects/{a.project_id}/decisions"
    payload = dict(finding_id=f.finding_id, reviewer_id="review", decision="accepted")
    selected, release = Event(), Event()
    deserialize = reader._deserialize_run_row
    connect = writer._connect

    def hold_after_select(row):
        selected.set()
        assert release.wait(10)
        return deserialize(row)

    def immediate_contention():
        db = connect()
        db.execute("PRAGMA busy_timeout = 0")
        return db

    monkeypatch.setattr(reader, "_deserialize_run_row", hold_after_select)
    monkeypatch.setattr(writer, "_connect", immediate_contention)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.post, url, json=payload)
        try:
            assert selected.wait(10), "Legacy request never reached the pinned row"
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                writer.save_run(b, report, 15)
        finally:
            release.set()
        result = pending.result(timeout=10)
    assert result.status_code == 200 and result.json()["run_id"] == original.run_id
    newer = writer.save_run(b, report, 15)
    assert client.post(url, json=payload).status_code == 409
    fresh = AuditSessionStore(path)
    assert len(fresh.get_run(original.run_id).report.reviewer_decisions) == 1
    assert fresh.get_run(newer.run_id).report.reviewer_decisions == []


def test_legacy_rollback_releases_lock(tmp_path, monkeypatch):
    path = tmp_path / "rollback.sqlite"
    store = AuditSessionStore(path)
    monkeypatch.setattr(api, "SESSION_STORE", store)
    b = priced()
    record = store.save_run(b, run_audit(b), 15)
    client = TestClient(api.app)
    url = f"/api/v1/projects/{b.project_id}/decisions"
    payload = dict(finding_id="nonexistent", reviewer_id="review", decision="accepted")
    assert client.post(url, json=payload).status_code == 422
    payload["finding_id"] = record.report.by_rule(RULE_BOQ_RECON)[0].finding_id
    assert client.post(url, json=payload).status_code == 200
    assert len(AuditSessionStore(path).list_project_decision_history(b.project_id)) == 1


def test_database_upgrade_preserves_old_run(tmp_path):
    path = tmp_path / "previous.sqlite"
    old = AuditSessionStore(path)
    b = priced()
    saved = old.save_run(b, run_audit(b), 15)
    with sqlite3.connect(path) as db:
        db.execute("ALTER TABLE audit_runs DROP COLUMN lidar_report_json")
    recovered = AuditSessionStore(path).get_run(saved.run_id)
    assert recovered.lidar_report is None
    assert recovered.report == saved.report


def walls(extra):
    rng = np.random.default_rng(129)
    x_wall = rng.uniform([0, 1, .3], [0, 7, 4.1], (500, 3))
    y_wall = rng.uniform([1, 0, .3], [10, 0, 4.1], (500, 3))
    return (np.vstack([x_wall, y_wall]) + rng.normal(0, .0007, (1000, 3))
            + [extra, extra, 0])


@pytest.mark.parametrize("case", ["supported", "floor_only", "distant_walls",
                                  "floor_probe", "external"])
def test_pose_support_must_come_from_matched_surfaces(case):
    # Pipe is installed at y=2.430 instead of y=2.400 m. Scan origin is shifted
    # by 30 mm too, so the scanner sees y=2.400. Only anchors can resolve this.
    surfaces = [floor(), pipe(2.43)]
    if case in ("supported", "distant_walls"):
        surfaces.append(walls(0. if case == "supported" else 20.))
    raw = np.vstack(surfaces) - [0., .030, 0.]
    kwargs = {}
    if case == "floor_probe":
        kwargs.update(assume_registered=True)
    if case == "external":
        kwargs.update(assume_registered=True, known_registration_residual_mm=1.,
                      init_transform=SE3.from_translation_yaw(0., .030, 0.))
    res = run_lidar_scan_pipeline(room(), raw, **kwargs)
    finding, = run_mode_c(res.graph)
    if case in ("supported", "external"):
        assert finding.disposition == "fail"
        assert finding.observed_value == pytest.approx(30., abs=2.)
        assert res.registration.transform.translation[1] == pytest.approx(.030, abs=.002)
    else:
        assert finding.disposition == "review", (res.registration_status, finding.summary)
        assert res.registration_status != "verified"
        obs, = res.graph.observations[-1].observations
        assert obs.uncertainty_mm is None and obs.registration_residual_mm is None


def test_zero_motion_on_supported_probe():
    cloud = np.vstack([floor(), pipe(2.43), walls(0.)])
    delta = SE3.from_translation_yaw(.004, .006, .008)
    res = run_lidar_scan_pipeline(room(), cloud, assume_registered=True, init_transform=delta)
    assert res.registration.transform == delta and res.registration.iterations == 0
    assert res.registration.rmse_mm > 2


@pytest.mark.parametrize("collision", ["capture", "frame", "evidence"])
def test_reject_historical_key_reuse(collision):
    cloud = np.vstack([floor(), pipe()])
    opts = dict(assume_registered=True, known_registration_residual_mm=1.)
    first = run_lidar_scan_pipeline(room(), cloud, capture_id="one", source_id="one.ply", **opts)
    before = first.graph.model_dump_json()
    second = dict(capture_id="two", source_id="two.ply")
    if collision == "capture":
        second["capture_id"] = "one"
    elif collision == "frame":
        second.update(scan_frame_id=first.scan_frame_id, init_transform=SE3.from_translation_yaw(0., .04, 0.))
    else:
        second["evidence_id"] = first.evidence_id
    with pytest.raises(ValueError, match="(?i)duplicate"):
        run_lidar_scan_pipeline(first.graph, cloud, **opts, **second)
    assert first.graph.model_dump_json() == before


@pytest.mark.parametrize("spacing", [.08, .30])
def test_two_fragments_with_small_pipes(spacing):
    # Two physically separate 60 mm OD pipes. Only the first is scanned.
    graph = prior["just_pipes"](spacing)
    data = graph.model_dump()
    for a in data["design_revisions"][0]["assets"]:
        a["geometry"]["radius_m"] = .03
        a["claims"] = []
    graph = type(graph).model_validate(data)
    fit, = extract_cylinders_ransac(pipe())[0]
    pieces = []
    for x0, x1 in [(1., 4.), (6., 9.)]:
        c = fit.geometry
        geometry = c.model_copy(update={
            "radius_m": .03, "start": c.start.model_copy(update={"x": x0, "y": 2.4, "z": 2.8}),
            "end": c.end.model_copy(update={"x": x1, "y": 2.4, "z": 2.8})})
        pieces.append(replace(fit, geometry=geometry))
    result = match_cylinders_to_design(pieces, graph)
    assert not any(m.lateral_offset_mm > 50. for m in result.matches), result


@pytest.fixture
def upload(tmp_path, monkeypatch):
    return prior["upload"].__wrapped__(tmp_path, monkeypatch)


@pytest.mark.parametrize("ext", ["ply", "las"])
def test_millimetre_upload_and_durable_rerun(upload, ext, monkeypatch):
    client, post, db = upload
    raw = np.vstack([floor(), pipe(2.03, z=3.)]) * 1000
    response = post(raw, ext, unit_scale_to_m=".001", assume_registered="true",
                    registration_residual_mm="1")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["has_observations"]
    summary = body["lidar_report"]
    assert summary["registration_status"] == "assumed_external"
    f, = [f for f in body["audit_report"]["findings"] if f["mode"] == "mode_c"]
    assert f["disposition"] == "fail" and f["observed_value"] == pytest.approx(30, abs=2)
    path = "/api/v1/runs/" + body["run_id"]
    monkeypatch.setattr(api, "SESSION_STORE", AuditSessionStore(db))
    rerun = client.post(path + "/rerun", params={"allowed_offset_mm": 40}).json()
    assert rerun["run_id"] != body["run_id"]
    monkeypatch.setattr(api, "SESSION_STORE", AuditSessionStore(db))
    for payload, verdict in [(body, "fail"), (rerun, "pass")]:
        restored = client.get("/api/v1/runs/" + payload["run_id"]).json()
        assert restored["lidar_report"] == summary
        assert [f["disposition"] for f in restored["audit_report"]["findings"]
                if f["mode"] == "mode_c"] == [verdict]


@pytest.mark.parametrize("field,value", [("unit_scale_to_m", "-1"), ("allowed_offset_mm", "-1"),
                                         ("allowed_offset_mm", "999"), ("registration_residual_mm", "-1")])
def test_invalid_scan_metadata_is_rejected(upload, field, value):
    _, post, _ = upload
    opts = dict(assume_registered="true", registration_residual_mm="1")
    opts[field] = value
    response = post(np.vstack([floor(), pipe(2.03, z=3.)]), **opts)
    assert response.status_code == 422, response.status_code


def test_laz_declined_at_upload_boundary(upload):
    client, _, _ = upload
    resp = client.post("/api/v1/audit/ifc-scan", files={
        "ifc_file": ("site.ifc", b"placeholder"), "scan_file": ("site.laz", b"placeholder")})
    assert resp.status_code == 400 and "point cloud" in resp.text
