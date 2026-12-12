"""Audit Mode C: Design vs. As-Built LiDAR observation tolerance verification (3-state metrology)."""
from __future__ import annotations

from typing import List

from core_bim.graph import AssetIdentityGraph
from geometry.distances import lateral_offset_between_cylinders_mm
from geometry.primitives import CylinderSegment3D
from geometry.uncertainty import evaluate_inclusive_tolerance

from .models import AuditFinding

RULE_PIPE_LATERAL_OFFSET = "MODE_C_PIPE_LATERAL_OFFSET"
RULE_OBSERVABILITY_GATE = "MODE_C_OBSERVABILITY_GATE"
RULE_VERSION = "1.0.0"


def run_mode_c(
    graph: AssetIdentityGraph,
    allowed_lateral_offset_mm: float = 15.0,
    max_occlusion_ratio: float = 0.50,
    max_registration_residual_mm: float = 10.0,
) -> List[AuditFinding]:
    """Evaluate pipe lateral offsets with strict uncertainty vs. tolerance separation.
    Occluded, poorly registered, unframed, or ambiguous observations ALWAYS return `review`
    (request review/rescan; never falsely mark missing or complete).
    """
    design = graph.active_design()
    assets_by_id = design.asset_by_id()
    findings: List[AuditFinding] = []

    for og in graph.observations:
        for obs in og.observations:
            # Ambiguous match -> quarantine for review
            if obs.is_ambiguous:
                findings.append(
                    AuditFinding(
                        finding_id=f"find-obs-ambig-{obs.observation_id}",
                        rule_id=RULE_OBSERVABILITY_GATE,
                        rule_version=RULE_VERSION,
                        mode="mode_c",
                        asset_id=obs.observation_id,
                        design_revision=design.design_revision,
                        evidence_ids=list(obs.evidence_ids),
                        unit="mm",
                        disposition="review",
                        summary=(
                            f"Ambiguous observation {obs.observation_id} matches multiple candidates "
                            f"{obs.candidate_asset_ids}; quarantined for manual review."
                        ),
                    )
                )
                continue

            if obs.matched_asset_id is None or obs.matched_asset_id not in assets_by_id:
                continue
            asset = assets_by_id[obs.matched_asset_id]

            # Observability & registration gates BEFORE geometric evaluation
            if obs.coordinate_frame is None or not graph.frames.has_frame(obs.coordinate_frame):
                findings.append(
                    AuditFinding(
                        finding_id=f"find-frame-{obs.observation_id}",
                        rule_id=RULE_OBSERVABILITY_GATE,
                        rule_version=RULE_VERSION,
                        mode="mode_c",
                        asset_id=asset.asset_id,
                        design_revision=design.design_revision,
                        evidence_ids=list(obs.evidence_ids),
                        unit="mm",
                        disposition="review",
                        summary=(
                            f"Missing or unregistered coordinate frame on {asset.tag} ({obs.observation_id}); "
                            "request review/rescan (not marked missing or complete)."
                        ),
                    )
                )
                continue

            if obs.occlusion_ratio > max_occlusion_ratio or obs.geometry is None:
                findings.append(
                    AuditFinding(
                        finding_id=f"find-occl-{obs.observation_id}",
                        rule_id=RULE_OBSERVABILITY_GATE,
                        rule_version=RULE_VERSION,
                        mode="mode_c",
                        asset_id=asset.asset_id,
                        design_revision=design.design_revision,
                        evidence_ids=list(obs.evidence_ids),
                        unit="ratio",
                        observed_value=obs.occlusion_ratio,
                        expected_value=max_occlusion_ratio,
                        disposition="review",
                        summary=(
                            f"Occluded observation on {asset.tag} (occlusion={obs.occlusion_ratio:.2f} > "
                            f"{max_occlusion_ratio:.2f}); request review/rescan (not marked missing or complete)."
                        ),
                    )
                )
                continue

            if (
                obs.registration_residual_mm is not None
                and obs.registration_residual_mm > max_registration_residual_mm
            ):
                findings.append(
                    AuditFinding(
                        finding_id=f"find-reg-{obs.observation_id}",
                        rule_id=RULE_OBSERVABILITY_GATE,
                        rule_version=RULE_VERSION,
                        mode="mode_c",
                        asset_id=asset.asset_id,
                        design_revision=design.design_revision,
                        evidence_ids=list(obs.evidence_ids),
                        unit="mm",
                        expected_value=max_registration_residual_mm,
                        observed_value=obs.registration_residual_mm,
                        disposition="review",
                        summary=(
                            f"Poor scan registration on {asset.tag} (residual={obs.registration_residual_mm:.1f} mm > "
                            f"{max_registration_residual_mm:.1f} mm); request review/rescan."
                        ),
                    )
                )
                continue

            if not isinstance(asset.geometry, CylinderSegment3D) or not isinstance(
                obs.geometry, CylinderSegment3D
            ):
                continue

            # Transform observed endpoints into the design asset's coordinate frame
            obs_start_in_design = graph.frames.transform_point(
                obs.geometry.start, obs.coordinate_frame, asset.coordinate_frame
            )
            obs_end_in_design = graph.frames.transform_point(
                obs.geometry.end, obs.coordinate_frame, asset.coordinate_frame
            )
            obs_cyl_aligned = CylinderSegment3D(
                start=obs_start_in_design,
                end=obs_end_in_design,
                radius_m=obs.geometry.radius_m,
            )

            offset_mm = lateral_offset_between_cylinders_mm(asset.geometry, obs_cyl_aligned)
            unc_mm = obs.uncertainty_mm if obs.uncertainty_mm is not None else 0.0
            disposition, detail = evaluate_inclusive_tolerance(
                observed_mm=offset_mm,
                uncertainty_mm=unc_mm,
                allowed_tolerance_mm=allowed_lateral_offset_mm,
            )

            findings.append(
                AuditFinding(
                    finding_id=f"find-offset-{obs.observation_id}",
                    rule_id=RULE_PIPE_LATERAL_OFFSET,
                    rule_version=RULE_VERSION,
                    mode="mode_c",
                    asset_id=asset.asset_id,
                    design_revision=design.design_revision,
                    evidence_ids=list(obs.evidence_ids),
                    expected_value=allowed_lateral_offset_mm,
                    observed_value=round(offset_mm, 3),
                    unit="mm",
                    uncertainty_mm=unc_mm,
                    location=obs_cyl_aligned.midpoint(),
                    disposition=disposition,
                    summary=f"{asset.tag} lateral offset check: {detail}",
                )
            )

    return findings
