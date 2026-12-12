"""Audit Mode B: Grouped BOQ reconciliation, unit normalization, quarantine propagation & schedule checks."""
from __future__ import annotations

from collections import OrderedDict
from decimal import Decimal
from typing import Dict, List, Optional, Tuple

from core_bim.contracts import AuditInputBundle, SubmittedBoqLine
from core_bim.projection import PROJECTED_ASSET_PROPERTIES, project_quantities

from .models import AuditFinding, CostImpact

RULE_BOQ_RECON = "MODE_B_BOQ_QUANTITY_RECON"
RULE_SCHEDULE_DIAMETER = "MODE_B_SCHEDULE_PLAN_DIAMETER"
RULE_REVISION_SUPERSESSION = "MODE_B_REVISION_SUPERSESSION"
RULE_VERSION = "1.1.0"

# Canonical SI unit conversion factors (family -> {unit_alias: factor_to_canonical})
_UNIT_CONVERSIONS: Dict[str, Tuple[str, Decimal]] = {
    "m": ("m", Decimal("1")),
    "rm": ("m", Decimal("1")),
    "mm": ("m", Decimal("0.001")),
    "cm": ("m", Decimal("0.01")),
    "ft": ("m", Decimal("0.3048")),
    "rft": ("m", Decimal("0.3048")),
    "in": ("m", Decimal("0.0254")),
    "nos": ("nos", Decimal("1")),
    "no": ("nos", Decimal("1")),
    "ea": ("nos", Decimal("1")),
    "each": ("nos", Decimal("1")),
    "count": ("nos", Decimal("1")),
}


def _normalize_quantity(qty: Decimal, raw_unit: str) -> Optional[Tuple[Decimal, str]]:
    key = raw_unit.strip().lower()
    if key not in _UNIT_CONVERSIONS:
        return None
    canonical_unit, factor = _UNIT_CONVERSIONS[key]
    return ((qty * factor).quantize(Decimal("0.0001")), canonical_unit)


