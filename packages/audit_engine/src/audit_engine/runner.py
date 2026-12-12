"""Top-level Phase 0 deterministic audit runner."""
from __future__ import annotations

from synthetic_gen.mechanical_room import AuditInputBundle

from .mode_b import run_mode_b
from .mode_c import run_mode_c
from .models import AuditReport


def run_audit(
    bundle: AuditInputBundle,
    allowed_lateral_offset_mm: float = 15.0,
) -> AuditReport:
    """Run deterministic Modes B and C against an AuditInputBundle (no expected manifest access)."""
    findings = []
    findings.extend(run_mode_b(bundle))
    findings.extend(run_mode_c(bundle.graph, allowed_lateral_offset_mm=allowed_lateral_offset_mm))
    return AuditReport(
        project_id=bundle.project_id,
        design_revision=bundle.graph.active_design_revision,
        findings=findings,
    )
