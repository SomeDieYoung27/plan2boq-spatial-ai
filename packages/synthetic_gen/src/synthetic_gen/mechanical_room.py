"""Deterministic Data Center Mechanical Room synthetic generator (chilled-water piping wedge).

Produces strictly separated outputs:
1. AuditInputBundle       — Shared contract (from core_bim.contracts); ZERO expected answers inside.
2. ExpectedDefectManifest — Independent Mode B + Mode C ground-truth test oracle (never calls audit_engine).
3. Synthetic 3D point cloud (.ply / ndarray) + standalone replayable plan/schedule dicts.
"""
from __future__ import annotations

import hashlib
import math
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
from pydantic import BaseModel, ConfigDict

from core_bim.contracts import (
    AuditInputBundle,
    ExpectedDefect,
    ExpectedDefectManifest,
    RateEntry,
    SplitName,
    SubmittedBoq,
    SubmittedBoqLine,
)
from core_bim.evidence import Evidence, EvidenceStore, SheetRegion
from core_bim.graph import (
    AssetIdentityGraph,
    DesignAsset,
    DesignGraph,
    LevelDef,
    LogicalConnection,
    Observation,
    ObservationGraph,
    PropertyClaim,
)
from geometry.frames import CoordinateFrame, FrameRegistry, SE3
from geometry.primitives import BoxSolid3D, CylinderSegment3D, Point3D

__all__ = [
    "AuditInputBundle",
    "ExpectedDefect",
    "ExpectedDefectManifest",
    "MechanicalRoomConfig",
    "RateEntry",
    "SplitName",
    "SubmittedBoq",
    "SubmittedBoqLine",
    "assign_layout_family_split",
    "build_replayable_sheet_artifacts",
    "generate_mechanical_room",
    "write_ascii_ply",
]


def assign_layout_family_split(layout_family: str) -> SplitName:
    """Deterministic split strictly by layout_family hash (zero template leakage across splits)."""
    h = int(hashlib.sha256(layout_family.encode("utf-8")).hexdigest()[:8], 16) % 100
    if h < 70:
        return "train"
    if h < 85:
        return "val"
    return "test"


class MechanicalRoomConfig(BaseModel):
    """Independently configurable clean design, altered installation, noise, and visibility knobs."""

    model_config = ConfigDict(extra="forbid")

    project_id: str = "DC-MECH-CHW-001"
    layout_family: str = "dc_mech_chw_room_v1"
    seed: int = 42
    design_revision: str = "REV-B"

    # Clean design geometry
    include_second_pipe: bool = True
    pipe_length_m: float = 10.0
    pipe_diameter_mm: float = 200.0
    allowed_lateral_offset_mm: float = 15.0

    # Mode B (Drawings / Schedule / Revision / BOQ) knobs
    duplicate_pipe1_across_two_sheets: bool = False
    submitted_pipe_boq_m: Optional[float] = None
    schedule_pipe1_diameter_mm: Optional[float] = None
    include_superseded_rev_a: bool = False
    superseded_pipe1_length_m: float = 12.0

    # Mode C (As-built installation & sensor observation) knobs
    include_observations: bool = True
    pipe1_lateral_offset_mm: float = 0.0
    pipe1_uncertainty_mm: float = 2.0
    pipe2_lateral_offset_mm: float = 0.0
    pipe2_uncertainty_mm: float = 2.0
    pipe2_occlusion_ratio: float = 0.0
    pipe2_registration_residual_mm: float = 2.0
    pipe2_missing_frame: bool = False

    # Point cloud noise (metres -> mm)
    sensor_noise_mm: float = 2.0
    points_per_pipe: int = 400
    include_rate_card: bool = False


