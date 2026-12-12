"""FastAPI backend orchestrating IFC4 ingestion, deterministic Modes A/B/C audits,
ReviewerDecisions, Excel exports, and Three.js spatial evidence scenes."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from audit_engine.models import AuditReport, ReviewerDecision
from audit_engine.runner import run_audit
from core_bim.contracts import AuditInputBundle, SubmittedBoq
from core_bim.graph import DesignAsset, PropertyClaim
from core_bim.ifc_ingest import ingest_ifc4_to_graph
from core_bim.projection import project_quantities
from geometry.primitives import BoxSolid3D, Point3D
from measurement.exporters.excel import export_audit_workbook
from synthetic_gen.mechanical_room import MechanicalRoomConfig, generate_mechanical_room

from .scene import build_viewer_scene

app = FastAPI(
    title="Spatial Verification API",
    version="0.1.1",
    description="Deterministic IFC4 ingestion, BOQ/BOM reconciliation, Mode A/B/C verification & 3D evidence API.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory reviewer decision ledger (kept strictly separate from deterministic AuditFindings)
_REVIEWER_DECISIONS: Dict[str, List[ReviewerDecision]] = {}


class DecisionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    finding_id: str = Field(min_length=1)
    reviewer_id: str = Field(min_length=1)
    decision: str
    note: str = ""


class AuditRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bundle: AuditInputBundle
    allowed_lateral_offset_mm: float = 15.0


def _build_demo_bundle(seed: int, allowed_offset_mm: float, include_clearance_clash: bool):
    cfg = MechanicalRoomConfig(
        seed=seed,
        allowed_lateral_offset_mm=allowed_offset_mm,
        duplicate_pipe1_across_two_sheets=True,
        schedule_pipe1_diameter_mm=250.0,
        include_superseded_rev_a=True,
        pipe1_lateral_offset_mm=24.0,
        pipe1_uncertainty_mm=3.0,
        pipe2_lateral_offset_mm=18.0,
        pipe2_uncertainty_mm=5.0,
        include_rate_card=True,
    )
    bundle, manifest, cloud = generate_mechanical_room(cfg)

    if include_clearance_clash:
        design = bundle.graph.active_design()
        design.assets.append(
            DesignAsset(
                asset_id="asset-swgr-mdb-01",
                asset_type="switchgear",
                tag="MDB-01",
                level_id="L0",
                coordinate_frame="world",
                geometry=BoxSolid3D(center=Point3D(x=9.5, y=1.0, z=1.1), size_x=2.4, size_y=0.8, size_z=2.2),
                contained_in_asset_id="asset-room-mech-01",
                claims=[
                    PropertyClaim(
                        claim_id="clm-mdb-vol",
                        property_name="volume_m3",
                        value=4.224,
                        unit="m3",
                        origin="measured",
                        evidence_id="ev-plan-m101-revb",
                    )
                ],
                metadata={"service": "415V_main_distribution_board"},
            )
        )
        design.assets.append(
            DesignAsset(
                asset_id="asset-cz-mdb-01",
                asset_type="clearance_zone",
                tag="CZ-MDB-01 (1.2m NEC Working Clearance)",
                level_id="L0",
                coordinate_frame="world",
                geometry=BoxSolid3D(center=Point3D(x=9.5, y=2.0, z=1.5), size_x=2.4, size_y=1.2, size_z=3.0),
                contained_in_asset_id="asset-swgr-mdb-01",
                claims=[
                    PropertyClaim(
                        claim_id="clm-cz-rule",
                        property_name="rule_ref",
                        value="NEC-110.26",
                        unit="code",
                        origin="derived",
                        evidence_id="ev-plan-m101-revb",
                    )
                ],
            )
        )

    return bundle, manifest, cloud


@app.get("/health")
def health() -> Dict[str, str]:
    return {"status": "ok", "version": app.version}


@app.get("/api/v1/demo/mechanical-room")
def get_demo_mechanical_room(
    seed: int = Query(default=42, ge=0),
    allowed_offset_mm: float = Query(default=15.0, ge=1.0, le=100.0),
    include_clearance_clash: bool = Query(default=True),
) -> Dict[str, Any]:
    bundle, _, cloud = _build_demo_bundle(seed, allowed_offset_mm, include_clearance_clash)
    report = run_audit(bundle, allowed_lateral_offset_mm=allowed_offset_mm)
    report.reviewer_decisions = list(_REVIEWER_DECISIONS.get(bundle.project_id, []))
    proj = project_quantities(bundle.graph)
    scene = build_viewer_scene(bundle, report, point_cloud_xyz=cloud)
    return {
        "project_id": bundle.project_id,
        "allowed_offset_mm": allowed_offset_mm,
        "projection": proj.model_dump(mode="json"),
        "audit_report": report.model_dump(mode="json"),
        "scene": scene,
        "evidence_store": bundle.graph.evidence_store.model_dump(mode="json"),
        "submitted_boq": bundle.submitted_boq.model_dump(mode="json"),
    }


@app.get("/api/v1/demo/mechanical-room/excel")
def export_demo_excel(
    seed: int = Query(default=42, ge=0),
    allowed_offset_mm: float = Query(default=15.0, ge=1.0, le=100.0),
    include_clearance_clash: bool = Query(default=True),
) -> Response:
    bundle, _, _ = _build_demo_bundle(seed, allowed_offset_mm, include_clearance_clash)
    report = run_audit(bundle, allowed_lateral_offset_mm=allowed_offset_mm)
    report.reviewer_decisions = list(_REVIEWER_DECISIONS.get(bundle.project_id, []))
    xlsx_bytes = export_audit_workbook(bundle, report)
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{bundle.project_id}_audit_bom.xlsx"'},
    )


@app.post("/api/v1/audit/run")
def run_audit_endpoint(req: AuditRunRequest) -> Dict[str, Any]:
    report = run_audit(req.bundle, allowed_lateral_offset_mm=req.allowed_lateral_offset_mm)
    report.reviewer_decisions = list(_REVIEWER_DECISIONS.get(req.bundle.project_id, []))
    proj = project_quantities(req.bundle.graph)
    scene = build_viewer_scene(req.bundle, report)
    return {
        "projection": proj.model_dump(mode="json"),
        "audit_report": report.model_dump(mode="json"),
        "scene": scene,
    }


@app.post("/api/v1/audit/ifc")
async def audit_uploaded_ifc(
    ifc_file: UploadFile = File(...),
    project_id: Optional[str] = Form(default=None),
    design_revision: str = Form(default="IFC-REV-1"),
    submitted_boq_json: Optional[str] = Form(default=None),
    allowed_offset_mm: float = Form(default=15.0),
) -> Dict[str, Any]:
    if not ifc_file.filename or not ifc_file.filename.lower().endswith(".ifc"):
        raise HTTPException(status_code=400, detail="Please upload a valid .ifc file.")

    raw = await ifc_file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Uploaded IFC file is empty.")

    with tempfile.TemporaryDirectory(prefix="spatial-ifc-") as tmpdir:
        tmp_path = Path(tmpdir) / Path(ifc_file.filename).name
        tmp_path.write_bytes(raw)
        try:
            graph, ingest_report = ingest_ifc4_to_graph(
                tmp_path,
                project_id=project_id,
                design_revision=design_revision,
                source_id=ifc_file.filename,
            )
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"IFC ingestion failed: {exc}") from exc

    if submitted_boq_json:
        try:
            boq = SubmittedBoq.model_validate(json.loads(submitted_boq_json))
        except (json.JSONDecodeError, ValidationError) as exc:
            raise HTTPException(status_code=422, detail=f"Invalid submitted_boq_json: {exc}") from exc
    else:
        boq = SubmittedBoq(
            submission_id=f"BOQ-{graph.project_id}-EMPTY",
            contractor_name="None Uploaded",
            lines=[],
        )

    bundle = AuditInputBundle(
        project_id=graph.project_id,
        layout_family="uploaded_ifc",
        split="test",
        seed=0,
        graph=graph,
        submitted_boq=boq,
    )
    report = run_audit(bundle, allowed_lateral_offset_mm=allowed_offset_mm)
    report.reviewer_decisions = list(_REVIEWER_DECISIONS.get(bundle.project_id, []))
    proj = project_quantities(graph)
    scene = build_viewer_scene(bundle, report)
    return {
        "ingest_report": ingest_report.model_dump(mode="json"),
        "projection": proj.model_dump(mode="json"),
        "audit_report": report.model_dump(mode="json"),
        "scene": scene,
        "evidence_store": graph.evidence_store.model_dump(mode="json"),
    }


@app.post("/api/v1/export/excel")
def export_bundle_excel(req: AuditRunRequest) -> Response:
    report = run_audit(req.bundle, allowed_lateral_offset_mm=req.allowed_lateral_offset_mm)
    report.reviewer_decisions = list(_REVIEWER_DECISIONS.get(req.bundle.project_id, []))
    xlsx_bytes = export_audit_workbook(req.bundle, report)
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{req.bundle.project_id}_audit_bom.xlsx"'},
    )


@app.post("/api/v1/projects/{project_id}/decisions")
def record_reviewer_decision(project_id: str, payload: DecisionCreateRequest) -> Dict[str, Any]:
    try:
        dec = ReviewerDecision(
            finding_id=payload.finding_id,
            reviewer_id=payload.reviewer_id,
            decision=payload.decision,  # type: ignore[arg-type]
            note=payload.note,
        )
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    _REVIEWER_DECISIONS.setdefault(project_id, []).append(dec)
    return dec.model_dump(mode="json")


@app.get("/api/v1/projects/{project_id}/decisions")
def list_reviewer_decisions(project_id: str) -> List[Dict[str, Any]]:
    return [d.model_dump(mode="json") for d in _REVIEWER_DECISIONS.get(project_id, [])]
