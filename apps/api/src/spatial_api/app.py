"""FastAPI backend orchestrating persistent AuditRuns, IFC4 + BOQ + Rates + Observations ingestion,
deterministic Modes A/B/C verification, revision-scoped ReviewerDecisions & run-scoped Excel export."""
from __future__ import annotations

import json
import math
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from audit_engine.runner import run_audit
from core_bim.contracts import AuditInputBundle, RateEntry, SubmittedBoq
from core_bim.evidence import Evidence, EvidenceStore
from core_bim.graph import DesignAsset, ObservationGraph, PropertyClaim
from core_bim.ifc_ingest import ingest_ifc4_to_graph
from core_bim.projection import project_quantities
from geometry.frames import CoordinateFrame, FrameRegistry
from geometry.primitives import BoxSolid3D, Point3D
from lidar_3d.pipeline import run_lidar_scan_pipeline
from measurement.exporters.excel import export_audit_workbook
from synthetic_gen.mechanical_room import MechanicalRoomConfig, generate_mechanical_room

from .scene import build_viewer_scene
from .store import AuditRunRecord, AuditSessionStore, evaluate_run_approval_eligibility

app = FastAPI(
    title="Spatial Verification API",
    version="0.1.2",
    description="Persistent AuditRun sessions, IFC4/BOQ/Rate/Scan ingestion, Modes A/B/C & Excel BOM.",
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

SESSION_STORE = AuditSessionStore()


class DecisionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    finding_id: str = Field(min_length=1)
    reviewer_id: str = Field(min_length=1)
    decision: str
    note: str = ""
    run_id: Optional[str] = None


class AuditRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bundle: AuditInputBundle
    allowed_lateral_offset_mm: float = 15.0


def _serialize_run_response(rec: AuditRunRecord) -> Dict[str, Any]:
    """Unified response contract returned by EVERY audit endpoint (demo, IFC upload, bundle run, rerun)."""
    proj = project_quantities(rec.bundle.graph)
    scene = build_viewer_scene(rec.bundle, rec.report, point_cloud_xyz=rec.point_cloud_xyz)
    return {
        "run_id": rec.run_id,
        "project_id": rec.project_id,
        "design_revision": rec.design_revision,
        "allowed_offset_mm": rec.allowed_offset_mm,
        "ingest_report": rec.ingest_report.model_dump(mode="json") if rec.ingest_report else None,
        "lidar_report": rec.lidar_report,
        "approval_eligible": evaluate_run_approval_eligibility(rec.lidar_report, rec.report)[0],
        "approval_block_reason": evaluate_run_approval_eligibility(rec.lidar_report, rec.report)[1],
        "projection": proj.model_dump(mode="json"),
        "audit_report": rec.report.model_dump(mode="json"),
        "scene": scene,
        "evidence_store": rec.bundle.graph.evidence_store.model_dump(mode="json"),
        "submitted_boq": rec.bundle.submitted_boq.model_dump(mode="json"),
        "has_observations": any(len(og.observations) > 0 for og in rec.bundle.graph.observations),
        "has_boq_lines": bool(rec.bundle.submitted_boq.lines),
        "has_rates": bool(rec.bundle.rates),
    }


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
    rec = SESSION_STORE.save_run(bundle, report, allowed_offset_mm=allowed_offset_mm, point_cloud_xyz=cloud)
    return _serialize_run_response(rec)


@app.get("/api/v1/demo/mechanical-room/excel")
def export_demo_excel(
    seed: int = Query(default=42, ge=0),
    allowed_offset_mm: float = Query(default=15.0, ge=1.0, le=100.0),
    include_clearance_clash: bool = Query(default=True),
) -> Response:
    bundle, _, _ = _build_demo_bundle(seed, allowed_offset_mm, include_clearance_clash)
    report = run_audit(bundle, allowed_lateral_offset_mm=allowed_offset_mm)
    report.reviewer_decisions = SESSION_STORE.matching_decisions_for_report(bundle.project_id, report)
    xlsx_bytes = export_audit_workbook(bundle, report)
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{bundle.project_id}_audit_bom.xlsx"'},
    )


@app.post("/api/v1/audit/run")
def run_audit_endpoint(req: AuditRunRequest) -> Dict[str, Any]:
    report = run_audit(req.bundle, allowed_lateral_offset_mm=req.allowed_lateral_offset_mm)
    rec = SESSION_STORE.save_run(req.bundle, report, allowed_offset_mm=req.allowed_lateral_offset_mm)
    return _serialize_run_response(rec)


