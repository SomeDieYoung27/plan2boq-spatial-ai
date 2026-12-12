"""Convert AssetIdentityGraph + AuditReport + optional point cloud into a Three.js viewer scene JSON.

Phase 1.1 upgrades:
- Introduces neutral `"unchecked"` coverage state: an asset with zero applicable audit findings is
  NEVER marked `"pass"`!
- Maps findings to BOTH `f.asset_id` AND every ID in `f.related_asset_ids` (so clash counterparts
  and BOQ-linked pipes highlight accurately).
- Exposes `geometry_quality` and full 3D `bounds` (min/max/center/radius) for model-independent camera fit.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

import numpy as np

from audit_engine.models import AuditReport
from core_bim.contracts import AuditInputBundle
from core_bim.graph import AssetIdentityGraph
from geometry.primitives import AABB3D, BoxSolid3D, CylinderSegment3D, Geometry3D

_DISPOSITION_RANK = {"fail": 3, "review": 2, "pass": 1}


def _geom_in_world(geom: Geometry3D, frame_id: str, graph: AssetIdentityGraph) -> Dict[str, Any]:
    _, tf = graph.frames.transform_to_root(frame_id)
    if isinstance(geom, CylinderSegment3D):
        s = tf.apply_point(geom.start)
        e = tf.apply_point(geom.end)
        return {
            "kind": "cylinder3d",
            "start": [round(s.x, 4), round(s.y, 4), round(s.z, 4)],
            "end": [round(e.x, 4), round(e.y, 4), round(e.z, 4)],
            "radius_m": round(geom.radius_m, 5),
            "length_m": round(geom.length_m, 4),
            "diameter_mm": round(geom.diameter_mm, 2),
        }
    if isinstance(geom, BoxSolid3D):
        c = tf.apply_point(geom.center)
        return {
            "kind": "box3d",
            "center": [round(c.x, 4), round(c.y, 4), round(c.z, 4)],
            "size": [round(geom.size_x, 4), round(geom.size_y, 4), round(geom.size_z, 4)],
            "yaw_rad": round(geom.yaw_rad, 5),
        }
    if isinstance(geom, AABB3D):
        mn = tf.apply_point(geom.min_pt)
        mx = tf.apply_point(geom.max_pt)
        cx, cy, cz = 0.5 * (mn.x + mx.x), 0.5 * (mn.y + mx.y), 0.5 * (mn.z + mx.z)
        return {
            "kind": "box3d",
            "center": [round(cx, 4), round(cy, 4), round(cz, 4)],
            "size": [round(abs(mx.x - mn.x), 4), round(abs(mx.y - mn.y), 4), round(abs(mx.z - mn.z), 4)],
            "yaw_rad": 0.0,
        }
    p = tf.apply_point(geom)
    return {"kind": "point3d", "point": [round(p.x, 4), round(p.y, 4), round(p.z, 4)]}


def build_viewer_scene(
    bundle: AuditInputBundle,
    report: AuditReport,
    point_cloud_xyz: Optional[np.ndarray] = None,
    max_cloud_points: int = 4000,
) -> Dict[str, Any]:
    """Serialize world-frame 3D assets, observed overlays, point cloud, and audit markers for Three.js."""
    graph = bundle.graph
    design = graph.active_design()

    worst_by_asset: Dict[str, str] = {}
    findings_by_asset: Dict[str, List[str]] = {}
    for f in report.findings:
        affected = [f.asset_id, *f.related_asset_ids]
        for aid in affected:
            findings_by_asset.setdefault(aid, []).append(f.finding_id)
            prev = worst_by_asset.get(aid)
            if prev is None or _DISPOSITION_RANK[f.disposition] > _DISPOSITION_RANK[prev]:
                worst_by_asset[aid] = f.disposition

    ev_map = graph.evidence_store.by_id()
    assets_out: List[Dict[str, Any]] = []
    all_pts: List[List[float]] = []

    for asset in design.assets:
        if asset.asset_type == "room":
            continue
        geom_json = _geom_in_world(asset.geometry, asset.coordinate_frame, graph)
        if geom_json["kind"] == "cylinder3d":
            all_pts.extend([geom_json["start"], geom_json["end"]])
        elif geom_json["kind"] == "box3d":
            c = geom_json["center"]
            s = geom_json["size"]
            all_pts.append([c[0] - 0.5 * s[0], c[1] - 0.5 * s[1], c[2] - 0.5 * s[2]])
            all_pts.append([c[0] + 0.5 * s[0], c[1] + 0.5 * s[1], c[2] + 0.5 * s[2]])

        origins = sorted({c.origin for c in asset.claims})
        primary_origin = (
            "assumed"
            if "assumed" in origins
            else ("derived" if "derived" in origins else ("measured" if origins else "derived"))
        )
        active_eids = sorted({c.evidence_id for c in asset.claims if graph.evidence_store.is_active(c.evidence_id)})

        # CRITICAL (P5): Unchecked assets stay strictly "unchecked", NEVER silently "pass"!
        verdict = worst_by_asset.get(asset.asset_id, "unchecked")

        assets_out.append(
            {
                "asset_id": asset.asset_id,
                "asset_type": asset.asset_type,
                "tag": asset.tag,
                "level_id": asset.level_id,
                "geometry": geom_json,
                "geometry_quality": asset.metadata.get("geometry_quality", "exact_parametric"),
                "verdict": verdict,
                "provenance": primary_origin,
                "finding_ids": findings_by_asset.get(asset.asset_id, []),
                "evidence_ids": active_eids,
                "claims": [
                    {
                        "claim_id": c.claim_id,
                        "property_name": c.property_name,
                        "value": c.value,
                        "unit": c.unit,
                        "origin": c.origin,
                        "evidence_id": c.evidence_id,
                        "source_id": ev_map[c.evidence_id].source_id,
                        "source_revision": ev_map[c.evidence_id].source_revision,
                        "active": graph.evidence_store.is_active(c.evidence_id),
                    }
                    for c in asset.claims
                ],
                "metadata": asset.metadata,
            }
        )

    observations_out: List[Dict[str, Any]] = []
    for og in graph.observations:
        for obs in og.observations:
            if obs.geometry is None or obs.coordinate_frame is None:
                continue
            try:
                obs_geom = _geom_in_world(obs.geometry, obs.coordinate_frame, graph)
            except (ValueError, KeyError):
                continue
            observations_out.append(
                {
                    "observation_id": obs.observation_id,
                    "capture_id": og.capture_id,
                    "matched_asset_id": obs.matched_asset_id,
                    "sensor_tier": obs.sensor_tier,
                    "uncertainty_mm": obs.uncertainty_mm,
                    "registration_residual_mm": obs.registration_residual_mm,
                    "geometry": obs_geom,
                }
            )

    cloud_flat: List[float] = []
    if point_cloud_xyz is not None and len(point_cloud_xyz) > 0:
        pts = np.asarray(point_cloud_xyz, dtype=np.float64)
        if len(pts) > max_cloud_points:
            step = max(1, len(pts) // max_cloud_points)
            pts = pts[::step][:max_cloud_points]
        cloud_flat = [round(float(v), 4) for v in pts.reshape(-1)]

    if all_pts:
        arr = np.asarray(all_pts, dtype=np.float64)
        mn = arr.min(axis=0)
        mx = arr.max(axis=0)
        ctr = 0.5 * (mn + mx)
        radius = max(1.0, float(0.5 * math.sqrt(float(np.sum((mx - mn) ** 2)))))
        bounds = {
            "min": [round(float(x), 3) for x in mn],
            "max": [round(float(x), 3) for x in mx],
            "center": [round(float(x), 3) for x in ctr],
            "radius": round(radius, 3),
        }
    else:
        bounds = {
            "min": [0.0, 0.0, 0.0],
            "max": [10.0, 10.0, 4.0],
            "center": [5.0, 5.0, 2.0],
            "radius": 8.0,
        }

    return {
        "project_id": bundle.project_id,
        "design_revision": design.design_revision,
        "levels": [lv.model_dump() for lv in design.levels],
        "assets": assets_out,
        "observations": observations_out,
        "point_cloud": cloud_flat,
        "bounds": bounds,
    }
