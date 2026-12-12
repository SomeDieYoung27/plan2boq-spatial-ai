"""Top-level deterministic audit runner (Modes A, B, C) and independent manifest comparator."""
from __future__ import annotations

from typing import Dict, List, Set, Tuple

from core_bim.contracts import AuditInputBundle, ExpectedDefectManifest

from .mode_a import run_mode_a
from .mode_b import run_mode_b
from .mode_c import run_mode_c
from .models import AuditReport


def run_audit(
    bundle: AuditInputBundle,
    allowed_lateral_offset_mm: float = 15.0,
    include_mode_a: bool = True,
) -> AuditReport:
    """Run deterministic Modes A, B, and C against an AuditInputBundle (zero synthetic_gen imports)."""
    findings = []
    if include_mode_a:
        findings.extend(run_mode_a(bundle.graph))
    findings.extend(run_mode_b(bundle))
    findings.extend(run_mode_c(bundle.graph, allowed_lateral_offset_mm=allowed_lateral_offset_mm))
    return AuditReport(
        project_id=bundle.project_id,
        design_revision=bundle.graph.active_design_revision,
        findings=findings,
    )


def compare_report_to_manifest(
    report: AuditReport,
    manifest: ExpectedDefectManifest,
) -> Dict[str, List[Tuple[str, str, str]]]:
    """Compare non-pass (fail/review) actual findings against independent ExpectedDefectManifest.

    Returns dict with `missing` (expected defects not caught) and `unexpected` (false alarms).
    """
    expected_set: Set[Tuple[str, str, str]] = {
        (item.rule_id, item.asset_id, item.expected_disposition)
        for item in manifest.expected_items
        if item.expected_disposition != "pass"
    }
    actual_set: Set[Tuple[str, str, str]] = {
        (f.rule_id, f.asset_id, f.disposition)
        for f in report.findings
        if f.disposition != "pass"
    }
    return {
        "missing": sorted(expected_set - actual_set),
        "unexpected": sorted(actual_set - expected_set),
    }
