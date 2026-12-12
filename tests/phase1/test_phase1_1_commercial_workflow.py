"""Phase 1.1 Commercial Exit Test:
End-to-end verification of an independently authored millimetre MEP IFC4 + contractor BOQ +
imperial rate card (USD/ft) + registered synthetic scan observations through one persistent
AuditRun session -> tolerance rerun -> revision-scoped decision -> priced Excel workbook."""
from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path

import openpyxl
from fastapi.testclient import TestClient

import spatial_api.app as api_app
from spatial_api.app import app
from spatial_api.store import AuditSessionStore


def _load_independent_ifc_author():
    sibling = Path(__file__).with_name("test_ifc_ingest_mode_a_and_api.py")
    spec = importlib.util.spec_from_file_location("_phase1_ifc_fixture", sibling)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._author_independent_mm_mep_ifc4


_author_independent_mm_mep_ifc4 = _load_independent_ifc_author()


def _build_registered_scan_observations_payload(
    project_id: str,
    pipe_a_id: str,
    pipe_b_id: str,
) -> dict:
    """Build registered LiDAR observations for CHW-HDR-A (24 +/- 3 mm) and CHW-BR-B (18 +/- 5 mm)."""
    return {
        "frames": [
            {
                "frame_id": "scan_epoch_1",
                "parent_frame_id": "world",
                "transform_to_parent": {
                    "rotation": [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
                    "translation": [0.0, 0.0, 0.0],
                },
            }
        ],
        "evidence": [
            {
                "evidence_id": "ev-lidar-pilot-01",
                "source_type": "lidar",
                "source_id": "chiller_plant_scan_2026_12.e57",
                "source_revision": "SCAN-01",
                "extraction_method": "lidar_ransac",
                "confidence": 0.96,
                "uncertainty_mm": 3.0,
                "coordinate_frame": "scan_epoch_1",
                "timestamp": "2026-12-12T10:00:00+00:00",
                "status": "active",
            }
        ],
        "observations": [
            {
                "capture_id": "cap-pilot-01",
                "project_id": project_id,
                "observations": [
                    {
                        "observation_id": "obs-hdr-a",
                        "matched_asset_id": pipe_a_id,
                        # Design Pipe A is (1, 2, 3) -> (9, 2, 3); shift laterally +24 mm in Y -> FAIL at 15 mm
                        "geometry": {
                            "kind": "cylinder3d",
                            "start": {"x": 1.0, "y": 2.024, "z": 3.0},
                            "end": {"x": 9.0, "y": 2.024, "z": 3.0},
                            "radius_m": 0.1,
                        },
                        "coordinate_frame": "scan_epoch_1",
                        "sensor_tier": "survey_controlled",
                        "uncertainty_mm": 3.0,
                        "registration_residual_mm": 1.8,
                        "evidence_ids": ["ev-lidar-pilot-01"],
                    },
                    {
                        "observation_id": "obs-br-b",
                        "matched_asset_id": pipe_b_id,
                        # Design Pipe B is (1, 4, 3) -> (7, 4, 3); shift laterally +18 mm in Y -> REVIEW at 15 mm
                        "geometry": {
                            "kind": "cylinder3d",
                            "start": {"x": 1.0, "y": 4.018, "z": 3.0},
                            "end": {"x": 7.0, "y": 4.018, "z": 3.0},
                            "radius_m": 0.075,
                        },
                        "coordinate_frame": "scan_epoch_1",
                        "sensor_tier": "survey_controlled",
                        "uncertainty_mm": 5.0,
                        "registration_residual_mm": 1.8,
                        "evidence_ids": ["ev-lidar-pilot-01"],
                    },
                ],
            }
        ],
    }


def test_phase1_1_full_commercial_uploaded_ifc_workflow(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(api_app, "SESSION_STORE", AuditSessionStore(tmp_path / "pilot_sessions.sqlite3"))
    ifc_path = _author_independent_mm_mep_ifc4(tmp_path / "dc_commercial_pilot.ifc")
    client = TestClient(app)

    # Step 1: Discover asset IDs by uploading IFC alone (no BOQ, no scan)
    probe = client.post(
        "/api/v1/audit/ifc",
        files={"ifc_file": ("dc_commercial_pilot.ifc", ifc_path.read_bytes(), "application/octet-stream")},
        data={"project_id": "DC-COMMERCIAL-PROBE", "design_revision": "REV-0"},
    )
    assert probe.status_code == 200
    probe_body = probe.json()
    probe_by_tag = {a["tag"]: a for a in probe_body["scene"]["assets"]}
    pipe_a_id = probe_by_tag["CHW-HDR-A"]["asset_id"]
    pipe_b_id = probe_by_tag["CHW-BR-B"]["asset_id"]
    # CHW-BR-B has no Mode A clash, no BOQ, and no observation -> MUST be "unchecked", never "pass"!
    assert probe_by_tag["CHW-BR-B"]["verdict"] == "unchecked"

    # Step 2: Upload full commercial package: IFC + contractor BOQ + USD/ft rate card + registered scan
    boq_payload = {
        "submission_id": "SUB-PILOT-2026-01",
        "contractor_name": "Apex Industrial MEP LLC",
        "lines": [
            {
                "line_id": "BOQ-PILOT-PIPE",
                "asset_type": "pipe_run",
                "description": "Chilled Water Piping (Header + Branch)",
                "submitted_quantity": "20.0",
                "unit": "m",
            },
        ],
    }
    rates_payload = {
        "pipe_run": {
            "asset_type": "pipe_run",
            "unit": "ft",
            "unit_rate": "30.48",  # Exact $100.00 / m after imperial conversion
            "currency": "USD",
            "rate_source": "EPC Contract Schedule C",
            "effective_date": "2026-01-01",
        },
    }
    obs_payload = _build_registered_scan_observations_payload(
        "DC-COMMERCIAL-PILOT", pipe_a_id, pipe_b_id
    )

    resp = client.post(
        "/api/v1/audit/ifc",
        files={"ifc_file": ("dc_commercial_pilot.ifc", ifc_path.read_bytes(), "application/octet-stream")},
        data={
            "project_id": "DC-COMMERCIAL-PILOT",
            "design_revision": "IFC-REV-4",
            "submitted_boq_json": json.dumps(boq_payload),
            "rates_json": json.dumps(rates_payload),
            "observations_json": json.dumps(obs_payload),
            "allowed_offset_mm": "15.0",
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()

    run_id = body["run_id"]
    assert run_id.startswith("run-")
    assert body["project_id"] == "DC-COMMERCIAL-PILOT"
    assert body["design_revision"] == "IFC-REV-4"
    assert body["has_boq_lines"] is True
    assert body["has_rates"] is True
    assert body["has_observations"] is True

    findings = body["audit_report"]["findings"]
    # Mode B: 20 m submitted vs 14 m derived -> 6 m excess * $100/m = $600
    boq_pipe = next(f for f in findings if f["asset_id"] == "BOQ-PILOT-PIPE")
    assert boq_pipe["disposition"] == "fail"
    assert abs(boq_pipe["expected_value"] - 14.0) < 0.05
    assert abs(float(boq_pipe["cost_impact"]["amount"]) - 600.0) < 0.50

    # Mode C at 15 mm: Pipe A (24 +/- 3 mm -> [21, 27]) FAIL, Pipe B (18 +/- 5 mm -> [13, 23]) REVIEW
    obs_a = next(f for f in findings if f["mode"] == "mode_c" and f["asset_id"] == pipe_a_id)
    obs_b = next(f for f in findings if f["mode"] == "mode_c" and f["asset_id"] == pipe_b_id)
    assert obs_a["disposition"] == "fail"
    assert obs_b["disposition"] == "review"

    # Dynamic bounds computed from uploaded IFC coordinates
    assert body["scene"]["bounds"]["radius"] > 1.0
    # Mode A catches switchgear separation and links both assets via related_asset_ids
    sep_findings = [f for f in findings if f["mode"] == "mode_a" and f["disposition"] == "fail"]
    assert sep_findings
    assert any(len(f["related_asset_ids"]) >= 1 for f in sep_findings)

    # Step 3: Rerun SAME run at 25 mm tolerance -> retains uploaded project, flips dispositions!
    rerun = client.post(f"/api/v1/runs/{run_id}/rerun?allowed_offset_mm=25.0")
    assert rerun.status_code == 200, rerun.text
    rerun_body = rerun.json()
    rerun_id = rerun_body["run_id"]
    assert rerun_body["project_id"] == "DC-COMMERCIAL-PILOT"
    assert rerun_body["design_revision"] == "IFC-REV-4"
    rerun_findings = rerun_body["audit_report"]["findings"]
    obs_a_25 = next(f for f in rerun_findings if f["mode"] == "mode_c" and f["asset_id"] == pipe_a_id)
    obs_b_25 = next(f for f in rerun_findings if f["mode"] == "mode_c" and f["asset_id"] == pipe_b_id)
    # 24 +/- 3 -> [21, 27] straddles 25 -> REVIEW; 18 +/- 5 -> [13, 23] <= 25 -> PASS
    assert obs_a_25["disposition"] == "review"
    assert obs_b_25["disposition"] == "pass"

    # Step 4: Submit reviewer decision on run (invalid finding_id rejected with 422, valid persists)
    bad_dec = client.post(
        f"/api/v1/runs/{rerun_id}/decisions",
        json={"finding_id": "nonexistent-finding", "reviewer_id": "qs@pilot.io", "decision": "accepted"},
    )
    assert bad_dec.status_code == 422

    ok_dec = client.post(
        f"/api/v1/runs/{rerun_id}/decisions",
        json={
            "finding_id": boq_pipe["finding_id"],
            "reviewer_id": "qs@pilot.io",
            "decision": "accepted",
            "note": "Confirmed 6 m excess claim against IFC rev 4.",
        },
    )
    assert ok_dec.status_code == 200, ok_dec.text
    assert ok_dec.json()["finding_id"] == boq_pipe["finding_id"]
    assert ok_dec.json()["run_id"] == rerun_id

    # Reloading run preserves the decision
    reloaded = client.get(f"/api/v1/runs/{rerun_id}")
    assert reloaded.status_code == 200
    assert len(reloaded.json()["audit_report"]["reviewer_decisions"]) == 1

    # Uploading a new design revision does NOT inherit old acceptance
    rev5 = client.post(
        "/api/v1/audit/ifc",
        files={"ifc_file": ("dc_commercial_pilot.ifc", ifc_path.read_bytes(), "application/octet-stream")},
        data={
            "project_id": "DC-COMMERCIAL-PILOT",
            "design_revision": "IFC-REV-5",
            "submitted_boq_json": json.dumps(boq_payload),
            "rates_json": json.dumps(rates_payload),
        },
    )
    assert rev5.status_code == 200
    assert rev5.json()["audit_report"]["reviewer_decisions"] == []

    # Step 5: Export Excel workbook strictly for the uploaded run_id (never demo!)
    xlsx_resp = client.get(f"/api/v1/runs/{rerun_id}/excel")
    assert xlsx_resp.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_resp.content))
    assert wb.sheetnames == [
        "BOQ Reconciliation",
        "Priced BOM",
        "Audit Findings",
        "Reviewer Decisions",
    ]
    boq_text = "\n".join(
        str(cell)
        for row in wb["BOQ Reconciliation"].iter_rows(values_only=True)
        for cell in row
        if cell is not None
    )
    assert "DC-COMMERCIAL-PILOT" in boq_text
    assert "IFC-REV-4" in boq_text
    assert "DC-MECH-001" not in boq_text

    # Verify Priced BOM uses shared imperial rate conversion ($30.48/ft -> $100/m * 14 m = $1,400)
    bom_rows = [
        r for r in wb["Priced BOM"].iter_rows(min_row=5, values_only=True) if r[0] == "pipe_run"
    ]
    assert len(bom_rows) == 2
    total_qty = sum(float(r[2]) for r in bom_rows)
    total_ext = sum(float(r[6]) for r in bom_rows)
    assert abs(total_qty - 14.0) < 0.05
    assert abs(total_ext - 1400.0) < 1.0
    assert all(r[9] == "PRICED" for r in bom_rows)

    # Verify Reviewer Decisions sheet captured our recorded decision
    dec_text = "\n".join(
        str(cell)
        for row in wb["Reviewer Decisions"].iter_rows(values_only=True)
        for cell in row
        if cell is not None
    )
    assert "qs@pilot.io" in dec_text
    assert boq_pipe["finding_id"] in dec_text
