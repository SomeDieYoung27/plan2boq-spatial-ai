"""Audit Mode A: Deterministic 3D Hard-Clash, Working Clearance Zone & MEP Separation checks.

Operates strictly in the project root/world coordinate frame (composing local frames via FrameRegistry)
with zero LLM guessing. Excludes intentionally connected ports (`LogicalConnection`) and
parent-child containment (`contained_in_asset_id`) from hard-clash false alarms.
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional, Set, Tuple

import numpy as np

from core_bim.graph import AssetIdentityGraph, DesignAsset
from geometry.primitives import AABB3D, BoxSolid3D, CylinderSegment3D, Geometry3D, Point3D

from .models import AuditFinding

RULE_HARD_CLASH = "MODE_A_HARD_CLASH"
RULE_CLEARANCE_ZONE = "MODE_A_CLEARANCE_ZONE"
RULE_MEP_SEPARATION = "MODE_A_MEP_SEPARATION"
RULE_VERSION = "1.0.0"

_NON_SOLID_TYPES = frozenset({"room", "clearance_zone", "penetration"})
_ELECTRICAL_TYPES = frozenset({"switchgear", "cable_tray"})
_WATER_TYPES = frozenset({"pipe_run"})


def _world_geometry(asset: DesignAsset, graph: AssetIdentityGraph) -> Geometry3D:
    _, tf = graph.frames.transform_to_root(asset.coordinate_frame)
    geom = asset.geometry
    if isinstance(geom, CylinderSegment3D):
        return CylinderSegment3D(
            start=tf.apply_point(geom.start),
            end=tf.apply_point(geom.end),
            radius_m=geom.radius_m,
        )
    if isinstance(geom, BoxSolid3D):
        # Transform all 8 corners into world frame and preserve yaw if pure Z-rotation
        hx, hy, hz = 0.5 * geom.size_x, 0.5 * geom.size_y, 0.5 * geom.size_z
        c, s = math.cos(geom.yaw_rad), math.sin(geom.yaw_rad)
        corners = []
        for dx in (-hx, hx):
            for dy in (-hy, hy):
                for dz in (-hz, hz):
                    lx = geom.center.x + c * dx - s * dy
                    ly = geom.center.y + s * dx + c * dy
                    lz = geom.center.z + dz
                    corners.append(tf.apply_point(Point3D(x=lx, y=ly, z=lz)))
        xs = [p.x for p in corners]
        ys = [p.y for p in corners]
        zs = [p.z for p in corners]
        return AABB3D(
            min_pt=Point3D(x=min(xs), y=min(ys), z=min(zs)),
            max_pt=Point3D(x=max(xs), y=max(ys), z=max(zs)),
        )
    if isinstance(geom, AABB3D):
        corners = [
            tf.apply_point(Point3D(x=x, y=y, z=z))
            for x in (geom.min_pt.x, geom.max_pt.x)
            for y in (geom.min_pt.y, geom.max_pt.y)
            for z in (geom.min_pt.z, geom.max_pt.z)
        ]
        return AABB3D(
            min_pt=Point3D(x=min(p.x for p in corners), y=min(p.y for p in corners), z=min(p.z for p in corners)),
            max_pt=Point3D(x=max(p.x for p in corners), y=max(p.y for p in corners), z=max(p.z for p in corners)),
        )
    return tf.apply_point(geom)


def _to_aabb(geom: Geometry3D) -> AABB3D:
    if isinstance(geom, AABB3D):
        return geom
    if isinstance(geom, (BoxSolid3D, CylinderSegment3D)):
        return geom.aabb()
    return AABB3D(min_pt=geom, max_pt=geom)


def _aabb_overlap(a: AABB3D, b: AABB3D) -> Tuple[float, Optional[Point3D]]:
    """Return (min_axis_penetration_mm, overlap_center) if AABBs overlap, else (0.0, None)."""
    ox = min(a.max_pt.x, b.max_pt.x) - max(a.min_pt.x, b.min_pt.x)
    oy = min(a.max_pt.y, b.max_pt.y) - max(a.min_pt.y, b.min_pt.y)
    oz = min(a.max_pt.z, b.max_pt.z) - max(a.min_pt.z, b.min_pt.z)
    if ox <= 0.0 or oy <= 0.0 or oz <= 0.0:
        return 0.0, None
    center = Point3D(
        x=0.5 * (max(a.min_pt.x, b.min_pt.x) + min(a.max_pt.x, b.max_pt.x)),
        y=0.5 * (max(a.min_pt.y, b.min_pt.y) + min(a.max_pt.y, b.max_pt.y)),
        z=0.5 * (max(a.min_pt.z, b.min_pt.z) + min(a.max_pt.z, b.max_pt.z)),
    )
    return min(ox, oy, oz) * 1000.0, center


def _aabb_surface_distance_mm(a: AABB3D, b: AABB3D) -> float:
    dx = max(0.0, max(a.min_pt.x - b.max_pt.x, b.min_pt.x - a.max_pt.x))
    dy = max(0.0, max(a.min_pt.y - b.max_pt.y, b.min_pt.y - a.max_pt.y))
    dz = max(0.0, max(a.min_pt.z - b.max_pt.z, b.min_pt.z - a.max_pt.z))
    return math.sqrt(dx * dx + dy * dy + dz * dz) * 1000.0


def _segment_to_segment_distance_m(
    p1: np.ndarray, q1: np.ndarray, p2: np.ndarray, q2: np.ndarray
) -> Tuple[float, np.ndarray]:
    """Exact closest distance between two finite 3D line segments + midpoint of closest pair."""
    d1 = q1 - p1
    d2 = q2 - p2
    r = p1 - p2
    a = float(np.dot(d1, d1))
    e = float(np.dot(d2, d2))
    f = float(np.dot(d2, r))
    eps = 1e-12
    if a <= eps and e <= eps:
        return float(np.linalg.norm(p1 - p2)), 0.5 * (p1 + p2)
    if a <= eps:
        s = 0.0
        t = max(0.0, min(1.0, f / e))
    else:
        c = float(np.dot(d1, r))
        if e <= eps:
            t = 0.0
            s = max(0.0, min(1.0, -c / a))
        else:
            b = float(np.dot(d1, d2))
            denom = a * e - b * b
            s = max(0.0, min(1.0, (b * f - c * e) / denom)) if denom > eps else 0.0
            t = (b * s + f) / e
            if t < 0.0:
                t = 0.0
                s = max(0.0, min(1.0, -c / a))
            elif t > 1.0:
                t = 1.0
                s = max(0.0, min(1.0, (b - c) / a))
    c1 = p1 + s * d1
    c2 = p2 + t * d2
    return float(np.linalg.norm(c1 - c2)), 0.5 * (c1 + c2)


def run_mode_a(
    graph: AssetIdentityGraph,
    min_penetration_mm: float = 5.0,
    min_elec_water_separation_mm: float = 300.0,
) -> List[AuditFinding]:
    """Run deterministic Mode A 3D clash, working-clearance, and MEP separation rules."""
    design = graph.active_design()
    findings: List[AuditFinding] = []

    connected_pairs: Set[Tuple[str, str]] = set()
    for conn in design.logical_connections:
        pair = tuple(sorted((conn.from_asset_id, conn.to_asset_id)))
        connected_pairs.add((pair[0], pair[1]))

    world_geoms: Dict[str, Geometry3D] = {a.asset_id: _world_geometry(a, graph) for a in design.assets}
    world_aabbs: Dict[str, AABB3D] = {aid: _to_aabb(g) for aid, g in world_geoms.items()}

    # 1. Explicit working clearance zones (e.g., switchgear/transformer front maintenance setback)
    clearance_assets = [a for a in design.assets if a.asset_type == "clearance_zone"]
    solid_assets = [a for a in design.assets if a.asset_type not in _NON_SOLID_TYPES]

    for cz in clearance_assets:
        cz_aabb = world_aabbs[cz.asset_id]
        cz_evs = sorted({c.evidence_id for c in cz.claims if graph.evidence_store.is_active(c.evidence_id)})
        for other in solid_assets:
            if other.asset_id == cz.asset_id or other.asset_id == cz.contained_in_asset_id:
                continue
            if other.asset_type == "slab":
                continue
            pen_mm, loc = _aabb_overlap(cz_aabb, world_aabbs[other.asset_id])
            if pen_mm > min_penetration_mm and loc is not None:
                o_evs = sorted(
                    {c.evidence_id for c in other.claims if graph.evidence_store.is_active(c.evidence_id)}
                )
                findings.append(
                    AuditFinding(
                        finding_id=f"find-clearance-{cz.asset_id}-{other.asset_id}",
                        rule_id=RULE_CLEARANCE_ZONE,
                        rule_version=RULE_VERSION,
                        mode="mode_a",
                        asset_id=other.asset_id,
                        design_revision=design.design_revision,
                        evidence_ids=sorted(set(cz_evs) | set(o_evs)),
                        expected_value=0.0,
                        observed_value=round(pen_mm, 2),
                        unit="mm",
                        location=loc,
                        disposition="fail",
                        summary=(
                            f"Working clearance violation: {other.tag} ({other.asset_type}) intrudes "
                            f"{pen_mm:.1f} mm into {cz.tag} ({cz.asset_id})."
                        ),
                    )
                )

    # 2. Pairwise 3D hard-clash & electrical-vs-water MEP separation checks
    for i in range(len(solid_assets)):
        a = solid_assets[i]
        ga = world_geoms[a.asset_id]
        ba = world_aabbs[a.asset_id]
        a_evs = {c.evidence_id for c in a.claims if graph.evidence_store.is_active(c.evidence_id)}
        for j in range(i + 1, len(solid_assets)):
            b = solid_assets[j]
            # Skip physically contained parent/child or logically connected ports
            if a.contained_in_asset_id == b.asset_id or b.contained_in_asset_id == a.asset_id:
                continue
            pair = tuple(sorted((a.asset_id, b.asset_id)))
            if (pair[0], pair[1]) in connected_pairs:
                continue

            gb = world_geoms[b.asset_id]
            bb = world_aabbs[b.asset_id]
            b_evs = {c.evidence_id for c in b.claims if graph.evidence_store.is_active(c.evidence_id)}
            shared_evs = sorted(a_evs | b_evs)

            # Exact cylinder-cylinder test for two pipes
            if isinstance(ga, CylinderSegment3D) and isinstance(gb, CylinderSegment3D):
                dist_m, mid = _segment_to_segment_distance_m(
                    np.array(ga.start.as_tuple()),
                    np.array(ga.end.as_tuple()),
                    np.array(gb.start.as_tuple()),
                    np.array(gb.end.as_tuple()),
                )
                pen_mm = ((ga.radius_m + gb.radius_m) - dist_m) * 1000.0
                loc = Point3D(x=float(mid[0]), y=float(mid[1]), z=float(mid[2])) if pen_mm > 0 else None
            else:
                pen_mm, loc = _aabb_overlap(ba, bb)

            if pen_mm > min_penetration_mm and loc is not None:
                findings.append(
                    AuditFinding(
                        finding_id=f"find-clash-{pair[0]}-{pair[1]}",
                        rule_id=RULE_HARD_CLASH,
                        rule_version=RULE_VERSION,
                        mode="mode_a",
                        asset_id=pair[0],
                        design_revision=design.design_revision,
                        evidence_ids=shared_evs,
                        expected_value=0.0,
                        observed_value=round(pen_mm, 2),
                        unit="mm",
                        location=loc,
                        disposition="fail",
                        summary=(
                            f"3D hard clash ({pen_mm:.1f} mm penetration) between "
                            f"{a.tag} ({a.asset_type}) and {b.tag} ({b.asset_type})."
                        ),
                    )
                )
                continue

            # 3. Electrical-vs-water separation check (Data Center / Substation safety rule)
            is_elec_water = (
                (a.asset_type in _ELECTRICAL_TYPES and b.asset_type in _WATER_TYPES)
                or (b.asset_type in _ELECTRICAL_TYPES and a.asset_type in _WATER_TYPES)
            )
            if is_elec_water:
                sep_mm = _aabb_surface_distance_mm(ba, bb)
                if sep_mm < min_elec_water_separation_mm:
                    ca, cb = ba.center(), bb.center()
                    mid_pt = Point3D(
                        x=0.5 * (ca.x + cb.x),
                        y=0.5 * (ca.y + cb.y),
                        z=0.5 * (ca.z + cb.z),
                    )
                    findings.append(
                        AuditFinding(
                            finding_id=f"find-sep-{pair[0]}-{pair[1]}",
                            rule_id=RULE_MEP_SEPARATION,
                            rule_version=RULE_VERSION,
                            mode="mode_a",
                            asset_id=pair[0],
                            design_revision=design.design_revision,
                            evidence_ids=shared_evs,
                            expected_value=min_elec_water_separation_mm,
                            observed_value=round(sep_mm, 2),
                            unit="mm",
                            location=mid_pt,
                            disposition="fail",
                            summary=(
                                f"Electrical/water separation violation: {a.tag} ({a.asset_type}) and "
                                f"{b.tag} ({b.asset_type}) are {sep_mm:.1f} mm apart "
                                f"(minimum {min_elec_water_separation_mm:.0f} mm required)."
                            ),
                        )
                    )

    return findings
