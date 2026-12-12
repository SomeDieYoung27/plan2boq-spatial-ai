"""IfcOpenShell IFC4 export and independent physical geometry round-trip verification.

Key guarantees:
1. Composes every asset's local geometry with its registered coordinate frame transform
   (translation + rotation) into the project root/world frame before writing IFC placements.
2. Persistent IFC GlobalIds are deterministically derived from `asset_id` via UUID5.
3. `round_trip_read_ifc4` independently extracts physical placement, orientation, profile
   dimensions, depth, and volume directly from the IFC `ObjectPlacement` and `Body` solid
   representation — NEVER trusting exporter-authored property sets for geometry verification.
4. Autodesk Revit compatibility must be validated separately in Revit.
"""
from __future__ import annotations

import math
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
from pydantic import BaseModel, ConfigDict

from geometry.primitives import BoxSolid3D, CylinderSegment3D

from .graph import AssetIdentityGraph, AssetType

_GUID_NAMESPACE = uuid.UUID("7f3b8f3c-1c7e-4b3b-9e68-0a9f2d5e6c11")

_IFC_CLASS_BY_ASSET_TYPE: Dict[AssetType, str] = {
    "slab": "IfcSlab",
    "wall": "IfcWall",
    "pipe_run": "IfcPipeSegment",
    "elbow": "IfcPipeFitting",
    "valve": "IfcValve",
    "pump": "IfcPump",
    "equipment": "IfcUnitaryEquipment",
    "penetration": "IfcOpeningElement",
    "switchgear": "IfcElectricDistributionBoard",
    "cable_tray": "IfcCableCarrierSegment",
    "duct": "IfcDuctSegment",
    "room": "IfcSpace",
    "clearance_zone": "IfcSpace",
}


def deterministic_ifc_guid(asset_id: str) -> str:
    """Stable 22-char IFC4 GlobalId derived deterministically from persistent asset_id."""
    import ifcopenshell.guid

    return ifcopenshell.guid.compress(uuid.uuid5(_GUID_NAMESPACE, asset_id).hex)


