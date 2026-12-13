"""End-to-end raw LiDAR scan -> preprocessing -> SE(3) ICP registration -> RANSAC plane/cylinder
fitting -> DesignGraph correspondence -> ObservationGraph pipeline (zero preconstructed observations)."""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

import numpy as np

from core_bim.evidence import Evidence, EvidenceStore
from core_bim.graph import AssetIdentityGraph, Observation, ObservationGraph
from geometry.frames import CoordinateFrame, FrameRegistry, SE3
from geometry.primitives import CylinderSegment3D

from .correspondence import CorrespondenceResult, match_cylinders_to_design
from .fitting import FittedCylinder, FittedPlane, extract_cylinders_ransac, extract_planes_ransac
from .io import PointCloud, load_point_cloud
from .preprocess import (
    detect_storey_elevations,
    estimate_normals,
    statistical_outlier_removal,
    voxel_downsample,
)
from .registration import (
    RegistrationResult,
    register_icp,
    sample_design_surface_points,
    sample_design_surface_with_normals,
)


@dataclass(frozen=True)
class LidarPipelineResult:
    """Full structured output of raw point-cloud perception attached to an AssetIdentityGraph."""

    graph: AssetIdentityGraph
    capture_id: str
    scan_frame_id: str
    evidence_id: str
    raw_point_count: int
    cleaned_point_count: int
    storey_elevations_m: List[float]
    registration: RegistrationResult
    planes: List[FittedPlane]
    cylinders_world: List[FittedCylinder]
    correspondence: CorrespondenceResult
    cleaned_points_world: np.ndarray

    def summary_dict(self) -> Dict[str, Any]:
        return {
            "capture_id": self.capture_id,
            "scan_frame_id": self.scan_frame_id,
            "evidence_id": self.evidence_id,
            "raw_point_count": self.raw_point_count,
            "cleaned_point_count": self.cleaned_point_count,
            "storey_elevations_m": self.storey_elevations_m,
            "registration_rmse_mm": round(self.registration.rmse_mm, 3),
            "registration_p95_mm": round(self.registration.p95_residual_mm, 3),
            "registration_fitness": round(self.registration.fitness, 4),
            "registration_converged": self.registration.converged,
            "planes_extracted": len(self.planes),
            "cylinders_fitted": len(self.cylinders_world),
            "matched_pipes": len(self.correspondence.matches),
            "ambiguous_cylinders": len(self.correspondence.ambiguous),
            "unmatched_cylinders": len(self.correspondence.unmatched_fitted_indices),
            "unmatched_design_pipes": list(self.correspondence.unmatched_design_asset_ids),
        }


