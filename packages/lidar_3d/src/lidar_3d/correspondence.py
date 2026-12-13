"""Spatial correspondence matching fitted 3D LiDAR cylinders to DesignGraph pipe assets,
with explicit ambiguity detection and optimal one-to-one Hungarian assignment."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Tuple

import numpy as np
from scipy.optimize import linear_sum_assignment

from core_bim.graph import AssetIdentityGraph, DesignAsset
from geometry.distances import cylinder_axial_overlap, lateral_offset_on_overlap_mm
from geometry.primitives import CylinderSegment3D

from .fitting import FittedCylinder


@dataclass(frozen=True)
class CylinderMatch:
    fitted_index: int
    asset_id: str
    lateral_offset_mm: float
    overlap_m: float
    radius_diff_mm: float
    cost: float


@dataclass(frozen=True)
class AmbiguousCylinder:
    fitted_index: int
    candidate_asset_ids: List[str]
    candidate_costs: Dict[str, float]


@dataclass(frozen=True)
class CorrespondenceResult:
    matches: List[CylinderMatch]
    ambiguous: List[AmbiguousCylinder]
    unmatched_fitted_indices: List[int]
    unmatched_design_asset_ids: List[str]


def _design_cyl_in_world(asset: DesignAsset, graph: AssetIdentityGraph) -> CylinderSegment3D:
    assert isinstance(asset.geometry, CylinderSegment3D)
    _, tf = graph.frames.transform_to_root(asset.coordinate_frame)
    return CylinderSegment3D(
        start=tf.apply_point(asset.geometry.start),
        end=tf.apply_point(asset.geometry.end),
        radius_m=asset.geometry.radius_m,
    )


def match_cylinders_to_design(
    fitted_cylinders_world: List[FittedCylinder],
    graph: AssetIdentityGraph,
    max_match_lateral_mm: float = 350.0,
    min_overlap_m: float = 0.05,
    min_obs_coverage: float = 0.25,
    min_axis_cos: float = 0.90,
    ambiguity_margin_mm: float = 40.0,
) -> CorrespondenceResult:
    """Match world-frame fitted cylinders against active `DesignGraph` pipe_run assets.

    - Enforces finite axial overlap, axis alignment, radius plausibility, and lateral proximity.
    - Explicitly flags ambiguous cylinders (two+ candidates within `ambiguity_margin_mm`)
      instead of arbitrarily guessing.
    - Uses Hungarian optimal assignment (`linear_sum_assignment`) for unambiguous candidates.
    """
    design = graph.active_design()
    design_pipes = [
        a
        for a in design.assets
        if a.asset_type == "pipe_run" and isinstance(a.geometry, CylinderSegment3D)
    ]
    if not fitted_cylinders_world or not design_pipes:
        return CorrespondenceResult(
            matches=[],
            ambiguous=[],
            unmatched_fitted_indices=list(range(len(fitted_cylinders_world))),
            unmatched_design_asset_ids=[a.asset_id for a in design_pipes],
        )

    design_world = {a.asset_id: _design_cyl_in_world(a, graph) for a in design_pipes}
    design_ids = [a.asset_id for a in design_pipes]

    # Collect all plausible candidates for each fitted cylinder
    candidates_per_fit: Dict[int, List[Tuple[str, float, float, float, float]]] = {}
    ambiguous: List[AmbiguousCylinder] = []
    ambiguous_fit_indices: set[int] = set()

    for fi, fc in enumerate(fitted_cylinders_world):
        cands: List[Tuple[str, float, float, float, float]] = []
        for aid in design_ids:
            dc = design_world[aid]
            overlap_m, _, obs_cov, axis_cos = cylinder_axial_overlap(dc, fc.geometry)
            if overlap_m < min_overlap_m or obs_cov < min_obs_coverage or axis_cos < min_axis_cos:
                continue
            r_diff_m = abs(fc.geometry.radius_m - dc.radius_m)
            if r_diff_m > max(0.035, 0.40 * dc.radius_m):
                continue
            lat_mm, _, _ = lateral_offset_on_overlap_mm(dc, fc.geometry)
            if lat_mm > max_match_lateral_mm:
                continue
            cost = lat_mm + 200.0 * r_diff_m
            cands.append((aid, cost, lat_mm, overlap_m, r_diff_m * 1000.0))

        cands.sort(key=lambda item: item[1])
        if len(cands) >= 2 and (cands[1][1] - cands[0][1]) <= ambiguity_margin_mm:
            ambiguous.append(
                AmbiguousCylinder(
                    fitted_index=fi,
                    candidate_asset_ids=[c[0] for c in cands],
                    candidate_costs={c[0]: round(c[1], 3) for c in cands},
                )
            )
            ambiguous_fit_indices.add(fi)
        elif cands:
            candidates_per_fit[fi] = cands

    # Solve optimal one-to-one assignment WITH explicit "unmatched" dummy columns so two
    # collinear fragments competing for Pipe A are NEVER forced onto a distant Pipe B!
    unambig_fit_indices = sorted(candidates_per_fit.keys())
    matches: List[CylinderMatch] = []
    matched_fit: set[int] = set()
    matched_design: set[str] = set()

    if unambig_fit_indices:
        huge = 1e9
        n_rows = len(unambig_fit_indices)
        n_des = len(design_ids)
        cost_matrix = np.full((n_rows, n_des + n_rows), huge, dtype=np.float64)
        lookup: Dict[Tuple[int, int], Tuple[float, float, float, float]] = {}
        d_index = {aid: j for j, aid in enumerate(design_ids)}

        for row_i, fi in enumerate(unambig_fit_indices):
            cands = candidates_per_fit[fi]
            best_aid, best_cost = cands[0][0], cands[0][1]
            best_diam_mm = 2000.0 * design_world[best_aid].radius_m
            # Scale the explicit unmatched gate to pipe diameter (max(25 mm, 0.5 * OD)):
            # protects dense small-bore service racks (e.g. 60 mm OD pipes 80 mm apart) so a second
            # collinear fragment of Pipe A is never forced onto neighboring Pipe B!
            reassignment_margin = max(25.0, 0.5 * best_diam_mm)
            unmatch_cost = min(max_match_lateral_mm, best_cost + reassignment_margin)
            cost_matrix[row_i, n_des + row_i] = unmatch_cost
            for aid, cost, lat_mm, ov_m, r_diff_mm in cands:
                col_j = d_index[aid]
                cost_matrix[row_i, col_j] = cost
                lookup[(row_i, col_j)] = (cost, lat_mm, ov_m, r_diff_mm)

        row_ind, col_ind = linear_sum_assignment(cost_matrix)
        for r_i, c_j in zip(row_ind, col_ind):
            if c_j >= n_des or cost_matrix[r_i, c_j] >= huge * 0.5:
                continue
            fi = unambig_fit_indices[int(r_i)]
            aid = design_ids[int(c_j)]
            cost, lat_mm, ov_m, r_diff_mm = lookup[(int(r_i), int(c_j))]
            matches.append(
                CylinderMatch(
                    fitted_index=fi,
                    asset_id=aid,
                    lateral_offset_mm=lat_mm,
                    overlap_m=ov_m,
                    radius_diff_mm=r_diff_mm,
                    cost=cost,
                )
            )
            matched_fit.add(fi)
            matched_design.add(aid)

    unmatched_fitted = [
        fi
        for fi in range(len(fitted_cylinders_world))
        if fi not in matched_fit and fi not in ambiguous_fit_indices
    ]
    unmatched_design = [aid for aid in design_ids if aid not in matched_design]
    return CorrespondenceResult(
        matches=matches,
        ambiguous=ambiguous,
        unmatched_fitted_indices=unmatched_fitted,
        unmatched_design_asset_ids=unmatched_design,
    )
