"""Multi-sheet hybrid 2D drawing + schedule extraction pipeline producing a strict `core_bim`
`AssetIdentityGraph` with revision superseding and Mode A/B audit compatibility."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from core_bim.evidence import Evidence, EvidenceStore
from core_bim.graph import AssetIdentityGraph, DesignAsset, DesignGraph, LevelDef
from geometry.frames import CoordinateFrame, FrameRegistry

from .extractors import DrawingSheetInput, ExtractedSheetPayload, SheetExtractionReport, extract_sheet
from .schedule import ParsedSchedule


@dataclass(frozen=True)
class Extraction2DResult:
    """Output of extracting a 2D drawing package (+ optional schedules) into `core_bim`."""

    graph: AssetIdentityGraph
    sheet_reports: List[SheetExtractionReport]
    requires_ml_or_review: bool
    warnings: List[str] = field(default_factory=list)


def extract_2d_package_to_graph(
    project_id: str,
    sheets: Sequence[DrawingSheetInput],
    schedules: Optional[Sequence[ParsedSchedule]] = None,
    active_design_revision: Optional[str] = None,
) -> Extraction2DResult:
    """Extract one or more 2D CAD/PDF sheets and optional schedules into a strict
    `AssetIdentityGraph` preserving revision lineage and cross-sheet claim provenance.

    - Superseded sheets (`status="superseded"`) keep their `Evidence` in `EvidenceStore`
      with `status="superseded"` and link `supersedes_evidence_id` from the active sheet,
      so Mode B automatically ignores superseded claims without losing revision history.
    - Schedule claims attach to matching pipe assets by uppercase `tag`, enabling immediate
      Plan-vs-Schedule contradiction detection in `audit_engine.mode_b`.
    """
    if not sheets:
        raise ValueError("At least one DrawingSheetInput is required")

    extracted: List[ExtractedSheetPayload] = [extract_sheet(sh) for sh in sheets]
    ev_by_sheet_rev: Dict[str, Evidence] = {}
    superseded_by_sheet: Dict[str, str] = {}
    for sh, payload in zip(sheets, extracted):
        ev_by_sheet_rev[payload.evidence.evidence_id] = payload.evidence
        if sh.status == "superseded":
            superseded_by_sheet[sh.sheet_id] = payload.evidence.evidence_id

    # Link active sheet evidence to superseded evidence on the same sheet_id
    all_evidence: List[Evidence] = []
    for sh, payload in zip(sheets, extracted):
        ev = payload.evidence
        if sh.status == "active":
            sup_key = sh.supersedes_sheet_id or sh.sheet_id
            sup_ev_id = superseded_by_sheet.get(sup_key)
            if sup_ev_id and sup_ev_id != ev.evidence_id:
                ev = ev.model_copy(update={"supersedes_evidence_id": sup_ev_id})
        all_evidence.append(ev)

    schedules = list(schedules or [])
    for sched in schedules:
        all_evidence.append(sched.evidence)

    # Merge assets across sheets by uppercase tag (active sheet provides primary geometry;
    # claims from both active & superseded sheets + schedules attach for full audit lineage)
    active_rev = active_design_revision
    if active_rev is None:
        active_sheets = [sh for sh in sheets if sh.status == "active"]
        active_rev = active_sheets[-1].source_revision if active_sheets else sheets[-1].source_revision

    assets_by_tag: Dict[str, DesignAsset] = {}
    # Process superseded sheets first so active sheets govern primary geometry
    ordered = sorted(
        zip(sheets, extracted),
        key=lambda pair: 0 if pair[0].status == "superseded" else 1,
    )
    for sh, payload in ordered:
        for asset in payload.assets:
            key = asset.tag.upper()
            if key not in assets_by_tag:
                assets_by_tag[key] = asset
            else:
                prev = assets_by_tag[key]
                merged_claims = [*prev.claims, *asset.claims]
                # Active sheet updates geometry & quality while keeping full claim history
                if sh.status == "active":
                    assets_by_tag[key] = asset.model_copy(
                        update={"asset_id": prev.asset_id, "claims": merged_claims}
                    )
                else:
                    assets_by_tag[key] = prev.model_copy(update={"claims": merged_claims})

    # Attach schedule claims onto matching assets by tag
    for sched in schedules:
        for tag, s_claims in sched.claims_by_tag.items():
            key = tag.upper()
            if key in assets_by_tag:
                prev = assets_by_tag[key]
                assets_by_tag[key] = prev.model_copy(update={"claims": [*prev.claims, *s_claims]})

    graph = AssetIdentityGraph(
        project_id=project_id,
        frames=FrameRegistry(frames=[CoordinateFrame(frame_id="world", parent_frame_id=None)]),
        evidence_store=EvidenceStore(items=all_evidence),
        design_revisions=[
            DesignGraph(
                project_id=project_id,
                design_revision=active_rev,
                levels=[LevelDef(level_id="L1", name="Level 1", elevation_m=0.0, floor_to_floor_m=4.0)],
                assets=list(assets_by_tag.values()),
            )
        ],
        active_design_revision=active_rev,
        observations=[],
    )

    reports = [p.report for p in extracted]
    warnings = [w for r in reports for w in r.warnings]
    return Extraction2DResult(
        graph=graph,
        sheet_reports=reports,
        requires_ml_or_review=any(r.requires_ml_or_review for r in reports),
        warnings=warnings,
    )
