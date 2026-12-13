"""Independent held-out 2D Vector CAD (DXF) & Vector PDF extraction benchmark (Phase 2B Item 4).

Evaluates exact hybrid 2D extraction (`vision_2d`) across:
- Millimetre & metre DXF drawings (`$INSUNITS=4` and `$INSUNITS=6`)
- Real Vector PDF drawings at `1:50` and `1:100` scales (parsed via `pypdfium2`, Apache/BSD)
- Multi-revision lineage (superseded REV-A vs active REV-B)
- Cross-sheet Plan-vs-Schedule contradictions (verified through `audit_engine.mode_b`)
- Raster-only scanned PDF trap (MUST flag `requires_ml_or_review=True`, zero silent clean pass)

Reports `dev` and held-out `eval` metrics strictly separately, keeping missed pipes in the
recall denominator.
"""
from __future__ import annotations

import argparse
import json
import math
import tempfile
import time
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import ezdxf

from audit_engine.mode_b import RULE_BOQ_RECON, RULE_SCHEDULE_DIAMETER, run_mode_b
from core_bim.contracts import AuditInputBundle, SubmittedBoq, SubmittedBoqLine
from vision_2d.extractors import DrawingSheetInput
from vision_2d.io.scale import METRES_PER_POINT_AT_1_1
from vision_2d.pipeline import extract_2d_package_to_graph
from vision_2d.schedule import parse_pipe_schedule_csv


@dataclass(frozen=True)
class PipeTruth2D:
    tag: str
    length_m: float
    diameter_mm: float


@dataclass(frozen=True)
class Vision2DSiteResult:
    site_id: str
    split: str
    document_kind: str
    requires_ml_or_review: bool
    expected_pipes: int
    extracted_pipes: int
    matched_pipes: int
    pipe_recall: float
    pipe_precision: float
    length_mape_pct: Optional[float]
    diameter_accuracy: Optional[float]
    expected_schedule_conflicts: int
    caught_schedule_conflicts: int
    raster_trap_caught: Optional[bool]
    runtime_ms: float


def write_minimal_vector_pdf(
    path: Path,
    width_pt: float,
    height_pt: float,
    lines: Sequence[Tuple[Tuple[float, float], Tuple[float, float], Tuple[float, float, float]]],
    texts: Sequence[Tuple[str, float, float]],
) -> Path:
    """Write a standards-compliant PDF 1.4 vector drawing (PDF bottom-left origin, points)."""
    stream_parts: List[str] = ["1.2 w"]
    for (x0, y0), (x1, y1), (r, g, b) in lines:
        stream_parts.append(f"{r:.3f} {g:.3f} {b:.3f} RG {x0:.2f} {y0:.2f} m {x1:.2f} {y1:.2f} l S")
    for txt, tx, ty in texts:
        esc = txt.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream_parts.append(f"0 0 0 rg BT /F1 9 Tf 1 0 0 1 {tx:.2f} {ty:.2f} Tm ({esc}) Tj ET")
    stream_bytes = ("\n".join(stream_parts) + "\n").encode("latin-1")

    objects = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        (
            f"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 {width_pt:.2f} {height_pt:.2f}] "
            f"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n"
        ).encode("latin-1"),
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        (
            f"5 0 obj << /Length {len(stream_bytes)} >> stream\n".encode("latin-1")
            + stream_bytes
            + b"endstream endobj\n"
        ),
    ]
    return _assemble_pdf(path, objects)


def write_minimal_raster_only_pdf(path: Path, width_pt: float = 595.0, height_pt: float = 420.0) -> Path:
    """Write a PDF 1.4 page containing ONLY an embedded raster Image XObject and zero vector paths."""
    img_data = bytes([180, 180, 180] * 16)  # 4x4 RGB pixels
    content = b"q 500 0 0 350 40 35 cm /Im1 Do Q\n"
    objects = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        (
            f"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 {width_pt:.2f} {height_pt:.2f}] "
            f"/Resources << /XObject << /Im1 4 0 R >> >> /Contents 5 0 R >> endobj\n"
        ).encode("latin-1"),
        (
            f"4 0 obj << /Type /XObject /Subtype /Image /Width 4 /Height 4 "
            f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Length {len(img_data)} >> stream\n".encode("latin-1")
            + img_data
            + b"\nendstream endobj\n"
        ),
        (
            f"5 0 obj << /Length {len(content)} >> stream\n".encode("latin-1")
            + content
            + b"endstream endobj\n"
        ),
    ]
    return _assemble_pdf(path, objects)


