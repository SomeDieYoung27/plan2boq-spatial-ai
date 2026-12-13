"""Phase 2B Item 4 tests: hybrid 2D Vector DXF & Vector PDF extraction into `core_bim`,
Mode B Plan-vs-Schedule & BOQ integration, revision superseding, and held-out 2D benchmark."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from audit_engine.mode_b import RULE_BOQ_RECON, RULE_SCHEDULE_DIAMETER, run_mode_b
from benchmarks.perception.vision2d_benchmark import (
    _write_dxf_plan,
    run_vision2d_benchmark,
    write_minimal_raster_only_pdf,
)
from core_bim.contracts import AuditInputBundle, SubmittedBoq, SubmittedBoqLine
from vision_2d import DrawingSheetInput, extract_2d_package_to_graph, parse_pipe_schedule_csv


def test_dxf_and_schedule_feed_directly_into_mode_b_audit(tmp_path: Path):
    """Exact vector DXF coordinates -> core_bim DesignGraph -> Mode B catches BOTH a
    schedule diameter conflict AND contractor BOQ overbilling without losing precision."""
    dxf_path = _write_dxf_plan(
        tmp_path / "plant.dxf",
        insunits=4,  # mm
        room_size_m=(12.0, 8.0),
        pipes=[
            ("CHW-HDR-01", (1.0, 2.0), (11.0, 2.0), 200.0),  # 10.0 m
            ("CHW-RET-01", (1.0, 4.0), (9.0, 4.0), 150.0),   # 8.0 m
        ],
    )
    sched = parse_pipe_schedule_csv(
        "tag,diameter_mm,length_m\nCHW-HDR-01,250,10.0\nCHW-RET-01,150,8.0\n",
        sheet_id="M-501",
        source_revision="REV-B",
    )
    res = extract_2d_package_to_graph(
        "DC-2D-AUDIT",
        [DrawingSheetInput(dxf_path, "M-101", "REV-B")],
        schedules=[sched],
    )
    assert not res.requires_ml_or_review
    assert res.sheet_reports[0].scale_source == "dxf_insunits"
    assert res.sheet_reports[0].pipes_extracted == 2

    bundle = AuditInputBundle(
        project_id="DC-2D-AUDIT",
        layout_family="dc_2d_dxf_audit",
        split="test",
        seed=42,
        graph=res.graph,
        submitted_boq=SubmittedBoq(
            submission_id="SUB-01",
            contractor_name="Industrial MEP Corp",
            lines=[
                SubmittedBoqLine(
                    line_id="L1",
                    asset_type="pipe_run",
                    description="Chilled Water Piping",
                    submitted_quantity=Decimal("24.0"),  # Design is 18.0 m -> 6 m excess!
                    unit="m",
                )
            ],
        ),
        rates={},
    )
    findings = run_mode_b(bundle)
    assert any(f.rule_id == RULE_SCHEDULE_DIAMETER and f.disposition == "fail" for f in findings), findings
    assert any(f.rule_id == RULE_BOQ_RECON and f.disposition == "fail" for f in findings), findings


def test_raster_only_pdf_flags_ml_review_instead_of_silent_clean_pass(tmp_path: Path):
    raster_pdf = write_minimal_raster_only_pdf(tmp_path / "scanned_plan.pdf")
    res = extract_2d_package_to_graph("DC-SCAN-PDF", [DrawingSheetInput(raster_pdf, "M-900", "REV-0")])
    assert res.requires_ml_or_review is True
    assert res.sheet_reports[0].document_kind == "raster_only_pdf"
    assert res.sheet_reports[0].pipes_extracted == 0
    assert any("raster" in w.lower() for w in res.warnings)


def test_vision2d_held_out_benchmark(tmp_path: Path):
    payload = run_vision2d_benchmark(out_dir=tmp_path)
    assert (tmp_path / "scorecard.json").exists()
    ev = payload["eval_summary"]
    assert ev["pipe_recall"] == 1.0, payload
    assert ev["pipe_precision"] == 1.0, payload
    assert ev["mean_length_mape_pct"] < 0.2, payload
    assert ev["mean_diameter_accuracy"] == 1.0, payload
    assert ev["schedule_conflicts_caught"] == ev["schedule_conflicts_expected"] == 1, payload
    assert ev["raster_traps_caught"] == ev["raster_traps_total"] == 1, payload
