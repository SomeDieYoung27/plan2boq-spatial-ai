"""Audit Mode B: Allocation-aware BOQ reconciliation, canonical unit normalization,
quarantine propagation & schedule-vs-plan diameter checks."""
from __future__ import annotations

from collections import OrderedDict
from decimal import Decimal
from typing import Dict, List, Optional, Set, Tuple

from core_bim.contracts import AuditInputBundle, SubmittedBoqLine
from core_bim.projection import PROJECTED_ASSET_PROPERTIES, project_quantities
from measurement.pricing import normalize_quantity as _normalize_quantity
from measurement.pricing import price_quantity

from .models import AuditFinding, CostImpact

RULE_BOQ_RECON = "MODE_B_BOQ_QUANTITY_RECON"
RULE_SCHEDULE_DIAMETER = "MODE_B_SCHEDULE_PLAN_DIAMETER"
RULE_REVISION_SUPERSESSION = "MODE_B_REVISION_SUPERSESSION"
RULE_VERSION = "1.3.0"

_LENGTH_TO_MM: Dict[str, float] = {
    "mm": 1.0,
    "cm": 10.0,
    "m": 1000.0,
    "in": 25.4,
    "ft": 304.8,
}


def _diameter_to_mm(value: float, raw_unit: str) -> Optional[float]:
    key = raw_unit.strip().lower()
    if key not in _LENGTH_TO_MM:
        return None
    return float(value) * _LENGTH_TO_MM[key]