def _assemble_pdf(path: Path, objects: Sequence[bytes]) -> Path:
    out = bytearray(b"%PDF-1.4\n")
    offsets: List[int] = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(
        f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1")
    )
    path.write_bytes(bytes(out))
    return path


def _write_dxf_plan(
    path: Path,
    insunits: int,
    room_size_m: Tuple[float, float],
    pipes: Sequence[Tuple[str, Tuple[float, float], Tuple[float, float], float]],
    equipment: Sequence[Tuple[float, float, float, float]] = (),
) -> Path:
    """Write an independent DXF drawing in mm (`insunits=4`) or metres (`insunits=6`)."""
    scale = 1000.0 if insunits == 4 else 1.0
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = insunits
    msp = doc.modelspace()
    lx, ly = room_size_m[0] * scale, room_size_m[1] * scale
    msp.add_lwpolyline([(0, 0), (lx, 0), (lx, ly), (0, ly)], close=True, dxfattribs={"layer": "A-WALL-ROOM"})
    for x0, y0, x1, y1 in equipment:
        msp.add_lwpolyline(
            [(x0 * scale, y0 * scale), (x1 * scale, y0 * scale), (x1 * scale, y1 * scale), (x0 * scale, y1 * scale)],
            close=True,
            dxfattribs={"layer": "M-EQUIP-PUMP"},
        )
    for tag, a, b, dia_mm in pipes:
        p0 = (a[0] * scale, a[1] * scale)
        p1 = (b[0] * scale, b[1] * scale)
        msp.add_line(p0, p1, dxfattribs={"layer": "M-CHW-PIPE"})
        mid = (0.5 * (p0[0] + p1[0]), 0.5 * (p0[1] + p1[1]) + 0.15 * scale)
        msp.add_text(
            f"{tag} DN{int(dia_mm)} EL +2.85m",
            dxfattribs={"layer": "M-ANNO-TEXT", "height": 0.15 * scale, "insert": mid},
        )
    doc.saveas(str(path))
    return path


def _score_site(
    site_id: str,
    split: str,
    res,
    truth: Sequence[PipeTruth2D],
    expected_schedule_conflicts: int = 0,
    expect_raster_trap: bool = False,
    elapsed_ms: float = 0.0,
) -> Vision2DSiteResult:
    rep = res.sheet_reports[-1]
    if expect_raster_trap:
        caught = rep.document_kind == "raster_only_pdf" and res.requires_ml_or_review
        return Vision2DSiteResult(
            site_id=site_id,
            split=split,
            document_kind=rep.document_kind,
            requires_ml_or_review=res.requires_ml_or_review,
            expected_pipes=0,
            extracted_pipes=0,
            matched_pipes=0,
            pipe_recall=1.0,
            pipe_precision=1.0,
            length_mape_pct=None,
            diameter_accuracy=None,
            expected_schedule_conflicts=0,
            caught_schedule_conflicts=0,
            raster_trap_caught=caught,
            runtime_ms=round(elapsed_ms, 2),
        )

    design = res.graph.active_design()
    pipes = [a for a in design.assets if a.asset_type == "pipe_run"]
    by_tag = {a.tag.upper(): a for a in pipes}

    matched = 0
    len_errs: List[float] = []
    dia_ok = 0
    for gt in truth:
        asset = by_tag.get(gt.tag.upper())
        if asset is None:
            continue
        matched += 1
        # Use active measured length claim
        len_m = float(asset.geometry.length_m)
        len_errs.append(abs(len_m - gt.length_m) / max(gt.length_m, 1e-6) * 100.0)
        dia_mm = round(float(asset.geometry.radius_m) * 2000.0, 1)
        if abs(dia_mm - gt.diameter_mm) <= 1.0:
            dia_ok += 1

    bundle = AuditInputBundle(
        project_id=res.graph.project_id,
        layout_family=site_id,
        split="val" if split == "dev" else "test",
        seed=42,
        graph=res.graph,
        submitted_boq=SubmittedBoq(submission_id="SUB-2D", contractor_name="MEP-Benchmark", lines=[]),
        rates={},
    )
    mode_b_findings = run_mode_b(bundle)
    sched_conflicts = sum(1 for f in mode_b_findings if f.rule_id == RULE_SCHEDULE_DIAMETER)

    return Vision2DSiteResult(
        site_id=site_id,
        split=split,
        document_kind=rep.document_kind,
        requires_ml_or_review=res.requires_ml_or_review,
        expected_pipes=len(truth),
        extracted_pipes=len(pipes),
        matched_pipes=matched,
        pipe_recall=round(matched / max(1, len(truth)), 4),
        pipe_precision=round(matched / max(1, len(pipes)), 4),
        length_mape_pct=round(sum(len_errs) / len(len_errs), 3) if len_errs else None,
        diameter_accuracy=round(dia_ok / max(1, len(truth)), 4),
        expected_schedule_conflicts=expected_schedule_conflicts,
        caught_schedule_conflicts=sched_conflicts,
        raster_trap_caught=None,
        runtime_ms=round(elapsed_ms, 2),
    )


