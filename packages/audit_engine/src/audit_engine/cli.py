"""Single-command Phase 0.1 exit-gate CLI: replayable inputs, IFC4 round-trip, audit & strict exit code.

Returns exit code 0 ONLY when:
1. IFC4 schema validation has 0 errors, AND
2. Actual audit findings match the independent ExpectedDefectManifest with 0 missing and 0 unexpected findings.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from core_bim.ifc_io import export_design_to_ifc4, round_trip_read_ifc4
from synthetic_gen.mechanical_room import (
    MechanicalRoomConfig,
    build_replayable_sheet_artifacts,
    generate_mechanical_room,
    write_ascii_ply,
)

from .runner import compare_report_to_manifest, run_audit


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Regenerate Phase 0 mechanical room sample and audit report.")
    parser.add_argument("--out", type=Path, default=Path("outputs/phase0_sample"), help="Output directory")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed")
    args = parser.parse_args(argv)

    cfg = MechanicalRoomConfig(
        seed=args.seed,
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
    plan_doc, schedule_doc = build_replayable_sheet_artifacts(cfg)
    report = run_audit(bundle, allowed_lateral_offset_mm=cfg.allowed_lateral_offset_mm)
    manifest_diff = compare_report_to_manifest(report, manifest)

    inputs_dir = args.out / "inputs"
    gt_dir = args.out / "ground_truth"
    inputs_dir.mkdir(parents=True, exist_ok=True)
    gt_dir.mkdir(parents=True, exist_ok=True)

    # Persist replayable inputs separately from independent ground truth
    (inputs_dir / "input_bundle.json").write_text(bundle.model_dump_json(indent=2), encoding="utf-8")
    (inputs_dir / "plan_sheet.json").write_text(json.dumps(plan_doc, indent=2), encoding="utf-8")
    (inputs_dir / "schedule_table.json").write_text(json.dumps(schedule_doc, indent=2), encoding="utf-8")
    (inputs_dir / "submitted_boq.json").write_text(
        bundle.submitted_boq.model_dump_json(indent=2), encoding="utf-8"
    )
    ply_path = write_ascii_ply(cloud, inputs_dir / "mechanical_room_scan.ply")

    # Export IFC4 and independently verify physical geometry & schema
    ifc_path = export_design_to_ifc4(bundle.graph, args.out / "mechanical_room.ifc")
    ifc_rt = round_trip_read_ifc4(ifc_path)

    (args.out / "audit_report.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
    (args.out / "ifc_roundtrip.json").write_text(ifc_rt.model_dump_json(indent=2), encoding="utf-8")
    (gt_dir / "expected_manifest.json").write_text(manifest.model_dump_json(indent=2), encoding="utf-8")

    ok = (
        len(ifc_rt.validation_errors) == 0
        and len(manifest_diff["missing"]) == 0
        and len(manifest_diff["unexpected"]) == 0
    )

    summary = {
        "project_id": bundle.project_id,
        "split": bundle.split,
        "ifc_schema": ifc_rt.schema_name,
        "ifc_validation_errors": len(ifc_rt.validation_errors),
        "ifc_elements": len(ifc_rt.elements),
        "point_cloud_vertices": int(len(cloud)),
        "ply_path": str(ply_path),
        "audit_counts": report.counts(),
        "manifest_match": manifest_diff,
        "exit_gate_passed": ok,
    }
    print(json.dumps(summary, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