@app.post("/api/v1/audit/ifc")
async def audit_uploaded_ifc(
    ifc_file: UploadFile = File(...),
    project_id: Optional[str] = Form(default=None),
    design_revision: str = Form(default="IFC-REV-1"),
    submitted_boq_json: Optional[str] = Form(default=None),
    rates_json: Optional[str] = Form(default=None),
    observations_json: Optional[str] = Form(default=None),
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

    # Optional submitted BOQ
    if submitted_boq_json:
        try:
            boq = SubmittedBoq.model_validate(json.loads(submitted_boq_json))
        except (json.JSONDecodeError, ValidationError) as exc:
            raise HTTPException(status_code=422, detail=f"Invalid submitted_boq_json: {exc}") from exc
    else:
        boq = SubmittedBoq(
            submission_id=f"BOQ-{graph.project_id}-NONE",
            contractor_name="None Uploaded",
            lines=[],
        )

    # Optional rate card (dict of asset_type -> RateEntry)
    rates: Dict[str, RateEntry] = {}
    if rates_json:
        try:
            raw_rates = json.loads(rates_json)
            if not isinstance(raw_rates, dict):
                raise ValueError("rates_json must be a JSON object mapping asset_type -> RateEntry")
            rates = {k: RateEntry.model_validate(v) for k, v in raw_rates.items()}
        except (json.JSONDecodeError, ValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=f"Invalid rates_json: {exc}") from exc

    # Optional registered scan observations + frames + evidence
    if observations_json:
        try:
            obs_payload = json.loads(observations_json)
            extra_frames = list(graph.frames.frames)
            frames_by_id = {f.frame_id: f for f in extra_frames}
            for f_raw in obs_payload.get("frames", []):
                cf = CoordinateFrame.model_validate(f_raw)
                if cf.frame_id in frames_by_id:
                    if frames_by_id[cf.frame_id].model_dump() != cf.model_dump():
                        raise ValueError(
                            f"Conflicting duplicate coordinate frame definition for {cf.frame_id!r}"
                        )
                else:
                    extra_frames.append(cf)
                    frames_by_id[cf.frame_id] = cf

            extra_evs = list(graph.evidence_store.items)
            evs_by_id = {e.evidence_id: e for e in extra_evs}
            for e_raw in obs_payload.get("evidence", []):
                ev = Evidence.model_validate(e_raw)
                if ev.evidence_id in evs_by_id:
                    if evs_by_id[ev.evidence_id].model_dump() != ev.model_dump():
                        raise ValueError(
                            f"Conflicting duplicate evidence definition for {ev.evidence_id!r}"
                        )
                else:
                    extra_evs.append(ev)
                    evs_by_id[ev.evidence_id] = ev
            raw_obs_graphs = obs_payload.get("observations", [])
            obs_graphs = [ObservationGraph.model_validate(og) for og in raw_obs_graphs]
            graph = type(graph).model_validate(
                {
                    **graph.model_dump(),
                    "frames": FrameRegistry(frames=extra_frames).model_dump(),
                    "evidence_store": EvidenceStore(items=extra_evs).model_dump(),
                    "observations": [og.model_dump() for og in obs_graphs],
                }
            )
        except (json.JSONDecodeError, ValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=f"Invalid observations_json: {exc}") from exc

    bundle = AuditInputBundle(
        project_id=graph.project_id,
        layout_family="uploaded_ifc",
        split="test",
        seed=0,
        graph=graph,
        submitted_boq=boq,
        rates=rates,
    )
    report = run_audit(bundle, allowed_lateral_offset_mm=allowed_offset_mm)
    rec = SESSION_STORE.save_run(
        bundle, report, allowed_offset_mm=allowed_offset_mm, ingest_report=ingest_report
    )
    return _serialize_run_response(rec)


@app.post("/api/v1/audit/ifc-scan")
async def audit_uploaded_ifc_and_lidar_scan(
    ifc_file: UploadFile = File(...),
    scan_file: UploadFile = File(...),
    project_id: Optional[str] = Form(default=None),
    design_revision: str = Form(default="IFC-REV-1"),
    submitted_boq_json: Optional[str] = Form(default=None),
    rates_json: Optional[str] = Form(default=None),
    allowed_offset_mm: float = Form(default=15.0),
    assume_registered: bool = Form(default=False),
    registration_residual_mm: Optional[float] = Form(default=None),
    unit_scale_to_m: float = Form(default=1.0),
    voxel_size_m: float = Form(default=0.015),
) -> Dict[str, Any]:
    """End-to-end Phase 2A commercial pipeline: upload IFC4 design + raw LiDAR scan (.ply/.las/.xyz)
    -> preprocess -> ICP register -> RANSAC plane/cylinder fit -> correspondence -> Mode A/B/C audit."""
    # Validate numeric metadata BEFORE parsing either file (consistent with /rerun 1-100 mm policy!)
    if not math.isfinite(unit_scale_to_m) or unit_scale_to_m <= 0.0:
        raise HTTPException(status_code=422, detail="unit_scale_to_m must be a finite positive number.")
    if not math.isfinite(allowed_offset_mm) or not (1.0 <= allowed_offset_mm <= 100.0):
        raise HTTPException(
            status_code=422, detail="allowed_offset_mm must be finite and within [1.0, 100.0] mm."
        )
    if registration_residual_mm is not None and (
        not math.isfinite(registration_residual_mm) or registration_residual_mm < 0.0
    ):
        raise HTTPException(
            status_code=422, detail="registration_residual_mm must be finite and non-negative."
        )
    if not math.isfinite(voxel_size_m) or voxel_size_m < 0.0:
        raise HTTPException(status_code=422, detail="voxel_size_m must be finite and non-negative.")

    if not ifc_file.filename or not ifc_file.filename.lower().endswith(".ifc"):
        raise HTTPException(status_code=400, detail="Please upload a valid .ifc file.")
    if not scan_file.filename or not scan_file.filename.lower().endswith(
        (".ply", ".las", ".xyz", ".pts")
    ):
        raise HTTPException(
            status_code=400, detail="Please upload a valid point cloud (.ply, .las, .xyz, .pts)."
        )

    raw_ifc = await ifc_file.read()
    raw_scan = await scan_file.read()
    if not raw_ifc or not raw_scan:
        raise HTTPException(status_code=400, detail="Uploaded IFC or scan file is empty.")

    with tempfile.TemporaryDirectory(prefix="spatial-ifc-scan-") as tmpdir:
        tmp_ifc = Path(tmpdir) / Path(ifc_file.filename).name
        tmp_scan = Path(tmpdir) / Path(scan_file.filename).name
        tmp_ifc.write_bytes(raw_ifc)
        tmp_scan.write_bytes(raw_scan)
        try:
            graph, ingest_report = ingest_ifc4_to_graph(
                tmp_ifc,
                project_id=project_id,
                design_revision=design_revision,
                source_id=ifc_file.filename,
            )
            lidar_res = run_lidar_scan_pipeline(
                graph=graph,
                scan=tmp_scan,
                source_id=scan_file.filename,
                unit_scale_to_m=unit_scale_to_m,
                assume_registered=assume_registered,
                known_registration_residual_mm=registration_residual_mm,
                voxel_size_m=voxel_size_m if voxel_size_m > 0 else None,
            )
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"IFC/LiDAR pipeline failed: {exc}") from exc

    if submitted_boq_json:
        try:
            boq = SubmittedBoq.model_validate(json.loads(submitted_boq_json))
        except (json.JSONDecodeError, ValidationError) as exc:
            raise HTTPException(status_code=422, detail=f"Invalid submitted_boq_json: {exc}") from exc
    else:
        boq = SubmittedBoq(
            submission_id=f"BOQ-{lidar_res.graph.project_id}-NONE",
            contractor_name="None Uploaded",
            lines=[],
        )

    rates: Dict[str, RateEntry] = {}
    if rates_json:
        try:
            raw_rates = json.loads(rates_json)
            if not isinstance(raw_rates, dict):
                raise ValueError("rates_json must map asset_type -> RateEntry")
            rates = {k: RateEntry.model_validate(v) for k, v in raw_rates.items()}
        except (json.JSONDecodeError, ValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=f"Invalid rates_json: {exc}") from exc

    bundle = AuditInputBundle(
        project_id=lidar_res.graph.project_id,
        layout_family="uploaded_ifc_lidar",
        split="test",
        seed=0,
        graph=lidar_res.graph,
        submitted_boq=boq,
        rates=rates,
    )
    report = run_audit(bundle, allowed_lateral_offset_mm=allowed_offset_mm)
    rec = SESSION_STORE.save_run(
        bundle,
        report,
        allowed_offset_mm=allowed_offset_mm,
        point_cloud_xyz=lidar_res.cleaned_points_world,
        ingest_report=ingest_report,
        lidar_report=lidar_res.summary_dict(),
    )
    return _serialize_run_response(rec)


