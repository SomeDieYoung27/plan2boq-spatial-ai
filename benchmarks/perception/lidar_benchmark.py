"""Non-circular multi-site 3D LiDAR perception benchmark (Phase 2B).

Key design guarantees:
1. ZERO design-surface sampling: every benchmark scan is generated analytically from independent
   room wall/floor equations and installed pipe equations with frozen independent SE(3) poses.
2. Strict site split (`dev` vs `eval`) with varied scan densities, 90-360 deg partial arcs,
   dense 80 mm small-bore pipe racks, unobserved/missing pipes, and false-confidence pose traps.
3. Missed/unobserved design assets ALWAYS stay in the benchmark denominator.
4. Measures pose translation/rotation error, cylinder recall, axis/radius MAE, wrong-asset rate,
   false-pass count on known physical violations, review rate, runtime (ms), and peak memory (MB).
"""
from __future__ import annotations

import argparse
import json
import math
import time
import tracemalloc
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

from audit_engine.mode_c import run_mode_c
from core_bim.evidence import Evidence, EvidenceStore
from core_bim.graph import AssetIdentityGraph, DesignAsset, DesignGraph, LevelDef, PropertyClaim
from geometry.distances import lateral_offset_on_overlap_mm
from geometry.frames import CoordinateFrame, FrameRegistry, SE3
from geometry.primitives import BoxSolid3D, CylinderSegment3D, Point3D
from lidar_3d.pipeline import run_lidar_scan_pipeline


@dataclass(frozen=True)
class InstalledPipeTruth:
    asset_id: str
    design_cyl: CylinderSegment3D
    installed_cyl: CylinderSegment3D
    injected_offset_mm: float
    is_scanned: bool
    arc_deg: float = 360.0
    fragments: Optional[List[Tuple[float, float]]] = None  # optional axial [x0, x1] sub-intervals


@dataclass(frozen=True)
class SiteScenario:
    site_id: str
    split: str  # "dev" | "eval"
    description: str
    graph: AssetIdentityGraph
    raw_scan: np.ndarray
    true_scan_to_world: SE3
    pipes_truth: List[InstalledPipeTruth]
    assume_registered: bool
    known_registration_residual_mm: Optional[float] = None
    init_transform: Optional[SE3] = None
    expect_pose_observable: bool = True
    allowed_offset_mm: float = 15.0


@dataclass(frozen=True)
class SiteBenchmarkResult:
    site_id: str
    split: str
    description: str
    mode: str
    raw_points: int
    registration_status: str
    pose_observable: bool
    pose_translation_err_mm: Optional[float]
    pose_rotation_err_deg: Optional[float]
    registration_rmse_mm: Optional[float]
    total_design_pipes: int
    scanned_design_pipes: int
    cylinders_fitted: int
    matched_pipes: int
    false_positive_cylinders: int
    duplicate_fragments: int
    cylinder_recall_all: float
    cylinder_recall_scanned: float
    axis_offset_mae_mm: Optional[float]
    radius_mae_mm: Optional[float]
    wrong_asset_assignments: int
    known_violations: int
    caught_violations: int
    false_passes: int
    review_findings: int
    unmatched_design_pipes: int
    runtime_ms: float
    peak_memory_mb: float