def _sample_cylinder_points(
    cyl: CylinderSegment3D,
    n_points: int,
    noise_mm: float,
    rng: np.random.Generator,
) -> np.ndarray:
    """Sample noisy 3D surface points on a cylinder segment (metres)."""
    a = np.array([cyl.start.x, cyl.start.y, cyl.start.z], dtype=np.float64)
    u = np.array([cyl.axis_unit().x, cyl.axis_unit().y, cyl.axis_unit().z], dtype=np.float64)
    ref = np.array([0.0, 0.0, 1.0]) if abs(u[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    v1 = np.cross(ref, u)
    v1 = v1 / np.linalg.norm(v1)
    v2 = np.cross(u, v1)

    t = rng.uniform(0.0, cyl.length_m, size=n_points)
    theta = rng.uniform(0.0, 2.0 * math.pi, size=n_points)
    r = cyl.radius_m + rng.normal(0.0, noise_mm / 1000.0, size=n_points)
    pts = (
        a[None, :]
        + np.outer(t, u)
        + np.outer(r * np.cos(theta), v1)
        + np.outer(r * np.sin(theta), v2)
    )
    return pts


def write_ascii_ply(points_xyz: np.ndarray, out_path: Path) -> Path:
    """Write a standard ASCII .ply point cloud with zero external dependencies."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pts = np.asarray(points_xyz, dtype=np.float64)
    lines = [
        "ply",
        "format ascii 1.0",
        f"element vertex {len(pts)}",
        "property float x",
        "property float y",
        "property float z",
        "end_header",
    ]
    for p in pts:
        lines.append(f"{p[0]:.6f} {p[1]:.6f} {p[2]:.6f}")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path


def _independent_offset_disposition(
    offset_mm: float, uncertainty_mm: float, allowed_mm: float
) -> str:
    """Independent ground-truth metrology check (does NOT call audit_engine)."""
    lo = max(0.0, abs(offset_mm) - uncertainty_mm)
    hi = abs(offset_mm) + uncertainty_mm
    if hi <= allowed_mm + 1e-9:
        return "pass"
    if lo > allowed_mm + 1e-9:
        return "fail"
    return "review"


def build_replayable_sheet_artifacts(cfg: MechanicalRoomConfig) -> Tuple[dict, dict]:
    """Return standalone replayable plan sheet & schedule table JSON payloads for a config."""
    plan_items = [
        {
            "sheet_id": "M-101",
            "revision": cfg.design_revision,
            "tag": "CHW-S-01",
            "asset_type": "pipe_run",
            "length_m": cfg.pipe_length_m,
            "diameter_mm": cfg.pipe_diameter_mm,
        },
        {
            "sheet_id": "M-101",
            "revision": cfg.design_revision,
            "tag": "SLB-01",
            "asset_type": "slab",
            "size_m": [12.0, 8.0, 0.30],
        },
    ]
    if cfg.include_second_pipe:
        plan_items.append(
            {
                "sheet_id": "M-101",
                "revision": cfg.design_revision,
                "tag": "CHW-R-02",
                "asset_type": "pipe_run",
                "length_m": cfg.pipe_length_m,
                "diameter_mm": cfg.pipe_diameter_mm,
            }
        )
    if cfg.duplicate_pipe1_across_two_sheets:
        plan_items.append(
            {
                "sheet_id": "M-104",
                "revision": cfg.design_revision,
                "tag": "CHW-S-01",
                "asset_type": "pipe_run",
                "length_m": cfg.pipe_length_m,
                "diameter_mm": cfg.pipe_diameter_mm,
            }
        )
    schedule_rows = [
        {
            "sheet_id": "M-501",
            "revision": cfg.design_revision,
            "tag": "CHW-S-01",
            "diameter_mm": (
                cfg.schedule_pipe1_diameter_mm
                if cfg.schedule_pipe1_diameter_mm is not None
                else cfg.pipe_diameter_mm
            ),
            "service": "chilled_water_supply",
        },
        {
            "sheet_id": "M-501",
            "revision": cfg.design_revision,
            "tag": "CHW-V-01",
            "diameter_mm": cfg.pipe_diameter_mm,
            "service": "isolation_valve",
        },
        {
            "sheet_id": "M-501",
            "revision": cfg.design_revision,
            "tag": "PMP-01",
            "service": "chilled_water_primary_pump",
        },
    ]
    return (
        {"project_id": cfg.project_id, "sheets": plan_items},
        {"project_id": cfg.project_id, "schedule_rows": schedule_rows},
    )


def generate_mechanical_room(
    cfg: Optional[MechanicalRoomConfig] = None,
) -> Tuple[AuditInputBundle, ExpectedDefectManifest, np.ndarray]:
    """Generate a reproducible Data Center Mechanical Room with chilled-water piping.

    Returns:
        (audit_bundle, independent_expected_manifest, synthetic_point_cloud_xyz)
    """
    cfg = cfg or MechanicalRoomConfig()
    rng = np.random.default_rng(cfg.seed)
    ts_design = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    ts_scan = datetime(2026, 12, 10, 14, 30, tzinfo=timezone.utc)

    frames = FrameRegistry(
        frames=[
            CoordinateFrame(frame_id="world", parent_frame_id=None, description="Project datum (m)"),
            CoordinateFrame(
                frame_id="scan_epoch_1",
                parent_frame_id="world",
                transform_to_parent=SE3.identity(),
                description="Registered terrestrial LiDAR frame",
            ),
        ]
    )

    ev_items: List[Evidence] = [
        Evidence(
            evidence_id="ev-plan-m101-revb",
            source_type="pdf",
            source_id="M-101",
            source_revision=cfg.design_revision,
            extraction_method="vector_cad",
            confidence=0.98,
            uncertainty_mm=1.0,
            coordinate_frame="world",
            timestamp=ts_design,
            sheet_ref=SheetRegion(sheet_id="M-101", page=1, bbox=(100.0, 100.0, 900.0, 600.0)),
            status="active",
            supersedes_evidence_id="ev-plan-m101-reva" if cfg.include_superseded_rev_a else None,
        ),
        Evidence(
            evidence_id="ev-sched-m501-revb",
            source_type="schedule",
            source_id="M-501",
            source_revision=cfg.design_revision,
            extraction_method="schedule_parser",
            confidence=0.99,
            uncertainty_mm=0.0,
            coordinate_frame="world",
            timestamp=ts_design,
            sheet_ref=SheetRegion(sheet_id="M-501", page=1, bbox=(50.0, 50.0, 700.0, 400.0)),
            status="active",
        ),
    ]
    if cfg.include_superseded_rev_a:
        ev_items.insert(
            0,
            Evidence(
                evidence_id="ev-plan-m101-reva",
                source_type="pdf",
                source_id="M-101",
                source_revision="REV-A",
                extraction_method="vector_cad",
                confidence=0.95,
                uncertainty_mm=1.0,
                coordinate_frame="world",
                timestamp=datetime(2026, 11, 15, 9, 0, tzinfo=timezone.utc),
                sheet_ref=SheetRegion(sheet_id="M-101", page=1, bbox=(100.0, 100.0, 900.0, 600.0)),
                status="superseded",
            ),
        )
    if cfg.duplicate_pipe1_across_two_sheets:
        ev_items.append(
            Evidence(
                evidence_id="ev-plan-m104-revb",
                source_type="pdf",
                source_id="M-104",
                source_revision=cfg.design_revision,
                extraction_method="vector_cad",
                confidence=0.97,
                uncertainty_mm=1.0,
                coordinate_frame="world",
                timestamp=ts_design,
                sheet_ref=SheetRegion(sheet_id="M-104", page=1, bbox=(120.0, 120.0, 880.0, 580.0)),
                status="active",
            )
        )
    if cfg.include_observations:
        ev_items.append(
            Evidence(
                evidence_id="ev-lidar-epoch1",
                source_type="lidar",
                source_id="SCAN-MECH-01",
                source_revision="T1",
                extraction_method="lidar_ransac",
                confidence=0.96,
                uncertainty_mm=cfg.sensor_noise_mm,
                coordinate_frame="scan_epoch_1",
                timestamp=ts_scan,
                status="active",
            )
        )

    store = EvidenceStore(items=ev_items)
    levels = [LevelDef(level_id="L0", name="Mechanical Room Level 0", elevation_m=0.0, floor_to_floor_m=4.5)]

    r_m = cfg.pipe_diameter_mm / 2000.0
    room_asset = DesignAsset(
        asset_id="asset-room-mech-01",
        asset_type="room",
        tag="MECH-01",
        level_id="L0",
        coordinate_frame="world",
        geometry=BoxSolid3D(center=Point3D(x=6.0, y=4.0, z=2.25), size_x=12.0, size_y=8.0, size_z=4.5),
    )
    slab_asset = DesignAsset(
        asset_id="asset-slab-01",
        asset_type="slab",
        tag="SLB-01",
        level_id="L0",
        coordinate_frame="world",
        geometry=BoxSolid3D(center=Point3D(x=6.0, y=4.0, z=-0.15), size_x=12.0, size_y=8.0, size_z=0.30),
        contained_in_asset_id="asset-room-mech-01",
        claims=[
            PropertyClaim(
                claim_id="clm-slab-thk",
                property_name="thickness_m",
                value=0.30,
                unit="m",
                origin="measured",
                evidence_id="ev-plan-m101-revb",
            )
        ],
    )

    pipe1_geom = CylinderSegment3D(
        start=Point3D(x=1.0, y=2.40, z=2.80),
        end=Point3D(x=1.0 + cfg.pipe_length_m, y=2.40, z=2.80),
        radius_m=r_m,
    )
    pipe1_claims: List[PropertyClaim] = [
        PropertyClaim(
            claim_id="clm-p1-len-m101",
            property_name="length_m",
            value=cfg.pipe_length_m,
            unit="m",
            origin="measured",
            evidence_id="ev-plan-m101-revb",
        ),
        PropertyClaim(
            claim_id="clm-p1-dia-m101",
            property_name="diameter_mm",
            value=cfg.pipe_diameter_mm,
            unit="mm",
            origin="measured",
            evidence_id="ev-plan-m101-revb",
        ),
        PropertyClaim(
            claim_id="clm-p1-dia-sched",
            property_name="diameter_mm",
            value=(
                cfg.schedule_pipe1_diameter_mm
                if cfg.schedule_pipe1_diameter_mm is not None
                else cfg.pipe_diameter_mm
            ),
            unit="mm",
            origin="schedule",
            evidence_id="ev-sched-m501-revb",
        ),
    ]
    if cfg.include_superseded_rev_a:
        pipe1_claims.append(
            PropertyClaim(
                claim_id="clm-p1-len-reva",
                property_name="length_m",
                value=cfg.superseded_pipe1_length_m,
                unit="m",
                origin="measured",
                evidence_id="ev-plan-m101-reva",
            )
        )
    if cfg.duplicate_pipe1_across_two_sheets:
        pipe1_claims.append(
            PropertyClaim(
                claim_id="clm-p1-len-m104",
                property_name="length_m",
                value=cfg.pipe_length_m,
                unit="m",
                origin="measured",
                evidence_id="ev-plan-m104-revb",
            )
        )

    pipe1_asset = DesignAsset(
        asset_id="asset-pipe-chw-s-01",
        asset_type="pipe_run",
        tag="CHW-S-01",
        level_id="L0",
        coordinate_frame="world",
        geometry=pipe1_geom,
        contained_in_asset_id="asset-room-mech-01",
        claims=pipe1_claims,
        metadata={"service": "chilled_water_supply"},
    )

    valve_asset = DesignAsset(
        asset_id="asset-valve-chw-v-01",
        asset_type="valve",
        tag="CHW-V-01",
        level_id="L0",
        coordinate_frame="world",
        geometry=BoxSolid3D(center=Point3D(x=3.0, y=2.40, z=2.80), size_x=0.35, size_y=0.35, size_z=0.45),
        contained_in_asset_id="asset-room-mech-01",
        claims=[
            PropertyClaim(
                claim_id="clm-v1-dia",
                property_name="diameter_mm",
                value=cfg.pipe_diameter_mm,
                unit="mm",
                origin="schedule",
                evidence_id="ev-sched-m501-revb",
            )
        ],
    )
    pump_asset = DesignAsset(
        asset_id="asset-pump-pmp-01",
        asset_type="pump",
        tag="PMP-01",
        level_id="L0",
        coordinate_frame="world",
        geometry=BoxSolid3D(center=Point3D(x=1.0, y=2.40, z=0.60), size_x=1.20, size_y=0.90, size_z=1.20),
        contained_in_asset_id="asset-room-mech-01",
        claims=[
            PropertyClaim(
                claim_id="clm-pmp1-tag",
                property_name="service",
                value="chilled_water_primary_pump",
                unit="text",
                origin="schedule",
                evidence_id="ev-sched-m501-revb",
            )
        ],
    )

    assets: List[DesignAsset] = [room_asset, slab_asset, pipe1_asset, valve_asset, pump_asset]
    pipe2_geom: Optional[CylinderSegment3D] = None
    if cfg.include_second_pipe:
        pipe2_geom = CylinderSegment3D(
            start=Point3D(x=1.0, y=3.20, z=2.80),
            end=Point3D(x=1.0 + cfg.pipe_length_m, y=3.20, z=2.80),
            radius_m=r_m,
        )
        assets.append(
            DesignAsset(
                asset_id="asset-pipe-chw-r-02",
                asset_type="pipe_run",
                tag="CHW-R-02",
                level_id="L0",
                coordinate_frame="world",
                geometry=pipe2_geom,
                contained_in_asset_id="asset-room-mech-01",
                claims=[
                    PropertyClaim(
                        claim_id="clm-p2-len-m101",
                        property_name="length_m",
                        value=cfg.pipe_length_m,
                        unit="m",
                        origin="measured",
                        evidence_id="ev-plan-m101-revb",
                    ),
                    PropertyClaim(
                        claim_id="clm-p2-dia-m101",
                        property_name="diameter_mm",
                        value=cfg.pipe_diameter_mm,
                        unit="mm",
                        origin="measured",
                        evidence_id="ev-plan-m101-revb",
                    ),
                ],
                metadata={"service": "chilled_water_return"},
            )
        )

    logical_conns = [
        LogicalConnection(
            connection_id="conn-pmp1-to-p1",
            from_asset_id="asset-pump-pmp-01",
            from_port="discharge",
            to_asset_id="asset-pipe-chw-s-01",
            to_port="inlet",
            medium="chilled_water",
            evidence_ids=["ev-plan-m101-revb"],
        ),
        LogicalConnection(
            connection_id="conn-p1-to-v1",
            from_asset_id="asset-pipe-chw-s-01",
            from_port="mid_flange",
            to_asset_id="asset-valve-chw-v-01",
            to_port="inlet",
            medium="chilled_water",
            evidence_ids=["ev-plan-m101-revb"],
        ),
    ]

    design = DesignGraph(
        project_id=cfg.project_id,
        design_revision=cfg.design_revision,
        is_approved_baseline=True,
        levels=levels,
        assets=assets,
        logical_connections=logical_conns,
    )

    obs_graphs: List[ObservationGraph] = []
    cloud_chunks: List[np.ndarray] = []

    if cfg.include_observations:
        obs_list: List[Observation] = []
        dy1_m = cfg.pipe1_lateral_offset_mm / 1000.0
        obs_p1_geom = CylinderSegment3D(
            start=Point3D(x=pipe1_geom.start.x, y=pipe1_geom.start.y + dy1_m, z=pipe1_geom.start.z),
            end=Point3D(x=pipe1_geom.end.x, y=pipe1_geom.end.y + dy1_m, z=pipe1_geom.end.z),
            radius_m=pipe1_geom.radius_m,
        )
        obs_list.append(
            Observation(
                observation_id="obs-pipe-chw-s-01",
                timestamp=ts_scan,
                sensor_tier="survey_controlled",
                matched_asset_id="asset-pipe-chw-s-01",
                coordinate_frame="scan_epoch_1",
                geometry=obs_p1_geom,
                registration_residual_mm=2.0,
                occlusion_ratio=0.05,
                uncertainty_mm=cfg.pipe1_uncertainty_mm,
                evidence_ids=["ev-lidar-epoch1"],
            )
        )
        cloud_chunks.append(_sample_cylinder_points(obs_p1_geom, cfg.points_per_pipe, cfg.sensor_noise_mm, rng))

        if pipe2_geom is not None:
            dy2_m = cfg.pipe2_lateral_offset_mm / 1000.0
            obs_p2_geom = CylinderSegment3D(
                start=Point3D(x=pipe2_geom.start.x, y=pipe2_geom.start.y + dy2_m, z=pipe2_geom.start.z),
                end=Point3D(x=pipe2_geom.end.x, y=pipe2_geom.end.y + dy2_m, z=pipe2_geom.end.z),
                radius_m=pipe2_geom.radius_m,
            )
            obs_list.append(
                Observation(
                    observation_id="obs-pipe-chw-r-02",
                    timestamp=ts_scan,
                    sensor_tier="survey_controlled",
                    matched_asset_id="asset-pipe-chw-r-02",
                    coordinate_frame=None if cfg.pipe2_missing_frame else "scan_epoch_1",
                    geometry=None if cfg.pipe2_occlusion_ratio > 0.5 else obs_p2_geom,
                    registration_residual_mm=cfg.pipe2_registration_residual_mm,
                    occlusion_ratio=cfg.pipe2_occlusion_ratio,
                    uncertainty_mm=cfg.pipe2_uncertainty_mm,
                    evidence_ids=["ev-lidar-epoch1"],
                )
            )
            if cfg.pipe2_occlusion_ratio <= 0.5:
                cloud_chunks.append(
                    _sample_cylinder_points(obs_p2_geom, cfg.points_per_pipe, cfg.sensor_noise_mm, rng)
                )

        obs_graphs.append(
            ObservationGraph(
                project_id=cfg.project_id,
                capture_id="capture-t1",
                timestamp=ts_scan,
                observations=obs_list,
            )
        )

    slab_x = rng.uniform(0.0, 12.0, size=300)
    slab_y = rng.uniform(0.0, 8.0, size=300)
    slab_z = rng.normal(0.0, cfg.sensor_noise_mm / 1000.0, size=300)
    cloud_chunks.append(np.column_stack([slab_x, slab_y, slab_z]))
    point_cloud_xyz = np.vstack(cloud_chunks)

    true_pipe_total = cfg.pipe_length_m * (2 if cfg.include_second_pipe else 1)
    submitted_pipe_total = (
        cfg.submitted_pipe_boq_m
        if cfg.submitted_pipe_boq_m is not None
        else (true_pipe_total + cfg.pipe_length_m if cfg.duplicate_pipe1_across_two_sheets else true_pipe_total)
    )
    boq_sheets = ["M-101", "M-104"] if cfg.duplicate_pipe1_across_two_sheets else ["M-101"]
    submitted_boq = SubmittedBoq(
        submission_id=f"BOQ-{cfg.project_id}-01",
        contractor_name="Synthetic Mechanical EPC",
        lines=[
            SubmittedBoqLine(
                line_id="boq-line-chw-pipe",
                asset_type="pipe_run",
                description="Chilled Water Pipe DN200 Sch40 CS",
                submitted_quantity=Decimal(str(round(submitted_pipe_total, 4))),
                unit="m",
                source_sheet_ids=boq_sheets,
            ),
            SubmittedBoqLine(
                line_id="boq-line-chw-valve",
                asset_type="valve",
                description="Butterfly Isolation Valve DN200",
                submitted_quantity=Decimal("1"),
                unit="nos",
                source_sheet_ids=["M-501"],
            ),
        ],
    )

    rates: Dict[str, RateEntry] = {}
    if cfg.include_rate_card:
        rates["pipe_run"] = RateEntry(
            asset_type="pipe_run",
            unit="m",
            unit_rate=Decimal("185.00"),
            currency="USD",
            rate_source="DC-EPC-Benchmark-2026",
            effective_date=date(2026, 12, 1),
        )

    graph = AssetIdentityGraph(
        project_id=cfg.project_id,
        frames=frames,
        evidence_store=store,
        design_revisions=[design],
        active_design_revision=cfg.design_revision,
        observations=obs_graphs,
    )

    bundle = AuditInputBundle(
        project_id=cfg.project_id,
        layout_family=cfg.layout_family,
        split=assign_layout_family_split(cfg.layout_family),
        seed=cfg.seed,
        graph=graph,
        submitted_boq=submitted_boq,
        rates=rates,
    )

    # Independent Mode B + Mode C expected defect manifest (NEVER passed to audit_engine)
    expected: List[ExpectedDefect] = []
    if abs(submitted_pipe_total - true_pipe_total) > 0.01:
        ev_refs = ["ev-plan-m101-revb", "ev-plan-m104-revb"] if cfg.duplicate_pipe1_across_two_sheets else ["ev-plan-m101-revb"]
        expected.append(
            ExpectedDefect(
                rule_id="MODE_B_BOQ_QUANTITY_RECON",
                asset_id="boq-line-chw-pipe",
                expected_disposition="fail",
                reason="Submitted pipe quantity disagrees with deduplicated design quantity",
                evidence_ids=ev_refs,
            )
        )
    if (
        cfg.schedule_pipe1_diameter_mm is not None
        and abs(cfg.schedule_pipe1_diameter_mm - cfg.pipe_diameter_mm) > 1e-6
    ):
        expected.append(
            ExpectedDefect(
                rule_id="MODE_B_SCHEDULE_PLAN_DIAMETER",
                asset_id="asset-pipe-chw-s-01",
                expected_disposition="fail",
                reason="Schedule and active plan disagree on pipe diameter",
                evidence_ids=["ev-plan-m101-revb", "ev-sched-m501-revb"],
            )
        )

    if cfg.include_observations:
        disp1 = _independent_offset_disposition(
            cfg.pipe1_lateral_offset_mm, cfg.pipe1_uncertainty_mm, cfg.allowed_lateral_offset_mm
        )
        if disp1 != "pass":
            expected.append(
                ExpectedDefect(
                    rule_id="MODE_C_PIPE_LATERAL_OFFSET",
                    asset_id="asset-pipe-chw-s-01",
                    expected_disposition=disp1,  # type: ignore[arg-type]
                    reason=f"Pipe 1 lateral offset {cfg.pipe1_lateral_offset_mm} ± {cfg.pipe1_uncertainty_mm} mm vs {cfg.allowed_lateral_offset_mm} mm limit",
                    evidence_ids=["ev-lidar-epoch1"],
                )
            )
        if cfg.include_second_pipe:
            if (
                cfg.pipe2_missing_frame
                or cfg.pipe2_occlusion_ratio > 0.50
                or cfg.pipe2_registration_residual_mm > 10.0
            ):
                expected.append(
                    ExpectedDefect(
                        rule_id="MODE_C_OBSERVABILITY_GATE",
                        asset_id="asset-pipe-chw-r-02",
                        expected_disposition="review",
                        reason="Pipe 2 observation fails observability/registration/frame gate",
                        evidence_ids=["ev-lidar-epoch1"],
                    )
                )
            else:
                disp2 = _independent_offset_disposition(
                    cfg.pipe2_lateral_offset_mm, cfg.pipe2_uncertainty_mm, cfg.allowed_lateral_offset_mm
                )
                if disp2 != "pass":
                    expected.append(
                        ExpectedDefect(
                            rule_id="MODE_C_PIPE_LATERAL_OFFSET",
                            asset_id="asset-pipe-chw-r-02",
                            expected_disposition=disp2,  # type: ignore[arg-type]
                            reason=f"Pipe 2 lateral offset {cfg.pipe2_lateral_offset_mm} ± {cfg.pipe2_uncertainty_mm} mm vs {cfg.allowed_lateral_offset_mm} mm limit",
                            evidence_ids=["ev-lidar-epoch1"],
                        )
                    )

    manifest = ExpectedDefectManifest(
        project_id=cfg.project_id,
        seed=cfg.seed,
        expected_items=expected,
    )
    return bundle, manifest, point_cloud_xyz