def run_vision2d_benchmark(out_dir: Optional[Path] = None) -> Dict[str, object]:
    results: List[Vision2DSiteResult] = []
    with tempfile.TemporaryDirectory(prefix="vision2d_bench_") as tmp:
        root = Path(tmp)

        # 1. DEV — Millimetre DXF mechanical room (3 pipes + equipment)
        t0 = time.perf_counter()
        p1 = _write_dxf_plan(
            root / "dev_mech_mm.dxf",
            insunits=4,
            room_size_m=(12.0, 8.0),
            pipes=[
                ("CHW-HDR-01", (1.0, 2.0), (10.0, 2.0), 200.0),
                ("CHW-RET-01", (1.0, 4.0), (10.0, 4.0), 150.0),
                ("CHW-BR-02", (2.0, 6.0), (7.5, 6.0), 100.0),
            ],
            equipment=[(1.0, 0.5, 2.6, 1.4)],
        )
        res1 = extract_2d_package_to_graph("V2D-DEV-01", [DrawingSheetInput(p1, "M-101", "REV-A")])
        results.append(
            _score_site(
                "dxf_mech_room_mm_dev",
                "dev",
                res1,
                [
                    PipeTruth2D("CHW-HDR-01", 9.0, 200.0),
                    PipeTruth2D("CHW-RET-01", 9.0, 150.0),
                    PipeTruth2D("CHW-BR-02", 5.5, 100.0),
                ],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        )

        # 2. EVAL — Metre DXF chiller plant + schedule conflict (DN250 schedule vs DN200 plan)
        t0 = time.perf_counter()
        p2 = _write_dxf_plan(
            root / "eval_chiller_m.dxf",
            insunits=6,
            room_size_m=(14.0, 10.0),
            pipes=[
                ("CHW-SUP-01", (1.0, 2.0), (12.0, 2.0), 200.0),
                ("CHW-RET-02", (1.0, 4.5), (12.0, 4.5), 200.0),
                ("CHW-RIS-03", (4.0, 5.5), (4.0, 9.0), 150.0),
                ("CHW-BYP-04", (8.0, 5.5), (11.5, 8.5), 100.0),
            ],
        )
        sched2 = parse_pipe_schedule_csv(
            "tag,diameter_mm,length_m\nCHW-SUP-01,250,11.0\nCHW-RET-02,200,11.0\n",
            sheet_id="M-501",
            source_revision="REV-B",
        )
        res2 = extract_2d_package_to_graph(
            "V2D-EVAL-01",
            [DrawingSheetInput(p2, "M-101", "REV-B")],
            schedules=[sched2],
        )
        results.append(
            _score_site(
                "dxf_chiller_plant_m_eval",
                "eval",
                res2,
                [
                    PipeTruth2D("CHW-SUP-01", 11.0, 200.0),
                    PipeTruth2D("CHW-RET-02", 11.0, 200.0),
                    PipeTruth2D("CHW-RIS-03", 3.5, 150.0),
                    PipeTruth2D("CHW-BYP-04", math.hypot(3.5, 3.0), 100.0),
                ],
                expected_schedule_conflicts=1,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        )

        # 3. EVAL — Vector PDF at SCALE 1:50 with superseded REV-A + active REV-B
        t0 = time.perf_counter()
        ppm_50 = 1.0 / (50.0 * METRES_PER_POINT_AT_1_1)  # points per metre at 1:50
        def _pt50(xm: float, ym: float) -> Tuple[float, float]:
            return (40.0 + xm * ppm_50, 50.0 + ym * ppm_50)

        pdf_reva = write_minimal_vector_pdf(
            root / "eval_pdf_50_reva.pdf",
            842.0,
            595.0,
            lines=[
                (_pt50(0.0, 0.0), _pt50(10.0, 0.0), (0.0, 0.0, 0.0)),
                (_pt50(10.0, 0.0), _pt50(10.0, 6.0), (0.0, 0.0, 0.0)),
                (_pt50(10.0, 6.0), _pt50(0.0, 6.0), (0.0, 0.0, 0.0)),
                (_pt50(0.0, 6.0), _pt50(0.0, 0.0), (0.0, 0.0, 0.0)),
                (_pt50(1.0, 2.0), _pt50(7.0, 2.0), (0.0, 0.2, 0.9)),  # old 6 m length
            ],
            texts=[
                ("SCALE 1:50", 680.0, 30.0),
                ("CHW-P101 DN200", *_pt50(3.5, 2.25)),
            ],
        )
        pdf_revb = write_minimal_vector_pdf(
            root / "eval_pdf_50_revb.pdf",
            842.0,
            595.0,
            lines=[
                (_pt50(0.0, 0.0), _pt50(10.0, 0.0), (0.0, 0.0, 0.0)),
                (_pt50(10.0, 0.0), _pt50(10.0, 6.0), (0.0, 0.0, 0.0)),
                (_pt50(10.0, 6.0), _pt50(0.0, 6.0), (0.0, 0.0, 0.0)),
                (_pt50(0.0, 6.0), _pt50(0.0, 0.0), (0.0, 0.0, 0.0)),
                (_pt50(1.0, 2.0), _pt50(9.0, 2.0), (0.0, 0.2, 0.9)),  # revised 8 m length
                (_pt50(1.0, 4.2), _pt50(8.0, 4.2), (0.0, 0.7, 0.8)),  # 7 m return
            ],
            texts=[
                ("SCALE 1:50", 680.0, 30.0),
                ("CHW-P101 DN200", *_pt50(4.5, 2.25)),
                ("CHW-P102 DN150", *_pt50(4.0, 4.45)),
            ],
        )
        res3 = extract_2d_package_to_graph(
            "V2D-EVAL-02",
            [
                DrawingSheetInput(pdf_reva, "M-201", "REV-A", status="superseded"),
                DrawingSheetInput(pdf_revb, "M-201", "REV-B", status="active"),
            ],
        )
        results.append(
            _score_site(
                "pdf_vector_scale50_eval",
                "eval",
                res3,
                [PipeTruth2D("CHW-P101", 8.0, 200.0), PipeTruth2D("CHW-P102", 7.0, 150.0)],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        )

        # 4. EVAL — Vector PDF at SCALE 1:100
        t0 = time.perf_counter()
        ppm_100 = 1.0 / (100.0 * METRES_PER_POINT_AT_1_1)
        def _pt100(xm: float, ym: float) -> Tuple[float, float]:
            return (50.0 + xm * ppm_100, 60.0 + ym * ppm_100)

        pdf_100 = write_minimal_vector_pdf(
            root / "eval_pdf_100.pdf",
            842.0,
            595.0,
            lines=[
                (_pt100(0.0, 0.0), _pt100(20.0, 0.0), (0.0, 0.0, 0.0)),
                (_pt100(20.0, 0.0), _pt100(20.0, 12.0), (0.0, 0.0, 0.0)),
                (_pt100(20.0, 12.0), _pt100(0.0, 12.0), (0.0, 0.0, 0.0)),
                (_pt100(0.0, 12.0), _pt100(0.0, 0.0), (0.0, 0.0, 0.0)),
                (_pt100(2.0, 3.0), _pt100(18.0, 3.0), (0.85, 0.1, 0.1)),
                (_pt100(2.0, 8.0), _pt100(14.0, 8.0), (0.1, 0.7, 0.2)),
            ],
            texts=[
                ("SCALE 1:100", 650.0, 30.0),
                ("FWS-HDR-01 DN150", *_pt100(9.0, 3.4)),
                ("CWS-RET-02 DN100", *_pt100(8.0, 8.4)),
            ],
        )
        res4 = extract_2d_package_to_graph("V2D-EVAL-03", [DrawingSheetInput(pdf_100, "M-301", "REV-C")])
        results.append(
            _score_site(
                "pdf_vector_scale100_eval",
                "eval",
                res4,
                [PipeTruth2D("FWS-HDR-01", 16.0, 150.0), PipeTruth2D("CWS-RET-02", 12.0, 100.0)],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        )

        # 5. EVAL — Raster-only scanned PDF trap (MUST flag requires_ml_or_review=True)
        t0 = time.perf_counter()
        pdf_raster = write_minimal_raster_only_pdf(root / "eval_raster_scan.pdf")
        res5 = extract_2d_package_to_graph("V2D-EVAL-RASTER", [DrawingSheetInput(pdf_raster, "M-999", "REV-0")])
        results.append(
            _score_site(
                "pdf_raster_trap_eval",
                "eval",
                res5,
                [],
                expect_raster_trap=True,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        )

    def _agg(subset: Sequence[Vision2DSiteResult]) -> Dict[str, object]:
        vec = [r for r in subset if r.raster_trap_caught is None]
        traps = [r for r in subset if r.raster_trap_caught is not None]
        tot_exp = sum(r.expected_pipes for r in vec)
        tot_ext = sum(r.extracted_pipes for r in vec)
        tot_mat = sum(r.matched_pipes for r in vec)
        mapes = [r.length_mape_pct for r in vec if r.length_mape_pct is not None]
        dias = [r.diameter_accuracy for r in vec if r.diameter_accuracy is not None]
        return {
            "site_count": len(subset),
            "vector_sites": len(vec),
            "expected_pipes": tot_exp,
            "extracted_pipes": tot_ext,
            "matched_pipes": tot_mat,
            "pipe_recall": round(tot_mat / max(1, tot_exp), 4),
            "pipe_precision": round(tot_mat / max(1, tot_ext), 4),
            "mean_length_mape_pct": round(sum(mapes) / len(mapes), 3) if mapes else None,
            "mean_diameter_accuracy": round(sum(dias) / len(dias), 4) if dias else None,
            "schedule_conflicts_caught": sum(r.caught_schedule_conflicts for r in vec),
            "schedule_conflicts_expected": sum(r.expected_schedule_conflicts for r in vec),
            "raster_traps_caught": sum(1 for r in traps if r.raster_trap_caught),
            "raster_traps_total": len(traps),
        }

    payload = {
        "benchmark": "phase_2b_vision2d_vector_extraction",
        "dev_summary": _agg([r for r in results if r.split == "dev"]),
        "eval_summary": _agg([r for r in results if r.split == "eval"]),
        "sites": [asdict(r) for r in results],
    }

    if out_dir is not None:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "scorecard.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Phase 2B Item 4 2D Vector CAD/PDF benchmark")
    parser.add_argument("--out", type=Path, default=Path("outputs/benchmarks/vision2d_phase2b"))
    args = parser.parse_args()
    summary = run_vision2d_benchmark(out_dir=args.out)
    print(json.dumps(summary["eval_summary"], indent=2))


if __name__ == "__main__":
    main()
