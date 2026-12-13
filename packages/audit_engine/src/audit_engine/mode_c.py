"""Audit Mode C: Design vs. As-Built LiDAR observation tolerance verification (3-state metrology).

Strict safety invariants:
1. Inactive (quarantined or superseded) scan evidence NEVER yields pass/fail -> routes to `review`.
2. Missing uncertainty_mm NEVER silently defaults to 0.0 -> routes to `review`.
3. Missing registration_residual_mm NEVER silently passes -> routes to `review`.
4. Non-survey sensor tiers (visual / calibrated RGB) route to `review` for tolerance sign-off.
5. Disconnected coordinate frames route to `review` without aborting other findings.
6. Every finding_id is scoped by `capture_id` so multi-epoch captures never collide.
"""
from __future__ import annotations

from typing import List, Optional

from core_bim.graph import AssetIdentityGraph, Observation
from geometry.distances import cylinder_axial_overlap, lateral_offset_on_overlap_mm
from geometry.primitives import CylinderSegment3D
from geometry.uncertainty import evaluate_inclusive_tolerance

from .models import AuditFinding, make_finding_id

RULE_PIPE_LATERAL_OFFSET = "MODE_C_PIPE_LATERAL_OFFSET"
RULE_OBSERVABILITY_GATE = "MODE_C_OBSERVABILITY_GATE"
RULE_VERSION = "1.3.0"

ELIGIBLE_OBSERVATION_SOURCE_TYPES = frozenset({"lidar", "rgb_video"})
SURVEY_CONTROLLED_SOURCE_TYPES = frozenset({"lidar"})


def _resolve_uncertainty_mm(obs: Observation, graph: AssetIdentityGraph) -> Optional[float]:
    """Return explicit measurement uncertainty (including explicit 0.0) from active evidence, or None."""
    if obs.uncertainty_mm is not None:
        return obs.uncertainty_mm
    ev_uncertainties = [
        graph.evidence_store.get(eid).uncertainty_mm
        for eid in obs.evidence_ids
        if graph.evidence_store.is_active(eid)
        and graph.evidence_store.get(eid).uncertainty_mm is not None
    ]
    if ev_uncertainties:
        return max(ev_uncertainties)
    return None


