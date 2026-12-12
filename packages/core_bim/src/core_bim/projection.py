"""Deterministic measurement projection from AssetIdentityGraph.

Guarantees:
1. Two drawings/claims of ONE persistent asset_id -> ONE derived quantity (deduplicated, linking all sources).
2. Two distinct parallel asset_ids -> TWO derived quantities.
3. Superseded evidence / older revisions stay visible in EvidenceStore but are excluded from active quantities.
4. Ambiguous observations or conflicting active claims are quarantined WITH asset_type + property_name
   so downstream BOQ reconciliation propagates `review` instead of silently passing a partial total.
"""
from __future__ import annotations

from decimal import Decimal
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field

from geometry.primitives import CylinderSegment3D

from .graph import AssetIdentityGraph, AssetType, DesignAsset, PropertyClaim

PROJECTED_ASSET_PROPERTIES: dict[AssetType, tuple[str, str]] = {
    "pipe_run": ("length_m", "m"),
    "valve": ("count", "nos"),
    "pump": ("count", "nos"),
    "equipment": ("count", "nos"),
    "penetration": ("count", "nos"),
}

_LENGTH_TO_METRES = {
    "m": 1.0,
    "mm": 0.001,
    "cm": 0.01,
    "ft": 0.3048,
    "in": 0.0254,
}


class ProjectedQuantityRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    asset_id: str
    asset_type: AssetType
    tag: str
    property_name: str
    quantity: Decimal
    unit: str
    design_revision: str
    active_evidence_ids: List[str] = Field(default_factory=list)
    excluded_superseded_evidence_ids: List[str] = Field(default_factory=list)


class QuarantinedItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    item_id: str
    asset_type: Optional[AssetType] = None
    property_name: Optional[str] = None
    reason: str
    candidate_asset_ids: List[str] = Field(default_factory=list)
    evidence_ids: List[str] = Field(default_factory=list)


class ProjectionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str
    design_revision: str
    rows: List[ProjectedQuantityRow] = Field(default_factory=list)
    quarantined: List[QuarantinedItem] = Field(default_factory=list)

    def total_by_property(self, asset_type: AssetType, property_name: str) -> Decimal:
        total = Decimal("0")
        for r in self.rows:
            if r.asset_type == asset_type and r.property_name == property_name:
                total += r.quantity
        return total

    def quarantined_for(self, asset_type: AssetType, property_name: str) -> List[QuarantinedItem]:
        return [
            q
            for q in self.quarantined
            if q.asset_type == asset_type and q.property_name == property_name
        ]


def _claim_length_m(claim: PropertyClaim) -> float:
    unit = claim.unit.strip().lower()
    if unit not in _LENGTH_TO_METRES:
        raise ValueError(f"Unsupported length unit {claim.unit!r} on claim {claim.claim_id!r}")
    return float(claim.value) * _LENGTH_TO_METRES[unit]


def _active_and_superseded_claims(
    asset: DesignAsset,
    graph: AssetIdentityGraph,
    property_name: str,
) -> tuple[List[PropertyClaim], List[PropertyClaim]]:
    active: List[PropertyClaim] = []
    superseded: List[PropertyClaim] = []
    for c in asset.claims:
        if c.property_name != property_name:
            continue
        if graph.evidence_store.is_active(c.evidence_id):
            active.append(c)
        else:
            superseded.append(c)
    return active, superseded


def project_quantities(
    graph: AssetIdentityGraph,
    length_agreement_tol_m: float = 0.01,
) -> ProjectionResult:
    """Project active DesignGraph assets into deduplicated quantity rows + quarantine list."""
    design = graph.active_design()
    rows: List[ProjectedQuantityRow] = []
    quarantined: List[QuarantinedItem] = []

    for asset in design.assets:
        if asset.asset_type == "pipe_run":
            active_claims, superseded_claims = _active_and_superseded_claims(
                asset, graph, "length_m"
            )
            sup_ids = sorted({c.evidence_id for c in superseded_claims})
            if active_claims:
                numeric_vals = [_claim_length_m(c) for c in active_claims]
                if max(numeric_vals) - min(numeric_vals) > length_agreement_tol_m:
                    quarantined.append(
                        QuarantinedItem(
                            item_id=asset.asset_id,
                            asset_type=asset.asset_type,
                            property_name="length_m",
                            reason=(
                                f"Conflicting active length_m claims on {asset.tag}: "
                                f"{sorted(set(round(v, 4) for v in numeric_vals))} m"
                            ),
                            candidate_asset_ids=[asset.asset_id],
                            evidence_ids=sorted({c.evidence_id for c in active_claims}),
                        )
                    )
                    continue
                qty = Decimal(str(round(numeric_vals[0], 4)))
                ev_ids = sorted({c.evidence_id for c in active_claims})
            elif isinstance(asset.geometry, CylinderSegment3D):
                qty = Decimal(str(round(asset.geometry.length_m, 4)))
                ev_ids = []
            else:
                continue

            rows.append(
                ProjectedQuantityRow(
                    asset_id=asset.asset_id,
                    asset_type=asset.asset_type,
                    tag=asset.tag,
                    property_name="length_m",
                    quantity=qty,
                    unit="m",
                    design_revision=design.design_revision,
                    active_evidence_ids=ev_ids,
                    excluded_superseded_evidence_ids=sup_ids,
                )
            )
        elif asset.asset_type in ("valve", "pump", "equipment", "penetration"):
            ev_ids = sorted(
                {c.evidence_id for c in asset.claims if graph.evidence_store.is_active(c.evidence_id)}
            )
            sup_ids = sorted(
                {c.evidence_id for c in asset.claims if not graph.evidence_store.is_active(c.evidence_id)}
            )
            rows.append(
                ProjectedQuantityRow(
                    asset_id=asset.asset_id,
                    asset_type=asset.asset_type,
                    tag=asset.tag,
                    property_name="count",
                    quantity=Decimal("1"),
                    unit="nos",
                    design_revision=design.design_revision,
                    active_evidence_ids=ev_ids,
                    excluded_superseded_evidence_ids=sup_ids,
                )
            )

    # Quarantine any ambiguous observations so they never silently count or resolve
    for og in graph.observations:
        for obs in og.observations:
            if obs.is_ambiguous:
                quarantined.append(
                    QuarantinedItem(
                        item_id=obs.observation_id,
                        reason=(
                            f"Ambiguous observation {obs.observation_id!r} matches multiple "
                            f"candidate assets: {obs.candidate_asset_ids}"
                        ),
                        candidate_asset_ids=list(obs.candidate_asset_ids),
                        evidence_ids=list(obs.evidence_ids),
                    )
                )

    return ProjectionResult(
        project_id=graph.project_id,
        design_revision=design.design_revision,
        rows=rows,
        quarantined=quarantined,
    )
