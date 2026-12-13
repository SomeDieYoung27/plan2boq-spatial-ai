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
    check_registration_constraints,
    evaluate_surface_residual,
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
    unit_scale_to_m: float
    storey_elevations_m: List[float]
    registration: RegistrationResult
    registration_status: str  # "verified" | "assumed_external" | "underdetermined" | "globally_ambiguous" | "no_independent_reference" | "failed"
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
            "unit_scale_to_m": self.unit_scale_to_m,
            "storey_elevations_m": self.storey_elevations_m,
            "registration_status": self.registration_status,
            "registration_pose_observable": self.registration.pose_observable,
            "registration_min_eig_ratio": round(self.registration.min_eig_ratio, 5),
            "registration_rmse_mm": (
                round(self.registration.rmse_mm, 3) if math.isfinite(self.registration.rmse_mm) else None
            ),
            "registration_p95_mm": (
                round(self.registration.p95_residual_mm, 3)
                if math.isfinite(self.registration.p95_residual_mm)
                else None
            ),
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
    scan_frame_id: Optional[str] = None,
    evidence_id: Optional[str] = None,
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
    """Ingest a raw 3D LiDAR point cloud, register it against independent structural design
    surfaces, extract planes & cylinders via RANSAC + SciPy TRF nonlinear least squares, match
    pipes, and return an updated `AssetIdentityGraph` with immutable capture-scoped lineage."""
    # Capture-scoped immutable defaults prevent a second epoch (T2) from mutating T1's frame/evidence!
    resolved_frame_id = scan_frame_id or f"scan_{capture_id}"
    resolved_evidence_id = evidence_id or f"ev-lidar-{capture_id}"

    # Reject duplicate capture_id up front so historical epochs are immutable
    if any(og.capture_id == capture_id for og in graph.observations):
        raise ValueError(f"Duplicate capture_id {capture_id!r} already exists in graph; historical captures are immutable.")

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

    # 3. Peel off genuine 2D structural planes (floor, ceiling, walls) FIRST in scan frame (SE(3)-invariant!).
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

    # 4. Registration (scan_frame -> world) STRICTLY against independent structural references
    # (NEVER align an inspected pipe onto itself and hide its own installation defect!)
    reg_res_mm: Optional[float] = None
    reg_status = "failed"
    competing_structural_poses: List[SE3] = []

    if assume_registered:
        tf_scan_to_world = init_transform or SE3.identity()
        R_sw, t_sw = tf_scan_to_world.as_numpy()
        pts_world = (pts @ R_sw.T) + t_sw[None, :]
        if known_registration_residual_mm is not None:
            reg_res_mm = float(known_registration_residual_mm)
            reg_status = "assumed_external"
            reg = RegistrationResult(
                transform=tf_scan_to_world,
                rmse_mm=reg_res_mm,
                p95_residual_mm=reg_res_mm,
                fitness=1.0,
                inlier_count=cleaned_count,
                iterations=0,
                converged=True,
            )
        else:
            # Evaluate orthogonal surface residual AND 6-DOF pose observability AT the supplied
            # transform against independent structural surfaces ONLY (ZERO ICP steps!).
            design_ref, design_nrm = sample_design_surface_with_normals(
                graph, spacing_m=0.10, include_pipes=False
            )
            src_nrm_world = normals_scan @ R_sw.T
            rmse_probe, p95_probe, fit_probe, inl_probe, obs_ok, eig_ratio = evaluate_surface_residual(
                pts_world,
                design_ref,
                design_nrm,
                max_correspondence_dist_m=0.05,
                trim_fraction=0.70,
                source_normals=src_nrm_world,
            )
            if rmse_probe is not None and obs_ok:
                reg_res_mm = round(rmse_probe, 3)
                reg_status = "verified"
                reg = RegistrationResult(
                    transform=tf_scan_to_world,
                    rmse_mm=rmse_probe,
                    p95_residual_mm=p95_probe if p95_probe is not None else rmse_probe,
                    fitness=fit_probe,
                    inlier_count=inl_probe,
                    iterations=0,
                    converged=True,
                    pose_observable=True,
                    min_eig_ratio=eig_ratio,
                )
            else:
                # Either zero independent references OR matched surfaces do not constrain all 6 DOF
                # (e.g., floor alone leaves lateral translation unobservable!): report diagnostic
                # residual, withhold certifying uncertainty, and route Mode C to review!
                reg_res_mm = None
                reg_status = "no_independent_reference" if len(design_ref) == 0 else "underdetermined"
                reg = RegistrationResult(
                    transform=tf_scan_to_world,
                    rmse_mm=rmse_probe if rmse_probe is not None else float("inf"),
                    p95_residual_mm=p95_probe if p95_probe is not None else float("inf"),
                    fitness=fit_probe,
                    inlier_count=inl_probe,
                    iterations=0,
                    converged=False,
                    pose_observable=False,
                    min_eig_ratio=eig_ratio,
                )
    else:
        design_ref, design_nrm = sample_design_surface_with_normals(
            graph, spacing_m=0.10, include_pipes=False
        )
        if len(design_ref) < 12 or not check_registration_constraints(design_nrm):
            # Pipe-only or single-plane design: cannot distinguish scanner pose from pipe error!
            tf_scan_to_world = init_transform or SE3.identity()
            R_sw, t_sw = tf_scan_to_world.as_numpy()
            pts_world = (pts @ R_sw.T) + t_sw[None, :]
            reg_res_mm = None
            reg_status = "no_independent_reference"
            reg = RegistrationResult(
                transform=tf_scan_to_world,
                rmse_mm=float("inf"),
                p95_residual_mm=float("inf"),
                fitness=0.0,
                inlier_count=0,
                iterations=0,
                converged=False,
                pose_observable=False,
                min_eig_ratio=0.0,
            )
        else:
            if len(plane_idx) >= 50:
                reg_source = pts[plane_idx]
                reg_source_nrm = np.vstack(
                    [np.tile(pl.normal, (len(pl.inlier_indices), 1)) for pl in planes_scan]
                )
            else:
                reg_source = pts
                reg_source_nrm = normals_scan

            if not check_registration_constraints(reg_source_nrm):
                tf_scan_to_world = init_transform or SE3.identity()
                R_sw, t_sw = tf_scan_to_world.as_numpy()
                pts_world = (pts @ R_sw.T) + t_sw[None, :]
                reg_res_mm = None
                reg_status = "underdetermined"
                reg = RegistrationResult(
                    transform=tf_scan_to_world,
                    rmse_mm=float("inf"),
                    p95_residual_mm=float("inf"),
                    fitness=0.0,
                    inlier_count=0,
                    iterations=0,
                    converged=False,
                    pose_observable=False,
                    min_eig_ratio=0.0,
                )
            else:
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
                # CRITICAL: Verify pose observability strictly on FINAL matched structural inliers!
                # Unmatched distant walls (e.g., 15 m away) satisfy pre-ICP normal checks but contribute
                # zero final correspondences and must NOT certify lateral alignment!
                if reg.converged and reg.pose_observable and math.isfinite(reg.rmse_mm) and reg.inlier_count >= 20:
                    reg_res_mm = round(reg.rmse_mm, 3)
                    reg_status = "verified"
                    # Global discrete-symmetry check for UNSEEDED automatic ICP (`init_transform is None`):
                    # A symmetric rectangular room has a full-rank local Jacobian at BOTH 0 deg and 180 deg!
                    # Probe orthogonal yaw symmetries purely on structural surfaces (pipes NEVER enter ICP).
                    if init_transform is None:
                        c_ref = design_ref.mean(axis=0)
                        R0, t0 = reg.transform.as_numpy()
                        for yaw in (0.5 * math.pi, math.pi, 1.5 * math.pi):
                            cy, sy = math.cos(yaw), math.sin(yaw)
                            R_y = np.array([[cy, -sy, 0.0], [sy, cy, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
                            R_init = R_y @ R0
                            t_init = R_y @ (t0 - c_ref) + c_ref
                            cand_reg = register_icp(
                                source_pts=reg_source,
                                target_pts=design_ref,
                                init_transform=SE3.from_numpy(R_init, t_init),
                                max_correspondence_dist_m=0.60,
                                max_iters=35,
                                trim_fraction=0.80,
                                target_normals=design_nrm,
                                source_normals=reg_source_nrm,
                            )
                            if (
                                not cand_reg.pose_observable
                                or cand_reg.inlier_count < 20
                                or not math.isfinite(cand_reg.rmse_mm)
                            ):
                                continue
                            if (
                                cand_reg.rmse_mm > max(5.0, reg.rmse_mm * 2.0 + 1.5)
                                or cand_reg.fitness < reg.fitness - 0.15
                            ):
                                continue
                            Rc, tc = cand_reg.transform.as_numpy()
                            dR = Rc.T @ R0
                            rot_deg = math.degrees(
                                math.acos(max(-1.0, min(1.0, 0.5 * (float(np.trace(dR)) - 1.0))))
                            )
                            p0_c = R0 @ c_ref + t0
                            pc_c = Rc @ c_ref + tc
                            if rot_deg > 10.0 or float(np.linalg.norm(pc_c - p0_c)) > 0.05:
                                competing_structural_poses.append(cand_reg.transform)
                elif not reg.pose_observable:
                    reg_res_mm = None
                    reg_status = "underdetermined"
                else:
                    reg_res_mm = None
                    reg_status = "failed"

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

    # 5. Extract 3D pipe cylinders on remaining non-planar points
    rem_pts = pts_world[non_plane_idx]
    cylinders_local, _ = extract_cylinders_ransac(
        rem_pts,
        normals=None,
        distance_threshold_m=cylinder_distance_threshold_m,
        min_inliers=cylinder_min_inliers,
        seed=seed,
    )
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

    # 6. Match fitted cylinders to DesignGraph pipe_run assets
    corr = match_cylinders_to_design(cylinders_world, graph)

    # 6b. Evaluate competing discrete structural symmetries (if unseeded automatic ICP found any):
    # Never use inspected pipes to choose a pose; instead withhold certification (`globally_ambiguous`)
    # whenever a competing structurally-plausible pose also explains the observed pipes with a
    # materially different offset (> 5 mm) or asset identity!
    if reg_status == "verified" and competing_structural_poses and corr.matches:
        inv_reg = reg.transform.inverse()
        R_inv, t_inv = inv_reg.as_numpy()
        base_offsets = {m.asset_id: m.lateral_offset_mm for m in corr.matches}
        for cand_tf in competing_structural_poses:
            Rc, tc = cand_tf.as_numpy()
            R_rel = Rc @ R_inv
            t_rel = Rc @ t_inv + tc
            rel_tf = SE3.from_numpy(R_rel, t_rel)
            cand_cyls = [
                FittedCylinder(
                    geometry=CylinderSegment3D(
                        start=rel_tf.apply_point(fc.geometry.start),
                        end=rel_tf.apply_point(fc.geometry.end),
                        radius_m=fc.geometry.radius_m,
                    ),
                    inlier_indices=fc.inlier_indices,
                    inlier_count=fc.inlier_count,
                    radial_rmse_mm=fc.radial_rmse_mm,
                    p95_radial_err_mm=fc.p95_radial_err_mm,
                    angular_coverage_deg=fc.angular_coverage_deg,
                )
                for fc in cylinders_world
            ]
            cand_corr = match_cylinders_to_design(cand_cyls, graph)
            if len(cand_corr.matches) >= len(corr.matches):
                cand_offsets = {m.asset_id: m.lateral_offset_mm for m in cand_corr.matches}
                disagrees = set(cand_offsets.keys()) != set(base_offsets.keys()) or any(
                    abs(cand_offsets[aid] - base_offsets[aid]) > 5.0 for aid in base_offsets
                )
                if disagrees:
                    reg_status = "globally_ambiguous"
                    reg_res_mm = None
                    reg = RegistrationResult(
                        transform=reg.transform,
                        rmse_mm=reg.rmse_mm,
                        p95_residual_mm=reg.p95_residual_mm,
                        fitness=reg.fitness,
                        inlier_count=reg.inlier_count,
                        iterations=reg.iterations,
                        converged=reg.converged,
                        pose_observable=False,
                        min_eig_ratio=reg.min_eig_ratio,
                    )
                    break

    # 7. Build immutable capture-scoped CoordinateFrame, Evidence, and ObservationGraph
    tf_world_to_scan = reg.transform.inverse()
    med_radial_mm = (
        float(np.median([fc.radial_rmse_mm for fc in cylinders_world]))
        if cylinders_world
        else None
    )
    ev_unc_mm = (
        round(max(0.5, math.hypot(med_radial_mm if med_radial_mm is not None else 0.0, reg_res_mm)), 3)
        if reg_res_mm is not None
        else None
    )

    scan_frame = CoordinateFrame(
        frame_id=resolved_frame_id,
        parent_frame_id="world",
        transform_to_parent=reg.transform,
        description=(
            f"LiDAR scan frame ({source_id}, status={reg_status}, "
            f"RMSE={'unknown' if reg_res_mm is None else f'{reg_res_mm:.2f} mm'})"
        ),
    )
    scan_ev = Evidence(
        evidence_id=resolved_evidence_id,
        source_type="lidar",
        source_id=source_id,
        source_revision=source_revision,
        extraction_method="lidar_ransac",
        confidence=round(min(0.99, max(0.1, reg.fitness)), 3),
        uncertainty_mm=ev_unc_mm,
        coordinate_frame=resolved_frame_id,
        timestamp=datetime.now(timezone.utc),
        status="active",
    )

    # Guard against overwriting an existing frame or evidence with conflicting definitions!
    existing_frames_by_id = {f.frame_id: f for f in graph.frames.frames}
    if resolved_frame_id in existing_frames_by_id:
        if existing_frames_by_id[resolved_frame_id].model_dump() != scan_frame.model_dump():
            raise ValueError(
                f"Conflicting duplicate coordinate frame {resolved_frame_id!r}; historical frames are immutable."
            )
        merged_frames = list(graph.frames.frames)
    else:
        merged_frames = [*graph.frames.frames, scan_frame]

    existing_evs_by_id = {e.evidence_id: e for e in graph.evidence_store.items}
    if resolved_evidence_id in existing_evs_by_id:
        if existing_evs_by_id[resolved_evidence_id].model_dump() != scan_ev.model_dump():
            raise ValueError(
                f"Conflicting duplicate evidence {resolved_evidence_id!r}; historical evidence is immutable."
            )
        merged_evs = list(graph.evidence_store.items)
    else:
        merged_evs = [*graph.evidence_store.items, scan_ev]

    observations: List[Observation] = []

    for m in corr.matches:
        fc = cylinders_world[m.fitted_index]
        cyl_in_scan = CylinderSegment3D(
            start=tf_world_to_scan.apply_point(fc.geometry.start),
            end=tf_world_to_scan.apply_point(fc.geometry.end),
            radius_m=fc.geometry.radius_m,
        )
        arc_factor = 1.0 if fc.angular_coverage_deg >= 150.0 else 1.5
        obs_unc_mm = (
            round(max(0.5, math.hypot(fc.radial_rmse_mm * arc_factor, reg_res_mm)), 3)
            if reg_res_mm is not None
            else None
        )
        observations.append(
            Observation(
                observation_id=f"obs-cyl-{m.fitted_index:03d}",
                matched_asset_id=m.asset_id,
                geometry=cyl_in_scan,
                coordinate_frame=resolved_frame_id,
                sensor_tier="survey_controlled",
                uncertainty_mm=obs_unc_mm,
                registration_residual_mm=reg_res_mm,
                occlusion_ratio=round(max(0.0, 1.0 - fc.angular_coverage_deg / 360.0) * 0.4, 3),
                evidence_ids=[resolved_evidence_id],
            )
        )

    for amb in corr.ambiguous:
        fc = cylinders_world[amb.fitted_index]
        cyl_in_scan = CylinderSegment3D(
            start=tf_world_to_scan.apply_point(fc.geometry.start),
            end=tf_world_to_scan.apply_point(fc.geometry.end),
            radius_m=fc.geometry.radius_m,
        )
        obs_unc_mm = (
            round(max(0.5, math.hypot(fc.radial_rmse_mm, reg_res_mm)), 3)
            if reg_res_mm is not None
            else None
        )
        # Note: `is_ambiguous` is a computed @property on Observation (never passed as an input field!)
        observations.append(
            Observation(
                observation_id=f"obs-ambig-{amb.fitted_index:03d}",
                matched_asset_id=None,
                candidate_asset_ids=list(amb.candidate_asset_ids),
                geometry=cyl_in_scan,
                coordinate_frame=resolved_frame_id,
                sensor_tier="survey_controlled",
                uncertainty_mm=obs_unc_mm,
                registration_residual_mm=reg_res_mm,
                evidence_ids=[resolved_evidence_id],
            )
        )

    obs_graph = ObservationGraph(
        capture_id=capture_id,
        project_id=graph.project_id,
        observations=observations,
    )

    updated_graph = AssetIdentityGraph.model_validate(
        {
            **graph.model_dump(),
            "frames": FrameRegistry(frames=merged_frames).model_dump(),
            "evidence_store": EvidenceStore(items=merged_evs).model_dump(),
            "observations": [*[og.model_dump() for og in graph.observations], obs_graph.model_dump()],
        }
    )

    return LidarPipelineResult(
        graph=updated_graph,
        capture_id=capture_id,
        scan_frame_id=resolved_frame_id,
        evidence_id=resolved_evidence_id,
        raw_point_count=raw_count,
        cleaned_point_count=cleaned_count,
        unit_scale_to_m=float(unit_scale_to_m),
        storey_elevations_m=storey_elevs,
        registration=reg,
        registration_status=reg_status,
        planes=planes,
        cylinders_world=cylinders_world,
        correspondence=corr,
        cleaned_points_world=pts_world,
    )
