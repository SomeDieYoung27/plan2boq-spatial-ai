"""Additional Phase 1.2 checks. Run pytest from the e24023b repository root.

These are acceptance probes. A failing case may be addressed by a different
safe policy, as discussed in the companion report.
"""
from copy import deepcopy
from io import BytesIO
import runpy

import numpy as np
from fastapi.testclient import TestClient
from openpyxl import load_workbook
import pytest
from pydantic import ValidationError

import spatial_api.app as api
from spatial_api.store import AuditSessionStore
from audit_engine.mode_a import RULE_HARD_CLASH, run_mode_a
from audit_engine.mode_b import RULE_BOQ_RECON
from audit_engine.mode_c import run_mode_c
from audit_engine.runner import run_audit
from core_bim.contracts import AuditInputBundle
from geometry.primitives import CylinderSegment3D, Point3D
from measurement.exporters.excel import export_audit_workbook
from synthetic_gen.mechanical_room import MechanicalRoomConfig, generate_mechanical_room


def sample(**kw):
    return generate_mechanical_room(MechanicalRoomConfig(**kw))[0]


@pytest.mark.parametrize("case", ["reversed", "overhang", "mismatch", "missing_frame", "rgb"])
def test_partial_capture(case):
    data = sample().model_dump()
    ev = next(e for e in data["graph"]["evidence_store"]["items"] if e["source_type"] == "lidar")
    obs = data["graph"]["observations"][0]["observations"][0]
    start, end = obs["geometry"]["start"], obs["geometry"]["end"]
    if case == "reversed":
        start["x"], end["x"] = 7., 5.
    elif case == "overhang":
        # Design x=[1,11]. Over x=[10,11] the lateral drift is 0..10 mm.
        # A 30 mm offset exists only at x=13, two metres beyond the design end.
        start["x"], end["x"] = 10., 13.
        end["y"] += .030
    elif case == "mismatch":
        ev["coordinate_frame"] = "world"
    elif case == "missing_frame":
        ev["coordinate_frame"] = None
    else:
        ev["source_type"] = "rgb_video"
    try:
        graph = AuditInputBundle.model_validate(data).graph
    except ValidationError:
        assert case in {"missing_frame", "rgb", "mismatch"}
        return
    f, = [f for f in run_mode_c(graph) if f.asset_id == obs["matched_asset_id"]]
    if case == "overhang":
        assert f.disposition in {"pass", "review"}, f.summary
    else:
        assert f.disposition == ("pass" if case == "reversed" else "review"), f.summary


def test_distinct_captures_cannot_share_decision_key():
    data = sample().model_dump()
    one = data["graph"]["observations"][0]
    one["observations"] = one["observations"][:1]
    two = deepcopy(one)
    one["capture_id"], one["observations"][0]["observation_id"] = "A-B", "C"
    two["capture_id"], two["observations"][0]["observation_id"] = "A", "B-C"
    for key in ("start", "end"):
        two["observations"][0]["geometry"][key]["y"] += .04
    data["graph"]["observations"] = [one, two]
    try:
        report = run_audit(AuditInputBundle.model_validate(data))
    except ValidationError:
        return
    checks = [(f.finding_id, f.disposition) for f in report.findings if f.mode == "mode_c"]
    assert len(set(k for k, _ in checks)) == len(checks) == 2, checks


@pytest.mark.parametrize("distance_mm,expected", [(194., "fail"), (195., "boundary"),
                                                 (196., "clear"), (200., "review")])