def _sample_analytical_cyl(
    cyl: CylinderSegment3D,
    n_pts: int,
    noise_mm: float,
    arc_deg: float,
    rng: np.random.Generator,
    x_clip: Optional[Tuple[float, float]] = None,
) -> np.ndarray:
    a = np.array(cyl.start.as_tuple(), dtype=np.float64)
    b = np.array(cyl.end.as_tuple(), dtype=np.float64)
    if x_clip is not None:
        a = np.array([x_clip[0], cyl.start.y, cyl.start.z], dtype=np.float64)
        b = np.array([x_clip[1], cyl.end.y, cyl.end.z], dtype=np.float64)
    diff = b - a
    length = float(np.linalg.norm(diff))
    u = diff / length
    ref = np.array([0.0, 0.0, 1.0]) if abs(u[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    v1 = np.cross(ref, u)
    v1 /= np.linalg.norm(v1)
    v2 = np.cross(u, v1)
    t = rng.uniform(0.0, length, size=n_pts)
    theta = rng.uniform(0.0, math.radians(arc_deg), size=n_pts)
    r = cyl.radius_m
    pts = a[None, :] + np.outer(t, u) + np.outer(r * np.cos(theta), v1) + np.outer(r * np.sin(theta), v2)
    return pts + rng.normal(0.0, noise_mm / 1000.0, size=pts.shape)


def _sample_analytical_room_planes(
    lx: float,
    ly: float,
    lz: float,
    rng: np.random.Generator,
    include_walls: bool = True,
    wall_shift_m: float = 0.0,
    noise_mm: float = 1.0,
) -> np.ndarray:
    """Analytically generate floor + optional perpendicular walls (NEVER sampled from DesignGraph!)."""
    sigma = noise_mm / 1000.0
    floor = np.column_stack(
        [
            rng.uniform(0.4, lx - 0.4, 900),
            rng.uniform(0.4, ly - 0.4, 900),
            rng.normal(0.0, sigma, 900),
        ]
    )
    if not include_walls:
        return floor
    x_wall = np.column_stack(
        [
            rng.normal(wall_shift_m, sigma, 500),
            rng.uniform(0.4, ly - 0.4, 500),
            rng.uniform(0.3, lz - 0.3, 500),
        ]
    )
    y_wall = np.column_stack(
        [
            rng.uniform(0.4, lx - 0.4, 500),
            rng.normal(wall_shift_m, sigma, 500),
            rng.uniform(0.3, lz - 0.3, 500),
        ]
    )
    return np.vstack([floor, x_wall, y_wall])


def _sample_analytical_box(
    box: BoxSolid3D,
    rng: np.random.Generator,
    n_per_face: int = 120,
    noise_mm: float = 1.0,
) -> np.ndarray:
    """Analytically sample exposed faces of a structural plinth/equipment box."""
    sigma = noise_mm / 1000.0
    cx, cy, cz = box.center.x, box.center.y, box.center.z
    hx, hy, hz = 0.5 * box.size_x, 0.5 * box.size_y, 0.5 * box.size_z
    top = np.column_stack(
        [
            rng.uniform(cx - hx + 0.05, cx + hx - 0.05, n_per_face),
            rng.uniform(cy - hy + 0.05, cy + hy - 0.05, n_per_face),
            rng.normal(cz + hz, sigma, n_per_face),
        ]
    )
    x_pos = np.column_stack(
        [
            rng.normal(cx + hx, sigma, n_per_face),
            rng.uniform(cy - hy + 0.05, cy + hy - 0.05, n_per_face),
            rng.uniform(cz - hz + 0.05, cz + hz - 0.05, n_per_face),
        ]
    )
    y_pos = np.column_stack(
        [
            rng.uniform(cx - hx + 0.05, cx + hx - 0.05, n_per_face),
            rng.normal(cy + hy, sigma, n_per_face),
            rng.uniform(cz - hz + 0.05, cz + hz - 0.05, n_per_face),
        ]
    )
    return np.vstack([top, x_pos, y_pos])


def _make_site_graph(
    project_id: str,
    lx: float,
    ly: float,
    lz: float,
    pipe_specs: List[Tuple[str, CylinderSegment3D]],
    extra_structural_boxes: Optional[List[Tuple[str, BoxSolid3D]]] = None,
) -> AssetIdentityGraph:
    ev_id = f"ev-ifc-{project_id}"
    ev = Evidence(
        evidence_id=ev_id,
        source_type="ifc",
        source_id=f"{project_id}.ifc",
        source_revision="REV-1",
        extraction_method="ifc_parser",
        confidence=0.99,
        coordinate_frame="world",
        timestamp=datetime(2026, 12, 1, tzinfo=timezone.utc),
        status="active",
    )
    assets: List[DesignAsset] = [
        DesignAsset(
            asset_id=f"{project_id}-room",
            asset_type="room",
            tag="ROOM-01",
            level_id="L1",
            geometry=BoxSolid3D(
                center=Point3D(x=0.5 * lx, y=0.5 * ly, z=0.5 * lz),
                size_x=lx,
                size_y=ly,
                size_z=lz,
            ),
            coordinate_frame="world",
            claims=[],
        )
    ]
    for bid, bbox in extra_structural_boxes or []:
        assets.append(
            DesignAsset(
                asset_id=bid,
                asset_type="equipment",
                tag=bid.upper(),
                level_id="L1",
                geometry=bbox,
                coordinate_frame="world",
                claims=[],
            )
        )
    for aid, cyl in pipe_specs:
        assets.append(
            DesignAsset(
                asset_id=aid,
                asset_type="pipe_run",
                tag=aid.upper(),
                level_id="L1",
                geometry=cyl,
                coordinate_frame="world",
                claims=[
                    PropertyClaim(
                        claim_id=f"clm-len-{aid}",
                        property_name="length_m",
                        value=round(cyl.length_m, 4),
                        unit="m",
                        origin="measured",
                        evidence_id=ev_id,
                    )
                ],
            )
        )
    return AssetIdentityGraph(
        project_id=project_id,
        frames=FrameRegistry(frames=[CoordinateFrame(frame_id="world", parent_frame_id=None)]),
        evidence_store=EvidenceStore(items=[ev]),
        design_revisions=[
            DesignGraph(
                project_id=project_id,
                design_revision="REV-1",
                levels=[LevelDef(level_id="L1", name="Level 1", elevation_m=0.0)],
                assets=assets,
            )
        ],
        active_design_revision="REV-1",
        observations=[],
    )


def _rotation_error_deg(R_est: np.ndarray, R_true: np.ndarray) -> float:
    dR = R_est.T @ R_true
    cos_val = max(-1.0, min(1.0, 0.5 * (float(np.trace(dR)) - 1.0)))
    return math.degrees(math.acos(cos_val))


def build_multisite_benchmark_scenarios() -> List[SiteScenario]:
    """Construct 6 independent analytical multi-site scenarios across `dev` and `eval` splits."""
    scenarios: List[SiteScenario] = []

    # 1. DEV — Chiller room, 3 pipes (DN200 + DN150 + DN100), misaligned scanner, full ICP
    rng1 = np.random.default_rng(1001)
    p1_specs = [
        ("pipe-dc-01", CylinderSegment3D(start=Point3D(x=1.0, y=2.0, z=2.8), end=Point3D(x=10.0, y=2.0, z=2.8), radius_m=0.100)),
        ("pipe-dc-02", CylinderSegment3D(start=Point3D(x=1.0, y=3.6, z=2.8), end=Point3D(x=10.0, y=3.6, z=2.8), radius_m=0.075)),
        ("pipe-dc-03", CylinderSegment3D(start=Point3D(x=1.0, y=5.2, z=2.8), end=Point3D(x=9.0, y=5.2, z=2.8), radius_m=0.050)),
    ]
    p1_truth = [
        InstalledPipeTruth(p1_specs[0][0], p1_specs[0][1], CylinderSegment3D(start=Point3D(x=1.0, y=2.028, z=2.8), end=Point3D(x=10.0, y=2.028, z=2.8), radius_m=0.100), 28.0, True),
        InstalledPipeTruth(p1_specs[1][0], p1_specs[1][1], CylinderSegment3D(start=Point3D(x=1.0, y=3.602, z=2.8), end=Point3D(x=10.0, y=3.602, z=2.8), radius_m=0.075), 2.0, True),
        InstalledPipeTruth(p1_specs[2][0], p1_specs[2][1], CylinderSegment3D(start=Point3D(x=1.0, y=5.203, z=2.8), end=Point3D(x=9.0, y=5.203, z=2.8), radius_m=0.050), 3.0, True),
    ]
    tf1 = SE3.from_translation_yaw(0.08, -0.06, 0.04, math.radians(3.0))
    w1 = np.vstack([
        _sample_analytical_room_planes(12.0, 8.0, 4.2, rng1, include_walls=True, noise_mm=1.2),
        *[_sample_analytical_cyl(pt.installed_cyl, 850, 1.5, 360.0, rng1) for pt in p1_truth],
    ])
    R1i, t1i = tf1.inverse().as_numpy()
    scenarios.append(
        SiteScenario(
            site_id="site_dc_chiller_dev",
            split="dev",
            description="Chiller plant (3 pipes DN200/150/100, 3 deg yaw + 108 mm shift, automatic ICP)",
            graph=_make_site_graph("SITE-DC-DEV", 12.0, 8.0, 4.2, p1_specs),
            raw_scan=(w1 @ R1i.T) + t1i[None, :],
            true_scan_to_world=tf1,
            pipes_truth=p1_truth,
            assume_registered=False,
        )
    )

    # 2. EVAL — Pump room with asymmetric pump concrete plinth, one-sided 120-deg partial arcs, automatic ICP
    rng2 = np.random.default_rng(2002)
    p2_specs = [
        ("pipe-pmp-01", CylinderSegment3D(start=Point3D(x=1.0, y=2.2, z=2.6), end=Point3D(x=8.5, y=2.2, z=2.6), radius_m=0.100)),
        ("pipe-pmp-02", CylinderSegment3D(start=Point3D(x=1.0, y=4.0, z=2.6), end=Point3D(x=8.5, y=4.0, z=2.6), radius_m=0.075)),
    ]
    p2_truth = [
        InstalledPipeTruth(p2_specs[0][0], p2_specs[0][1], CylinderSegment3D(start=Point3D(x=1.0, y=2.230, z=2.6), end=Point3D(x=8.5, y=2.230, z=2.6), radius_m=0.100), 30.0, True, arc_deg=120.0),
        InstalledPipeTruth(p2_specs[1][0], p2_specs[1][1], CylinderSegment3D(start=Point3D(x=1.0, y=4.002, z=2.6), end=Point3D(x=8.5, y=4.002, z=2.6), radius_m=0.075), 2.0, True, arc_deg=120.0),
    ]
    p2_plinth = BoxSolid3D(center=Point3D(x=2.2, y=1.1, z=0.6), size_x=2.4, size_y=1.4, size_z=1.2)
    tf2 = SE3.from_translation_yaw(-0.09, 0.05, 0.03, math.radians(-4.0))
    w2 = np.vstack([
        _sample_analytical_room_planes(10.0, 6.0, 4.0, rng2, include_walls=True, noise_mm=1.0),
        _sample_analytical_box(p2_plinth, rng2, n_per_face=350, noise_mm=1.0),
        *[_sample_analytical_cyl(pt.installed_cyl, 950, 1.2, pt.arc_deg, rng2) for pt in p2_truth],
    ])
    R2i, t2i = tf2.inverse().as_numpy()
    scenarios.append(
        SiteScenario(
            site_id="site_pump_skid_eval",
            split="eval",
            description="Pump skid (asymmetric plinth, 120-deg partial arcs, -4 deg yaw, automatic ICP)",
            graph=_make_site_graph("SITE-PMP-EVAL", 10.0, 6.0, 4.0, p2_specs, extra_structural_boxes=[("plinth-pmp-01", p2_plinth)]),
            raw_scan=(w2 @ R2i.T) + t2i[None, :],
            true_scan_to_world=tf2,
            pipes_truth=p2_truth,
            assume_registered=False,
        )
    )

    # 2b. EVAL — Second automatic ICP site: Substation cooling bay with asymmetric transformer pad
    rng2b = np.random.default_rng(2025)
    p2b_specs = [
        ("pipe-sub-01", CylinderSegment3D(start=Point3D(x=1.2, y=2.6, z=2.9), end=Point3D(x=9.2, y=2.6, z=2.9), radius_m=0.080)),
        ("pipe-sub-02", CylinderSegment3D(start=Point3D(x=1.2, y=4.6, z=2.9), end=Point3D(x=9.2, y=4.6, z=2.9), radius_m=0.060)),
    ]
    p2b_truth = [
        InstalledPipeTruth(p2b_specs[0][0], p2b_specs[0][1], CylinderSegment3D(start=Point3D(x=1.2, y=2.626, z=2.9), end=Point3D(x=9.2, y=2.626, z=2.9), radius_m=0.080), 26.0, True),
        InstalledPipeTruth(p2b_specs[1][0], p2b_specs[1][1], CylinderSegment3D(start=Point3D(x=1.2, y=4.602, z=2.9), end=Point3D(x=9.2, y=4.602, z=2.9), radius_m=0.060), 2.0, True),
    ]
    p2b_pad = BoxSolid3D(center=Point3D(x=3.0, y=1.0, z=0.6), size_x=2.4, size_y=1.4, size_z=1.2)
    tf2b = SE3.from_translation_yaw(0.06, -0.07, 0.02, math.radians(5.0))
    w2b = np.vstack([
        _sample_analytical_room_planes(11.0, 7.0, 4.2, rng2b, include_walls=True, noise_mm=1.1),
        _sample_analytical_box(p2b_pad, rng2b, n_per_face=350, noise_mm=1.1),
        *[_sample_analytical_cyl(pt.installed_cyl, 900, 1.3, 360.0, rng2b) for pt in p2b_truth],
    ])
    R2bi, t2bi = tf2b.inverse().as_numpy()
    scenarios.append(
        SiteScenario(
            site_id="site_substation_icp_eval",
            split="eval",
            description="Substation cooling bay (asymmetric transformer pad, +5 deg yaw, automatic ICP)",
            graph=_make_site_graph("SITE-SUB-EVAL", 11.0, 7.0, 4.2, p2b_specs, extra_structural_boxes=[("pad-xfmr-01", p2b_pad)]),
            raw_scan=(w2b @ R2bi.T) + t2bi[None, :],
            true_scan_to_world=tf2b,
            pipes_truth=p2b_truth,
            assume_registered=False,
        )
    )

    # 3. EVAL — Dense 60 mm OD pipe rack (80 mm spacing) with 1 unobserved pipe (kept in denominator!)
    rng3 = np.random.default_rng(3003)
    p3_specs = [
        ("rack-s-01", CylinderSegment3D(start=Point3D(x=1.0, y=2.40, z=2.8), end=Point3D(x=8.0, y=2.40, z=2.8), radius_m=0.030)),
        ("rack-s-02", CylinderSegment3D(start=Point3D(x=1.0, y=2.48, z=2.8), end=Point3D(x=8.0, y=2.48, z=2.8), radius_m=0.030)),
        ("rack-s-03", CylinderSegment3D(start=Point3D(x=1.0, y=3.20, z=2.8), end=Point3D(x=8.0, y=3.20, z=2.8), radius_m=0.030)),
    ]
    p3_truth = [
        InstalledPipeTruth(p3_specs[0][0], p3_specs[0][1], CylinderSegment3D(start=Point3D(x=1.0, y=2.400, z=2.8), end=Point3D(x=8.0, y=2.400, z=2.8), radius_m=0.030), 0.0, True),
        InstalledPipeTruth(p3_specs[1][0], p3_specs[1][1], p3_specs[1][1], 0.0, False),  # Unscanned neighbor 80 mm away!
        InstalledPipeTruth(p3_specs[2][0], p3_specs[2][1], CylinderSegment3D(start=Point3D(x=1.0, y=3.225, z=2.8), end=Point3D(x=8.0, y=3.225, z=2.8), radius_m=0.030), 25.0, True),
    ]
    w3 = np.vstack([
        _sample_analytical_room_planes(10.0, 6.0, 4.0, rng3, include_walls=False, noise_mm=1.0),
        _sample_analytical_cyl(p3_truth[0].installed_cyl, 800, 1.0, 360.0, rng3),
        _sample_analytical_cyl(p3_truth[2].installed_cyl, 800, 1.0, 360.0, rng3),
    ])
    scenarios.append(
        SiteScenario(
            site_id="site_dense_rack_eval",
            split="eval",
            description="Dense 60 mm OD rack (80 mm spacing, 1 of 3 pipes unscanned, external control)",
            graph=_make_site_graph("SITE-RACK-EVAL", 10.0, 6.0, 4.0, p3_specs),
            raw_scan=w3,
            true_scan_to_world=SE3.identity(),
            pipes_truth=p3_truth,
            assume_registered=True,
            known_registration_residual_mm=1.0,
        )
    )

    # 3b. EVAL — Dense 60 mm OD pipe rack with BOTH adjacent 80 mm pipes visible
    rng3b = np.random.default_rng(3033)
    p3b_specs = [
        ("rack-b-01", CylinderSegment3D(start=Point3D(x=1.0, y=2.40, z=2.8), end=Point3D(x=9.0, y=2.40, z=2.8), radius_m=0.030)),
        ("rack-b-02", CylinderSegment3D(start=Point3D(x=1.0, y=2.48, z=2.8), end=Point3D(x=9.0, y=2.48, z=2.8), radius_m=0.030)),
    ]
    p3b_truth = [
        InstalledPipeTruth(p3b_specs[0][0], p3b_specs[0][1], p3b_specs[0][1], 0.0, True),
        InstalledPipeTruth(p3b_specs[1][0], p3b_specs[1][1], p3b_specs[1][1], 0.0, True),
    ]
    w3b = np.vstack([
        _sample_analytical_room_planes(10.0, 6.0, 4.0, rng3b, include_walls=False, noise_mm=1.0),
        _sample_analytical_cyl(p3b_truth[0].installed_cyl, 800, 1.0, 360.0, rng3b),
        _sample_analytical_cyl(p3b_truth[1].installed_cyl, 800, 1.0, 360.0, rng3b),
    ])
    scenarios.append(
        SiteScenario(
            site_id="site_dense_both_visible_eval",
            split="eval",
            description="Dense 60 mm OD rack with BOTH adjacent 80 mm neighbors visible (external control)",
            graph=_make_site_graph("SITE-RACK2-EVAL", 10.0, 6.0, 4.0, p3b_specs),
            raw_scan=w3b,
            true_scan_to_world=SE3.identity(),
            pipes_truth=p3b_truth,
            assume_registered=True,
            known_registration_residual_mm=1.0,
        )
    )

    # 4. EVAL — Fragmented single pipe beside an unscanned 80 mm neighbor (tests zero forced wrong-asset!)
    rng4 = np.random.default_rng(4004)
    p4_specs = [
        ("frag-p-01", CylinderSegment3D(start=Point3D(x=1.0, y=2.40, z=2.8), end=Point3D(x=9.0, y=2.40, z=2.8), radius_m=0.030)),
        ("frag-p-02", CylinderSegment3D(start=Point3D(x=1.0, y=2.48, z=2.8), end=Point3D(x=9.0, y=2.48, z=2.8), radius_m=0.030)),
    ]
    p4_truth = [
        InstalledPipeTruth(p4_specs[0][0], p4_specs[0][1], p4_specs[0][1], 0.0, True, fragments=[(1.0, 4.0), (6.0, 9.0)]),
        InstalledPipeTruth(p4_specs[1][0], p4_specs[1][1], p4_specs[1][1], 0.0, False),
    ]
    w4 = np.vstack([
        _sample_analytical_room_planes(11.0, 6.0, 4.0, rng4, include_walls=False, noise_mm=1.0),
        _sample_analytical_cyl(p4_truth[0].installed_cyl, 500, 1.0, 360.0, rng4, x_clip=(1.0, 4.0)),
        _sample_analytical_cyl(p4_truth[0].installed_cyl, 500, 1.0, 360.0, rng4, x_clip=(6.0, 9.0)),
    ])
    scenarios.append(
        SiteScenario(
            site_id="site_fragmented_rack_eval",
            split="eval",
            description="Fragmented pipe next to unscanned 80 mm neighbor (zero wrong-asset check)",
            graph=_make_site_graph("SITE-FRAG-EVAL", 11.0, 6.0, 4.0, p4_specs),
            raw_scan=w4,
            true_scan_to_world=SE3.identity(),
            pipes_truth=p4_truth,
            assume_registered=True,
            known_registration_residual_mm=1.0,
        )
    )

    # 5. EVAL — False-confidence trap A: Floor-only visibility + 30 mm shifted pipe & scanner
    rng5 = np.random.default_rng(5005)
    p5_specs = [
        ("trap-fl-01", CylinderSegment3D(start=Point3D(x=1.0, y=2.40, z=2.8), end=Point3D(x=9.0, y=2.40, z=2.8), radius_m=0.100)),
    ]
    p5_truth = [
        InstalledPipeTruth(p5_specs[0][0], p5_specs[0][1], CylinderSegment3D(start=Point3D(x=1.0, y=2.430, z=2.8), end=Point3D(x=9.0, y=2.430, z=2.8), radius_m=0.100), 30.0, True),
    ]
    tf5 = SE3.from_translation_yaw(0.0, 0.030, 0.0)
    w5 = np.vstack([
        _sample_analytical_room_planes(10.0, 6.0, 4.0, rng5, include_walls=False, noise_mm=1.0),
        _sample_analytical_cyl(p5_truth[0].installed_cyl, 900, 1.0, 360.0, rng5),
    ])
    scenarios.append(
        SiteScenario(
            site_id="site_floor_only_trap_eval",
            split="eval",
            description="False-confidence trap: floor-only + 30 mm pipe & scanner shift (MUST REVIEW, 0 false PASS)",
            graph=_make_site_graph("SITE-TRAP-FL", 10.0, 6.0, 4.0, p5_specs),
            raw_scan=w5 - np.array([0.0, 0.030, 0.0]),
            true_scan_to_world=tf5,
            pipes_truth=p5_truth,
            assume_registered=True,
            known_registration_residual_mm=None,
            expect_pose_observable=False,
        )
    )

    # 6. EVAL — False-confidence trap B: Floor + 2 unrelated distant walls 18 m away + 30 mm shift
    rng6 = np.random.default_rng(6006)
    p6_specs = [
        ("trap-dw-01", CylinderSegment3D(start=Point3D(x=1.0, y=2.40, z=2.8), end=Point3D(x=9.0, y=2.40, z=2.8), radius_m=0.100)),
    ]
    p6_truth = [
        InstalledPipeTruth(p6_specs[0][0], p6_specs[0][1], CylinderSegment3D(start=Point3D(x=1.0, y=2.430, z=2.8), end=Point3D(x=9.0, y=2.430, z=2.8), radius_m=0.100), 30.0, True),
    ]
    tf6 = SE3.from_translation_yaw(0.0, 0.030, 0.0)
    w6 = np.vstack([
        _sample_analytical_room_planes(10.0, 6.0, 4.0, rng6, include_walls=True, wall_shift_m=18.0, noise_mm=1.0),
        _sample_analytical_cyl(p6_truth[0].installed_cyl, 900, 1.0, 360.0, rng6),
    ])
    scenarios.append(
        SiteScenario(
            site_id="site_distant_walls_trap_eval",
            split="eval",
            description="False-confidence trap: floor + 2 distant 18 m walls + 30 mm shift (MUST REVIEW, 0 false PASS)",
            graph=_make_site_graph("SITE-TRAP-DW", 10.0, 6.0, 4.0, p6_specs),
            raw_scan=w6 - np.array([0.0, 0.030, 0.0]),
            true_scan_to_world=tf6,
            pipes_truth=p6_truth,
            assume_registered=False,
            expect_pose_observable=False,
        )
    )

    # 7. EVAL — False-confidence trap C: Globally symmetric 10x6 room rotated 180 deg unseeded
    rng7 = np.random.default_rng(7007)
    p7_specs = [
        ("trap-sym-01", CylinderSegment3D(start=Point3D(x=1.0, y=2.985, z=2.8), end=Point3D(x=9.0, y=2.985, z=2.8), radius_m=0.100)),
    ]
    p7_truth = [
        InstalledPipeTruth(p7_specs[0][0], p7_specs[0][1], CylinderSegment3D(start=Point3D(x=1.0, y=3.015, z=2.8), end=Point3D(x=9.0, y=3.015, z=2.8), radius_m=0.100), 30.0, True),
    ]
    tf7 = SE3.from_translation_yaw(10.0, 6.0, 0.0, math.pi)
    R7, t7 = tf7.as_numpy()
    w7 = np.vstack([
        _sample_analytical_room_planes(10.0, 6.0, 4.0, rng7, include_walls=True, noise_mm=1.0),
        _sample_analytical_cyl(p7_truth[0].installed_cyl, 900, 1.0, 360.0, rng7),
    ])
    scenarios.append(
        SiteScenario(
            site_id="site_symmetric_room_trap_eval",
            split="eval",
            description="False-confidence trap: 180-deg symmetric rectangular room unseeded (MUST REVIEW, 0 false PASS)",
            graph=_make_site_graph("SITE-TRAP-SYM", 10.0, 6.0, 4.0, p7_specs),
            raw_scan=(w7 - t7[None, :]) @ R7,
            true_scan_to_world=tf7,
            pipes_truth=p7_truth,
            assume_registered=False,
            expect_pose_observable=False,
        )
    )

    return scenarios


def _finite_support_cylinder_metrics(
    gt: CylinderSegment3D, pred: CylinderSegment3D
) -> Tuple[float, float, float, float, float]:
    """Independent finite-support cylinder comparison returning:
    `(axis_angle_deg, overlap_len_m, overlap_ratio, lateral_mm, radius_err_mm)`.

    Crucially checks finite axial overlap so disjoint collinear segments (e.g. x=1..4 vs x=6..9)
    yield `overlap_len_m == 0.0` and NEVER false-match each other!
    """
    a_gt = np.array(gt.start.as_tuple(), dtype=np.float64)
    gt_u = gt.axis_unit()
    pr_u = pred.axis_unit()
    u_gt = np.array([gt_u.x, gt_u.y, gt_u.z], dtype=np.float64)
    u_pr = np.array([pr_u.x, pr_u.y, pr_u.z], dtype=np.float64)
    ang_deg = math.degrees(math.acos(max(-1.0, min(1.0, abs(float(np.dot(u_gt, u_pr)))))))

    p0 = np.array(pred.start.as_tuple(), dtype=np.float64)
    p1 = np.array(pred.end.as_tuple(), dtype=np.float64)
    s0 = float(np.dot(p0 - a_gt, u_gt))
    s1 = float(np.dot(p1 - a_gt, u_gt))
    s_lo, s_hi = (s0, s1) if s0 <= s1 else (s1, s0)
    ov_lo = max(0.0, s_lo)
    ov_hi = min(gt.length_m, s_hi)
    ov_len = max(0.0, ov_hi - ov_lo)
    ov_ratio = ov_len / max(gt.length_m, pred.length_m, 1e-6)

    if ov_len > 1e-4:
        lat_mm = lateral_offset_on_overlap_mm(gt, pred)[0]
    else:
        # Disjoint axially: use full 3D midpoint separation so collinear non-overlapping pipes are penalized
        gt_mid = np.array(gt.midpoint().as_tuple(), dtype=np.float64)
        pr_mid = np.array(pred.midpoint().as_tuple(), dtype=np.float64)
        lat_mm = float(np.linalg.norm(pr_mid - gt_mid)) * 1000.0
    rad_err_mm = abs(pred.radius_m - gt.radius_m) * 1000.0
    return ang_deg, ov_len, ov_ratio, lat_mm, rad_err_mm


def evaluate_scenario(sc: SiteScenario) -> SiteBenchmarkResult:
    tracemalloc.start()
    t0 = time.perf_counter()
    res = run_lidar_scan_pipeline(
        graph=sc.graph,
        scan=sc.raw_scan,
        source_id=f"{sc.site_id}.ply",
        capture_id=f"bench-{sc.site_id}",
        assume_registered=sc.assume_registered,
        known_registration_residual_mm=sc.known_registration_residual_mm,
        init_transform=sc.init_transform,
        voxel_size_m=0.015,
        seed=42,
    )
    findings = run_mode_c(res.graph, allowed_lateral_offset_mm=sc.allowed_offset_mm)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    R_est, t_est = res.registration.transform.as_numpy()
    R_true, t_true = sc.true_scan_to_world.as_numpy()
    if sc.expect_pose_observable:
        center = np.array([5.0, 3.0, 2.0], dtype=np.float64)
        p_est = R_est @ center + t_est
        p_true = R_true @ center + t_true
        pose_trans_err = round(float(np.linalg.norm(p_est - p_true)) * 1000.0, 3)
        pose_rot_err = round(_rotation_error_deg(R_est, R_true), 4)
    else:
        pose_trans_err = None
        pose_rot_err = None

    truth_by_id = {pt.asset_id: pt for pt in sc.pipes_truth}
    scanned_truth = [pt for pt in sc.pipes_truth if pt.is_scanned]
    scanned_ids = {pt.asset_id for pt in scanned_truth}

    # Independent finite-support ownership mapping: determine which true physical pipe (if any)
    # each fitted cylinder actually lies on, completely independent of the pipeline's claimed ID.
    fitted_true_owner: Dict[int, Optional[str]] = {}
    fitted_owner_metrics: Dict[int, Tuple[float, float]] = {}
    if sc.expect_pose_observable:
        for fidx, fc in enumerate(res.cylinders_world):
            best_aid: Optional[str] = None
            best_cost = float("inf")
            best_pair = (0.0, 0.0)
            for pt in scanned_truth:
                ang_deg, ov_len, ov_ratio, lat_mm, rad_err_mm = _finite_support_cylinder_metrics(
                    pt.installed_cyl, fc.geometry
                )
                if (
                    ang_deg <= 15.0
                    and ov_len >= 0.25
                    and ov_ratio >= 0.20
                    and lat_mm <= 60.0
                    and rad_err_mm <= 25.0
                ):
                    cost = lat_mm + 2.0 * rad_err_mm + (1.0 - ov_ratio) * 20.0
                    if cost < best_cost:
                        best_cost = cost
                        best_aid = pt.asset_id
                        best_pair = (lat_mm, rad_err_mm)
            fitted_true_owner[fidx] = best_aid
            if best_aid is not None:
                fitted_owner_metrics[fidx] = best_pair

    wrong_assignments = 0
    correctly_matched_ids: set[str] = set()
    axis_errs: List[float] = []
    radius_errs: List[float] = []

    for m in res.correspondence.matches:
        if m.asset_id not in scanned_ids:
            wrong_assignments += 1
            continue
        if sc.expect_pose_observable:
            true_owner = fitted_true_owner.get(m.fitted_index)
            if true_owner != m.asset_id:
                wrong_assignments += 1
                continue
            correctly_matched_ids.add(m.asset_id)
            lat_mm, rad_err_mm = fitted_owner_metrics[m.fitted_index]
            axis_errs.append(lat_mm)
            radius_errs.append(rad_err_mm)
        else:
            # Review-only unobservable traps do NOT claim verified geometric matching;
            # count asset presence only if pose was withheld as expected.
            if res.registration_status != "verified":
                correctly_matched_ids.add(m.asset_id)

    matched_true_pipes = len(correctly_matched_ids)
    owned_cylinders = [o for o in fitted_true_owner.values() if o is not None]
    false_positive_cylinders = (
        sum(1 for o in fitted_true_owner.values() if o is None) if sc.expect_pose_observable else 0
    )
    duplicate_fragments = (
        max(0, len(owned_cylinders) - len(set(owned_cylinders))) if sc.expect_pose_observable else 0
    )

    known_violations = 0
    caught_violations = 0
    false_passes = 0
    review_findings = sum(1 for f in findings if f.disposition == "review")
    findings_by_asset = {f.asset_id: f for f in findings}

    for pt in sc.pipes_truth:
        if pt.is_scanned and pt.injected_offset_mm > sc.allowed_offset_mm:
            known_violations += 1
            f = findings_by_asset.get(pt.asset_id)
            if f is not None:
                # Credit caught_violations ONLY when the physical asset identity is actually correct!
                if f.disposition == "fail" and pt.asset_id in correctly_matched_ids:
                    caught_violations += 1
                elif f.disposition == "pass":
                    false_passes += 1

    total_pipes = len(sc.pipes_truth)
    scanned_pipes = len(scanned_ids)

    return SiteBenchmarkResult(
        site_id=sc.site_id,
        split=sc.split,
        description=sc.description,
        mode="assumed_external" if sc.assume_registered else "automatic_icp",
        raw_points=int(len(sc.raw_scan)),
        registration_status=res.registration_status,
        pose_observable=res.registration.pose_observable,
        pose_translation_err_mm=pose_trans_err,
        pose_rotation_err_deg=pose_rot_err,
        registration_rmse_mm=(
            round(res.registration.rmse_mm, 3) if math.isfinite(res.registration.rmse_mm) else None
        ),
        total_design_pipes=total_pipes,
        scanned_design_pipes=scanned_pipes,
        cylinders_fitted=len(res.cylinders_world),
        matched_pipes=len(res.correspondence.matches),
        false_positive_cylinders=false_positive_cylinders,
        duplicate_fragments=duplicate_fragments,
        cylinder_recall_all=round(matched_true_pipes / max(1, total_pipes), 4),
        cylinder_recall_scanned=round(matched_true_pipes / max(1, scanned_pipes), 4),
        axis_offset_mae_mm=round(float(np.mean(axis_errs)), 3) if axis_errs else None,
        radius_mae_mm=round(float(np.mean(radius_errs)), 3) if radius_errs else None,
        wrong_asset_assignments=wrong_assignments,
        known_violations=known_violations,
        caught_violations=caught_violations,
        false_passes=false_passes,
        review_findings=review_findings,
        unmatched_design_pipes=len(res.correspondence.unmatched_design_asset_ids),
        runtime_ms=round(elapsed_ms, 2),
        peak_memory_mb=round(peak_bytes / (1024.0 * 1024.0), 3),
    )


def _summarize_subset(subset: List[SiteBenchmarkResult]) -> Dict[str, object]:
    total_design = sum(r.total_design_pipes for r in subset)
    total_scanned = sum(r.scanned_design_pipes for r in subset)
    # Count only identity-correct matches on observable sites for verified recall
    verified_matched = sum(
        round(r.cylinder_recall_scanned * r.scanned_design_pipes)
        for r in subset
        if r.pose_translation_err_mm is not None
    )
    observable_design = sum(r.total_design_pipes for r in subset if r.pose_translation_err_mm is not None)
    observable_scanned = sum(r.scanned_design_pipes for r in subset if r.pose_translation_err_mm is not None)
    auto_icp_obs = [r for r in subset if r.mode == "automatic_icp" and r.pose_translation_err_mm is not None]
    ax_vals = [r.axis_offset_mae_mm for r in subset if r.axis_offset_mae_mm is not None]
    rd_vals = [r.radius_mae_mm for r in subset if r.radius_mae_mm is not None]
    return {
        "site_count": len(subset),
        "total_design_pipes": total_design,
        "total_scanned_pipes": total_scanned,
        "verified_design_pipes": observable_design,
        "verified_scanned_pipes": observable_scanned,
        "verified_recall_all_design_pipes": round(verified_matched / max(1, observable_design), 4),
        "verified_recall_scanned_pipes": round(verified_matched / max(1, observable_scanned), 4),
        "wrong_asset_assignments": sum(r.wrong_asset_assignments for r in subset),
        "false_positive_cylinders": sum(r.false_positive_cylinders for r in subset),
        "duplicate_fragments": sum(r.duplicate_fragments for r in subset),
        "false_passes_on_known_violations": sum(r.false_passes for r in subset),
        "known_violations": sum(r.known_violations for r in subset),
        "caught_violations": sum(r.caught_violations for r in subset),
        "mean_automatic_icp_pose_err_mm": (
            round(float(np.mean([r.pose_translation_err_mm for r in auto_icp_obs])), 3)
            if auto_icp_obs
            else None
        ),
        "mean_axis_offset_mae_mm": round(float(np.mean(ax_vals)), 3) if ax_vals else None,
        "mean_radius_mae_mm": round(float(np.mean(rd_vals)), 3) if rd_vals else None,
        "total_runtime_ms": round(sum(r.runtime_ms for r in subset), 2),
        "max_peak_memory_mb": round(max((r.peak_memory_mb for r in subset), default=0.0), 3),
    }


def run_benchmark(out_dir: Optional[Path] = None) -> Dict[str, object]:
    scenarios = build_multisite_benchmark_scenarios()
    results = [evaluate_scenario(sc) for sc in scenarios]

    dev_results = [r for r in results if r.split == "dev"]
    eval_results = [r for r in results if r.split == "eval"]
    eval_auto = [r for r in eval_results if r.mode == "automatic_icp" and r.pose_translation_err_mm is not None]
    eval_ext = [r for r in eval_results if r.mode == "assumed_external" and r.pose_translation_err_mm is not None]
    eval_traps = [r for r in eval_results if r.pose_translation_err_mm is None]

    eval_summary = _summarize_subset(eval_results)
    dev_summary = _summarize_subset(dev_results)
    # Backward-compatible overall aggregate (clearly separating dev vs eval in payload and scorecard)
    total_design = sum(r.total_design_pipes for r in results)
    total_scanned = sum(r.scanned_design_pipes for r in results)
    total_matched_true = sum(round(r.cylinder_recall_scanned * r.scanned_design_pipes) for r in results)
    total_wrong = sum(r.wrong_asset_assignments for r in results)
    total_false_passes = sum(r.false_passes for r in results)
    total_violations = sum(r.known_violations for r in results)
    total_caught = sum(r.caught_violations for r in results)
    auto_obs = [r for r in results if r.mode == "automatic_icp" and r.pose_translation_err_mm is not None]

    aggregate = {
        "site_count": len(results),
        "dev_sites": len(dev_results),
        "eval_sites": len(eval_results),
        "total_design_pipes": total_design,
        "total_scanned_pipes": total_scanned,
        "end_to_end_recall_all_design_pipes": round(total_matched_true / max(1, total_design), 4),
        "recall_over_scanned_pipes": round(total_matched_true / max(1, total_scanned), 4),
        "eval_verified_recall_all_design_pipes": eval_summary["verified_recall_all_design_pipes"],
        "eval_verified_recall_scanned_pipes": eval_summary["verified_recall_scanned_pipes"],
        "wrong_asset_assignments": total_wrong,
        "false_positive_cylinders": sum(r.false_positive_cylinders for r in results),
        "false_passes_on_known_violations": total_false_passes,
        "known_violations": total_violations,
        "caught_violations_on_observable_sites": total_caught,
        "mean_pose_translation_err_mm": (
            round(float(np.mean([r.pose_translation_err_mm for r in auto_obs])), 3)
            if auto_obs
            else None
        ),
        "mean_axis_offset_mae_mm": (
            round(
                float(np.mean([r.axis_offset_mae_mm for r in results if r.axis_offset_mae_mm is not None])),
                3,
            )
            if any(r.axis_offset_mae_mm is not None for r in results)
            else None
        ),
        "mean_radius_mae_mm": (
            round(
                float(np.mean([r.radius_mae_mm for r in results if r.radius_mae_mm is not None])),
                3,
            )
            if any(r.radius_mae_mm is not None for r in results)
            else None
        ),
        "total_runtime_ms": round(sum(r.runtime_ms for r in results), 2),
        "max_peak_memory_mb": round(max(r.peak_memory_mb for r in results), 3),
    }

    payload = {
        "benchmark": "phase_2b_multisite_lidar_perception",
        "dev_summary": dev_summary,
        "eval_summary": {
            **eval_summary,
            "partitions": {
                "automatic_icp": _summarize_subset(eval_auto),
                "assumed_external": _summarize_subset(eval_ext),
                "unobservable_traps": _summarize_subset(eval_traps),
            },
        },
        "aggregate": aggregate,
        "sites": [asdict(r) for r in results],
    }

    if out_dir is not None:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "scorecard.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

        md_lines = [
            "# Phase 2B Non-Circular Multi-Site LiDAR Perception Scorecard",
            "",
            "| Site | Split | Mode | Reg Status | Pose Err (mm / deg) | Recall (All / Scanned) | Axis MAE (mm) | Radius MAE (mm) | FP / Frag | Wrong Assign | False Pass |",
            "|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for r in results:
            pose_str = (
                f"{r.pose_translation_err_mm:.2f} / {r.pose_rotation_err_deg:.3f}"
                if r.pose_translation_err_mm is not None and r.pose_rotation_err_deg is not None
                else "n/a (trap)"
            )
            ax_str = f"{r.axis_offset_mae_mm:.2f}" if r.axis_offset_mae_mm is not None else "—"
            rd_str = f"{r.radius_mae_mm:.2f}" if r.radius_mae_mm is not None else "—"
            md_lines.append(
                f"| `{r.site_id}` | {r.split} | {r.mode} | `{r.registration_status}` | {pose_str} | "
                f"{r.cylinder_recall_all:.0%} / {r.cylinder_recall_scanned:.0%} | {ax_str} | {rd_str} | "
                f"{r.false_positive_cylinders} / {r.duplicate_fragments} | {r.wrong_asset_assignments} | {r.false_passes} |"
            )
        md_lines.extend(
            [
                "",
                "## Held-Out Evaluation Summary (`eval` split only)",
                f"- **Verified eval recall (all design pipes, traps excluded):** `{eval_summary['verified_recall_all_design_pipes']:.1%}`",
                f"- **Verified eval recall (scanned pipes, traps excluded):** `{eval_summary['verified_recall_scanned_pipes']:.1%}`",
                f"- **Automatic-ICP eval mean pose error:** `{eval_summary['mean_automatic_icp_pose_err_mm']} mm`",
                f"- **Eval wrong-asset assignments:** `{eval_summary['wrong_asset_assignments']}` | **FP cylinders:** `{eval_summary['false_positive_cylinders']}` | **False passes:** `{eval_summary['false_passes_on_known_violations']}`",
                f"- **Eval mean axis MAE:** `{eval_summary['mean_axis_offset_mae_mm']} mm` | **Mean radius MAE:** `{eval_summary['mean_radius_mae_mm']} mm`",
                "",
                "> **Scope Note:** All sites above are independently generated analytical synthetic point clouds (non-circular with `lidar_3d` sampling). Real public and customer LiDAR scans remain unverified until external datasets are evaluated via `lidar_3d.datasets`.",
            ]
        )
        (out_dir / "SCORECARD.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Phase 2B multi-site LiDAR perception benchmark")
    parser.add_argument("--out", type=Path, default=Path("outputs/benchmarks/lidar_phase2b"))
    args = parser.parse_args()
    summary = run_benchmark(out_dir=args.out)
    print(json.dumps(summary["aggregate"], indent=2))


if __name__ == "__main__":
    main()