def _z_axis_rotation_matrix(axis: np.ndarray) -> np.ndarray:
    """Build a right-handed 3x3 rotation matrix whose local +Z maps to unit `axis`."""
    z = axis / np.linalg.norm(axis)
    ref = np.array([0.0, 0.0, 1.0]) if abs(z[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    x = np.cross(ref, z)
    x = x / np.linalg.norm(x)
    y = np.cross(z, x)
    return np.column_stack([x, y, z])


def export_design_to_ifc4(graph: AssetIdentityGraph, out_path: Path) -> Path:
    """Export active DesignGraph to schema-valid IFC4 in world coordinates using IfcOpenShell."""
    import ifcopenshell
    import ifcopenshell.api

    design = graph.active_design()
    model = ifcopenshell.api.run("project.create_file", version="IFC4")
    project = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcProject", name=design.project_id)
    ifcopenshell.api.run("unit.assign_unit", model, length={"is_metric": True, "raw": "METRE"})

    ctx_model = ifcopenshell.api.run("context.add_context", model, context_type="Model")
    body = ifcopenshell.api.run(
        "context.add_context",
        model,
        context_type="Model",
        context_identifier="Body",
        target_view="MODEL_VIEW",
        parent=ctx_model,
    )

    site = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcSite", name="Site")
    building = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuilding", name=design.project_id)
    ifcopenshell.api.run("aggregate.assign_object", model, relating_object=project, products=[site])
    ifcopenshell.api.run("aggregate.assign_object", model, relating_object=site, products=[building])

    storeys: Dict[str, object] = {}
    for lv in design.levels:
        st = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuildingStorey", name=lv.name)
        st.Elevation = float(lv.elevation_m)
        ifcopenshell.api.run("aggregate.assign_object", model, relating_object=building, products=[st])
        storeys[lv.level_id] = st

    for asset in design.assets:
        if asset.asset_type in ("room", "clearance_zone"):
            continue
        ifc_class = _IFC_CLASS_BY_ASSET_TYPE.get(asset.asset_type, "IfcBuildingElementProxy")
        elem = ifcopenshell.api.run("root.create_entity", model, ifc_class=ifc_class, name=asset.tag)
        elem.GlobalId = deterministic_ifc_guid(asset.asset_id)
        elem.Tag = asset.tag
        ifcopenshell.api.run(
            "spatial.assign_container", model, relating_structure=storeys[asset.level_id], products=[elem]
        )

        # Compose registered coordinate frame transform into project root (world) coordinates
        _, frame_to_root = graph.frames.transform_to_root(asset.coordinate_frame)
        frame_mat = frame_to_root.as_matrix()

        geom = asset.geometry
        if isinstance(geom, BoxSolid3D):
            profile = model.create_entity(
                "IfcRectangleProfileDef",
                ProfileType="AREA",
                XDim=float(geom.size_x),
                YDim=float(geom.size_y),
            )
            solid = model.create_entity(
                "IfcExtrudedAreaSolid",
                SweptArea=profile,
                Position=model.create_entity(
                    "IfcAxis2Placement3D",
                    Location=model.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0)),
                ),
                ExtrudedDirection=model.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
                Depth=float(geom.size_z),
            )
            rep = model.create_entity(
                "IfcShapeRepresentation",
                ContextOfItems=body,
                RepresentationIdentifier="Body",
                RepresentationType="SweptSolid",
                Items=[solid],
            )
            ifcopenshell.api.run("geometry.assign_representation", model, product=elem, representation=rep)
            c, s = math.cos(geom.yaw_rad), math.sin(geom.yaw_rad)
            local_mat = np.array(
                [
                    [c, -s, 0.0, geom.center.x],
                    [s, c, 0.0, geom.center.y],
                    [0.0, 0.0, 1.0, geom.center.z - 0.5 * geom.size_z],
                    [0.0, 0.0, 0.0, 1.0],
                ],
                dtype=np.float64,
            )
            world_mat = frame_mat @ local_mat
            ifcopenshell.api.run("geometry.edit_object_placement", model, product=elem, matrix=world_mat)

        elif isinstance(geom, CylinderSegment3D):
            profile = model.create_entity(
                "IfcCircleProfileDef",
                ProfileType="AREA",
                Radius=float(geom.radius_m),
            )
            solid = model.create_entity(
                "IfcExtrudedAreaSolid",
                SweptArea=profile,
                Position=model.create_entity(
                    "IfcAxis2Placement3D",
                    Location=model.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0)),
                ),
                ExtrudedDirection=model.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
                Depth=float(geom.length_m),
            )
            rep = model.create_entity(
                "IfcShapeRepresentation",
                ContextOfItems=body,
                RepresentationIdentifier="Body",
                RepresentationType="SweptSolid",
                Items=[solid],
            )
            ifcopenshell.api.run("geometry.assign_representation", model, product=elem, representation=rep)
            axis = np.array(
                [geom.end.x - geom.start.x, geom.end.y - geom.start.y, geom.end.z - geom.start.z],
                dtype=np.float64,
            )
            local_mat = np.eye(4, dtype=np.float64)
            local_mat[:3, :3] = _z_axis_rotation_matrix(axis)
            local_mat[:3, 3] = [geom.start.x, geom.start.y, geom.start.z]
            world_mat = frame_mat @ local_mat
            ifcopenshell.api.run("geometry.edit_object_placement", model, product=elem, matrix=world_mat)

        # Metadata property set (identity & revision only; geometry is verified directly from IFC solids)
        pset = ifcopenshell.api.run("pset.add_pset", model, product=elem, name="Pset_SpatialVerification")
        ifcopenshell.api.run(
            "pset.edit_pset",
            model,
            pset=pset,
            properties={
                "AssetId": asset.asset_id,
                "AssetType": asset.asset_type,
                "Tag": asset.tag,
                "DesignRevision": design.design_revision,
            },
        )

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    model.write(str(out_path))
    return out_path


