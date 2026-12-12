"""Phase 1 review at 0f1649e. Run from the checkout:
python -m pytest -c pyproject.toml /path/to/test_phase1_review.py

Uses the repository's independent millimetre IFC authoring helper. All new IFCs
are temporary. Tests express desired behavior and include positive controls.
"""
import io
import runpy
from pathlib import Path
from uuid import uuid4

import ifcopenshell
import ifcopenshell.api
import ifcopenshell.geom
import numpy as np
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from audit_engine.mode_a import RULE_HARD_CLASH, run_mode_a
from audit_engine.runner import run_audit
from core_bim.contracts import AuditInputBundle
from core_bim.ifc_ingest import ingest_ifc4_to_graph
from core_bim.projection import project_quantities
from geometry.primitives import CylinderSegment3D, Point3D
from measurement.exporters.excel import export_audit_workbook
from spatial_api.app import app
from spatial_api.scene import build_viewer_scene
from synthetic_gen.mechanical_room import MechanicalRoomConfig, generate_mechanical_room


@pytest.fixture
def independent(tmp_path):
    helper = Path("tests/phase1/test_ifc_ingest_mode_a_and_api.py")
    author = runpy.run_path(str(helper))["_author_independent_mm_mep_ifc4"]
    path = author(tmp_path / "phase1-review.ifc")
    model = ifcopenshell.open(str(path))
    pipe = next(p for p in model.by_type("IfcPipeSegment") if p.Tag == "CHW-HDR-A")
    return path, model, pipe


def load_model(independent):
    path, model, _ = independent
    model.write(str(path))
    graph, report = ingest_ifc4_to_graph(path)
    assert report.validation_errors == []
    return graph


@pytest.mark.parametrize("offset_mm", [0.0, 600.0])
def test_pipe_profile_placement_agrees_with_ifc_mesh(independent, offset_mm):
    _, model, pipe = independent
    profile = pipe.Representation.Representations[0].Items[0].SweptArea
    profile.Position = model.create_entity(
        "IfcAxis2Placement2D",
        Location=model.create_entity("IfcCartesianPoint", Coordinates=(0.0, offset_mm)),
    )
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    shape = ifcopenshell.geom.create_shape(settings, pipe)
    verts = np.asarray(shape.geometry.verts).reshape(-1, 3)
    mesh_midpoint = (verts.min(axis=0) + verts.max(axis=0)) / 2
    graph = load_model(independent)
    asset = next(a for a in graph.active_design().assets if a.tag == pipe.Tag)
    assert asset.geometry.midpoint().as_tuple() == pytest.approx(tuple(mesh_midpoint), abs=0.001)


def add_length(model, pipe, value, explicit_unit=None):
    length = model.create_entity("IfcQuantityLength", Name="Length", Unit=explicit_unit,
                                 LengthValue=float(value))
    qto = ifcopenshell.api.run("pset.add_qto", model, product=pipe,
                              name="Qto_PipeSegmentBaseQuantities")
    qto.Quantities = [length]


def test_quantity_unit_overrides_millimetre_project_default(independent):
    _, model, pipe = independent
    metre = model.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE")
    add_length(model, pipe, 8, metre)
    projection = project_quantities(load_model(independent))
    qty = float(projection.total_by_property("pipe_run", "length_m"))
    assert qty == pytest.approx(14.0, abs=0.05)


def test_conflicting_quantity_and_solid_are_not_silently_billed(independent):
    _, model, pipe = independent
    add_length(model, pipe, 12000)  # 12 m reported for a straight 8 m solid.
    projection = project_quantities(load_model(independent))
    total = projection.total_by_property("pipe_run", "length_m")
    assert projection.quarantined_for("pipe_run", "length_m"), f"Uncontested total = {total} m"


@pytest.mark.parametrize("gap,expected", [(0.05, False), (-0.05, True)])
def test_flat_pipe_ends_are_not_rounded_caps(gap, expected):
    bundle, _, _ = generate_mechanical_room(MechanicalRoomConfig())
    graph = bundle.graph.model_dump()
    design = graph["design_revisions"][0]
    pipes = [a for a in design["assets"] if a["asset_type"] == "pipe_run"]
    assert len(pipes) == 2
    design.update(assets=pipes, logical_connections=[])
    for asset, x in zip(pipes, (0.0, 10.0 + gap)):
        asset["contained_in_asset_id"] = None
        asset["geometry"] = CylinderSegment3D(
            start=Point3D(x=x, y=0, z=0), end=Point3D(x=x+10, y=0, z=0), radius_m=0.1
        ).model_dump()
    findings = run_mode_a(type(bundle.graph).model_validate(graph))
    clashes = [f.summary for f in findings if f.rule_id == RULE_HARD_CLASH]
    assert bool(clashes) == expected, clashes


def test_uploaded_project_id_is_available_to_web_client(independent):
    path, _, _ = independent
    result = TestClient(app).post("/api/v1/audit/ifc",
        files={"ifc_file": (path.name, path.read_bytes(), "application/octet-stream")},
        data={"project_id": "external-plant"})
    assert result.status_code == 200, result.text
    payload = result.json()
    assert payload.get("project_id") == payload["audit_report"]["project_id"] == "external-plant"


def test_no_checks_does_not_mean_verified():
    bundle, _, _ = generate_mechanical_room(MechanicalRoomConfig(include_observations=False))
    bundle.submitted_boq.lines.clear()
    report = run_audit(bundle)
    assert not report.findings
    scene = build_viewer_scene(bundle, report)
    assert not [a["tag"] for a in scene["assets"] if a["verdict"] == "pass"]


def test_decisions_cannot_carry_over_into_new_revision():
    project = "revision-test-" + uuid4().hex
    bundle, _, _ = generate_mechanical_room(MechanicalRoomConfig(project_id=project))
    client = TestClient(app)
    request = {"bundle": bundle.model_dump(mode="json")}
    report = client.post("/api/v1/audit/run", json=request).json()["audit_report"]
    finding = report["findings"][0]
    response = client.post(f"/api/v1/projects/{project}/decisions", json={
        "finding_id": finding["finding_id"], "reviewer_id": "reviewer-1", "decision": "accepted"
    })
    assert response.status_code == 200
    graph = request["bundle"]["graph"]
    graph["active_design_revision"] = graph["design_revisions"][0]["design_revision"] = "REV-C"
    request["bundle"]["submitted_boq"]["lines"][0]["submitted_quantity"] = "100"
    current = client.post("/api/v1/audit/run", json=request).json()["audit_report"]
    assert current["design_revision"] == "REV-C"
    assert not current["reviewer_decisions"], current["reviewer_decisions"]


def test_bom_uses_same_convertible_rate_as_audit():
    bundle, _, _ = generate_mechanical_room(MechanicalRoomConfig(
        include_rate_card=True, submitted_pipe_boq_m=30,
    ))
    data = bundle.model_dump()
    data["rates"]["pipe_run"].update(unit="ft", unit_rate="30.48")
    bundle = AuditInputBundle.model_validate(data)
    report = run_audit(bundle)
    assert any(f.cost_impact and f.cost_impact.amount == 1000 for f in report.findings)
    binary = export_audit_workbook(bundle, report)
    sheet = load_workbook(io.BytesIO(binary))["Priced BOM"]
    totals = [r[6] for r in sheet.iter_rows(min_row=5, values_only=True) if r[0] == "pipe_run"]
    assert totals and all(isinstance(t, (float, int)) for t in totals), totals
    assert sum(totals) == pytest.approx(2000)