def test_mode_a_parallel_contact(distance_mm, expected):
    data = sample(include_observations=False).model_dump()
    design = data["graph"]["design_revisions"][0]
    pipes = [a for a in design["assets"] if a["asset_type"] == "pipe_run"]
    design.update(assets=pipes, logical_connections=[])
    for a, y in zip(pipes, (0., distance_mm / 1000), strict=True):
        a["contained_in_asset_id"] = None
        a["geometry"] = CylinderSegment3D(start=Point3D(x=0, y=y, z=0),
            end=Point3D(x=1, y=y, z=0), radius_m=.1).model_dump()
    results = run_mode_a(AuditInputBundle.model_validate(data).graph, min_penetration_mm=5.)
    clashes = [f for f in results if f.rule_id == RULE_HARD_CLASH]
    if expected == "boundary":
        assert all(f.disposition != "fail" for f in clashes), [f.summary for f in clashes]
    else:
        assert [f.disposition for f in clashes] == ([] if expected == "clear" else [expected])


@pytest.mark.parametrize("envelope_only", [False, True])
def test_allocated_pipe_requires_projectable_length(envelope_only):
    data = sample(include_rate_card=True).model_dump()
    assets = data["graph"]["design_revisions"][0]["assets"]
    pipe = next(a for a in assets if a["asset_type"] == "pipe_run")
    line = data["submitted_boq"]["lines"][0]
    line.update(allocated_asset_ids=[pipe["asset_id"]], submitted_quantity=10)
    if envelope_only:
        pipe["claims"] = []
        pipe["geometry"] = dict(kind="box3d", center=dict(x=6., y=2.4, z=2.8),
                                size_x=10., size_y=.2, size_z=.2, yaw_rad=0.)
        pipe["metadata"]["geometry_quality"] = "bounding_envelope"
    try:
        report = run_audit(AuditInputBundle.model_validate(data))
    except ValidationError:
        assert envelope_only
        return
    f = next(f for f in report.by_rule(RULE_BOQ_RECON) if f.asset_id == line["line_id"])
    if envelope_only:
        assert f.disposition == "review" and f.cost_impact is None, (f.summary, f.cost_impact)
    else:
        assert f.disposition == "pass" and f.expected_value == 10


@pytest.mark.parametrize("second_pipe", [True, False])
def test_quarantined_rate_is_per_metre(second_pipe):
    data = sample(include_rate_card=True, include_second_pipe=second_pipe,
                  duplicate_pipe1_across_two_sheets=True).model_dump()
    data["rates"]["pipe_run"].update(unit="ft", unit_rate="10")
    assets = data["graph"]["design_revisions"][0]["assets"]
    claim = next(c for a in assets for c in a["claims"] if c["claim_id"] == "clm-p1-len-m104")
    claim["value"] = 12
    bundle = AuditInputBundle.model_validate(data)
    wb = load_workbook(BytesIO(export_audit_workbook(bundle, run_audit(bundle))))
    row, = [r for r in wb["Priced BOM"].iter_rows(min_row=5, values_only=True) if r[0] == "pipe_run"]
    assert row[3] == "m" and row[9] == "PARTIAL / REVIEW" and "Withheld" in row[6]
    assert not isinstance(row[4], (int, float)) or row[4] == pytest.approx(10 / .3048, abs=.005), row


@pytest.mark.parametrize("endpoint", ["run", "project"])
def test_approval_targets_reviewed_price(tmp_path, monkeypatch, endpoint):
    db = tmp_path / "runs.db"
    writer, reader = AuditSessionStore(db), AuditSessionStore(db)
    monkeypatch.setattr(api, "SESSION_STORE", reader)
    client = TestClient(api.app)
    b = sample(include_rate_card=True, submitted_pipe_boq_m=30)
    a = writer.save_run(b, run_audit(b), 15)
    f = a.report.by_rule(RULE_BOQ_RECON)[0]
    assert reader.get_run(a.run_id).report.by_rule(RULE_BOQ_RECON)[0].cost_impact.amount == 1850
    data = b.model_dump()
    data["rates"]["pipe_run"]["unit_rate"] *= 2
    b2 = AuditInputBundle.model_validate(data)
    newer = writer.save_run(b2, run_audit(b2), 15)
    assert newer.report.by_rule(RULE_BOQ_RECON)[0].cost_impact.amount == 3700
    target = f"runs/{a.run_id}" if endpoint == "run" else f"projects/{b.project_id}"
    resp = client.post(f"/api/v1/{target}/decisions", json={
        "finding_id": f.finding_id, "reviewer_id": "QS", "decision": "accepted"})
    if endpoint == "run":
        assert resp.status_code == 200 and resp.json()["run_id"] == a.run_id
        assert len(writer.get_run(a.run_id).report.reviewer_decisions) == 1
    assert not writer.get_run(newer.run_id).report.reviewer_decisions, resp.text


