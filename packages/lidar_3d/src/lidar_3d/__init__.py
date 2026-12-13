"""Phase 2A 3D LiDAR perception: ingestion (.ply/.las/.xyz), preprocessing, SE(3) ICP
registration, RANSAC plane/cylinder fitting, DesignGraph correspondence & scan-to-audit pipeline."""
from __future__ import annotations

from .correspondence import AmbiguousCylinder, CorrespondenceResult, CylinderMatch, match_cylinders_to_design
from .fitting import FittedCylinder, FittedPlane, extract_cylinders_ransac, extract_planes_ransac
from .io import PointCloud, load_point_cloud, write_las, write_ply
from .pipeline import LidarPipelineResult, run_lidar_scan_pipeline
from .preprocess import (
    detect_storey_elevations,
    estimate_normals,
    statistical_outlier_removal,
    voxel_downsample,
)
from .registration import RegistrationResult, register_icp, sample_design_surface_points, solve_rigid_svd

__all__ = [
    "AmbiguousCylinder",
    "CorrespondenceResult",
    "CylinderMatch",
    "FittedCylinder",
    "FittedPlane",
    "LidarPipelineResult",
    "PointCloud",
    "RegistrationResult",
    "detect_storey_elevations",
    "estimate_normals",
    "extract_cylinders_ransac",
    "extract_planes_ransac",
    "load_point_cloud",
    "match_cylinders_to_design",
    "register_icp",
    "run_lidar_scan_pipeline",
    "sample_design_surface_points",
    "solve_rigid_svd",
    "statistical_outlier_removal",
    "voxel_downsample",
    "write_las",
    "write_ply",
]