class RoundTripElement(BaseModel):
    """Physical geometry & placement recovered independently from IFC representation (not Psets)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    global_id: str
    ifc_class: str
    asset_id: Optional[str]
    tag: Optional[str]
    design_revision: Optional[str]
    world_origin_m: Optional[Tuple[float, float, float]] = None
    world_axis: Optional[Tuple[float, float, float]] = None
    length_m: Optional[float] = None
    diameter_mm: Optional[float] = None
    box_dims_m: Optional[Tuple[float, float, float]] = None
    volume_m3: Optional[float] = None


class IfcRoundTripSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_name: str
    validation_errors: List[str]
    elements: List[RoundTripElement]


def round_trip_read_ifc4(ifc_path: Path) -> IfcRoundTripSummary:
    """Open IFC4, validate schema, and independently recover physical placement & solid geometry."""
    import ifcopenshell
    import ifcopenshell.util.element
    import ifcopenshell.util.placement
    import ifcopenshell.validate

    model = ifcopenshell.open(str(ifc_path))
    logger = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(model, logger)
    errors = [str(item) for item in logger.statements]

    elements: List[RoundTripElement] = []
    for prod in model.by_type("IfcElement"):
        psets = ifcopenshell.util.element.get_psets(prod)
        sv = psets.get("Pset_SpatialVerification", {})

        world_origin_m: Optional[Tuple[float, float, float]] = None
        world_axis: Optional[Tuple[float, float, float]] = None
        length_m: Optional[float] = None
        diameter_mm: Optional[float] = None
        box_dims_m: Optional[Tuple[float, float, float]] = None
        volume_m3: Optional[float] = None

        if prod.ObjectPlacement is not None and prod.Representation is not None:
            placement = ifcopenshell.util.placement.get_local_placement(prod.ObjectPlacement)
            body = next(
                (r for r in prod.Representation.Representations if r.RepresentationIdentifier == "Body"),
                None,
            )
            if body is not None and body.Items:
                solid = body.Items[0]
                if solid.is_a("IfcExtrudedAreaSolid"):
                    solid_pos = (
                        ifcopenshell.util.placement.get_axis2placement(solid.Position)
                        if solid.Position is not None
                        else np.eye(4)
                    )
                    full = placement @ solid_pos
                    world_origin_m = (
                        round(float(full[0, 3]), 6),
                        round(float(full[1, 3]), 6),
                        round(float(full[2, 3]), 6),
                    )
                    dir_ratios = np.asarray(solid.ExtrudedDirection.DirectionRatios, dtype=np.float64)
                    dir_ratios = dir_ratios / np.linalg.norm(dir_ratios)
                    w_axis = full[:3, :3] @ dir_ratios
                    w_axis = w_axis / np.linalg.norm(w_axis)
                    world_axis = (
                        round(float(w_axis[0]), 6),
                        round(float(w_axis[1]), 6),
                        round(float(w_axis[2]), 6),
                    )
                    depth = float(solid.Depth)
                    profile = solid.SweptArea
                    if profile.is_a("IfcCircleProfileDef"):
                        radius = float(profile.Radius)
                        length_m = round(depth, 6)
                        diameter_mm = round(2000.0 * radius, 3)
                        volume_m3 = round(math.pi * radius * radius * depth, 6)
                    elif profile.is_a("IfcRectangleProfileDef"):
                        xdim = float(profile.XDim)
                        ydim = float(profile.YDim)
                        box_dims_m = (round(xdim, 6), round(ydim, 6), round(depth, 6))
                        volume_m3 = round(xdim * ydim * depth, 6)

        elements.append(
            RoundTripElement(
                global_id=prod.GlobalId,
                ifc_class=prod.is_a(),
                asset_id=sv.get("AssetId"),
                tag=sv.get("Tag") or prod.Tag,
                design_revision=sv.get("DesignRevision"),
                world_origin_m=world_origin_m,
                world_axis=world_axis,
                length_m=length_m,
                diameter_mm=diameter_mm,
                box_dims_m=box_dims_m,
                volume_m3=volume_m3,
            )
        )
    return IfcRoundTripSummary(
        schema_name=model.schema,
        validation_errors=errors,
        elements=elements,
    )