def run_mode_c(
    graph: AssetIdentityGraph,
    allowed_lateral_offset_mm: float = 15.0,
    max_occlusion_ratio: float = 0.50,
    max_registration_residual_mm: float = 10.0,
) -> List[AuditFinding]:
    """Evaluate pipe lateral offsets with strict evidence-eligibility, uncertainty & observability gates."""
    design = graph.active_design()
    assets_by_id = design.asset_by_id()
    findings: List[AuditFinding] = []

    for og in graph.observations:
        cap = og.capture_id
        for obs in og.observations:
            # Ambiguous match -> quarantine for review
            if obs.is_ambiguous:
                findings.append(
                    AuditFinding(
                        finding_id=make_finding_id("find-obs-ambig", cap, obs.observation_id),
                        rule_id=RULE_OBSERVABILITY_GATE,
                        rule_version=RULE_VERSION,
                        mode="mode_c",
                        asset_id=obs.observation_id,
                        design_revision=design.design_revision,
                        evidence_ids=list(obs.evidence_ids),
                        unit="mm",
                        disposition="review",
                        summary=(
                            f"Ambiguous observation {obs.observation_id} ({cap}) matches multiple "
                            f"candidates {obs.candidate_asset_ids}; quarantined for manual review."
                        ),
                    )
                )
                continue

            if obs.matched_asset_id is None or obs.matched_asset_id not in assets_by_id:
                continue
            asset = assets_by_id[obs.matched_asset_id]

            # Gate 0: Require active, eligible observation-capture evidence (never pass/fail on PDFs, CAD, or inactive scans!)
            inactive_eids = [eid for eid in obs.evidence_ids if not graph.evidence_store.is_active(eid)]
            if not obs.evidence_ids or inactive_eids:
                statuses = [
                    f"{eid}:{graph.evidence_store.get(eid).status}" for eid in inactive_eids
                ]
                findings.append(
                    AuditFinding(
                        finding_id=make_finding_id("find-ev-inactive", cap, obs.observation_id),
                        rule_id=RULE_OBSERVABILITY_GATE,
                        rule_version=RULE_VERSION,
                        mode="mode_c",
                        asset_id=asset.asset_id,
                        design_revision=design.design_revision,
                        evidence_ids=list(obs.evidence_ids),
                        unit="mm",
                        disposition="review",
                        summary=(
                            f"Observation on {asset.tag} ({cap}/{obs.observation_id}) relies on "
                            f"inactive/ineligible evidence ({', '.join(statuses)}); route to review."
                        ),
                    )
                )
                continue

            allowed_sources = (
                SURVEY_CONTROLLED_SOURCE_TYPES
                if obs.sensor_tier == "survey_controlled"
                else ELIGIBLE_OBSERVATION_SOURCE_TYPES
            )
            bad_sources = [
                f"{eid}:{graph.evidence_store.get(eid).source_type}"
                for eid in obs.evidence_ids
                if graph.evidence_store.get(eid).source_type not in allowed_sources
            ]
            if bad_sources:
                findings.append(
                    AuditFinding(
                        finding_id=make_finding_id("find-ev-source", cap, obs.observation_id),
                        rule_id=RULE_OBSERVABILITY_GATE,
                        rule_version=RULE_VERSION,
                        mode="mode_c",
                        asset_id=asset.asset_id,
                        design_revision=design.design_revision,
                        evidence_ids=list(obs.evidence_ids),
                        unit="mm",
                        disposition="review",
                        summary=(
                            f"Observation on {asset.tag} ({cap}/{obs.observation_id}) references "
                            f"non-scan/ineligible evidence source ({', '.join(bad_sources)}) for "
                            f"sensor_tier={obs.sensor_tier!r}; route to review."
                        ),
                    )
                )
                continue

            # Survey-controlled evidence must explicitly declare its source coordinate frame for traceable lineage
            if obs.sensor_tier == "survey_controlled":
                missing_ev_frames = [
                    eid
                    for eid in obs.evidence_ids
                    if graph.evidence_store.get(eid).coordinate_frame is None
                ]
                if missing_ev_frames:
                    findings.append(
                        AuditFinding(
                            finding_id=make_finding_id("find-ev-frame-missing", cap, obs.observation_id),
                            rule_id=RULE_OBSERVABILITY_GATE,
                            rule_version=RULE_VERSION,
                            mode="mode_c",
                            asset_id=asset.asset_id,
                            design_revision=design.design_revision,
                            evidence_ids=list(obs.evidence_ids),
                            unit="mm",
                            disposition="review",
                            summary=(
                                f"Survey-controlled observation on {asset.tag} ({cap}/{obs.observation_id}) "
                                f"has incomplete registration lineage: evidence {missing_ev_frames} lacks "
                                "an explicit coordinate_frame; route to review."
                            ),
                        )
                    )
                    continue

            mismatched_ev_frames = [
                f"{eid}:{graph.evidence_store.get(eid).coordinate_frame}"
                for eid in obs.evidence_ids
                if obs.coordinate_frame is not None
                and graph.evidence_store.get(eid).coordinate_frame is not None
                and graph.evidence_store.get(eid).coordinate_frame != obs.coordinate_frame
            ]
            if mismatched_ev_frames:
                findings.append(
                    AuditFinding(
                        finding_id=make_finding_id("find-ev-frame", cap, obs.observation_id),
                        rule_id=RULE_OBSERVABILITY_GATE,
                        rule_version=RULE_VERSION,
                        mode="mode_c",
                        asset_id=asset.asset_id,
                        design_revision=design.design_revision,
                        evidence_ids=list(obs.evidence_ids),
                        unit="mm",
                        disposition="review",
                        summary=(
                            f"Observation on {asset.tag} ({cap}/{obs.observation_id}) has coordinate_frame "
                            f"{obs.coordinate_frame!r} disagreeing with evidence frame(s) "
                            f"({', '.join(mismatched_ev_frames)}); route to review."
                        ),
                    )
                )
                continue

            # Gate 1: Coordinate frame presence
            if obs.coordinate_frame is None or not graph.frames.has_frame(obs.coordinate_frame):
                findings.append(
                    AuditFinding(
                        finding_id=make_finding_id("find-frame", cap, obs.observation_id),
                        rule_id=RULE_OBSERVABILITY_GATE,
                        rule_version=RULE_VERSION,
                        mode="mode_c",
                        asset_id=asset.asset_id,
                        design_revision=design.design_revision,
                        evidence_ids=list(obs.evidence_ids),
                        unit="mm",
                        disposition="review",
                        summary=(
                            f"Missing or unregistered coordinate frame on {asset.tag} ({cap}/{obs.observation_id}); "
                            "request review/rescan (not marked missing or complete)."
                        ),
                    )
                )
                continue

            # Gate 2: Occlusion / missing geometry
            if obs.occlusion_ratio > max_occlusion_ratio or obs.geometry is None:
                findings.append(
                    AuditFinding(
                        finding_id=make_finding_id("find-occl", cap, obs.observation_id),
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
                            f"Occluded observation on {asset.tag} ({cap}, occlusion={obs.occlusion_ratio:.2f} > "
                            f"{max_occlusion_ratio:.2f}); request review/rescan (not marked missing or complete)."
                        ),
                    )
                )
                continue

            # Gate 3: Registration quality MUST be documented AND within threshold
            if obs.registration_residual_mm is None:
                findings.append(
                    AuditFinding(
                        finding_id=make_finding_id("find-reg-missing", cap, obs.observation_id),
                        rule_id=RULE_OBSERVABILITY_GATE,
                        rule_version=RULE_VERSION,
                        mode="mode_c",
                        asset_id=asset.asset_id,
                        design_revision=design.design_revision,
                        evidence_ids=list(obs.evidence_ids),
                        unit="mm",
                        expected_value=max_registration_residual_mm,
                        disposition="review",
                        summary=(
                            f"Missing registration quality metadata on {asset.tag} ({cap}); "
                            "cannot certify metric alignment without documented residual."
                        ),
                    )
                )
                continue

            if obs.registration_residual_mm > max_registration_residual_mm:
                findings.append(
                    AuditFinding(
                        finding_id=make_finding_id("find-reg", cap, obs.observation_id),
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
                            f"Poor scan registration on {asset.tag} ({cap}, residual={obs.registration_residual_mm:.1f} mm > "
                            f"{max_registration_residual_mm:.1f} mm); request review/rescan."
                        ),
                    )
                )
                continue

            # Gate 4: Sensor tier must be survey-controlled for tolerance sign-off
            if obs.sensor_tier != "survey_controlled":
                findings.append(
                    AuditFinding(
                        finding_id=make_finding_id("find-tier", cap, obs.observation_id),
                        rule_id=RULE_OBSERVABILITY_GATE,
                        rule_version=RULE_VERSION,
                        mode="mode_c",
                        asset_id=asset.asset_id,
                        design_revision=design.design_revision,
                        evidence_ids=list(obs.evidence_ids),
                        unit="mm",
                        disposition="review",
                        summary=(
                            f"Sensor tier {obs.sensor_tier!r} on {asset.tag} ({cap}) is not "
                            "survey_controlled; route tolerance decision to review."
                        ),
                    )
                )
                continue

            # Gate 5: Explicit uncertainty MUST be present (never silently default None -> 0.0!)
            unc_mm = _resolve_uncertainty_mm(obs, graph)
            if unc_mm is None:
                findings.append(
                    AuditFinding(
                        finding_id=make_finding_id("find-unc-missing", cap, obs.observation_id),
                        rule_id=RULE_OBSERVABILITY_GATE,
                        rule_version=RULE_VERSION,
                        mode="mode_c",
                        asset_id=asset.asset_id,
                        design_revision=design.design_revision,
                        evidence_ids=list(obs.evidence_ids),
                        unit="mm",
                        expected_value=allowed_lateral_offset_mm,
                        disposition="review",
                        summary=(
                            f"Missing measurement uncertainty on {asset.tag} ({cap}); "
                            "unknown uncertainty cannot default to zero — route to review."
                        ),
                    )
                )
                continue

            if not isinstance(asset.geometry, CylinderSegment3D) or not isinstance(
                obs.geometry, CylinderSegment3D
            ):
                continue

            # Gate 6: Gracefully handle disconnected coordinate frames without aborting the audit
            try:
                obs_start_in_design = graph.frames.transform_point(
                    obs.geometry.start, obs.coordinate_frame, asset.coordinate_frame
                )
                obs_end_in_design = graph.frames.transform_point(
                    obs.geometry.end, obs.coordinate_frame, asset.coordinate_frame
                )
            except (ValueError, KeyError) as exc:
                findings.append(
                    AuditFinding(
                        finding_id=make_finding_id("find-frame-disc", cap, obs.observation_id),
                        rule_id=RULE_OBSERVABILITY_GATE,
                        rule_version=RULE_VERSION,
                        mode="mode_c",
                        asset_id=asset.asset_id,
                        design_revision=design.design_revision,
                        evidence_ids=list(obs.evidence_ids),
                        unit="mm",
                        disposition="review",
                        summary=(
                            f"Disconnected coordinate frame on {asset.tag} ({cap}): {exc}; "
                            "route to registration review without aborting audit."
                        ),
                    )
                )
                continue

            obs_cyl_aligned = CylinderSegment3D(
                start=obs_start_in_design,
                end=obs_end_in_design,
                radius_m=obs.geometry.radius_m,
            )

            # Gate 7: Finite spatial correspondence (axial overlap & axis alignment) before lateral offset!
            overlap_m, design_cov, obs_cov, axis_cos = cylinder_axial_overlap(
                asset.geometry, obs_cyl_aligned
            )
            if overlap_m <= 1e-4 or obs_cov < 0.25 or axis_cos < 0.90:
                findings.append(
                    AuditFinding(
                        finding_id=make_finding_id("find-corr", cap, obs.observation_id),
                        rule_id=RULE_OBSERVABILITY_GATE,
                        rule_version=RULE_VERSION,
                        mode="mode_c",
                        asset_id=asset.asset_id,
                        design_revision=design.design_revision,
                        evidence_ids=list(obs.evidence_ids),
                        expected_value=round(asset.geometry.length_m, 3),
                        observed_value=round(overlap_m, 3),
                        unit="m",
                        location=obs_cyl_aligned.midpoint(),
                        disposition="review",
                        summary=(
                            f"Insufficient spatial correspondence for {asset.tag} ({cap}/{obs.observation_id}): "
                            f"axial overlap={overlap_m:.3f} m (design_cov={design_cov:.2%}, "
                            f"obs_cov={obs_cov:.2%}, axis_cos={axis_cos:.3f}); cannot certify lateral tolerance."
                        ),
                    )
                )
                continue

            # Evaluate lateral offset STRICTLY over the overlapping design axial interval
            # (extensions beyond design ends never inflate offset on the shared run)
            offset_mm, overhang_m, overlap_mid = lateral_offset_on_overlap_mm(
                asset.geometry, obs_cyl_aligned
            )
            disposition, detail = evaluate_inclusive_tolerance(
                observed_mm=offset_mm,
                uncertainty_mm=unc_mm,
                allowed_tolerance_mm=allowed_lateral_offset_mm,
            )
            overhang_note = (
                f" [observed run extends {overhang_m:.2f} m beyond design span; lateral offset evaluated on shared {overlap_m:.2f} m overlap]"
                if overhang_m > 0.05
                else ""
            )

            findings.append(
                AuditFinding(
                    finding_id=make_finding_id("find-offset", cap, obs.observation_id),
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
                    location=overlap_mid,
                    disposition=disposition,
                    summary=f"{asset.tag} ({cap}) lateral offset check: {detail}{overhang_note}",
                )
            )

    return findings
