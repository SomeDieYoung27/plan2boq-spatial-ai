"""IfcOpenShell IFC4 export and round-trip import verification with persistent GlobalIds.

Notes:
- Persistent IFC GlobalIds are deterministically derived from `asset_id` via UUID5 so
  re-exports preserve exact IFC identities.
- Revit compatibility must be validated and recorded separately in Autodesk Revit;
  passing IfcOpenShell round-trip validation establishes IFC4 schema & geometry integrity only.
"""
from __future__ import annotations

import math
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
from pydantic import BaseModel, ConfigDict

from geometry.primitives import BoxSolid3D, CylinderSegment3D

from .graph import AssetIdentityGraph, AssetType, DesignAsset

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
    """Export active DesignGraph to a schema-valid IFC4 file using IfcOpenShell API."""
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
        ifcopenshell.api.run("spatial.assign_container", model, relating_structure=storeys[asset.level_id], products=[elem])

        # Create exact parametric extruded solid representation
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
            mat = np.array(
                [
                    [c, -s, 0.0, geom.center.x],
                    [s, c, 0.0, geom.center.y],
                    [0.0, 0.0, 1.0, geom.center.z - 0.5 * geom.size_z],
                    [0.0, 0.0, 0.0, 1.0],
                ],
                dtype=np.float64,
            )
            ifcopenshell.api.run("geometry.edit_object_placement", model, product=elem, matrix=mat)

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
            rot = _z_axis_rotation_matrix(axis)
            mat = np.eye(4, dtype=np.float64)
            mat[:3, :3] = rot
            mat[:3, 3] = [geom.start.x, geom.start.y, geom.start.z]
            ifcopenshell.api.run("geometry.edit_object_placement", model, product=elem, matrix=mat)

        # Attach provenance & persistent asset_id property set
        pset = ifcopenshell.api.run("pset.add_pset", model, product=elem, name="Pset_SpatialVerification")
        props: Dict[str, object] = {
            "AssetId": asset.asset_id,
            "AssetType": asset.asset_type,
            "Tag": asset.tag,
            "DesignRevision": design.design_revision,
        }
        if isinstance(geom, CylinderSegment3D):
            props["LengthM"] = round(geom.length_m, 6)
            props["DiameterMM"] = round(geom.diameter_mm, 3)
        elif isinstance(geom, BoxSolid3D):
            props["VolumeM3"] = round(geom.volume(), 6)
        ifcopenshell.api.run("pset.edit_pset", model, pset=pset, properties=props)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    model.write(str(out_path))
    return out_path


class RoundTripElement(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    global_id: str
    ifc_class: str
    asset_id: Optional[str]
    tag: Optional[str]
    design_revision: Optional[str]
    length_m: Optional[float] = None
    diameter_mm: Optional[float] = None
    volume_m3: Optional[float] = None


class IfcRoundTripSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_name: str
    validation_errors: List[str]
    elements: List[RoundTripElement]


def round_trip_read_ifc4(ifc_path: Path) -> IfcRoundTripSummary:
    """Re-open an IFC4 file with IfcOpenShell, validate schema, and recover persistent IDs & geometry."""
    import ifcopenshell
    import ifcopenshell.util.element
    import ifcopenshell.validate

    model = ifcopenshell.open(str(ifc_path))
    logger = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(model, logger)
    errors = [str(item) for item in logger.statements]

    elements: List[RoundTripElement] = []
    for prod in model.by_type("IfcElement"):
        psets = ifcopenshell.util.element.get_psets(prod)
        sv = psets.get("Pset_SpatialVerification", {})
        elements.append(
            RoundTripElement(
                global_id=prod.GlobalId,
                ifc_class=prod.is_a(),
                asset_id=sv.get("AssetId"),
                tag=sv.get("Tag") or prod.Tag,
                design_revision=sv.get("DesignRevision"),
                length_m=sv.get("LengthM"),
                diameter_mm=sv.get("DiameterMM"),
                volume_m3=sv.get("VolumeM3"),
            )
        )
    return IfcRoundTripSummary(
        schema_name=model.schema,
        validation_errors=errors,
        elements=elements,
    )