def test_persisted_package_and_excel(tmp_path, monkeypatch):
    db = tmp_path / "restart.db"
    b = sample(include_rate_card=True)
    points = np.array([[1., 2., 3.], [1.125, -21., 4.]])
    a = AuditSessionStore(db).save_run(b, run_audit(b), 15, point_cloud_xyz=points)
    other = AuditSessionStore(db)
    monkeypatch.setattr(api, "SESSION_STORE", other)
    recovered = other.get_run(a.run_id)
    np.testing.assert_array_equal(points, recovered.point_cloud_xyz)
    assert recovered.bundle.model_dump(mode="json") == b.model_dump(mode="json")
    client = TestClient(api.app)
    path = f"/api/v1/runs/{a.run_id}"
    assert client.get(path).json()["run_id"] == a.run_id
    assert "Priced BOM" in load_workbook(BytesIO(client.get(path + "/excel").content)).sheetnames
    rerun = client.post(path + "/rerun", params={"allowed_offset_mm": 22}).json()
    assert rerun["run_id"] != a.run_id and rerun["allowed_offset_mm"] == 22


@pytest.mark.parametrize("slope", [0.6, 0.013])
def test_oblique_sweep_mesh_extent(tmp_path, slope):
    # Reuse the previous independent 1 mm mesh comparison unchanged.
    old = runpy.run_path("docs/reviews/phase-1.1/test_phase1_1_independent.py")
    fixture = runpy.run_path("tests/phase1/test_phase1_1_commercial_workflow.py")
    path = fixture["_author_independent_mm_mep_ifc4"](tmp_path / "sweep.ifc")
    old["test_exact_cylinder_contains_mesh_along_axis"](
        (fixture, path), (slope, 0., (1 - slope**2)**.5))


def test_identical_duplicate_frames_and_evidence(tmp_path, monkeypatch):
    import json
    from core_bim.ifc_ingest import ingest_ifc4_to_graph
    fixture = runpy.run_path("tests/phase1/test_phase1_1_commercial_workflow.py")
    path = fixture["_author_independent_mm_mep_ifc4"](tmp_path / "equal.ifc")
    graph, _ = ingest_ifc4_to_graph(path)
    ids = {a.tag: a.asset_id for a in graph.active_design().assets}
    payload = fixture["_build_registered_scan_observations_payload"](
        graph.project_id, ids["CHW-HDR-A"], ids["CHW-BR-B"])
    for key in ("frames", "evidence"):
        payload[key].append(deepcopy(payload[key][0]))
    db = tmp_path / "ifc.db"
    monkeypatch.setattr(api, "SESSION_STORE", AuditSessionStore(db))
    client = TestClient(api.app)
    resp = client.post("/api/v1/audit/ifc",
        files={"ifc_file": (path.name, path.read_bytes(), "application/octet-stream")},
        data={"observations_json": json.dumps(payload)})
    assert resp.status_code == 200, resp.text
    result = resp.json()
    assert result["has_observations"]
    monkeypatch.setattr(api, "SESSION_STORE", AuditSessionStore(db))
    retrieved = client.get("/api/v1/runs/" + result["run_id"]).json()
    assert retrieved["ingest_report"] == result["ingest_report"]
    assert retrieved["audit_report"] == result["audit_report"]