@app.get("/api/v1/runs/{run_id}")
def get_audit_run(run_id: str) -> Dict[str, Any]:
    rec = SESSION_STORE.get_run(run_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"Unknown audit run: {run_id}")
    return _serialize_run_response(rec)


@app.post("/api/v1/runs/{run_id}/rerun")
def rerun_audit_with_tolerance(
    run_id: str,
    allowed_offset_mm: float = Query(default=15.0, ge=1.0, le=100.0),
) -> Dict[str, Any]:
    """Re-evaluate the SAME uploaded/loaded project at a new tolerance without reverting to demo."""
    rec = SESSION_STORE.get_run(run_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"Unknown audit run: {run_id}")
    report = run_audit(rec.bundle, allowed_lateral_offset_mm=allowed_offset_mm)
    new_rec = SESSION_STORE.save_run(
        rec.bundle,
        report,
        allowed_offset_mm=allowed_offset_mm,
        point_cloud_xyz=rec.point_cloud_xyz,
        ingest_report=rec.ingest_report,
        lidar_report=rec.lidar_report,
    )
    return _serialize_run_response(new_rec)


@app.get("/api/v1/runs/{run_id}/excel")
def export_run_excel(run_id: str) -> Response:
    """Export the 4-sheet Excel workbook strictly for THIS audit run & project."""
    rec = SESSION_STORE.get_run(run_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"Unknown audit run: {run_id}")
    xlsx_bytes = export_audit_workbook(rec.bundle, rec.report)
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{rec.project_id}_{rec.design_revision}_{rec.run_id}_audit_bom.xlsx"'
            )
        },
    )


