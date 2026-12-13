"""Deterministic LiDAR preprocessing: voxel downsampling, statistical outlier removal,
elevation-histogram storey slicing, and k-NN PCA surface normal estimation."""
from __future__ import annotations

from typing import List, Optional, Tuple

import numpy as np
from scipy.spatial import cKDTree


def voxel_downsample(points: np.ndarray, voxel_size_m: float = 0.02) -> np.ndarray:
    """Deterministic centroid-averaging voxel grid filter (exact NumPy integer hashing)."""
    pts = np.asarray(points, dtype=np.float64)
    if len(pts) == 0:
        return pts.reshape(0, 3)
    if voxel_size_m <= 0.0:
        raise ValueError("voxel_size_m must be positive")

    grid_idx = np.floor(pts / voxel_size_m).astype(np.int64)
    _, inverse, counts = np.unique(grid_idx, axis=0, return_inverse=True, return_counts=True)
    sums = np.zeros((len(counts), 3), dtype=np.float64)
    np.add.at(sums, inverse, pts)
    return sums / counts[:, None]


def statistical_outlier_removal(
    points: np.ndarray,
    nb_neighbors: int = 16,
    std_ratio: float = 2.0,
) -> Tuple[np.ndarray, np.ndarray]:
    """Remove sparse stray LiDAR outliers whose mean k-NN distance exceeds `mean + std_ratio * std`."""
    pts = np.asarray(points, dtype=np.float64)
    n = len(pts)
    if n == 0:
        return pts.reshape(0, 3), np.zeros(0, dtype=bool)
    k = min(nb_neighbors + 1, n)
    if k <= 2:
        return pts.copy(), np.ones(n, dtype=bool)

    tree = cKDTree(pts)
    dists, _ = tree.query(pts, k=k)
    mean_d = dists[:, 1:].mean(axis=1)
    thresh = float(mean_d.mean() + std_ratio * mean_d.std())
    mask = mean_d <= thresh
    return pts[mask], mask


def estimate_normals(
    points: np.ndarray,
    k: int = 16,
    orient_towards: Optional[np.ndarray] = None,
) -> np.ndarray:
    """Estimate unit surface normals for each point via vectorized k-NN PCA covariance."""
    pts = np.asarray(points, dtype=np.float64)
    n = len(pts)
    if n == 0:
        return np.zeros((0, 3), dtype=np.float64)
    k_eff = min(max(3, k), n)

    tree = cKDTree(pts)
    _, idxs = tree.query(pts, k=k_eff)
    neighbors = pts[idxs]  # (N, k, 3)
    centered = neighbors - neighbors.mean(axis=1, keepdims=True)
    cov = np.einsum("nki,nkj->nij", centered, centered) / float(k_eff)
    _, eigvecs = np.linalg.eigh(cov)
    normals = eigvecs[:, :, 0]  # eigenvector corresponding to smallest eigenvalue
    norms = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = np.divide(normals, np.maximum(norms, 1e-12))

    if orient_towards is not None:
        vp = np.asarray(orient_towards, dtype=np.float64).reshape(1, 3)
        to_vp = vp - pts
        flip = np.sum(normals * to_vp, axis=1) < 0.0
        normals[flip] *= -1.0

    return normals


def detect_storey_elevations(
    points: np.ndarray,
    bin_size_m: float = 0.05,
    min_fraction: float = 0.05,
    min_separation_m: float = 1.8,
) -> List[float]:
    """Detect major horizontal floor/ceiling slab elevations (metres) from Z-density peaks."""
    pts = np.asarray(points, dtype=np.float64)
    if len(pts) == 0:
        return []
    z = pts[:, 2]
    z_min, z_max = float(z.min()), float(z.max())
    if z_max - z_min < bin_size_m:
        return [round(float(z.mean()), 4)]

    edges = np.arange(z_min, z_max + bin_size_m * 1.5, bin_size_m)
    hist, edges = np.histogram(z, bins=edges)
    centers = 0.5 * (edges[:-1] + edges[1:])
    min_count = max(10, int(len(pts) * min_fraction))

    # Pick strongest peaks greedily enforcing minimum vertical separation
    order = np.argsort(hist)[::-1]
    peaks: List[float] = []
    for idx in order:
        if hist[idx] < min_count:
            break
        zc = float(centers[idx])
        if all(abs(zc - p) >= min_separation_m for p in peaks):
            # Refine elevation as median Z of points inside +/- bin_size_m of peak
            band = z[np.abs(z - zc) <= bin_size_m]
            peaks.append(round(float(np.median(band)), 4))
    return sorted(peaks)
