"""Independent acceptance probes for ef8b4ff. Run from the repository root.

python -m pytest -c pyproject.toml -q /path/to/test_phase1_1_independent.py
These tests describe proposed safeguards, including treating unmatched or
insufficient evidence as review. They write only to temporary test paths.
"""
import io
import json
import runpy
from pathlib import Path

import ifcopenshell
import ifcopenshell.api
import ifcopenshell.geom
import numpy as np
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from pydantic import ValidationError

import spatial_api.app as api
from audit_engine.mode_a import RULE_HARD_CLASH, run_mode_a
from audit_engine.mode_b import RULE_BOQ_RECON
from audit_engine.runner import run_audit
from core_bim.contracts import AuditInputBundle
from core_bim.ifc_ingest import ingest_ifc4_to_graph
from core_bim.projection import project_quantities
from geometry.primitives import CylinderSegment3D, Point3D
from measurement.exporters.excel import export_audit_workbook
from spatial_api.store import AuditSessionStore
from synthetic_gen.mechanical_room import MechanicalRoomConfig, generate_mechanical_room


def sample(**kw):
    return generate_mechanical_room(MechanicalRoomConfig(**kw))[0]


def save(store, bundle):
    return store.save_run(bundle, run_audit(bundle), 15)


def accepted(store):
    bundle = sample(include_rate_card=True, submitted_pipe_boq_m=30)
    rec = save(store, bundle)
    f = rec.report.by_rule(RULE_BOQ_RECON)[0]
    assert f.cost_impact is not None
    store.record_decision_for_run(rec.run_id, f.finding_id, "test-reviewer", "accepted")
    return rec


def test_reopen_run_in_new_store(tmp_path, monkeypatch):
    db = tmp_path / "reopen.sqlite"
    rec = accepted(AuditSessionStore(db))
    reopened = AuditSessionStore(db)
    assert len(reopened.list_project_decision_history(rec.project_id)) == 1
    monkeypatch.setattr(api, "SESSION_STORE", reopened)
    client = TestClient(api.app)
    path = f"/api/v1/runs/{rec.run_id}"
    statuses = [client.get(path + suffix).status_code for suffix in ("", "/excel")]
    assert statuses == [200, 200], statuses


@pytest.mark.parametrize("change", ["revision", "rate"])
def test_changed_run_does_not_inherit_signoff(tmp_path, change):
    store = AuditSessionStore(tmp_path / "scope.sqlite")
    old = accepted(store)
    data = old.bundle.model_dump()
    if change == "revision":
        graph = data["graph"]
        graph["active_design_revision"] = graph["design_revisions"][0]["design_revision"] = "NEXT"
    else:
        data["rates"]["pipe_run"]["unit_rate"] *= 2
    new = save(store, AuditInputBundle.model_validate(data))
    assert new.run_id != old.run_id
    if change == "rate":
        first, second = [r.report.by_rule(RULE_BOQ_RECON)[0] for r in (old, new)]
        assert second.cost_impact.amount == first.cost_impact.amount * 2
    assert not new.report.reviewer_decisions, new.report.reviewer_decisions


@pytest.mark.parametrize("height,overlap", [(0.08, True), (0.14, False)])
def test_mode_a_perpendicular_ends(height, overlap):
    # A ends at x=0. B starts at y=.08, with x=.08. At a common point
    # x<=0 and y>=.08, each 100 mm radius permits at most 60 mm of
    # vertical reach, so a 140 mm vertical separation proves disjointness.
    graph = sample(include_observations=False).graph
    data = graph.model_dump()
    design = data["design_revisions"][0]
    pipes = [a for a in design["assets"] if a["asset_type"] == "pipe_run"]
    design.update(assets=pipes, logical_connections=[])
    ends = [((-10, 0, 0), (0, 0, 0)), ((.08, .08, height), (.08, 10.08, height))]
    for pipe, (p, q) in zip(pipes, ends, strict=True):
        pipe["contained_in_asset_id"] = None
        pipe["geometry"] = CylinderSegment3D(
            start=Point3D(x=p[0], y=p[1], z=p[2]),
            end=Point3D(x=q[0], y=q[1], z=q[2]), radius_m=.1
        ).model_dump()
    findings = run_mode_a(type(graph).model_validate(data))
    clashes = [f.summary for f in findings if f.rule_id == RULE_HARD_CLASH and f.disposition == "fail"]
    assert bool(clashes) == overlap, clashes


def test_mode_b_reject_wrong_asset_class_before_cost():
    data = sample(include_rate_card=True).model_dump()
    line = data["submitted_boq"]["lines"][0]
    assert line["asset_type"] == "pipe_run"
    line["allocated_asset_ids"] = ["asset-pump-pmp-01"]
    try:
        report = run_audit(AuditInputBundle.model_validate(data))
    except ValidationError:
        return
    f = next(f for f in report.by_rule(RULE_BOQ_RECON) if f.asset_id == line["line_id"])
    assert f.disposition != "pass" and f.cost_impact is None, f


@pytest.mark.parametrize("case", ["valid", "pdf", "no_overlap"])
def test_mode_c_requires_relevant_evidence_and_coverage(case):
    data = sample().model_dump()
    obs = data["graph"]["observations"][0]["observations"][0]
    if case == "pdf":
        obs["evidence_ids"] = ["ev-plan-m101-revb"]
    if case == "no_overlap":
        for end in ("start", "end"):
            obs["geometry"][end]["x"] += 100
    try:
        report = run_audit(AuditInputBundle.model_validate(data))
    except ValidationError:
        assert case != "valid"
        return
    checked = [f for f in report.by_asset(obs["matched_asset_id"]) if f.mode == "mode_c"]
    assert [f.disposition for f in checked] == ["pass" if case == "valid" else "review"], checked