def run_mode_b(
    bundle: AuditInputBundle,
    quantity_tol: Decimal = Decimal("0.01"),
) -> List[AuditFinding]:
    """Deterministic Mode B cross-sheet & grouped BOQ reconciliation (zero LLM guessing)."""
    graph = bundle.graph
    design = graph.active_design()
    proj = project_quantities(graph)
    findings: List[AuditFinding] = []

    # 1. Group compatible contractor BOQ lines before comparing against deduplicated design quantities
    groups: "OrderedDict[Tuple[str, str, str, str], List[SubmittedBoqLine]]" = OrderedDict()
    for line in bundle.submitted_boq.lines:
        gkey = (line.asset_type, line.system, line.spec, line.scope)
        groups.setdefault(gkey, []).append(line)

    for (asset_type, system, spec, scope), group_lines in groups.items():
        group_id = group_lines[0].line_id if len(group_lines) == 1 else f"group-{group_lines[0].line_id}"
        line_ids = [ln.line_id for ln in group_lines]

        # Do not compare unprojected categories (e.g., slab) against a silent default of 0
        if asset_type not in PROJECTED_ASSET_PROPERTIES:
            findings.append(
                AuditFinding(
                    finding_id=f"find-boq-{group_id}",
                    rule_id=RULE_BOQ_RECON,
                    rule_version=RULE_VERSION,
                    mode="mode_b",
                    asset_id=group_lines[0].line_id,
                    design_revision=design.design_revision,
                    evidence_ids=[],
                    unit=group_lines[0].unit,
                    disposition="review",
                    summary=(
                        f"Asset category {asset_type!r} (lines {', '.join(line_ids)}) is not yet "
                        "projected for automated BOQ reconciliation; route to manual QS review."
                    ),
                )
            )
            continue

        prop_name, canonical_unit = PROJECTED_ASSET_PROPERTIES[asset_type]

        # Normalize & sum all compatible lines in this reconciliation group
        normalized_total = Decimal("0")
        unit_errors: List[str] = []
        for ln in group_lines:
            norm = _normalize_quantity(ln.submitted_quantity, ln.unit)
            if norm is None:
                unit_errors.append(f"{ln.line_id} has unsupported unit {ln.unit!r}")
            else:
                norm_qty, norm_unit = norm
                if norm_unit != canonical_unit:
                    unit_errors.append(
                        f"{ln.line_id} unit {ln.unit!r} ({norm_unit}) is incompatible with "
                        f"design canonical unit {canonical_unit!r}"
                    )
                else:
                    normalized_total += norm_qty

        matching_rows = [
            r for r in proj.rows if r.asset_type == asset_type and r.property_name == prop_name
        ]
        derived_qty = proj.total_by_property(asset_type, prop_name)
        evidence_ids = sorted({eid for r in matching_rows for eid in r.active_evidence_ids})
        superseded_ids = sorted(
            {eid for r in matching_rows for eid in r.excluded_superseded_evidence_ids}
        )
        quarantined_items = proj.quarantined_for(asset_type, prop_name)

        # Reject incompatible / unsupported units explicitly (never pass 20 ft vs 20 m!)
        if unit_errors:
            findings.append(
                AuditFinding(
                    finding_id=f"find-boq-{group_id}",
                    rule_id=RULE_BOQ_RECON,
                    rule_version=RULE_VERSION,
                    mode="mode_b",
                    asset_id=group_lines[0].line_id,
                    design_revision=design.design_revision,
                    evidence_ids=evidence_ids,
                    expected_value=float(derived_qty),
                    unit=canonical_unit,
                    disposition="fail",
                    summary="Unit normalization failure: " + "; ".join(unit_errors),
                )
            )
            continue

        # Propagate quarantined design quantities -> REVIEW (withhold cost_impact until resolved!)
        if quarantined_items:
            q_ev_ids = sorted(
                set(evidence_ids) | {eid for q in quarantined_items for eid in q.evidence_ids}
            )
            q_reasons = "; ".join(q.reason for q in quarantined_items)
            findings.append(
                AuditFinding(
                    finding_id=f"find-boq-{group_id}",
                    rule_id=RULE_BOQ_RECON,
                    rule_version=RULE_VERSION,
                    mode="mode_b",
                    asset_id=group_lines[0].line_id,
                    design_revision=design.design_revision,
                    evidence_ids=q_ev_ids,
                    expected_value=float(derived_qty),
                    observed_value=float(normalized_total),
                    unit=canonical_unit,
                    disposition="review",
                    summary=(
                        f"Incomplete design quantity for {asset_type} (lines {', '.join(line_ids)}): "
                        f"known uncontested subtotal is {derived_qty} {canonical_unit}, submitted "
                        f"{normalized_total} {canonical_unit}, but {len(quarantined_items)} asset(s) "
                        f"are quarantined ({q_reasons}). Final reconciliation and cost withheld pending review."
                    ),
                    cost_impact=None,
                )
            )
            continue

        diff = normalized_total - derived_qty

        # Compute cost impact ONCE per reconciled group (only with explicit rate source + currency + date)
        cost_impact = None
        if abs(diff) > quantity_tol and asset_type in bundle.rates:
            rate = bundle.rates[asset_type]
            rate_norm = _normalize_quantity(Decimal("1"), rate.unit)
            if rate_norm is not None and rate_norm[1] == canonical_unit:
                unit_rate_per_canonical = rate.unit_rate / rate_norm[0]
                cost_impact = CostImpact(
                    amount=(abs(diff) * unit_rate_per_canonical).quantize(Decimal("0.01")),
                    currency=rate.currency,
                    rate_source=rate.rate_source,
                    effective_date=rate.effective_date,
                    basis=(
                        f"|{normalized_total} - {derived_qty}| {canonical_unit} "
                        f"x {unit_rate_per_canonical}/{canonical_unit}"
                    ),
                )

        if abs(diff) <= quantity_tol:
            findings.append(
                AuditFinding(
                    finding_id=f"find-boq-{group_id}",
                    rule_id=RULE_BOQ_RECON,
                    rule_version=RULE_VERSION,
                    mode="mode_b",
                    asset_id=group_lines[0].line_id,
                    design_revision=design.design_revision,
                    evidence_ids=evidence_ids,
                    expected_value=float(derived_qty),
                    observed_value=float(normalized_total),
                    unit=canonical_unit,
                    disposition="pass",
                    summary=(
                        f"Reconciled BOQ group ({', '.join(line_ids)}) matches deduplicated design "
                        f"quantity ({derived_qty} {canonical_unit})."
                    ),
                )
            )
        else:
            direction = "excess" if diff > 0 else "shortfall"
            findings.append(
                AuditFinding(
                    finding_id=f"find-boq-{group_id}",
                    rule_id=RULE_BOQ_RECON,
                    rule_version=RULE_VERSION,
                    mode="mode_b",
                    asset_id=group_lines[0].line_id,
                    design_revision=design.design_revision,
                    evidence_ids=evidence_ids,
                    expected_value=float(derived_qty),
                    observed_value=float(normalized_total),
                    unit=canonical_unit,
                    disposition="fail",
                    summary=(
                        f"BOQ quantity {direction} of {abs(diff)} {canonical_unit} across lines "
                        f"({', '.join(line_ids)}): derived {derived_qty} {canonical_unit} across "
                        f"{len(matching_rows)} distinct asset(s), submitted {normalized_total} "
                        f"{canonical_unit} (linked evidence: {', '.join(evidence_ids)})."
                    ),
                    cost_impact=cost_impact,
                )
            )

        if superseded_ids:
            findings.append(
                AuditFinding(
                    finding_id=f"find-superseded-{group_id}",
                    rule_id=RULE_REVISION_SUPERSESSION,
                    rule_version=RULE_VERSION,
                    mode="mode_b",
                    asset_id=group_lines[0].line_id,
                    design_revision=design.design_revision,
                    evidence_ids=superseded_ids,
                    expected_value=float(derived_qty),
                    observed_value=float(derived_qty),
                    unit=canonical_unit,
                    disposition="pass",
                    summary=(
                        f"Retained {len(superseded_ids)} superseded revision evidence item(s) for "
                        f"audit trail and excluded them from active quantities ({', '.join(superseded_ids)})."
                    ),
                )
            )

    # 2. Schedule vs. active plan diameter conflicts — explicit role assignment (plan=expected, schedule=observed)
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
            plan_claims = [
                c
                for c in active_dia
                if graph.evidence_store.get(c.evidence_id).source_type in ("pdf", "dxf", "dwg", "ifc")
                or c.origin == "measured"
            ]
            sched_claims = [
                c
                for c in active_dia
                if graph.evidence_store.get(c.evidence_id).source_type == "schedule"
                or c.origin == "schedule"
            ]
            if plan_claims and sched_claims:
                expected_val = float(plan_claims[0].value)
                observed_val = float(sched_claims[0].value)
            else:
                ordered = sorted(active_dia, key=lambda c: c.evidence_id)
                expected_val = float(ordered[0].value)
                observed_val = float(ordered[-1].value)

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
                    expected_value=expected_val,
                    observed_value=observed_val,
                    unit="mm",
                    disposition="fail",
                    summary=f"Diameter disagreement on {asset.tag}: " + " vs. ".join(claim_desc),
                )
            )

    return findings