def run_mode_b(
    bundle: AuditInputBundle,
    quantity_tol: Decimal = Decimal("0.01"),
) -> List[AuditFinding]:
    """Deterministic Mode B cross-sheet & allocation-aware BOQ reconciliation."""
    graph = bundle.graph
    design = graph.active_design()
    assets_by_id = design.asset_by_id()
    proj = project_quantities(graph)
    findings: List[AuditFinding] = []

    # 1. Group compatible contractor BOQ lines by (asset_type, system, spec, scope)
    groups: "OrderedDict[Tuple[str, str, str, str], List[SubmittedBoqLine]]" = OrderedDict()
    for line in bundle.submitted_boq.lines:
        gkey = (line.asset_type, line.system, line.spec, line.scope)
        groups.setdefault(gkey, []).append(line)

    # Pre-scan allocations per asset_type to detect cross-group double-allocation & competing unallocated scopes
    groups_by_type: Dict[str, List[Tuple[Tuple[str, str, str, str], List[SubmittedBoqLine]]]] = {}
    alloc_owners: Dict[str, List[str]] = {}
    for gkey, glines in groups.items():
        asset_type = gkey[0]
        groups_by_type.setdefault(asset_type, []).append((gkey, glines))
        g_id = glines[0].line_id
        for aid in sorted({a for ln in glines for a in ln.allocated_asset_ids}):
            alloc_owners.setdefault(aid, []).append(g_id)

    for (asset_type, system, spec, scope), group_lines in groups.items():
        group_id = group_lines[0].line_id if len(group_lines) == 1 else f"group-{group_lines[0].line_id}"
        line_ids = [ln.line_id for ln in group_lines]
        group_alloc_ids: Set[str] = {a for ln in group_lines for a in ln.allocated_asset_ids}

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

        # Resolve allocated vs. unallocated asset scope
        if group_alloc_ids:
            unknown_ids = sorted(aid for aid in group_alloc_ids if aid not in assets_by_id)
            if unknown_ids:
                findings.append(
                    AuditFinding(
                        finding_id=f"find-boq-{group_id}",
                        rule_id=RULE_BOQ_RECON,
                        rule_version=RULE_VERSION,
                        mode="mode_b",
                        asset_id=group_lines[0].line_id,
                        design_revision=design.design_revision,
                        evidence_ids=[],
                        observed_value=float(normalized_total),
                        unit=canonical_unit,
                        disposition="review",
                        summary=(
                            f"BOQ group ({', '.join(line_ids)}) references unknown allocated_asset_ids "
                            f"{unknown_ids}; route to manual QS review."
                        ),
                    )
                )
                continue

            wrong_class = sorted(
                f"{aid}({assets_by_id[aid].asset_type})"
                for aid in group_alloc_ids
                if assets_by_id[aid].asset_type != asset_type
            )
            if wrong_class:
                findings.append(
                    AuditFinding(
                        finding_id=f"find-boq-{group_id}",
                        rule_id=RULE_BOQ_RECON,
                        rule_version=RULE_VERSION,
                        mode="mode_b",
                        asset_id=group_lines[0].line_id,
                        related_asset_ids=sorted(group_alloc_ids),
                        design_revision=design.design_revision,
                        evidence_ids=[],
                        observed_value=float(normalized_total),
                        unit=canonical_unit,
                        disposition="review",
                        cost_impact=None,
                        summary=(
                            f"Invalid BOQ allocation for {asset_type!r} (lines {', '.join(line_ids)}): "
                            f"allocated asset(s) {wrong_class} have incompatible asset class; "
                            "withhold financial impact and route to QS review."
                        ),
                    )
                )
                continue

            double_allocated = sorted(aid for aid in group_alloc_ids if len(alloc_owners.get(aid, [])) > 1)
            if double_allocated:
                findings.append(
                    AuditFinding(
                        finding_id=f"find-boq-{group_id}",
                        rule_id=RULE_BOQ_RECON,
                        rule_version=RULE_VERSION,
                        mode="mode_b",
                        asset_id=group_lines[0].line_id,
                        design_revision=design.design_revision,
                        evidence_ids=[],
                        observed_value=float(normalized_total),
                        unit=canonical_unit,
                        disposition="fail",
                        summary=(
                            f"Double allocation detected for asset(s) {double_allocated} across multiple "
                            f"BOQ scopes ({', '.join(line_ids)})."
                        ),
                    )
                )
                continue

            matching_rows = [
                r
                for r in proj.rows
                if r.asset_id in group_alloc_ids
                and r.asset_type == asset_type
                and r.property_name == prop_name
            ]
            quarantined_items = [
                q
                for q in proj.quarantined_for(asset_type, prop_name)
                if q.item_id in group_alloc_ids or any(cid in group_alloc_ids for cid in q.candidate_asset_ids)
            ]
            # Every allocated asset MUST produce a measurable projected quantity or an explicit quarantine!
            # Never silently treat an unmeasurable (e.g. envelope-only) allocated pipe as 0 m and price an excess!
            accounted_ids = (
                {r.asset_id for r in matching_rows}
                | {q.item_id for q in quarantined_items}
                | {cid for q in quarantined_items for cid in q.candidate_asset_ids}
            )
            unmeasurable_ids = sorted(aid for aid in group_alloc_ids if aid not in accounted_ids)
            if unmeasurable_ids:
                findings.append(
                    AuditFinding(
                        finding_id=f"find-boq-{group_id}",
                        rule_id=RULE_BOQ_RECON,
                        rule_version=RULE_VERSION,
                        mode="mode_b",
                        asset_id=group_lines[0].line_id,
                        related_asset_ids=sorted(group_alloc_ids),
                        design_revision=design.design_revision,
                        evidence_ids=sorted({eid for r in matching_rows for eid in r.active_evidence_ids}),
                        observed_value=float(normalized_total),
                        unit=canonical_unit,
                        disposition="review",
                        cost_impact=None,
                        summary=(
                            f"Allocated {asset_type} asset(s) {unmeasurable_ids} (lines {', '.join(line_ids)}) "
                            f"lack measurable projectable {prop_name}; withhold financial impact and route to QS review."
                        ),
                    )
                )
                continue
        else:
            # Unallocated group: if multiple competing scopes exist for the same asset_type,
            # NEVER compare each scope against the entire design total (prevents double-billing!)
            peer_groups = groups_by_type.get(asset_type, [])
            if len(peer_groups) > 1:
                findings.append(
                    AuditFinding(
                        finding_id=f"find-boq-{group_id}",
                        rule_id=RULE_BOQ_RECON,
                        rule_version=RULE_VERSION,
                        mode="mode_b",
                        asset_id=group_lines[0].line_id,
                        design_revision=design.design_revision,
                        evidence_ids=[],
                        observed_value=float(normalized_total),
                        unit=canonical_unit,
                        disposition="review",
                        summary=(
                            f"Unallocated BOQ scope ({system}/{spec}/{scope}; lines {', '.join(line_ids)}) "
                            f"competes with {len(peer_groups) - 1} other {asset_type} group(s); provide "
                            "explicit allocated_asset_ids before reconciling against shared design pool."
                        ),
                    )
                )
                continue

            matching_rows = [
                r for r in proj.rows if r.asset_type == asset_type and r.property_name == prop_name
            ]
            quarantined_items = proj.quarantined_for(asset_type, prop_name)

        derived_qty = sum((r.quantity for r in matching_rows), Decimal("0"))
        evidence_ids = sorted({eid for r in matching_rows for eid in r.active_evidence_ids})
        superseded_ids = sorted(
            {eid for r in matching_rows for eid in r.excluded_superseded_evidence_ids}
        )

        # Reject incompatible / unsupported units explicitly (never pass 20 ft vs 20 m!)
        if unit_errors:
            u_related_ids = sorted({r.asset_id for r in matching_rows})
            findings.append(
                AuditFinding(
                    finding_id=f"find-boq-{group_id}",
                    rule_id=RULE_BOQ_RECON,
                    rule_version=RULE_VERSION,
                    mode="mode_b",
                    asset_id=group_lines[0].line_id,
                    related_asset_ids=u_related_ids,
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
            q_related_ids = sorted(
                {r.asset_id for r in matching_rows}
                | {q.item_id for q in quarantined_items if q.item_id in assets_by_id}
                | {cid for q in quarantined_items for cid in q.candidate_asset_ids if cid in assets_by_id}
            )
            findings.append(
                AuditFinding(
                    finding_id=f"find-boq-{group_id}",
                    rule_id=RULE_BOQ_RECON,
                    rule_version=RULE_VERSION,
                    mode="mode_b",
                    asset_id=group_lines[0].line_id,
                    related_asset_ids=q_related_ids,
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

        # Compute cost impact ONCE per reconciled group using shared pricing service
        cost_impact = None
        if abs(diff) > quantity_tol and asset_type in bundle.rates:
            rate = bundle.rates[asset_type]
            priced = price_quantity(abs(diff), canonical_unit, rate)
            if priced is not None:
                unit_rate_per_canonical, ext_amount = priced
                cost_impact = CostImpact(
                    amount=ext_amount,
                    currency=rate.currency,
                    rate_source=rate.rate_source,
                    effective_date=rate.effective_date,
                    basis=(
                        f"|{normalized_total} - {derived_qty}| {canonical_unit} "
                        f"x {unit_rate_per_canonical}/{canonical_unit}"
                    ),
                )

        related_ids = sorted({r.asset_id for r in matching_rows})

        if abs(diff) <= quantity_tol:
            findings.append(
                AuditFinding(
                    finding_id=f"find-boq-{group_id}",
                    rule_id=RULE_BOQ_RECON,
                    rule_version=RULE_VERSION,
                    mode="mode_b",
                    asset_id=group_lines[0].line_id,
                    related_asset_ids=related_ids,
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
                    related_asset_ids=related_ids,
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

    # 2. Schedule vs. active plan diameter conflicts — normalize ALL claims to millimetres first!
    for asset in design.assets:
        active_dia = [
            c
            for c in asset.claims
            if c.property_name == "diameter_mm" and graph.evidence_store.is_active(c.evidence_id)
        ]
        if len(active_dia) < 2:
            continue

        normalized_claims: List[Tuple[object, float]] = []
        unsupported_units: List[str] = []
        for c in active_dia:
            mm_val = _diameter_to_mm(float(c.value), c.unit)
            if mm_val is None:
                unsupported_units.append(f"{c.claim_id}({c.unit!r})")
            else:
                normalized_claims.append((c, mm_val))

        if unsupported_units:
            findings.append(
                AuditFinding(
                    finding_id=f"find-dia-unit-{asset.asset_id}",
                    rule_id=RULE_SCHEDULE_DIAMETER,
                    rule_version=RULE_VERSION,
                    mode="mode_b",
                    asset_id=asset.asset_id,
                    design_revision=design.design_revision,
                    evidence_ids=sorted({c.evidence_id for c in active_dia}),
                    unit="mm",
                    disposition="review",
                    summary=f"Unsupported diameter unit on {asset.tag}: {', '.join(unsupported_units)}",
                )
            )
            continue

        mm_vals = [v for _, v in normalized_claims]
        if max(mm_vals) - min(mm_vals) > 1e-3:
            ev_ids = sorted({c.evidence_id for c, _ in normalized_claims})
            plan_claims = [
                (c, v)
                for c, v in normalized_claims
                if graph.evidence_store.get(c.evidence_id).source_type in ("pdf", "dxf", "dwg", "ifc")
                or c.origin == "measured"
            ]
            sched_claims = [
                (c, v)
                for c, v in normalized_claims
                if graph.evidence_store.get(c.evidence_id).source_type == "schedule"
                or c.origin == "schedule"
            ]
            if plan_claims and sched_claims:
                expected_val = round(plan_claims[0][1], 4)
                observed_val = round(sched_claims[0][1], 4)
            else:
                ordered = sorted(normalized_claims, key=lambda pair: pair[0].evidence_id)
                expected_val = round(ordered[0][1], 4)
                observed_val = round(ordered[-1][1], 4)

            claim_desc = []
            for c, v in normalized_claims:
                ev = graph.evidence_store.get(c.evidence_id)
                claim_desc.append(f"{ev.source_id} ({ev.source_revision}): {v:g} mm ({c.value:g} {c.unit})")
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
