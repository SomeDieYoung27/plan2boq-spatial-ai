"""Single-command Phase 0 exit-gate CLI: regenerate mechanical room, IFC4 round-trip & audit report."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from core_bim.ifc_io import export_design_to_ifc4, round_trip_read_ifc4
from synthetic_gen.mechanical_room import (
    MechanicalRoomConfig,
    generate_mechanical_room,
    write_ascii_ply,
)

from .runner import run_audit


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
    report = run_audit(bundle, allowed_lateral_offset_mm=15.0)

    args.out.mkdir(parents=True, exist_ok=True)
    ifc_path = export_design_to_ifc4(bundle.graph, args.out / "mechanical_room.ifc")
    ifc_rt = round_trip_read_ifc4(ifc_path)
    ply_path = write_ascii_ply(cloud, args.out / "mechanical_room_scan.ply")
    (args.out / "audit_report.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
    (args.out / "ifc_roundtrip.json").write_text(ifc_rt.model_dump_json(indent=2), encoding="utf-8")
    (args.out / "expected_manifest.json").write_text(manifest.model_dump_json(indent=2), encoding="utf-8")

    summary = {
        "project_id": bundle.project_id,
        "split": bundle.split,
        "ifc_schema": ifc_rt.schema_name,
        "ifc_validation_errors": len(ifc_rt.validation_errors),
        "ifc_elements": len(ifc_rt.elements),
        "point_cloud_vertices": int(len(cloud)),
        "ply_path": str(ply_path),
        "audit_counts": report.counts(),
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
