"""Real IfcOpenShell IFC4/IFC2x3 ingestion into strict 3-graph DesignGraph + EvidenceStore.

Handles independently authored IFC files from Revit, Tekla, Navisworks, BlenderBIM, etc.:
- Automatic IFC project length unit scaling (mm, cm, ft, in -> strict SI metres)
- Nested `IfcObjectPlacement` composition into project `"world"` frame
- Dual geometry extraction:
  1. Exact parametric extraction for `IfcExtrudedAreaSolid` (`IfcCircleProfileDef` -> `CylinderSegment3D`,
     `IfcRectangleProfileDef` -> `BoxSolid3D`)
  2. General `ifcopenshell.geom` tessellation fallback for `IfcFacetedBrep`, `IfcTriangulatedFaceSet`,
     `IfcSweptDiskSolid`, `IfcBooleanClippingResult`, and arbitrary complex MEP/equipment meshes
- Preserves persistent `asset_id` (`Pset_SpatialVerification.AssetId` when present, else `ifc-<GlobalId>`)
- Extracts `PropertyClaim`s from IFC `Qto_*` base quantities and geometry with explicit `Evidence` provenance
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from geometry.frames import CoordinateFrame, FrameRegistry
from geometry.primitives import BoxSolid3D, CylinderSegment3D, Geometry3D, Point3D

from .evidence import Evidence, EvidenceStore
from .graph import (
    AssetIdentityGraph,
    AssetType,
    DesignAsset,
    DesignGraph,
    LevelDef,
    PropertyClaim,
)

# Map standard IFC4 / IFC2x3 entity classes into Archetype A AssetType
_ASSET_TYPE_BY_IFC_CLASS: Dict[str, AssetType] = {
    "IfcPipeSegment": "pipe_run",
    "IfcFlowSegment": "pipe_run",
    "IfcPipeFitting": "elbow",
    "IfcValve": "valve",
    "IfcPump": "pump",
    "IfcUnitaryEquipment": "equipment",
    "IfcChiller": "equipment",
    "IfcBoiler": "equipment",
    "IfcCoil": "equipment",
    "IfcHeatExchanger": "equipment",
    "IfcTank": "equipment",
    "IfcAirTerminalBox": "equipment",
    "IfcFlowMovingDevice": "equipment",
    "IfcEnergyConversionDevice": "equipment",
    "IfcElectricDistributionBoard": "switchgear",
    "IfcSwitchingDevice": "switchgear",
    "IfcTransformer": "switchgear",
    "IfcProtectiveDevice": "switchgear",
    "IfcCableCarrierSegment": "cable_tray",
    "IfcCableSegment": "cable_tray",
    "IfcDuctSegment": "duct",
    "IfcSlab": "slab",
    "IfcWall": "wall",
    "IfcWallStandardCase": "wall",
    "IfcOpeningElement": "penetration",
    "IfcSpace": "room",
}


class IfcIngestReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_file: str
    ifc_schema: str
    unit_scale_to_m: float
    total_ifc_elements: int
    ingested_assets: int
    skipped_elements: List[str] = Field(default_factory=list)
    validation_errors: List[str] = Field(default_factory=list)


def _extract_parametric_geometry(
    prod: object,
    unit_scale: float,
) -> Optional[Geometry3D]:
    """Exact world-frame geometry extraction for IfcExtrudedAreaSolid (circles & rectangles)."""
    import ifcopenshell.util.placement

    if getattr(prod, "ObjectPlacement", None) is None or getattr(prod, "Representation", None) is None:
        return None
    body = next(
        (r for r in prod.Representation.Representations if r.RepresentationIdentifier == "Body"),
        None,
    )
    if body is None or not body.Items:
        return None

    solid = body.Items[0]
    if not solid.is_a("IfcExtrudedAreaSolid"):
        return None

    placement = ifcopenshell.util.placement.get_local_placement(prod.ObjectPlacement)
    solid_pos = (
        ifcopenshell.util.placement.get_axis2placement(solid.Position)
        if solid.Position is not None
        else np.eye(4, dtype=np.float64)
    )
    full = placement @ solid_pos
    origin_m = full[:3, 3] * unit_scale

    dir_ratios = np.asarray(solid.ExtrudedDirection.DirectionRatios, dtype=np.float64)
    dir_norm = float(np.linalg.norm(dir_ratios))
    if dir_norm <= 1e-12:
        return None
    w_axis = full[:3, :3] @ (dir_ratios / dir_norm)
    w_axis_norm = float(np.linalg.norm(w_axis))
    if w_axis_norm <= 1e-12:
        return None
    w_axis = w_axis / w_axis_norm

    depth_m = float(solid.Depth) * unit_scale
    if depth_m <= 1e-6:
        return None

    profile = solid.SweptArea
    if profile.is_a("IfcCircleProfileDef"):
        radius_m = float(profile.Radius) * unit_scale
        if radius_m <= 1e-6:
            return None
        end_m = origin_m + w_axis * depth_m
        return CylinderSegment3D(
            start=Point3D(x=float(origin_m[0]), y=float(origin_m[1]), z=float(origin_m[2])),
            end=Point3D(x=float(end_m[0]), y=float(end_m[1]), z=float(end_m[2])),
            radius_m=radius_m,
        )

    if profile.is_a("IfcRectangleProfileDef"):
        sx = float(profile.XDim) * unit_scale
        sy = float(profile.YDim) * unit_scale
        sz = depth_m
        if sx <= 1e-6 or sy <= 1e-6 or sz <= 1e-6:
            return None
        # Compute world center (midway along extrusion axis) and yaw from local X axis
        center_m = origin_m + w_axis * (0.5 * sz)
        # Only use direct BoxSolid3D when extrusion axis is vertical; otherwise fall back to tessellation
        if abs(abs(float(w_axis[2])) - 1.0) < 1e-3:
            local_x_world = full[:3, 0]
            yaw = math.atan2(float(local_x_world[1]), float(local_x_world[0]))
            return BoxSolid3D(
                center=Point3D(x=float(center_m[0]), y=float(center_m[1]), z=float(center_m[2])),
                size_x=sx,
                size_y=sy,
                size_z=sz,
                yaw_rad=yaw,
            )
    return None


def _extract_tessellated_geometry(
    prod: object,
    asset_type: AssetType,
    geom_settings: object,
) -> Optional[Geometry3D]:
    """General fallback via ifcopenshell.geom tessellation (already outputs SI metres in world coords)."""
    import ifcopenshell.geom

    try:
        shape = ifcopenshell.geom.create_shape(geom_settings, prod)
    except Exception:
        return None

    verts = np.asarray(shape.geometry.verts, dtype=np.float64).reshape(-1, 3)
    if len(verts) < 3 or not np.all(np.isfinite(verts)):
        return None

    mins = verts.min(axis=0)
    maxs = verts.max(axis=0)
    spans = maxs - mins

    # For pipe segments with complex geometry (e.g., IfcSweptDiskSolid / Brep), fit principal axis cylinder
    if asset_type == "pipe_run":
        centered = verts - verts.mean(axis=0)
        cov = np.cov(centered.T)
        eigvals, eigvecs = np.linalg.eigh(cov)
        axis = eigvecs[:, int(np.argmax(eigvals))]
        axis = axis / np.linalg.norm(axis)
        proj = centered @ axis
        lo, hi = float(proj.min()), float(proj.max())
        length_m = hi - lo
        perp = centered - np.outer(proj, axis)
        radii = np.linalg.norm(perp, axis=1)
        radius_m = float(np.median(radii))
        if length_m > 1e-4 and radius_m > 1e-4:
            mean_pt = verts.mean(axis=0)
            start_pt = mean_pt + axis * lo
            end_pt = mean_pt + axis * hi
            return CylinderSegment3D(
                start=Point3D(x=float(start_pt[0]), y=float(start_pt[1]), z=float(start_pt[2])),
                end=Point3D(x=float(end_pt[0]), y=float(end_pt[1]), z=float(end_pt[2])),
                radius_m=radius_m,
            )

    # BoxSolid3D bounding envelope (clamp tiny degenerate thickness to 1 mm if planar)
    sx = max(float(spans[0]), 0.001)
    sy = max(float(spans[1]), 0.001)
    sz = max(float(spans[2]), 0.001)
    center = 0.5 * (mins + maxs)
    return BoxSolid3D(
        center=Point3D(x=float(center[0]), y=float(center[1]), z=float(center[2])),
        size_x=sx,
        size_y=sy,
        size_z=sz,
    )


def _find_storey_id(prod: object, storey_map: Dict[str, str], default_level_id: str) -> str:
    import ifcopenshell.util.element

    container = ifcopenshell.util.element.get_container(prod)
    if container is not None and getattr(container, "GlobalId", None) in storey_map:
        return storey_map[container.GlobalId]
    return default_level_id


def ingest_ifc4_to_graph(
    ifc_path: Path,
    project_id: Optional[str] = None,
    design_revision: str = "IFC-REV-1",
    source_id: Optional[str] = None,
    validate_schema: bool = True,
    uncertainty_mm: float = 1.0,
) -> Tuple[AssetIdentityGraph, IfcIngestReport]:
    """Ingest an independently authored IFC4/IFC2x3 file into a validated AssetIdentityGraph."""
    import ifcopenshell
    import ifcopenshell.geom
    import ifcopenshell.util.element
    import ifcopenshell.util.unit
    import ifcopenshell.validate

    ifc_path = Path(ifc_path)
    model = ifcopenshell.open(str(ifc_path))
    unit_scale = float(ifcopenshell.util.unit.calculate_unit_scale(model))
    if not math.isfinite(unit_scale) or unit_scale <= 0.0:
        unit_scale = 1.0

    validation_errors: List[str] = []
    if validate_schema:
        logger = ifcopenshell.validate.json_logger()
        ifcopenshell.validate.validate(model, logger)
        validation_errors = [str(s) for s in logger.statements]

    projects = model.by_type("IfcProject")
    resolved_project_id = (
        project_id
        or (projects[0].Name if projects and projects[0].Name else None)
        or ifc_path.stem
    )
    resolved_source_id = source_id or ifc_path.name
    ev_id = f"ev-ifc-{ifc_path.stem}-{design_revision}".replace(" ", "_")

    # Extract levels from IfcBuildingStorey (sorted by elevation)
    storeys = model.by_type("IfcBuildingStorey")
    levels: List[LevelDef] = []
    storey_map: Dict[str, str] = {}
    if storeys:
        sorted_storeys = sorted(
            storeys, key=lambda s: float(s.Elevation) if s.Elevation is not None else 0.0
        )
        for idx, st in enumerate(sorted_storeys):
            lid = f"L{idx}-{st.GlobalId[:8]}"
            elev_m = (float(st.Elevation) * unit_scale) if st.Elevation is not None else 0.0
            levels.append(LevelDef(level_id=lid, name=st.Name or f"Level {idx}", elevation_m=elev_m))
            storey_map[st.GlobalId] = lid
    else:
        levels.append(LevelDef(level_id="L0-default", name="Default Level", elevation_m=0.0))
    default_level_id = levels[0].level_id

    ev = Evidence(
        evidence_id=ev_id,
        source_type="ifc",
        source_id=resolved_source_id,
        source_revision=design_revision,
        extraction_method="ifc_parser",
        confidence=0.98,
        uncertainty_mm=uncertainty_mm,
        coordinate_frame="world",
        timestamp=datetime.now(timezone.utc),
        status="active",
    )
    store = EvidenceStore(items=[ev])
    frames = FrameRegistry(
        frames=[CoordinateFrame(frame_id="world", parent_frame_id=None, description="IFC project world frame (m)")]
    )

    geom_settings = ifcopenshell.geom.settings()
    geom_settings.set("use-world-coords", True)

    assets: List[DesignAsset] = []
    skipped: List[str] = []
    seen_asset_ids: set[str] = set()
    ifc_elements = list(model.by_type("IfcElement"))

    for prod in ifc_elements:
        ifc_cls = prod.is_a()
        asset_type = _ASSET_TYPE_BY_IFC_CLASS.get(ifc_cls)
        if asset_type is None:
            skipped.append(f"{ifc_cls}:{prod.GlobalId} (unmapped class)")
            continue

        psets = ifcopenshell.util.element.get_psets(prod)
        sv_pset = psets.get("Pset_SpatialVerification", {})
        qtos = ifcopenshell.util.element.get_psets(prod, qtos_only=True)

        asset_id = str(sv_pset.get("AssetId") or f"ifc-{prod.GlobalId}")
        if asset_id in seen_asset_ids:
            asset_id = f"{asset_id}-{prod.id()}"
        seen_asset_ids.add(asset_id)

        tag = str(sv_pset.get("Tag") or getattr(prod, "Tag", None) or prod.Name or prod.GlobalId[:8])
        level_id = _find_storey_id(prod, storey_map, default_level_id)

        geom = _extract_parametric_geometry(prod, unit_scale)
        if geom is None:
            geom = _extract_tessellated_geometry(prod, asset_type, geom_settings)
        if geom is None:
            skipped.append(f"{ifc_cls}:{prod.GlobalId} (no extractable 3D geometry)")
            continue

        claims: List[PropertyClaim] = []
        if isinstance(geom, CylinderSegment3D):
            # Prefer explicit Qto Length if present and positive, else exact geometry length
            qto_len = None
            for qdata in qtos.values():
                if isinstance(qdata, dict) and qdata.get("Length") is not None:
                    cand = float(qdata["Length"]) * unit_scale
                    if cand > 1e-4:
                        qto_len = cand
                        break
            length_m = qto_len if qto_len is not None else geom.length_m
            claims.append(
                PropertyClaim(
                    claim_id=f"clm-{asset_id}-len",
                    property_name="length_m",
                    value=round(length_m, 6),
                    unit="m",
                    origin="measured",
                    evidence_id=ev_id,
                )
            )
            claims.append(
                PropertyClaim(
                    claim_id=f"clm-{asset_id}-dia",
                    property_name="diameter_mm",
                    value=round(geom.diameter_mm, 3),
                    unit="mm",
                    origin="measured",
                    evidence_id=ev_id,
                )
            )
        elif isinstance(geom, BoxSolid3D):
            claims.append(
                PropertyClaim(
                    claim_id=f"clm-{asset_id}-vol",
                    property_name="volume_m3",
                    value=round(geom.volume(), 6),
                    unit="m3",
                    origin="derived",
                    evidence_id=ev_id,
                )
            )

        meta: Dict[str, str] = {"ifc_class": ifc_cls, "ifc_global_id": str(prod.GlobalId)}
        if prod.Name:
            meta["ifc_name"] = str(prod.Name)

        assets.append(
            DesignAsset(
                asset_id=asset_id,
                asset_type=asset_type,
                tag=tag,
                level_id=level_id,
                coordinate_frame="world",
                geometry=geom,
                claims=claims,
                metadata=meta,
            )
        )

    design = DesignGraph(
        project_id=resolved_project_id,
        design_revision=design_revision,
        is_approved_baseline=True,
        levels=levels,
        assets=assets,
    )
    graph = AssetIdentityGraph(
        project_id=resolved_project_id,
        frames=frames,
        evidence_store=store,
        design_revisions=[design],
        active_design_revision=design_revision,
    )
    report = IfcIngestReport(
        source_file=str(ifc_path.name),
        ifc_schema=model.schema,
        unit_scale_to_m=unit_scale,
        total_ifc_elements=len(ifc_elements),
        ingested_assets=len(assets),
        skipped_elements=skipped,
        validation_errors=validation_errors,
    )
    return graph, report