@app.post("/api/v1/runs/{run_id}/decisions")
def record_run_decision(run_id: str, payload: DecisionCreateRequest) -> Dict[str, Any]:
    try:
        dec = SESSION_STORE.record_decision_for_run(
            run_id=run_id,
            finding_id=payload.finding_id,
            reviewer_id=payload.reviewer_id,
            decision=payload.decision,
            note=payload.note,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return dec.model_dump(mode="json")


@app.post("/api/v1/export/excel")
def export_bundle_excel(req: AuditRunRequest) -> Response:
    report = run_audit(req.bundle, allowed_lateral_offset_mm=req.allowed_lateral_offset_mm)
    report.reviewer_decisions = SESSION_STORE.matching_decisions_for_report(req.bundle.project_id, report)
    xlsx_bytes = export_audit_workbook(req.bundle, report)
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{req.bundle.project_id}_audit_bom.xlsx"'},
    )


@app.post("/api/v1/projects/{project_id}/decisions")
def record_reviewer_decision(project_id: str, payload: DecisionCreateRequest) -> Dict[str, Any]:
    """Attach a reviewer decision to an explicit `run_id`, or atomically to the sole AuditRun of
    `project_id` inside one SQLite write transaction (preventing concurrent-run approval races)."""
    if payload.run_id is not None:
        rec = SESSION_STORE.get_run(payload.run_id)
        if rec is None or rec.project_id != project_id:
            raise HTTPException(
                status_code=404,
                detail=f"Audit run {payload.run_id!r} not found for project {project_id!r}",
            )
        try:
            dec = SESSION_STORE.record_decision_for_run(
                run_id=rec.run_id,
                finding_id=payload.finding_id,
                reviewer_id=payload.reviewer_id,
                decision=payload.decision,
                note=payload.note,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (ValueError, ValidationError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return dec.model_dump(mode="json")

    try:
        dec = SESSION_STORE.record_decision_for_sole_project_run(
            project_id=project_id,
            finding_id=payload.finding_id,
            reviewer_id=payload.reviewer_id,
            decision=payload.decision,
            note=payload.note,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (RuntimeError, PermissionError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return dec.model_dump(mode="json")


@app.get("/api/v1/projects/{project_id}/decisions")
def list_reviewer_decisions(project_id: str) -> List[Dict[str, Any]]:
    return [d.model_dump(mode="json") for d in SESSION_STORE.list_project_decision_history(project_id)]
