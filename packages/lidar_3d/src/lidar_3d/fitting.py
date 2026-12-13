"""Deterministic RANSAC multi-plane extraction and hybrid local-PCA / normal-guided RANSAC
cylinder fitting with SciPy bounded trust-region reflective (`method="trf"`) nonlinear refinement."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Tuple

import numpy as np
from scipy.optimize import least_squares
from scipy.spatial import cKDTree

from geometry.primitives import CylinderSegment3D, Point3D

from .preprocess import estimate_normals


@dataclass(frozen=True)
class FittedPlane:
    """Plane `n · x + d = 0` fitted from a 3D point cloud."""

    normal: np.ndarray  # unit (3,)
    d: float
    centroid: np.ndarray  # (3,)
    inlier_indices: np.ndarray  # indices into original cloud
    rmse_mm: float
    is_horizontal: bool


@dataclass(frozen=True)
class FittedCylinder:
    """Finite 3D cylinder segment fitted from raw LiDAR points via RANSAC + SciPy TRF refinement."""

    geometry: CylinderSegment3D
    inlier_indices: np.ndarray  # indices into original cloud
    inlier_count: int
    radial_rmse_mm: float
    p95_radial_err_mm: float
    angular_coverage_deg: float


def _orthonormal_basis(u: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    u = u / np.linalg.norm(u)
    ref = np.array([0.0, 0.0, 1.0], dtype=np.float64) if abs(u[2]) < 0.9 else np.array([1.0, 0.0, 0.0], dtype=np.float64)
    e1 = np.cross(ref, u)
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(u, e1)
    return e1, e2


def extract_planes_ransac(
    points: np.ndarray,
    normals: Optional[np.ndarray] = None,
    distance_threshold_m: float = 0.015,
    normal_cos_threshold: float = 0.95,
    min_plane_width_m: float = 0.35,
    min_inliers: int = 120,
    max_planes: int = 8,
    max_iters: int = 250,
    seed: int = 42,
) -> Tuple[List[FittedPlane], np.ndarray]:
    """Iteratively extract genuine 2D planar surfaces (slabs, walls, ceilings) via normal-checked RANSAC.

    Enforces BOTH tight normal agreement (``|n_i · n| >= normal_cos_threshold``) AND true 2D
    planar width (second in-plane principal span ``>= min_plane_width_m``) so curved cylindrical
    pipe arcs (e.g., 90-degree DN200 scans) are never misclassified and peeled away as planes.

    Returns ``(fitted_planes, remaining_indices)`` where ``remaining_indices`` are indices into
    ``points`` not belonging to any extracted plane (pipes, valves, equipment).
    """
    pts = np.asarray(points, dtype=np.float64)
    n_total = len(pts)
    if n_total < min_inliers:
        return [], np.arange(n_total, dtype=np.int64)

    nrm = normals if normals is not None else estimate_normals(pts, k=16)
    rng = np.random.default_rng(seed)
    active = np.arange(n_total, dtype=np.int64)
    planes: List[FittedPlane] = []

    for _ in range(max_planes):
        if len(active) < min_inliers:
            break
        sub_pts = pts[active]
        sub_nrm = nrm[active]
        n_sub = len(sub_pts)

        best_mask: Optional[np.ndarray] = None
        best_count = 0

        for it in range(max_iters):
            if it % 2 == 0:
                # 1-point normal-guided plane hypothesis: O(p) hit rate vs O(p^3) for 3-point sampling!
                i0 = int(rng.integers(0, n_sub))
                p0 = sub_pts[i0]
                cand_n = sub_nrm[i0]
                norm = float(np.linalg.norm(cand_n))
                if norm <= 1e-8:
                    continue
                cand_n = cand_n / norm
            else:
                idx = rng.choice(n_sub, size=3, replace=False)
                p0, p1, p2 = sub_pts[idx[0]], sub_pts[idx[1]], sub_pts[idx[2]]
                cand_n = np.cross(p1 - p0, p2 - p0)
                norm = float(np.linalg.norm(cand_n))
                if norm <= 1e-8:
                    continue
                cand_n = cand_n / norm
            cand_d = -float(np.dot(cand_n, p0))

            dist = np.abs(sub_pts @ cand_n + cand_d)
            mask = dist <= distance_threshold_m
            if normal_cos_threshold > 0.0:
                mask &= np.abs(sub_nrm @ cand_n) >= normal_cos_threshold
            cnt = int(np.count_nonzero(mask))
            if cnt > best_count:
                # Reject skinny cylindrical arc strips before accepting as best plane candidate
                if cnt >= min_inliers and min_plane_width_m > 0.0:
                    cand_inl = sub_pts[mask]
                    c_cent = cand_inl - cand_inl.mean(axis=0)
                    _, _, c_vt = np.linalg.svd(c_cent, full_matrices=False)
                    proj_w = c_cent @ c_vt[1]
                    width_2d = float(np.percentile(proj_w, 95) - np.percentile(proj_w, 5))
                    if width_2d < min_plane_width_m:
                        continue
                best_count = cnt
                best_mask = mask

        if best_mask is None or best_count < min_inliers:
            break

        # Exact SVD plane refit on all inliers
        inl_pts = sub_pts[best_mask]
        centroid = inl_pts.mean(axis=0)
        centered = inl_pts - centroid
        _, _, vt = np.linalg.svd(centered, full_matrices=False)
        ref_n = vt[-1]
        ref_n /= np.linalg.norm(ref_n)
        if ref_n[2] < 0.0:
            ref_n = -ref_n
        ref_d = -float(np.dot(ref_n, centroid))

        # Re-evaluate inliers after SVD refit
        ref_dist = np.abs(sub_pts @ ref_n + ref_d)
        ref_mask = ref_dist <= distance_threshold_m
        if normal_cos_threshold > 0.0:
            ref_mask &= np.abs(sub_nrm @ ref_n) >= normal_cos_threshold
        if int(np.count_nonzero(ref_mask)) < min_inliers:
            break

        # Final 2D planar support check (guards against narrow curved pipe strips!)
        ref_inl = sub_pts[ref_mask]
        ref_centered = ref_inl - ref_inl.mean(axis=0)
        _, _, ref_vt = np.linalg.svd(ref_centered, full_matrices=False)
        width_2d = float(
            np.percentile(ref_centered @ ref_vt[1], 95) - np.percentile(ref_centered @ ref_vt[1], 5)
        )
        if min_plane_width_m > 0.0 and width_2d < min_plane_width_m:
            break

        final_errs = ref_dist[ref_mask]
        rmse_mm = float(math.sqrt(float(np.mean(final_errs ** 2)))) * 1000.0
        global_inliers = active[ref_mask]

        planes.append(
            FittedPlane(
                normal=ref_n,
                d=ref_d,
                centroid=ref_inl.mean(axis=0),
                inlier_indices=global_inliers,
                rmse_mm=rmse_mm,
                is_horizontal=abs(float(ref_n[2])) >= 0.92,
            )
        )
        active = active[~ref_mask]

    return planes, active


def _refine_cylinder_trf(
    pts: np.ndarray,
    c_init: np.ndarray,
    u_init: np.ndarray,
    r_init: float,
    min_radius_m: float,
    max_radius_m: float,
) -> Tuple[np.ndarray, np.ndarray, float]:
    """Bounded trust-region reflective (SciPy `method="trf"`) nonlinear refinement of infinite
    cylinder `(center, unit_axis, radius)` minimizing orthogonal radial residuals."""
    e1, e2 = _orthonormal_basis(u_init)
    u0 = u_init / np.linalg.norm(u_init)
    # Anchor center at centroid projection onto initial axis for numerical conditioning
    centroid = pts.mean(axis=0)
    c0 = c_init + float(np.dot(centroid - c_init, u0)) * u0

    def residuals(params: np.ndarray) -> np.ndarray:
        alpha, beta, dx, dy, rad = params
        u = u0 + alpha * e1 + beta * e2
        u = u / np.linalg.norm(u)
        c = c0 + dx * e1 + dy * e2
        diff = pts - c[None, :]
        proj = diff @ u
        perp = diff - np.outer(proj, u)
        radial_d = np.linalg.norm(perp, axis=1)
        return radial_d - rad

    x0 = np.array([0.0, 0.0, 0.0, 0.0, r_init], dtype=np.float64)
    lb = np.array([-0.6, -0.6, -0.5, -0.5, min_radius_m], dtype=np.float64)
    ub = np.array([0.6, 0.6, 0.5, 0.5, max_radius_m], dtype=np.float64)
    res = least_squares(residuals, x0, bounds=(lb, ub), method="trf", max_nfev=60)
    alpha, beta, dx, dy, rad = res.x
    u_opt = u0 + alpha * e1 + beta * e2
    u_opt /= np.linalg.norm(u_opt)
    c_opt = c0 + dx * e1 + dy * e2
    return c_opt, u_opt, float(rad)


def _select_largest_contiguous_run(
    pts: np.ndarray,
    local_indices: np.ndarray,
    c: np.ndarray,
    u: np.ndarray,
    max_axial_gap_m: float,
) -> np.ndarray:
    """Keep the largest continuous axial run so two collinear separated pipes do not merge."""
    if len(local_indices) == 0:
        return local_indices
    proj = (pts[local_indices] - c[None, :]) @ u
    order = np.argsort(proj)
    sorted_proj = proj[order]
    sorted_idx = local_indices[order]
    gaps = np.nonzero(np.diff(sorted_proj) > max_axial_gap_m)[0]
    splits = np.split(sorted_idx, gaps + 1)
    best = max(splits, key=len)
    return best


def _fit_circle_2d(pts_2d: np.ndarray) -> Optional[Tuple[np.ndarray, float]]:
    """Algebraic Kasa 2D circle fit `(x - cx)^2 + (y - cy)^2 = r^2`."""
    if len(pts_2d) < 3:
        return None
    x = pts_2d[:, 0]
    y = pts_2d[:, 1]
    A = np.column_stack([2.0 * x, 2.0 * y, np.ones(len(x), dtype=np.float64)])
    b = x * x + y * y
    try:
        sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
    except np.linalg.LinAlgError:
        return None
    cx, cy, c0 = float(sol[0]), float(sol[1]), float(sol[2])
    r_sq = c0 + cx * cx + cy * cy
    if r_sq <= 1e-10:
        return None
    return np.array([cx, cy], dtype=np.float64), math.sqrt(r_sq)


def _extract_2d_ring_component(
    pts_2d: np.ndarray,
    seed_idx: int,
    link_radius_m: float = 0.010,
) -> np.ndarray:
    """Return indices of the 2D cross-sectional connected component containing `seed_idx`.

    On dense parallel pipe racks (e.g., 60 mm OD pipes at 80 mm spacing with 20 mm surface gap),
    3D Euclidean k-NN bridges across neighboring pipes because axial spacing exceeds 20 mm, whereas
    in the 2D cross-section perpendicular to the pipe axis circumferential point spacing collapses
    to sub-millimetre density — separating adjacent pipes with zero cross-pipe contamination.
    """
    tree_2d = cKDTree(pts_2d)
    visited = np.zeros(len(pts_2d), dtype=bool)
    queue = [int(seed_idx)]
    visited[seed_idx] = True
    head = 0
    while head < len(queue):
        curr = queue[head]
        head += 1
        for nb in tree_2d.query_ball_point(pts_2d[curr], r=link_radius_m):
            if not visited[nb]:
                visited[nb] = True
                queue.append(nb)
    return np.asarray(queue, dtype=np.int64)


def extract_cylinders_ransac(
    points: np.ndarray,
    normals: Optional[np.ndarray] = None,
    min_radius_m: float = 0.025,
    max_radius_m: float = 0.50,
    distance_threshold_m: float = 0.012,
    normal_cos_threshold: float = 0.50,
    min_inliers: int = 50,
    min_length_m: float = 0.30,
    max_axial_gap_m: float = 0.50,
    max_cylinders: int = 12,
    max_iters: int = 400,
    seed: int = 42,
) -> Tuple[List[FittedCylinder], np.ndarray]:
    """Extract finite 3D pipe cylinders via hybrid 2D cross-section ring clustering + local-PCA
    + normal-guided RANSAC, followed by SciPy bounded TRF nonlinear geometric refinement.

    Returns ``(fitted_cylinders, remaining_indices)`` where ``remaining_indices`` are indices into
    ``points`` not consumed by any cylinder.
    """
    pts = np.asarray(points, dtype=np.float64)
    n_total = len(pts)
    if n_total < min_inliers:
        return [], np.arange(n_total, dtype=np.int64)

    # Use compact k=8 neighborhood so thin pipes (e.g. DN50-DN150) preserve crisp surface normals
    nrm = normals if normals is not None else estimate_normals(pts, k=min(8, max(3, n_total - 1)))
    rng = np.random.default_rng(seed)
    active = np.arange(n_total, dtype=np.int64)
    cylinders: List[FittedCylinder] = []

    for _ in range(max_cylinders):
        if len(active) < min_inliers:
            break
        sub_pts = pts[active]
        sub_nrm = nrm[active]
        n_sub = len(sub_pts)
        tree = cKDTree(sub_pts)
        k_local = min(20, n_sub)
        k_pca_wide = min(60, n_sub)

        best_inliers_local: Optional[np.ndarray] = None
        best_model: Optional[Tuple[np.ndarray, np.ndarray, float]] = None
        best_score: float = -1.0

        def _consider_candidate(
            cand_c: np.ndarray,
            cand_u: np.ndarray,
            cand_r: float,
            use_normal_filter: bool,
        ) -> None:
            nonlocal best_inliers_local, best_model, best_score
            diff = sub_pts - cand_c[None, :]
            proj = diff @ cand_u
            perp = diff - np.outer(proj, cand_u)
            r_dist = np.linalg.norm(perp, axis=1)
            r_err = np.abs(r_dist - cand_r)
            mask = r_err <= distance_threshold_m
            if use_normal_filter and normal_cos_threshold > 0.0:
                radial_unit = np.divide(perp, np.maximum(r_dist[:, None], 1e-9))
                mask &= np.abs(np.sum(radial_unit * sub_nrm, axis=1)) >= normal_cos_threshold
            cnt = int(np.count_nonzero(mask))
            if cnt < min_inliers:
                return
            mean_err_mm = float(np.mean(r_err[mask])) * 1000.0
            # Quality-weighted score: crisp 1 mm rings decisively beat sloppy cross-pipe cylinders
            score = float(cnt) / (1.0 + mean_err_mm / 4.0)
            if score > best_score:
                best_score = score
                best_inliers_local = np.nonzero(mask)[0]
                best_model = (cand_c, cand_u, cand_r)

        # Stage 1: 2D cross-sectional ring decomposition on dominant local/global pipe axes (excels on
        # dense parallel MEP racks where 3D k-NN bridges across 20 mm pipe-to-pipe gaps!).
        # Use a wide axial neighborhood (`k_axis`) so local PCA spans >= 0.8 m along the pipe and
        # recovers the true run direction within ~0.5 deg even when two pipes sit 80 mm apart.
        candidate_axes: List[Tuple[int, np.ndarray]] = []
        if n_sub >= 12:
            # Global dominant axis of remaining non-planar cloud (nails parallel pipe racks immediately)
            g_cent = sub_pts - sub_pts.mean(axis=0)
            _, _, g_vt = np.linalg.svd(g_cent, full_matrices=False)
            g_u = g_vt[0]
            if float(np.linalg.norm(g_u)) > 1e-8:
                g_u = g_u / float(np.linalg.norm(g_u))
                n_g_seeds = min(8, n_sub)
                for i_seed in rng.choice(n_sub, size=n_g_seeds, replace=False):
                    candidate_axes.append((int(i_seed), g_u))

            k_axis = min(240, n_sub)
            n_cross_probes = min(10, max(4, n_sub // 200))
            for i_seed in rng.choice(n_sub, size=n_cross_probes, replace=False):
                p_seed = sub_pts[int(i_seed)]
                _, patch_idx = tree.query(p_seed, k=k_axis)
                patch = sub_pts[patch_idx]
                centered = patch - patch.mean(axis=0)
                _, _, vt = np.linalg.svd(centered, full_matrices=False)
                u = vt[0]
                u_norm = float(np.linalg.norm(u))
                if u_norm >= 1e-8:
                    candidate_axes.append((int(i_seed), u / u_norm))

        for i_seed, u in candidate_axes:
            p_seed = sub_pts[i_seed]
            e1, e2 = _orthonormal_basis(u)
            pts_2d_all = np.column_stack([sub_pts @ e1, sub_pts @ e2])
            comp = _extract_2d_ring_component(
                pts_2d_all, i_seed, link_radius_m=min(0.012, distance_threshold_m)
            )
            if len(comp) < min_inliers:
                continue
            # Refine axis u directly on the isolated component (eliminates any residual tilt)
            comp_pts = sub_pts[comp]
            comp_cent = comp_pts - comp_pts.mean(axis=0)
            _, _, c_vt = np.linalg.svd(comp_cent, full_matrices=False)
            u_ref = c_vt[0]
            if float(np.linalg.norm(u_ref)) >= 1e-8:
                u = u_ref / float(np.linalg.norm(u_ref))
                e1, e2 = _orthonormal_basis(u)
            circ = _fit_circle_2d(np.column_stack([comp_pts @ e1, comp_pts @ e2]))
            if circ is None:
                continue
            c_2d, rad = circ
            if rad < min_radius_m or rad > max_radius_m:
                continue
            cand_c = c_2d[0] * e1 + c_2d[1] * e2 + float(np.dot(p_seed, u)) * u
            _consider_candidate(cand_c, u, rad, use_normal_filter=False)

        # Stage 2: Hybrid local-PCA + normal-guided 2-point RANSAC (covers sparse / angled / partial pipes)
        for it in range(max_iters):
            i1 = int(rng.integers(0, n_sub))
            p1, n1 = sub_pts[i1], sub_nrm[i1]

            if it % 2 == 0 and k_pca_wide >= 12:
                _, patch_idx = tree.query(p1, k=k_pca_wide)
                patch = sub_pts[patch_idx]
                centered = patch - patch.mean(axis=0)
                _, _, vt = np.linalg.svd(centered, full_matrices=False)
                u = vt[0]
                u_norm = float(np.linalg.norm(u))
                if u_norm < 1e-8:
                    continue
                u /= u_norm
                e1, e2 = _orthonormal_basis(u)
                pts_2d = np.column_stack([patch @ e1, patch @ e2])
                circ = _fit_circle_2d(pts_2d)
                if circ is None:
                    continue
                c_2d, rad = circ
                if rad < min_radius_m or rad > max_radius_m:
                    continue
                cand_c = c_2d[0] * e1 + c_2d[1] * e2 + float(np.dot(p1, u)) * u
                _consider_candidate(cand_c, u, rad, use_normal_filter=False)
            else:
                _, nbrs = tree.query(p1, k=k_local)
                i2 = int(nbrs[int(rng.integers(1, len(nbrs)))]) if len(nbrs) > 1 else i1
                if i2 == i1:
                    continue
                p2, n2 = sub_pts[i2], sub_nrm[i2]

                u = np.cross(n1, n2)
                u_norm = float(np.linalg.norm(u))
                if u_norm < 0.20:
                    continue
                u /= u_norm

                e1, e2 = _orthonormal_basis(u)
                q1 = np.array([float(np.dot(p1, e1)), float(np.dot(p1, e2))], dtype=np.float64)
                q2 = np.array([float(np.dot(p2, e1)), float(np.dot(p2, e2))], dtype=np.float64)
                m1 = np.array([float(np.dot(n1, e1)), float(np.dot(n1, e2))], dtype=np.float64)
                m2 = np.array([float(np.dot(n2, e1)), float(np.dot(n2, e2))], dtype=np.float64)
                m1_n, m2_n = float(np.linalg.norm(m1)), float(np.linalg.norm(m2))
                if m1_n < 1e-4 or m2_n < 1e-4:
                    continue
                m1 /= m1_n
                m2 /= m2_n

                A = np.array([[m1[0], -m2[0]], [m1[1], -m2[1]]], dtype=np.float64)
                det = float(A[0, 0] * A[1, 1] - A[0, 1] * A[1, 0])
                if abs(det) < 1e-4:
                    continue
                rhs = q2 - q1
                s1 = (rhs[0] * A[1, 1] - rhs[1] * A[0, 1]) / det
                s2 = (A[0, 0] * rhs[1] - A[1, 0] * rhs[0]) / det
                c_2d = 0.5 * ((q1 + s1 * m1) + (q2 + s2 * m2))
                r1 = float(np.linalg.norm(q1 - c_2d))
                r2 = float(np.linalg.norm(q2 - c_2d))
                rad = 0.5 * (r1 + r2)
                if rad < min_radius_m or rad > max_radius_m or abs(r1 - r2) > distance_threshold_m * 2.0:
                    continue
                cand_c = c_2d[0] * e1 + c_2d[1] * e2 + float(np.dot(p1, u)) * u
                _consider_candidate(cand_c, u, rad, use_normal_filter=True)

        if best_inliers_local is None or best_model is None or len(best_inliers_local) < min_inliers:
            break

        # Split collinear separated segments and refine best contiguous pipe run via TRF
        c_raw, u_raw, r_raw = best_model
        contig = _select_largest_contiguous_run(sub_pts, best_inliers_local, c_raw, u_raw, max_axial_gap_m)
        if len(contig) < min_inliers:
            break

        c_opt, u_opt, r_opt = _refine_cylinder_trf(
            sub_pts[contig], c_raw, u_raw, r_raw, min_radius_m, max_radius_m
        )

        # Canonicalize axis direction for deterministic start/end orientation
        for coord in u_opt:
            if abs(float(coord)) > 1e-6:
                if coord < 0.0:
                    u_opt = -u_opt
                break

        # Final inlier pass on refined cylinder (within axial span of contiguous run + small margin)
        contig_proj = (sub_pts[contig] - c_opt[None, :]) @ u_opt
        s_lo_ref, s_hi_ref = float(contig_proj.min()) - 0.05, float(contig_proj.max()) + 0.05

        diff_all = sub_pts - c_opt[None, :]
        proj_all = diff_all @ u_opt
        perp_all = diff_all - np.outer(proj_all, u_opt)
        r_dist_all = np.linalg.norm(perp_all, axis=1)
        radial_err = np.abs(r_dist_all - r_opt)
        final_mask = (
            (radial_err <= distance_threshold_m)
            & (proj_all >= s_lo_ref)
            & (proj_all <= s_hi_ref)
        )
        final_local = np.nonzero(final_mask)[0]
        if len(final_local) < min_inliers:
            break

        inl_proj = proj_all[final_local]
        s_min, s_max = float(inl_proj.min()), float(inl_proj.max())
        length_m = s_max - s_min
        if length_m < min_length_m:
            # Consume tiny noisy patch and continue
            active = np.delete(active, final_local)
            continue

        start_pt = c_opt + s_min * u_opt
        end_pt = c_opt + s_max * u_opt
        errs = radial_err[final_local]
        rmse_mm = float(math.sqrt(float(np.mean(errs ** 2)))) * 1000.0
        p95_mm = float(np.percentile(errs, 95)) * 1000.0

        # Estimate circumferential angular coverage (detects single-sided partial scans)
        e1, e2 = _orthonormal_basis(u_opt)
        inl_perp = perp_all[final_local]
        angles = np.arctan2(inl_perp @ e2, inl_perp @ e1)  # [-pi, pi]
        bins = np.floor((angles + math.pi) / (2.0 * math.pi) * 36.0).astype(int) % 36
        angular_cov_deg = float(len(np.unique(bins))) * 10.0

        cylinders.append(
            FittedCylinder(
                geometry=CylinderSegment3D(
                    start=Point3D(x=float(start_pt[0]), y=float(start_pt[1]), z=float(start_pt[2])),
                    end=Point3D(x=float(end_pt[0]), y=float(end_pt[1]), z=float(end_pt[2])),
                    radius_m=float(r_opt),
                ),
                inlier_indices=active[final_local],
                inlier_count=int(len(final_local)),
                radial_rmse_mm=rmse_mm,
                p95_radial_err_mm=p95_mm,
                angular_coverage_deg=angular_cov_deg,
            )
        )
        active = np.delete(active, final_local)

    return cylinders, active