def run_lidar_scan_pipeline(
    graph: AssetIdentityGraph,
    scan: Union[Path, str, PointCloud, np.ndarray],
    source_id: str = "uploaded_scan.ply",
    source_revision: str = "SCAN-01",
    capture_id: str = "cap-lidar-01",
    scan_frame_id: str = "scan_lidar_01",
    evidence_id: str = "ev-lidar-scan-01",
    unit_scale_to_m: float = 1.0,
    voxel_size_m: Optional[float] = 0.015,
    sor_std_ratio: float = 2.0,
    assume_registered: bool = False,
    known_registration_residual_mm: Optional[float] = None,
    init_transform: Optional[SE3] = None,
    plane_distance_threshold_m: float = 0.015,
    plane_min_inliers: int = 120,
    cylinder_distance_threshold_m: float = 0.012,
    cylinder_min_inliers: int = 50,
    seed: int = 42,
) -> LidarPipelineResult:
    """Ingest a raw 3D LiDAR point cloud, register it to the DesignGraph, extract planes &
    cylinders via RANSAC + LM, match pipes, and return an updated `AssetIdentityGraph` with
    real `Evidence`, `CoordinateFrame`, and `ObservationGraph` (zero preconstructed observations)."""
    # 1. Load raw point cloud
    if isinstance(scan, PointCloud):
        cloud = scan
    elif isinstance(scan, (str, Path)):
        cloud = load_point_cloud(scan, unit_scale_to_m=unit_scale_to_m)
    else:
        pts_arr = np.asarray(scan, dtype=np.float64) * float(unit_scale_to_m)
        cloud = PointCloud(points=pts_arr, source_format="ndarray", unit_scale_to_m=unit_scale_to_m)

    raw_count = cloud.point_count
    if raw_count < 10:
        raise ValueError(f"Point cloud too sparse ({raw_count} points) for geometric fitting")

    # 2. Preprocessing: optional voxel downsample + Statistical Outlier Removal
    pts = cloud.points
    if voxel_size_m is not None and voxel_size_m > 0.0 and len(pts) > 500:
        pts = voxel_downsample(pts, voxel_size_m=voxel_size_m)
    if len(pts) >= 24:
        pts, _ = statistical_outlier_removal(pts, nb_neighbors=min(16, len(pts) - 1), std_ratio=sor_std_ratio)
    cleaned_count = len(pts)

    # 3. Peel off structural planes (floor, ceiling, walls) FIRST in scan frame (SE(3)-invariant!).
    # Registering planar structural points against fixed design structure prevents dense or
    # displaced MEP piping from biasing the room's rigid SE(3) alignment!
    normals_scan = estimate_normals(pts, k=min(16, max(3, len(pts) - 1)))
    eff_plane_min = min(plane_min_inliers, max(35, len(pts) // 60))
    planes_scan, non_plane_idx = extract_planes_ransac(
        pts,
        normals=normals_scan,
        distance_threshold_m=plane_distance_threshold_m,
        min_inliers=eff_plane_min,
        seed=seed,
    )
    plane_idx = (
        np.concatenate([p.inlier_indices for p in planes_scan])
        if planes_scan
        else np.zeros(0, dtype=np.int64)
    )

    # 4. Registration (scan_frame -> world)
    if assume_registered:
        tf_scan_to_world = init_transform or SE3.identity()
        R_sw, t_sw = tf_scan_to_world.as_numpy()
        pts_world = (pts @ R_sw.T) + t_sw[None, :]
        if known_registration_residual_mm is not None:
            reg_rmse = float(known_registration_residual_mm)
            reg_p95 = reg_rmse
            reg_fit = 1.0
        else:
            design_ref = sample_design_surface_points(graph, spacing_m=0.10, include_pipes=True)
            if len(design_ref) >= 10:
                probe = register_icp(
                    pts_world,
                    design_ref,
                    init_transform=SE3.identity(),
                    max_correspondence_dist_m=0.05,
                    max_iters=1,
                    trim_fraction=0.70,
                )
                reg_rmse = probe.rmse_mm if math.isfinite(probe.rmse_mm) else 2.0
                reg_p95 = probe.p95_residual_mm if math.isfinite(probe.p95_residual_mm) else reg_rmse
                reg_fit = max(probe.fitness, 0.5)
            else:
                reg_rmse, reg_p95, reg_fit = 2.0, 2.0, 1.0
        reg = RegistrationResult(
            transform=tf_scan_to_world,
            rmse_mm=reg_rmse,
            p95_residual_mm=reg_p95,
            fitness=reg_fit,
            inlier_count=cleaned_count,
            iterations=0,
            converged=True,
        )
    else:
        design_ref, design_nrm = sample_design_surface_with_normals(
            graph, spacing_m=0.10, include_pipes=False
        )
        if len(design_ref) < 3:
            raise ValueError("DesignGraph contains no sampleable geometry for ICP registration")
        if len(plane_idx) >= 50:
            reg_source = pts[plane_idx]
            # Use crisp fitted plane normals for each structural plane inlier (zero corner noise!)
            reg_source_nrm = np.vstack(
                [np.tile(pl.normal, (len(pl.inlier_indices), 1)) for pl in planes_scan]
            )
        else:
            reg_source = pts
            reg_source_nrm = normals_scan
        reg = register_icp(
            source_pts=reg_source,
            target_pts=design_ref,
            init_transform=init_transform,
            max_correspondence_dist_m=0.60,
            max_iters=80,
            trim_fraction=0.80,
            target_normals=design_nrm,
            source_normals=reg_source_nrm,
        )
        R_sw, t_sw = reg.transform.as_numpy()
        pts_world = (pts @ R_sw.T) + t_sw[None, :]

    # Transform extracted planes into world coordinates & detect storey elevations
    R_sw, t_sw = reg.transform.as_numpy()
    planes: List[FittedPlane] = []
    for pl in planes_scan:
        n_w = R_sw @ pl.normal
        n_w /= np.linalg.norm(n_w)
        if n_w[2] < 0.0:
            n_w = -n_w
        c_w = R_sw @ pl.centroid + t_sw
        d_w = -float(np.dot(n_w, c_w))
        planes.append(
            FittedPlane(
                normal=n_w,
                d=d_w,
                centroid=c_w,
                inlier_indices=pl.inlier_indices,
                rmse_mm=pl.rmse_mm,
                is_horizontal=abs(float(n_w[2])) >= 0.92,
            )
        )
    storey_elevs = detect_storey_elevations(pts_world)

    # 5. Extract 3D pipe cylinders on remaining non-planar points (hybrid PCA/normal RANSAC + LM)
    rem_pts = pts_world[non_plane_idx]
    cylinders_local, _ = extract_cylinders_ransac(
        rem_pts,
        normals=None,
        distance_threshold_m=cylinder_distance_threshold_m,
        min_inliers=cylinder_min_inliers,
        seed=seed,
    )
    # Remap inlier indices back into `pts_world`
    cylinders_world = [
        FittedCylinder(
            geometry=fc.geometry,
            inlier_indices=non_plane_idx[fc.inlier_indices],
            inlier_count=fc.inlier_count,
            radial_rmse_mm=fc.radial_rmse_mm,
            p95_radial_err_mm=fc.p95_radial_err_mm,
            angular_coverage_deg=fc.angular_coverage_deg,
        )
        for fc in cylinders_local
    ]

    # 7. Match fitted cylinders to DesignGraph pipe_run assets
    corr = match_cylinders_to_design(cylinders_world, graph)

    # 8. Build traceable CoordinateFrame, Evidence, and ObservationGraph (in scan_frame coordinates!)
    tf_world_to_scan = reg.transform.inverse()
    reg_res_mm = round(reg.rmse_mm, 3) if math.isfinite(reg.rmse_mm) else 999.0

    # Overall evidence uncertainty combines registration residual with median cylinder radial RMSE
    med_radial_mm = (
        float(np.median([fc.radial_rmse_mm for fc in cylinders_world]))
        if cylinders_world
        else 2.0
    )
    ev_unc_mm = round(max(0.5, math.hypot(med_radial_mm, min(reg_res_mm, 50.0))), 3)

    scan_frame = CoordinateFrame(
        frame_id=scan_frame_id,
        parent_frame_id="world",
        transform_to_parent=reg.transform,
        description=f"ICP-registered LiDAR scan frame ({source_id}, RMSE={reg_res_mm:.2f} mm)",
    )
    scan_ev = Evidence(
        evidence_id=evidence_id,
        source_type="lidar",
        source_id=source_id,
        source_revision=source_revision,
        extraction_method="lidar_ransac",
        confidence=round(min(0.99, max(0.5, reg.fitness)), 3),
        uncertainty_mm=ev_unc_mm,
        coordinate_frame=scan_frame_id,
        timestamp=datetime.now(timezone.utc),
        status="active",
    )

    observations: List[Observation] = []

    for m in corr.matches:
        fc = cylinders_world[m.fitted_index]
        # Store geometry in scan_frame so Mode C runs through the full FrameRegistry transform chain!
        cyl_in_scan = CylinderSegment3D(
            start=tf_world_to_scan.apply_point(fc.geometry.start),
            end=tf_world_to_scan.apply_point(fc.geometry.end),
            radius_m=fc.geometry.radius_m,
        )
        # Honest combined 1-sigma metrology uncertainty (radial fit + ICP registration + partial-arc penalty)
        arc_factor = 1.0 if fc.angular_coverage_deg >= 150.0 else 1.5
        obs_unc_mm = round(
            max(0.5, math.hypot(fc.radial_rmse_mm * arc_factor, reg_res_mm)),
            3,
        )
        observations.append(
            Observation(
                observation_id=f"obs-cyl-{m.fitted_index:03d}",
                matched_asset_id=m.asset_id,
                geometry=cyl_in_scan,
                coordinate_frame=scan_frame_id,
                sensor_tier="survey_controlled",
                uncertainty_mm=obs_unc_mm,
                registration_residual_mm=reg_res_mm,
                occlusion_ratio=round(max(0.0, 1.0 - fc.angular_coverage_deg / 360.0) * 0.4, 3),
                evidence_ids=[evidence_id],
            )
        )

    for amb in corr.ambiguous:
        fc = cylinders_world[amb.fitted_index]
        cyl_in_scan = CylinderSegment3D(
            start=tf_world_to_scan.apply_point(fc.geometry.start),
            end=tf_world_to_scan.apply_point(fc.geometry.end),
            radius_m=fc.geometry.radius_m,
        )
        observations.append(
            Observation(
                observation_id=f"obs-ambig-{amb.fitted_index:03d}",
                matched_asset_id=None,
                is_ambiguous=True,
                candidate_asset_ids=list(amb.candidate_asset_ids),
                geometry=cyl_in_scan,
                coordinate_frame=scan_frame_id,
                sensor_tier="survey_controlled",
                uncertainty_mm=round(max(0.5, math.hypot(fc.radial_rmse_mm, reg_res_mm)), 3),
                registration_residual_mm=reg_res_mm,
                evidence_ids=[evidence_id],
            )
        )

    obs_graph = ObservationGraph(
        capture_id=capture_id,
        project_id=graph.project_id,
        observations=observations,
    )

    # Merge frame, evidence, and observation graph cleanly into updated AssetIdentityGraph
    existing_frames = [f for f in graph.frames.frames if f.frame_id != scan_frame_id]
    existing_frames.append(scan_frame)
    existing_evs = [e for e in graph.evidence_store.items if e.evidence_id != evidence_id]
    existing_evs.append(scan_ev)
    existing_obs = [og for og in graph.observations if og.capture_id != capture_id]
    existing_obs.append(obs_graph)

    updated_graph = AssetIdentityGraph.model_validate(
        {
            **graph.model_dump(),
            "frames": FrameRegistry(frames=existing_frames).model_dump(),
            "evidence_store": EvidenceStore(items=existing_evs).model_dump(),
            "observations": [og.model_dump() for og in existing_obs],
        }
    )

    return LidarPipelineResult(
        graph=updated_graph,
        capture_id=capture_id,
        scan_frame_id=scan_frame_id,
        evidence_id=evidence_id,
        raw_point_count=raw_count,
        cleaned_point_count=cleaned_count,
        storey_elevations_m=storey_elevs,
        registration=reg,
        planes=planes,
        cylinders_world=cylinders_world,
        correspondence=corr,
        cleaned_points_world=pts_world,
    )