@pytest.mark.parametrize("second_pipe", [True, False])
def test_excel_discloses_quarantined_pipe_even_with_no_remaining_rows(second_pipe):
    data = sample(include_rate_card=True, include_second_pipe=second_pipe,
                  duplicate_pipe1_across_two_sheets=True).model_dump()
    assets = data["graph"]["design_revisions"][0]["assets"]
    claim = next(c for a in assets for c in a["claims"] if c["claim_id"] == "clm-p1-len-m104")
    claim["value"] = 12
    bundle = AuditInputBundle.model_validate(data)
    report = run_audit(bundle)
    f = report.by_rule(RULE_BOQ_RECON)[0]
    assert f.disposition == "review" and f.cost_impact is None
    wb = load_workbook(io.BytesIO(export_audit_workbook(bundle, report)))
    rows = [row for row in wb["Priced BOM"].iter_rows(min_row=5, values_only=True)
            if row[0] == "pipe_run"]
    assert rows and all(row[9] == "PARTIAL / REVIEW" for row in rows), rows


@pytest.fixture
def external(tmp_path):
    helper = runpy.run_path(str(Path("tests/phase1/test_phase1_1_commercial_workflow.py")))
    path = helper["_author_independent_mm_mep_ifc4"](tmp_path / "external.ifc")
    return helper, path


def test_ifc_rotated_rectangular_profile(external):
    _, path = external
    model = ifcopenshell.open(str(path))
    profile = model.by_type("IfcRectangleProfileDef")[0]
    profile.Position = model.create_entity("IfcAxis2Placement2D",
        Location=model.create_entity("IfcCartesianPoint", Coordinates=(500., 200.)),
        RefDirection=model.create_entity("IfcDirection", DirectionRatios=(0., 1.)))
    model.write(str(path))
    graph, result = ingest_ifc4_to_graph(path)
    assert result.validation_errors == []
    box = next(a.geometry for a in graph.active_design().assets if a.tag == "SWGR-01")
    assert (box.center.x, box.center.y, box.yaw_rad) == pytest.approx((3.5, 2.2, 1.5707963268))


def test_ifc_explicit_foot_unit(external):
    _, path = external
    model = ifcopenshell.open(str(path))
    pipe = next(a for a in model.by_type("IfcPipeSegment") if a.Tag == "CHW-HDR-A")
    unit = ifcopenshell.api.run("unit.add_conversion_based_unit", model, name="foot")
    qto = ifcopenshell.api.run("pset.add_qto", model, product=pipe, name="Qto_PipeSegmentBaseQuantities")
    qto.Quantities = [model.create_entity("IfcQuantityLength", Name="Length", Unit=unit, LengthValue=8/.3048)]
    model.write(str(path))
    graph, result = ingest_ifc4_to_graph(path)
    assert not result.validation_errors
    assert float(project_quantities(graph).total_by_property("pipe_run","length_m")) == pytest.approx(14, abs=.05)


@pytest.mark.parametrize("direction", [(0., 0., 1.), (.6, 0., .8)])
def test_exact_cylinder_contains_mesh_along_axis(external, direction):
    _, path = external
    model = ifcopenshell.open(str(path))
    pipe = next(p for p in model.by_type("IfcPipeSegment") if p.Tag == "CHW-HDR-A")
    solid = next(r for r in pipe.Representation.Representations
                 if r.RepresentationIdentifier == "Body").Items[0]
    solid.ExtrudedDirection = model.create_entity("IfcDirection", DirectionRatios=direction)
    model.write(str(path))
    graph, result = ingest_ifc4_to_graph(path)
    assert not result.validation_errors
    asset = next(a for a in graph.active_design().assets if a.tag == pipe.Tag)
    if direction == (0., 0., 1.):
        assert asset.metadata["geometry_quality"] == "exact_parametric"
    if asset.metadata["geometry_quality"] != "exact_parametric" or not isinstance(
            asset.geometry, CylinderSegment3D):
        return
    settings = ifcopenshell.geom.settings()
    settings.set(settings.USE_WORLD_COORDS, True)
    shape = ifcopenshell.geom.create_shape(settings, pipe)
    vertices = np.array(shape.geometry.verts).reshape(-1, 3)
    start = np.array(asset.geometry.start.as_tuple())
    axis = np.array(asset.geometry.end.as_tuple()) - start
    length = np.linalg.norm(axis)
    projected = (vertices - start) @ (axis / length)
    assert projected.min() >= -.001 and projected.max() <= length + .001, (
        float(projected.min()), float(projected.max()), float(length))


def test_ifc_conflicting_scan_frames_rejected(external, monkeypatch, tmp_path):
    helper, path = external
    graph, _ = ingest_ifc4_to_graph(path)
    ids = {a.tag: a.asset_id for a in graph.active_design().assets}
    payload = helper["_build_registered_scan_observations_payload"](
        graph.project_id, ids["CHW-HDR-A"], ids["CHW-BR-B"])
    from copy import deepcopy
    conflict = deepcopy(payload["frames"][0])
    conflict["transform_to_parent"]["translation"][1] = 10
    payload["frames"].append(conflict)
    monkeypatch.setattr(api, "SESSION_STORE", AuditSessionStore(tmp_path / "api.sqlite"))
    response = TestClient(api.app).post("/api/v1/audit/ifc",
        files={"ifc_file": (path.name, path.read_bytes(), "application/octet-stream")},
        data={"observations_json": json.dumps(payload)})
    assert response.status_code == 422, response.status_code
