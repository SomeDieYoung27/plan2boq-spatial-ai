"""Audit Mode B: Cross-sheet, schedule-vs-plan, revision supersession, and BOQ quantity checks."""
from __future__ import annotations

from decimal import Decimal
from typing import List

from core_bim.projection import project_quantities
from synthetic_gen.mechanical_room import AuditInputBundle

from .models import AuditFinding, CostImpact

RULE_BOQ_RECON = "MODE_B_BOQ_QUANTITY_RECON"
RULE_SCHEDULE_DIAMETER = "MODE_B_SCHEDULE_PLAN_DIAMETER"
RULE_REVISION_SUPERSESSION = "MODE_B_REVISION_SUPERSESSION"
RULE_VERSION = "1.0.0"


def run_mode_b(
    bundle: AuditInputBundle,
    quantity_tol: Decimal = Decimal("0.01"),
) -> List[AuditFinding]:
    """Deterministic Mode B cross-sheet & BOQ reconciliation (zero LLM guessing)."""
    graph = bundle.graph
    design = graph.active_design()
    proj = project_quantities(graph)
    findings: List[AuditFinding] = []

    # 1. Submitted BOQ reconciliation against deduplicated projected design quantities
    for line in bundle.submitted_boq.lines:
        if line.asset_type == "pipe_run":
            derived_qty = proj.total_by_property("pipe_run", "length_m")
            matching_rows = [r for r in proj.rows if r.asset_type == "pipe_run" and r.property_name == "length_m"]
        else:
            derived_qty = proj.total_by_property(line.asset_type, "count")
            matching_rows = [r for r in proj.rows if r.asset_type == line.asset_type and r.property_name == "count"]

        evidence_ids = sorted({eid for r in matching_rows for eid in r.active_evidence_ids})
        superseded_ids = sorted({eid for r in matching_rows for eid in r.excluded_superseded_evidence_ids})
        diff = line.submitted_quantity - derived_qty

        cost_impact = None
        if abs(diff) > quantity_tol and line.asset_type in bundle.rates:
            rate = bundle.rates[line.asset_type]
            if rate.unit == line.unit:
                cost_impact = CostImpact(
                    amount=(abs(diff) * rate.unit_rate).quantize(Decimal("0.01")),
                    currency=rate.currency,
                    rate_source=rate.rate_source,
                    effective_date=rate.effective_date,
                    basis=f"|{line.submitted_quantity} - {derived_qty}| {line.unit} x {rate.unit_rate}/{rate.unit}",
                )

        if abs(diff) <= quantity_tol:
            findings.append(
                AuditFinding(
                    finding_id=f"find-boq-{line.line_id}",
                    rule_id=RULE_BOQ_RECON,
                    rule_version=RULE_VERSION,
                    mode="mode_b",
                    asset_id=line.line_id,
                    design_revision=design.design_revision,
                    evidence_ids=evidence_ids,
                    expected_value=float(derived_qty),
                    observed_value=float(line.submitted_quantity),
                    unit=line.unit,
                    disposition="pass",
                    summary=(
                        f"BOQ line {line.line_id} matches deduplicated design quantity "
                        f"({derived_qty} {line.unit})."
                    ),
                )
            )
        else:
            direction = "excess" if diff > 0 else "shortfall"
            findings.append(
                AuditFinding(
                    finding_id=f"find-boq-{line.line_id}",
                    rule_id=RULE_BOQ_RECON,
                    rule_version=RULE_VERSION,
                    mode="mode_b",
                    asset_id=line.line_id,
                    design_revision=design.design_revision,
                    evidence_ids=evidence_ids,
                    expected_value=float(derived_qty),
                    observed_value=float(line.submitted_quantity),
                    unit=line.unit,
                    disposition="fail",
                    summary=(
                        f"BOQ quantity {direction} of {abs(diff)} {line.unit}: derived {derived_qty} {line.unit} "
                        f"across {len(matching_rows)} distinct asset(s), submitted {line.submitted_quantity} {line.unit} "
                        f"(linked evidence: {', '.join(evidence_ids)})."
                    ),
                    cost_impact=cost_impact,
                )
            )

        if superseded_ids:
            findings.append(
                AuditFinding(
                    finding_id=f"find-superseded-{line.line_id}",
                    rule_id=RULE_REVISION_SUPERSESSION,
                    rule_version=RULE_VERSION,
                    mode="mode_b",
                    asset_id=line.line_id,
                    design_revision=design.design_revision,
                    evidence_ids=superseded_ids,
                    expected_value=float(derived_qty),
                    observed_value=float(derived_qty),
                    unit=line.unit,
                    disposition="pass",
                    summary=(
                        f"Retained {len(superseded_ids)} superseded revision evidence item(s) for audit trail "
                        f"and excluded them from active quantities ({', '.join(superseded_ids)})."
                    ),
                )
            )

    # 2. Schedule vs. active plan diameter conflicts on every asset
    for asset in design.assets:
        active_dia = [
            c
            for c in asset.claims
            if c.property_name == "diameter_mm" and graph.evidence_store.is_active(c.evidence_id)
        ]
        if len(active_dia) < 2:
            continue
        vals = [float(c.value) for c in active_dia]
        if max(vals) - min(vals) > 1e-6:
            ev_ids = sorted({c.evidence_id for c in active_dia})
            claim_desc = []
            for c in active_dia:
                ev = graph.evidence_store.get(c.evidence_id)
                claim_desc.append(f"{ev.source_id} ({ev.source_revision}): {float(c.value):.0f} mm")
            findings.append(
                AuditFinding(
                    finding_id=f"find-dia-conflict-{asset.asset_id}",
                    rule_id=RULE_SCHEDULE_DIAMETER,
                    rule_version=RULE_VERSION,
                    mode="mode_b",
                    asset_id=asset.asset_id,
                    design_revision=design.design_revision,
                    evidence_ids=ev_ids,
                    expected_value=min(vals),
                    observed_value=max(vals),
                    unit="mm",
                    disposition="fail",
                    summary=f"Diameter disagreement on {asset.tag}: " + " vs. ".join(claim_desc),
                )
            )

    return findings
