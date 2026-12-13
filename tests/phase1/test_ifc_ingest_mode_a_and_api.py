"""Phase 1 tests: independently authored mm-unit IFC4 ingestion, Mode A 3D clashes/clearances,
4-sheet pure-Python Excel export, and FastAPI OpenAPI endpoints."""
from __future__ import annotations

import io
import json
from pathlib import Path

import ifcopenshell
import ifcopenshell.api
import numpy as np
import openpyxl
import pytest
from fastapi.testclient import TestClient

from audit_engine.mode_a import (
    RULE_CLEARANCE_ZONE,
    RULE_HARD_CLASH,
    RULE_MEP_SEPARATION,
    run_mode_a,
)
from audit_engine.mode_b import RULE_BOQ_RECON
from audit_engine.runner import run_audit
from core_bim.graph import DesignAsset, PropertyClaim
from core_bim.ifc_ingest import ingest_ifc4_to_graph
from core_bim.ifc_io import export_design_to_ifc4
from core_bim.projection import project_quantities
from geometry.primitives import BoxSolid3D, CylinderSegment3D, Point3D
from measurement.exporters.excel import export_audit_workbook
from spatial_api.app import app
from synthetic_gen.mechanical_room import MechanicalRoomConfig, generate_mechanical_room


def _author_independent_mm_mep_ifc4(out_path: Path) -> Path:
    """Create an independently authored MEP IFC4 file in MILLIMETRES (no Pset_SpatialVerification!),
    with nested placements, a SweptSolid pipe, a SweptDiskSolid pipe, switchgear, valve, and slab."""
    model = ifcopenshell.api.run("project.create_file", version="IFC4")
    project = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcProject", name="IND-DC-PLANT-MM")
    ifcopenshell.api.run(
        "unit.assign_unit",
        model,
        length={"is_metric": True, "raw": "MILLIMETRE"},
    )
    ctx = ifcopenshell.api.run("context.add_context", model, context_type="Model")
    body = ifcopenshell.api.run(
        "context.add_context",
        model,
        context_type="Model",
        context_identifier="Body",
        target_view="MODEL_VIEW",
        parent=ctx,
    )
    site = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcSite", name="Site")
    bldg = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuilding", name="Plant")
    storey = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuildingStorey", name="Chiller Plant")
    storey.Elevation = 0.0
    ifcopenshell.api.run("aggregate.assign_object", model, relating_object=project, products=[site])
    ifcopenshell.api.run("aggregate.assign_object", model, relating_object=site, products=[bldg])
    ifcopenshell.api.run("aggregate.assign_object", model, relating_object=bldg, products=[storey])

    # 1. Pipe A: 8000 mm long, 100 mm radius (DN200), placed at (1000, 2000, 3000) mm along +X
    pipe_a = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcPipeSegment", name="CHW-HDR-A")
    pipe_a.Tag = "CHW-HDR-A"
    ifcopenshell.api.run("spatial.assign_container", model, relating_structure=storey, products=[pipe_a])
    prof_a = model.create_entity("IfcCircleProfileDef", ProfileType="AREA", Radius=100.0)
    solid_a = model.create_entity(
        "IfcExtrudedAreaSolid",
        SweptArea=prof_a,
        Position=model.create_entity(
            "IfcAxis2Placement3D",
            Location=model.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0)),
        ),
        ExtrudedDirection=model.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
        Depth=8000.0,
    )
    rep_a = model.create_entity(
        "IfcShapeRepresentation", ContextOfItems=body, RepresentationIdentifier="Body",
        RepresentationType="SweptSolid", Items=[solid_a],
    )
    ifcopenshell.api.run("geometry.assign_representation", model, product=pipe_a, representation=rep_a)
    # Note: ifcopenshell.api edit_object_placement expects metres and scales to file units (mm) automatically!
    mat_a = np.array(
        [
            [0.0, 0.0, 1.0, 1.0],
            [0.0, 1.0, 0.0, 2.0],
            [-1.0, 0.0, 0.0, 3.0],
            [0.0, 0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    ifcopenshell.api.run("geometry.edit_object_placement", model, product=pipe_a, matrix=mat_a)

    # 2. Pipe B: IfcSweptDiskSolid (exercises tessellation fallback!), 6000 mm long, 75 mm radius (DN150)
    pipe_b = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcPipeSegment", name="CHW-BR-B")
    pipe_b.Tag = "CHW-BR-B"
    ifcopenshell.api.run("spatial.assign_container", model, relating_structure=storey, products=[pipe_b])
    curve_b = model.create_entity(
        "IfcPolyline",
        Points=[
            model.create_entity("IfcCartesianPoint", Coordinates=(1000.0, 4000.0, 3000.0)),
            model.create_entity("IfcCartesianPoint", Coordinates=(7000.0, 4000.0, 3000.0)),
        ],
    )
    disk_b = model.create_entity("IfcSweptDiskSolid", Directrix=curve_b, Radius=75.0)
    rep_b = model.create_entity(
        "IfcShapeRepresentation", ContextOfItems=body, RepresentationIdentifier="Body",
        RepresentationType="AdvancedSweptSolid", Items=[disk_b],
    )
    ifcopenshell.api.run("geometry.assign_representation", model, product=pipe_b, representation=rep_b)
    ifcopenshell.api.run("geometry.edit_object_placement", model, product=pipe_b, matrix=np.eye(4))

    # 3. Switchgear cabinet placed dangerously close (150 mm) below Pipe A -> triggers Mode A separation!
    swgr = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcElectricDistributionBoard", name="SWGR-01")
    swgr.Tag = "SWGR-01"
    ifcopenshell.api.run("spatial.assign_container", model, relating_structure=storey, products=[swgr])
    prof_s = model.create_entity("IfcRectangleProfileDef", ProfileType="AREA", XDim=2000.0, YDim=800.0)
    solid_s = model.create_entity(
        "IfcExtrudedAreaSolid",
        SweptArea=prof_s,
        Position=model.create_entity(
            "IfcAxis2Placement3D",
            Location=model.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0)),
        ),
        ExtrudedDirection=model.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
        Depth=2750.0,
    )
    rep_s = model.create_entity(
        "IfcShapeRepresentation", ContextOfItems=body, RepresentationIdentifier="Body",
        RepresentationType="SweptSolid", Items=[solid_s],
    )
    ifcopenshell.api.run("geometry.assign_representation", model, product=swgr, representation=rep_s)
    mat_s = np.eye(4, dtype=np.float64)
    mat_s[:3, 3] = [3.0, 2.0, 0.0]
    ifcopenshell.api.run("geometry.edit_object_placement", model, product=swgr, matrix=mat_s)

    model.write(str(out_path))
    return out_path


def test_independent_mm_unit_ifc4_ingestion_and_tessellation_fallback(tmp_path: Path):
    ifc_path = _author_independent_mm_mep_ifc4(tmp_path / "independent_plant_mm.ifc")
    graph, rep = ingest_ifc4_to_graph(ifc_path)

    assert rep.ifc_schema == "IFC4"
    assert rep.unit_scale_to_m == pytest.approx(0.001, abs=1e-9)
    assert rep.validation_errors == []
    assert rep.ingested_assets == 3

    by_tag = {a.tag: a for a in graph.active_design().assets}
    assert set(by_tag.keys()) == {"CHW-HDR-A", "CHW-BR-B", "SWGR-01"}

    # SweptSolid pipe converted from mm -> exact metres
    pa = by_tag["CHW-HDR-A"].geometry
    assert isinstance(pa, CylinderSegment3D)
    assert pa.length_m == pytest.approx(8.0, abs=1e-3)
    assert pa.diameter_mm == pytest.approx(200.0, abs=1.0)
    assert pa.start.x == pytest.approx(1.0, abs=1e-3)

    # SweptDiskSolid pipe recovered via ifcopenshell.geom tessellation fallback
    pb = by_tag["CHW-BR-B"].geometry
    assert isinstance(pb, CylinderSegment3D)
    assert pb.length_m == pytest.approx(6.0, abs=0.05)
    assert pb.diameter_mm == pytest.approx(150.0, abs=5.0)

    # Projection sums both pipes cleanly (8 m + 6 m = 14 m)
    proj = project_quantities(graph)
    assert float(proj.total_by_property("pipe_run", "length_m")) == pytest.approx(14.0, abs=0.05)

    # Mode A catches the electrical switchgear within 150 mm (< 300 mm min) of CHW-HDR-A!
    mode_a_findings = run_mode_a(graph)
    assert any(f.rule_id == RULE_MEP_SEPARATION and f.disposition == "fail" for f in mode_a_findings)


def test_export_then_ingest_round_trip_on_mechanical_room(tmp_path: Path):
    bundle, _, _ = generate_mechanical_room(MechanicalRoomConfig(seed=42))
    ifc_path = export_design_to_ifc4(bundle.graph, tmp_path / "mech.ifc")
    ingested, rep = ingest_ifc4_to_graph(ifc_path)
    assert rep.validation_errors == []
    assert rep.ingested_assets == 5
    by_id = ingested.active_design().asset_by_id()
    assert "asset-pipe-chw-s-01" in by_id
    assert isinstance(by_id["asset-pipe-chw-s-01"].geometry, CylinderSegment3D)
    assert by_id["asset-pipe-chw-s-01"].geometry.length_m == pytest.approx(10.0, abs=1e-3)


def test_mode_a_detects_hard_clash_and_clearance_zone_without_false_alarming_connected_valve():
    bundle, _, _ = generate_mechanical_room(MechanicalRoomConfig(seed=42))
    # Clean room has zero Mode A clashes (valve connected to pipe is NOT a false alarm!)
    assert run_mode_a(bundle.graph) == []

    # Inject a hard clash (crossing pipe intersecting CHW-S-01) and a clearance zone intrusion
    design = bundle.graph.active_design()
    design.assets.append(
        DesignAsset(
            asset_id="asset-pipe-clash",
            asset_type="pipe_run",
            tag="CLASH-PIPE",
            level_id="L0",
            coordinate_frame="world",
            geometry=CylinderSegment3D(start=Point3D(x=5.0, y=1.0, z=2.8), end=Point3D(x=5.0, y=3.0, z=2.8), radius_m=0.1),
            claims=[
                PropertyClaim(
                    claim_id="clm-clash-len", property_name="length_m", value=2.0,
                    unit="m", origin="measured", evidence_id="ev-plan-m101-revb",
                )
            ],
        )
    )
    design.assets.append(
        DesignAsset(
            asset_id="asset-cz-pump",
            asset_type="clearance_zone",
            tag="CZ-PMP-01",
            level_id="L0",
            coordinate_frame="world",
            geometry=BoxSolid3D(center=Point3D(x=5.0, y=2.4, z=2.8), size_x=1.5, size_y=1.5, size_z=1.5),
            contained_in_asset_id="asset-pump-pmp-01",
        )
    )
    findings = run_mode_a(bundle.graph)
    rule_ids = {f.rule_id for f in findings}
    assert RULE_HARD_CLASH in rule_ids
    assert RULE_CLEARANCE_ZONE in rule_ids
    assert all(f.disposition == "fail" and f.location is not None for f in findings)


def test_pure_python_excel_exporter_writes_four_valid_sheets():
    bundle, _, _ = generate_mechanical_room(
        MechanicalRoomConfig(
            seed=42,
            duplicate_pipe1_across_two_sheets=True,
            schedule_pipe1_diameter_mm=250.0,
            pipe1_lateral_offset_mm=24.0,
            pipe1_uncertainty_mm=3.0,
            include_rate_card=True,
        )
    )
    report = run_audit(bundle)
    xlsx = export_audit_workbook(bundle, report)
    wb = openpyxl.load_workbook(io.BytesIO(xlsx))
    assert wb.sheetnames == ["BOQ Reconciliation", "Priced BOM", "Audit Findings", "Reviewer Decisions"]
    assert wb["BOQ Reconciliation"]["A5"].value == "boq-line-chw-pipe"
    assert wb["BOQ Reconciliation"]["F5"].value == "FAIL"
    assert wb["Audit Findings"].max_row >= 6


def test_fastapi_endpoints_demo_ifc_upload_decisions_and_excel(tmp_path: Path):
    client = TestClient(app)

    # 1. Health check
    r_health = client.get("/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"

    # 2. Demo mechanical room (Modes A + B + C + 3D scene + point cloud)
    r_demo = client.get("/api/v1/demo/mechanical-room?allowed_offset_mm=15&include_clearance_clash=true")
    assert r_demo.status_code == 200
    body = r_demo.json()
    assert len(body["scene"]["assets"]) >= 6
    assert len(body["scene"]["point_cloud"]) > 0
    modes = {f["mode"] for f in body["audit_report"]["findings"]}
    assert {"mode_a", "mode_b", "mode_c"}.issubset(modes)

    # 3. Upload independently authored mm-unit IFC4 + contractor BOQ JSON
    ifc_path = _author_independent_mm_mep_ifc4(tmp_path / "upload_plant.ifc")
    boq_payload = {
        "submission_id": "BOQ-UP-01",
        "contractor_name": "MEP Contractor",
        "lines": [
            {
                "line_id": "boq-pipes",
                "asset_type": "pipe_run",
                "description": "Chilled Water Pipes",
                "submitted_quantity": "18.0",
                "unit": "m",
            }
        ],
    }
    with open(ifc_path, "rb") as fh:
        r_ifc = client.post(
            "/api/v1/audit/ifc",
            files={"ifc_file": ("upload_plant.ifc", fh, "application/octet-stream")},
            data={"submitted_boq_json": json.dumps(boq_payload)},
        )
    assert r_ifc.status_code == 200
    ifc_res = r_ifc.json()
    assert ifc_res["ingest_report"]["ingested_assets"] == 3
    boq_f = [f for f in ifc_res["audit_report"]["findings"] if f["rule_id"] == RULE_BOQ_RECON][0]
    assert boq_f["disposition"] == "fail"  # 18 m submitted vs ~14 m derived from IFC!

    # 4. Record separate ReviewerDecision strictly against the active run_id
    r_dec = client.post(
        f"/api/v1/runs/{body['run_id']}/decisions",
        json={
            "finding_id": body["audit_report"]["findings"][0]["finding_id"],
            "reviewer_id": "eng-01",
            "decision": "accepted",
            "note": "Verified on site.",
        },
    )
    assert r_dec.status_code == 200
    assert r_dec.json()["decision"] == "accepted"

    # 5. Excel download
    r_xlsx = client.get("/api/v1/demo/mechanical-room/excel")
    assert r_xlsx.status_code == 200
    assert "spreadsheetml" in r_xlsx.headers["content-type"]
    assert len(r_xlsx.content) > 2000
