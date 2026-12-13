"""Rigid SE(3) point-cloud registration (SVD/Kabsch + Trimmed ICP against DesignGraph surfaces)."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Tuple

import numpy as np
from scipy.spatial import cKDTree

from core_bim.graph import AssetIdentityGraph
from geometry.frames import SE3
from geometry.primitives import AABB3D, BoxSolid3D, CylinderSegment3D

from .preprocess import estimate_normals


def _rodrigues_so3(w: np.ndarray) -> np.ndarray:
    """Exponential map so(3) -> SO(3) via Rodrigues formula."""
    theta = float(np.linalg.norm(w))
    if theta < 1e-12:
        return np.eye(3, dtype=np.float64)
    k = w / theta
    K = np.array([[0.0, -k[2], k[1]], [k[2], 0.0, -k[0]], [-k[1], k[0], 0.0]], dtype=np.float64)
    return np.eye(3, dtype=np.float64) + math.sin(theta) * K + (1.0 - math.cos(theta)) * (K @ K)


def _solve_point_to_plane_step(
    src: np.ndarray,
    dst: np.ndarray,
    dst_normals: np.ndarray,
    damping: float = 1e-6,
) -> Optional[SE3]:
    """Single linearized 6-DOF Gauss-Newton step minimizing sum ((R*p + t - q) · n_q)^2."""
    # Jacobian row i: [ (p_i x n_i)^T,  n_i^T ]
    cross = np.cross(src, dst_normals)
    J = np.hstack([cross, dst_normals])  # (N, 6)
    r = np.sum((src - dst) * dst_normals, axis=1)  # (N,)
    H = J.T @ J + damping * np.eye(6, dtype=np.float64)
    g = -(J.T @ r)
    try:
        dx = np.linalg.solve(H, g)
    except np.linalg.LinAlgError:
        return None
    w = dx[:3]
    t = dx[3:]
    # Guard against wild leap across parallel walls in under-constrained geometry
    w_norm = float(np.linalg.norm(w))
    t_norm = float(np.linalg.norm(t))
    if w_norm > 0.25:
        w = w * (0.25 / w_norm)
    if t_norm > 0.35:
        t = t * (0.35 / t_norm)
    R = _rodrigues_so3(w)
    return SE3.from_numpy(R, t)


@dataclass(frozen=True)
class RegistrationResult:
    """Measured registration outcome transforming scan coordinates into design world coordinates."""

    transform: SE3  # maps scan_frame -> world
    rmse_mm: float
    p95_residual_mm: float
    fitness: float  # fraction of source points within max_correspondence_dist_m
    inlier_count: int
    iterations: int
    converged: bool
    pose_observable: bool = True
    min_eig_ratio: float = 0.0


def solve_rigid_svd(src: np.ndarray, dst: np.ndarray) -> SE3:
    """Closed-form Kabsch / Umeyama rigid SE(3) minimizing sum ||R * src_i + t - dst_i||^2."""
    s = np.asarray(src, dtype=np.float64)
    d = np.asarray(dst, dtype=np.float64)
    if s.shape != d.shape or s.ndim != 2 or s.shape[1] != 3 or len(s) < 3:
        raise ValueError("solve_rigid_svd requires matching (N>=3, 3) arrays")

    c_s = s.mean(axis=0)
    c_d = d.mean(axis=0)
    H = (s - c_s).T @ (d - c_d)
    U, _, Vt = np.linalg.svd(H)
    R = Vt.T @ U.T
    if np.linalg.det(R) < 0.0:
        Vt[-1, :] *= -1.0
        R = Vt.T @ U.T
    t = c_d - R @ c_s
    return SE3.from_numpy(R, t)


def _sample_box_surface_with_normals(box: BoxSolid3D, spacing_m: float) -> Tuple[np.ndarray, np.ndarray]:
    """Sample deterministic points AND exact analytical face normals on all 6 faces of a BoxSolid3D."""
    hx, hy, hz = 0.5 * box.size_x, 0.5 * box.size_y, 0.5 * box.size_z
    nx = max(2, int(round(box.size_x / spacing_m)) + 1)
    ny = max(2, int(round(box.size_y / spacing_m)) + 1)
    nz = max(2, int(round(box.size_z / spacing_m)) + 1)
    xs = np.linspace(-hx, hx, nx)
    ys = np.linspace(-hy, hy, ny)
    zs = np.linspace(-hz, hz, nz)

    faces: List[np.ndarray] = []
    norms: List[np.ndarray] = []
    gx, gy = np.meshgrid(xs, ys, indexing="ij")
    for z_val, nz_sign in ((-hz, -1.0), (hz, 1.0)):
        faces.append(np.column_stack([gx.ravel(), gy.ravel(), np.full(gx.size, z_val)]))
        norms.append(np.tile(np.array([0.0, 0.0, nz_sign]), (gx.size, 1)))
    gx2, gz2 = np.meshgrid(xs, zs, indexing="ij")
    for y_val, ny_sign in ((-hy, -1.0), (hy, 1.0)):
        faces.append(np.column_stack([gx2.ravel(), np.full(gx2.size, y_val), gz2.ravel()]))
        norms.append(np.tile(np.array([0.0, ny_sign, 0.0]), (gx2.size, 1)))
    gy3, gz3 = np.meshgrid(ys, zs, indexing="ij")
    for x_val, nx_sign in ((-hx, -1.0), (hx, 1.0)):
        faces.append(np.column_stack([np.full(gy3.size, x_val), gy3.ravel(), gz3.ravel()]))
        norms.append(np.tile(np.array([nx_sign, 0.0, 0.0]), (gy3.size, 1)))

    local = np.vstack(faces)
    local_n = np.vstack(norms)
    c_yaw, s_yaw = math.cos(box.yaw_rad), math.sin(box.yaw_rad)
    rot_z = np.array([[c_yaw, -s_yaw, 0.0], [s_yaw, c_yaw, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    center = np.array([box.center.x, box.center.y, box.center.z], dtype=np.float64)
    return (local @ rot_z.T) + center[None, :], (local_n @ rot_z.T)


def _sample_cylinder_surface_with_normals(
    cyl: CylinderSegment3D, spacing_m: float
) -> Tuple[np.ndarray, np.ndarray]:
    a = np.array(cyl.start.as_tuple(), dtype=np.float64)
    u = np.array([cyl.axis_unit().x, cyl.axis_unit().y, cyl.axis_unit().z], dtype=np.float64)
    ref = np.array([0.0, 0.0, 1.0]) if abs(u[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    v1 = np.cross(ref, u)
    v1 /= np.linalg.norm(v1)
    v2 = np.cross(u, v1)

    n_ax = max(4, int(round(cyl.length_m / spacing_m)) + 1)
    n_ang = max(12, int(round(2.0 * math.pi * cyl.radius_m / max(spacing_m * 0.5, 0.02))))
    ts = np.linspace(0.0, cyl.length_m, n_ax)
    thetas = np.linspace(0.0, 2.0 * math.pi, n_ang, endpoint=False)
    gt, ga = np.meshgrid(ts, thetas, indexing="ij")
    gt_f, ga_f = gt.ravel(), ga.ravel()
    radial_n = np.outer(np.cos(ga_f), v1) + np.outer(np.sin(ga_f), v2)
    pts = a[None, :] + np.outer(gt_f, u) + cyl.radius_m * radial_n
    return pts, radial_n


def sample_design_surface_with_normals(
    graph: AssetIdentityGraph,
    spacing_m: float = 0.12,
    include_pipes: bool = False,
) -> Tuple[np.ndarray, np.ndarray]:
    """Sample world-frame reference surface points AND exact analytical normals from `DesignGraph`."""
    design = graph.active_design()
    structural_pts: List[np.ndarray] = []
    structural_nrm: List[np.ndarray] = []
    pipe_pts: List[np.ndarray] = []
    pipe_nrm: List[np.ndarray] = []

    for asset in design.assets:
        if asset.asset_type == "clearance_zone":
            continue
        _, tf = graph.frames.transform_to_root(asset.coordinate_frame)
        R, t = tf.as_numpy()
        g = asset.geometry
        sampled: Optional[Tuple[np.ndarray, np.ndarray]] = None
        if isinstance(g, BoxSolid3D):
            sampled = _sample_box_surface_with_normals(g, spacing_m)
        elif isinstance(g, AABB3D):
            c = g.center()
            b = BoxSolid3D(
                center=c,
                size_x=max(g.max_pt.x - g.min_pt.x, 0.02),
                size_y=max(g.max_pt.y - g.min_pt.y, 0.02),
                size_z=max(g.max_pt.z - g.min_pt.z, 0.02),
            )
            sampled = _sample_box_surface_with_normals(b, spacing_m)
        elif isinstance(g, CylinderSegment3D):
            sampled = _sample_cylinder_surface_with_normals(g, spacing_m)

        if sampled is None or len(sampled[0]) == 0:
            continue
        pts_world = (sampled[0] @ R.T) + t[None, :]
        nrm_world = sampled[1] @ R.T
        if asset.asset_type == "pipe_run":
            pipe_pts.append(pts_world)
            pipe_nrm.append(nrm_world)
        else:
            structural_pts.append(pts_world)
            structural_nrm.append(nrm_world)

    chosen_pts = list(structural_pts)
    chosen_nrm = list(structural_nrm)
    if include_pipes:
        chosen_pts.extend(pipe_pts)
        chosen_nrm.extend(pipe_nrm)
    if not chosen_pts:
        empty = np.zeros((0, 3), dtype=np.float64)
        return empty, empty
    return np.vstack(chosen_pts), np.vstack(chosen_nrm)


def evaluate_surface_residual(
    points_world: np.ndarray,
    target_pts: np.ndarray,
    target_normals: np.ndarray,
    max_correspondence_dist_m: float = 0.05,
    trim_fraction: float = 0.70,
    min_inliers: int = 20,
    source_normals: Optional[np.ndarray] = None,
) -> Tuple[Optional[float], Optional[float], float, int, bool, float]:
    """Evaluate orthogonal point-to-surface residual AND 6-DOF pose observability AT the exact
    supplied world pose (ZERO ICP motion!).

    Returns ``(rmse_mm, p95_mm, fitness, inlier_count, pose_observable, min_eig_ratio)``,
    computing observability strictly from the FINAL matched, normal-compatible, trimmed structural
    inliers (never from unmatched distant surfaces).
    """
    pts = np.asarray(points_world, dtype=np.float64)
    tgt = np.asarray(target_pts, dtype=np.float64)
    nrm = np.asarray(target_normals, dtype=np.float64)
    if len(pts) == 0 or len(tgt) < 3:
        return None, None, 0.0, 0, False, 0.0
    tree = cKDTree(tgt)
    dists, idx = tree.query(pts, k=1)
    within = dists <= max_correspondence_dist_m
    if source_normals is not None and len(source_normals) == len(pts):
        sn = np.asarray(source_normals, dtype=np.float64)
        within = within & (np.abs(np.sum(sn * nrm[idx], axis=1)) >= 0.70)
    fitness = float(np.mean(within))
    valid_src = np.nonzero(within)[0]
    if len(valid_src) < min_inliers:
        return None, None, fitness, int(len(valid_src)), False, 0.0
    surf_dists = np.abs(np.sum((pts[valid_src] - tgt[idx[valid_src]]) * nrm[idx[valid_src]], axis=1))
    keep_n = max(min_inliers, int(math.floor(len(surf_dists) * min(1.0, max(0.2, trim_fraction)))))
    keep_n = min(keep_n, len(surf_dists))
    order = np.argsort(surf_dists)[:keep_n]
    trimmed = surf_dists[order]
    matched_pts = pts[valid_src[order]]
    matched_nrm = nrm[idx[valid_src[order]]]
    obs_ok, eig_ratio = check_pose_observability(matched_pts, matched_nrm)
    rmse_mm = float(math.sqrt(float(np.mean(trimmed ** 2)))) * 1000.0
    p95_mm = float(np.percentile(trimmed, 95)) * 1000.0
    return rmse_mm, p95_mm, fitness, int(len(trimmed)), obs_ok, eig_ratio


def check_pose_observability(
    matched_points: np.ndarray,
    matched_normals: np.ndarray,
    min_eig_ratio: float = 0.01,
) -> Tuple[bool, float]:
    """Check whether the ACTUAL matched structural correspondences constrain all 6 rigid pose DOF
    (3 translations + 3 rotations) using the undamped, scene-scaled pose Jacobian ``J^T J``.

    A single horizontal floor slab leaves lateral X/Y translation and yaw unconstrained and
    returns ``(False, 0.0)``; matched floor + two perpendicular walls returns ``(True, ratio)``.
    """
    pts = np.asarray(matched_points, dtype=np.float64)
    nrm = np.asarray(matched_normals, dtype=np.float64)
    if len(pts) < 20 or len(nrm) != len(pts):
        return False, 0.0

    # 1. Pure 3-axis translation normal matrix N^T N
    ntn = nrm.T @ nrm
    t_eigs = np.linalg.eigvalsh(ntn)
    t_max = float(t_eigs[-1])
    if t_max <= 1e-9:
        return False, 0.0
    t_ratio = float(t_eigs[0]) / t_max
    if t_ratio < min_eig_ratio:
        return False, t_ratio

    # 2. Full 6-DOF undamped pose Jacobian scaled by characteristic scene radius
    centered = pts - pts.mean(axis=0, keepdims=True)
    scale = max(float(np.mean(np.linalg.norm(centered, axis=1))), 1.0)
    rot_cols = np.cross(centered, nrm) / scale
    J = np.hstack([rot_cols, nrm])  # (K, 6)
    H = J.T @ J
    h_eigs = np.linalg.eigvalsh(H)
    h_max = float(h_eigs[-1])
    if h_max <= 1e-9:
        return False, 0.0
    h_ratio = float(h_eigs[0]) / h_max
    eff_ratio = min(t_ratio, h_ratio)
    return (t_ratio >= min_eig_ratio and h_ratio >= min_eig_ratio * 0.1), eff_ratio


def check_registration_constraints(
    inlier_normals: np.ndarray,
    min_eig_ratio: float = 0.01,
) -> bool:
    """Verify the undamped translation normal matrix ``N^T N`` constrains all 3 spatial axes."""
    if len(inlier_normals) < 12:
        return False
    ntn = inlier_normals.T @ inlier_normals
    eigs = np.linalg.eigvalsh(ntn)
    max_eig = float(eigs[-1])
    if max_eig <= 1e-9:
        return False
    return float(eigs[0]) / max_eig >= min_eig_ratio


def sample_design_surface_points(
    graph: AssetIdentityGraph,
    spacing_m: float = 0.12,
    include_pipes: bool = False,
) -> np.ndarray:
    """Sample world-frame reference surface points from `DesignGraph` for scan registration."""
    pts, _ = sample_design_surface_with_normals(
        graph, spacing_m=spacing_m, include_pipes=include_pipes
    )
    return pts


def register_icp(
    source_pts: np.ndarray,
    target_pts: np.ndarray,
    init_transform: Optional[SE3] = None,
    max_correspondence_dist_m: float = 0.50,
    max_iters: int = 60,
    trim_fraction: float = 0.80,
    tol_m: float = 1e-4,
    point_to_plane: bool = True,
    target_normals: Optional[np.ndarray] = None,
    source_normals: Optional[np.ndarray] = None,
) -> RegistrationResult:
    """Multi-scale Trimmed Point-to-Plane ICP aligning `source_pts` into `target_pts`.

    Robust to partial scans, unmodeled clutter, and displaced pipes; evaluates true orthogonal
    point-to-surface residuals so grid-sampling spacing does not inflate registration RMSE.
    """
    src = np.asarray(source_pts, dtype=np.float64)
    tgt = np.asarray(target_pts, dtype=np.float64)
    if len(src) < 3 or len(tgt) < 3:
        raise ValueError("ICP requires at least 3 points in both source and target clouds")

    tf_curr = init_transform or SE3.identity()
    R_tot, t_tot = tf_curr.as_numpy()
    tree = cKDTree(tgt)
    tgt_normals = (
        np.asarray(target_normals, dtype=np.float64)
        if target_normals is not None
        else (estimate_normals(tgt, k=min(12, max(3, len(tgt) - 1))) if point_to_plane else None)
    )
    src_normals = (
        np.asarray(source_normals, dtype=np.float64)
        if source_normals is not None
        else (estimate_normals(src, k=min(12, max(3, len(src) - 1))) if point_to_plane else None)
    )

    converged = False
    iters = 0
    fitness = 0.0

    # Multi-scale coarse-to-fine schedule (global capture -> fine point-to-plane lock-in).
    # Keep a high trim fraction in the coarse stage so far-end vertical walls rotated by 5-15 deg
    # are NOT discarded before yaw aligns, then tighten trimming in the fine stage.
    coarse_dist = max(max_correspondence_dist_m * 1.6, 1.0)
    fine_dist = min(max_correspondence_dist_m, 0.20)
    if max_iters <= 1:
        stage_schedule = [(max_correspondence_dist_m, max_iters, trim_fraction)]
    else:
        n1 = max(20, max_iters // 3)
        n2 = max(20, max_iters // 3)
        n3 = max(40, max_iters - n1 - n2)
        stage_schedule = [
            (coarse_dist, n1, max(trim_fraction, 0.96)),
            (max_correspondence_dist_m, n2, max(trim_fraction, 0.90)),
            (fine_dist, n3, trim_fraction),
        ]

    for stage_dist, stage_iters, stage_trim in stage_schedule:
        stage_conv = False
        for _ in range(stage_iters):
            iters += 1
            transformed = (src @ R_tot.T) + t_tot[None, :]
            dists, indices = tree.query(transformed, k=1)

            within = dists <= stage_dist
            # Enforce normal-compatible correspondences so vertical walls never snap onto horizontal floors!
            if src_normals is not None and tgt_normals is not None:
                rot_src_n = src_normals @ R_tot.T
                normal_agree = np.abs(np.sum(rot_src_n * tgt_normals[indices], axis=1)) >= 0.70
                compat = within & normal_agree
                if int(np.count_nonzero(compat)) >= 12:
                    within = compat
            fitness = float(np.mean(within))
            valid_idx = np.nonzero(within)[0]
            if len(valid_idx) < 6:
                break

            # Trimmed ICP: retain lowest `stage_trim` of valid correspondences
            valid_dists = dists[valid_idx]
            keep_n = max(6, int(math.floor(len(valid_idx) * min(1.0, max(0.2, stage_trim)))))
            order = np.argsort(valid_dists)[:keep_n]
            sel_src_idx = valid_idx[order]
            sel_tgt_idx = indices[sel_src_idx]

            delta_tf: Optional[SE3] = None
            if tgt_normals is not None:
                delta_tf = _solve_point_to_plane_step(
                    transformed[sel_src_idx], tgt[sel_tgt_idx], tgt_normals[sel_tgt_idx]
                )
            if delta_tf is None:
                delta_tf = solve_rigid_svd(transformed[sel_src_idx], tgt[sel_tgt_idx])

            dR, dt = delta_tf.as_numpy()
            R_tot = dR @ R_tot
            t_tot = dR @ t_tot + dt

            rot_angle = math.acos(max(-1.0, min(1.0, 0.5 * (float(np.trace(dR)) - 1.0))))
            trans_norm = float(np.linalg.norm(dt))
            if trans_norm < tol_m and rot_angle < 1e-4:
                stage_conv = True
                break
        converged = stage_conv

    # Final orthogonal point-to-surface residual AND 6-DOF pose observability on ACTUAL final matches!
    final_pts = (src @ R_tot.T) + t_tot[None, :]
    final_dists, final_idx = tree.query(final_pts, k=1)
    within = final_dists <= max_correspondence_dist_m
    if src_normals is not None and tgt_normals is not None:
        rot_src_n = src_normals @ R_tot.T
        compat = within & (np.abs(np.sum(rot_src_n * tgt_normals[final_idx], axis=1)) >= 0.70)
        if int(np.count_nonzero(compat)) >= 6:
            within = compat
    fitness = float(np.mean(within))
    valid_src_idx = np.nonzero(within)[0]
    pose_observable = False
    min_eig_ratio = 0.0
    if len(valid_src_idx) >= 3:
        if tgt_normals is not None:
            surf_dists = np.abs(
                np.sum(
                    (final_pts[valid_src_idx] - tgt[final_idx[valid_src_idx]])
                    * tgt_normals[final_idx[valid_src_idx]],
                    axis=1,
                )
            )
        else:
            surf_dists = final_dists[valid_src_idx]
        keep_n = max(3, int(math.floor(len(surf_dists) * min(1.0, max(0.2, trim_fraction)))))
        order = np.argsort(surf_dists)[:keep_n]
        trimmed = surf_dists[order]
        rmse_mm = float(math.sqrt(float(np.mean(trimmed ** 2)))) * 1000.0
        p95_mm = float(np.percentile(trimmed, 95)) * 1000.0
        inlier_count = int(len(trimmed))
        if tgt_normals is not None:
            matched_pts = final_pts[valid_src_idx[order]]
            matched_nrm = tgt_normals[final_idx[valid_src_idx[order]]]
            pose_observable, min_eig_ratio = check_pose_observability(matched_pts, matched_nrm)
    else:
        rmse_mm = float("inf")
        p95_mm = float("inf")
        inlier_count = int(len(valid_src_idx))

    return RegistrationResult(
        transform=SE3.from_numpy(R_tot, t_tot),
        rmse_mm=rmse_mm,
        p95_residual_mm=p95_mm,
        fitness=fitness,
        inlier_count=inlier_count,
        iterations=iters,
        converged=converged,
        pose_observable=pose_observable,
        min_eig_ratio=min_eig_ratio,
    )
