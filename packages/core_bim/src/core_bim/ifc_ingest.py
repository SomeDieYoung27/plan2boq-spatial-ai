"""Real IfcOpenShell IFC4/IFC2x3 ingestion into strict 3-graph DesignGraph + EvidenceStore.

Phase 1.1 upgrades:
- Composes full placement hierarchy: ObjectPlacement @ Solid.Position @ SweptArea.Position (2D profile offset!)
- Reads explicit IFC quantity units (`IfcQuantityLength.Unit`) before falling back to project length units
- Preserves BOTH geometric length claims AND IFC Qto length claims separately so disagreements
  surface as conflicts / quarantined quantities rather than being silently overwritten
- Classifies `geometry_quality` ∈ {exact_parametric, exact_mesh, fitted_primitive, bounding_envelope, assumed}
- Uploaded IFCs default to `is_approved_baseline=False` (never auto-blessed as approved baseline)
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Literal, Optional, Tuple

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

GeometryQuality = Literal[
    "exact_parametric",
    "exact_mesh",
    "fitted_primitive",
    "bounding_envelope",
    "assumed",
]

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

_SI_PREFIX_SCALE: Dict[Optional[str], float] = {
    None: 1.0,
    "MILLI": 1e-3,
    "CENTI": 1e-2,
    "DECI": 1e-1,
    "KILO": 1e3,
    "MICRO": 1e-6,
}

_IMPERIAL_LENGTH_TO_M: Dict[str, float] = {
    "FOOT": 0.3048,
    "FEET": 0.3048,
    "FT": 0.3048,
    "INCH": 0.0254,
    "INCHES": 0.0254,
    "IN": 0.0254,
    "YARD": 0.9144,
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


def _ifc_unit_to_metres(unit_entity: object, default_project_scale: float) -> float:
    """Resolve an explicit IFC length unit entity into a multiplier to SI metres."""
    if unit_entity is None:
        return default_project_scale
    if unit_entity.is_a("IfcSIUnit"):
        name = (getattr(unit_entity, "Name", None) or "").upper()
        prefix = getattr(unit_entity, "Prefix", None)
        if name == "METRE":
            return _SI_PREFIX_SCALE.get(prefix.upper() if prefix else None, default_project_scale)
    if unit_entity.is_a("IfcConversionBasedUnit"):
        name = (getattr(unit_entity, "Name", None) or "").upper()
        if name in _IMPERIAL_LENGTH_TO_M:
            return _IMPERIAL_LENGTH_TO_M[name]
        cf = getattr(unit_entity, "ConversionFactor", None)
        if cf is not None and getattr(cf, "ValueComponent", None) is not None:
            factor_val = float(cf.ValueComponent.wrappedValue)
            base_scale = _ifc_unit_to_metres(getattr(cf, "UnitComponent", None), 1.0)
            return factor_val * base_scale
    return default_project_scale


def _profile_2d_placement_matrix(profile: object) -> np.ndarray:
    """Build 4x4 homogeneous transform for IfcParameterizedProfileDef.Position (IfcAxis2Placement2D)."""
    mat = np.eye(4, dtype=np.float64)
    pos = getattr(profile, "Position", None)
    if pos is None:
        return mat
    loc = getattr(pos, "Location", None)
    if loc is not None and getattr(loc, "Coordinates", None):
        coords = list(loc.Coordinates)
        mat[0, 3] = float(coords[0]) if len(coords) > 0 else 0.0
        mat[1, 3] = float(coords[1]) if len(coords) > 1 else 0.0
    ref_dir = getattr(pos, "RefDirection", None)
    if ref_dir is not None and getattr(ref_dir, "DirectionRatios", None):
        dr = list(ref_dir.DirectionRatios)
        rx = float(dr[0]) if len(dr) > 0 else 1.0
        ry = float(dr[1]) if len(dr) > 1 else 0.0
        n = math.hypot(rx, ry)
        if n > 1e-12:
            c, s = rx / n, ry / n
            mat[0, 0], mat[0, 1] = c, -s
            mat[1, 0], mat[1, 1] = s, c
    return mat


def _extract_parametric_geometry(
    prod: object,
    unit_scale: float,
) -> Optional[Tuple[Geometry3D, GeometryQuality]]:
    """Exact world-frame geometry extraction composing Object @ Solid @ Profile placements."""
    import ifcopenshell.util.placement

    if getattr(prod, "ObjectPlacement", None) is None or getattr(prod, "Representation", None) is None:
        return None
    body = next(
        (r for r in prod.Representation.Representations if r.RepresentationIdentifier == "Body"),
        None,
    )
    if body is None or not body.Items or len(body.Items) != 1:
        # Multi-item bodies fall through to full tessellation so nothing is silently dropped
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
    profile = solid.SweptArea
    profile_pos = _profile_2d_placement_matrix(profile)

    # Full transform chain: ObjectPlacement @ SolidPosition @ Profile2DPosition
    full = placement @ solid_pos @ profile_pos
    origin_m = full[:3, 3] * unit_scale

    # Extrusion direction is defined in SolidPosition frame (not profile 2D frame).
    # A right cylinder / rectangular prism requires ExtrudedDirection perpendicular to the
    # 2D profile plane (local +Z / -Z); oblique sweeps (e.g. (0.6, 0, 0.8)) have sheared
    # non-perpendicular end caps and MUST fall through to exact mesh tessellation instead of
    # being misclassified as `exact_parametric`.
    solid_world = placement @ solid_pos
    dir_ratios = np.asarray(solid.ExtrudedDirection.DirectionRatios, dtype=np.float64)
    dir_norm = float(np.linalg.norm(dir_ratios))
    if dir_norm <= 1e-12:
        return None
    local_dir = dir_ratios / dir_norm
    sin_oblique = math.sqrt(max(0.0, 1.0 - min(1.0, float(local_dir[2]) ** 2)))
    w_axis = solid_world[:3, :3] @ local_dir
    w_axis_norm = float(np.linalg.norm(w_axis))
    if w_axis_norm <= 1e-12:
        return None
    w_axis = w_axis / w_axis_norm

    depth_m = float(solid.Depth) * unit_scale
    if depth_m <= 1e-6:
        return None

    # Dimensional error budget for classifying a swept solid as an exact right primitive:
    # oblique end-cap overhang must be <= 0.5 mm; otherwise fall back to world-space mesh tessellation.
    max_oblique_overhang_m = 0.0005

    if profile.is_a("IfcCircleProfileDef"):
        radius_m = float(profile.Radius) * unit_scale
        if radius_m <= 1e-6:
            return None
        if radius_m * sin_oblique > max_oblique_overhang_m:
            return None
        end_m = origin_m + w_axis * depth_m
        return (
            CylinderSegment3D(
                start=Point3D(x=float(origin_m[0]), y=float(origin_m[1]), z=float(origin_m[2])),
                end=Point3D(x=float(end_m[0]), y=float(end_m[1]), z=float(end_m[2])),
                radius_m=radius_m,
            ),
            "exact_parametric",
        )

    if profile.is_a("IfcRectangleProfileDef"):
        sx = float(profile.XDim) * unit_scale
        sy = float(profile.YDim) * unit_scale
        sz = depth_m
        if sx <= 1e-6 or sy <= 1e-6 or sz <= 1e-6:
            return None
        if 0.5 * math.hypot(sx, sy) * sin_oblique > max_oblique_overhang_m:
            return None
        center_m = origin_m + w_axis * (0.5 * sz)
        if abs(abs(float(w_axis[2])) - 1.0) < 1e-3:
            local_x_world = full[:3, 0]
            yaw = math.atan2(float(local_x_world[1]), float(local_x_world[0]))
            return (
                BoxSolid3D(
                    center=Point3D(x=float(center_m[0]), y=float(center_m[1]), z=float(center_m[2])),
                    size_x=sx,
                    size_y=sy,
                    size_z=sz,
                    yaw_rad=yaw,
                ),
                "exact_parametric",
            )
    return None


def _extract_tessellated_geometry(
    prod: object,
    asset_type: AssetType,
    geom_settings: object,
) -> Optional[Tuple[Geometry3D, GeometryQuality]]:
    """General fallback via ifcopenshell.geom tessellation (world SI metres)."""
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
            return (
                CylinderSegment3D(
                    start=Point3D(x=float(start_pt[0]), y=float(start_pt[1]), z=float(start_pt[2])),
                    end=Point3D(x=float(end_pt[0]), y=float(end_pt[1]), z=float(end_pt[2])),
                    radius_m=radius_m,
                ),
                "fitted_primitive",
            )

    sx = max(float(spans[0]), 0.001)
    sy = max(float(spans[1]), 0.001)
    sz = max(float(spans[2]), 0.001)
    center = 0.5 * (mins + maxs)
    return (
        BoxSolid3D(
            center=Point3D(x=float(center[0]), y=float(center[1]), z=float(center[2])),
            size_x=sx,
            size_y=sy,
            size_z=sz,
        ),
        "bounding_envelope",
    )


def _extract_ifc_length_quantities(
    prod: object,
    default_unit_scale: float,
) -> List[Tuple[str, str, float]]:
    """Inspect raw IfcElementQuantity entities so explicit `IfcQuantityLength.Unit` is respected!
    Returns list of (qto_set_name, quantity_field_name, length_in_metres).
    """
    results: List[Tuple[str, str, float]] = []
    for rel in getattr(prod, "IsDefinedBy", ()) or ():
        if not rel.is_a("IfcRelDefinesByProperties"):
            continue
        pdef = rel.RelatingPropertyDefinition
        if pdef is None or not pdef.is_a("IfcElementQuantity"):
            continue
        qto_name = str(getattr(pdef, "Name", None) or "IfcElementQuantity")
        for q in getattr(pdef, "Quantities", ()) or ():
            if q.is_a("IfcQuantityLength") and getattr(q, "LengthValue", None) is not None:
                q_name = str(getattr(q, "Name", None) or "Length")
                if q_name.lower() in ("length", "netlength", "grosslength"):
                    scale = _ifc_unit_to_metres(getattr(q, "Unit", None), default_unit_scale)
                    val_m = float(q.LengthValue) * scale
                    if math.isfinite(val_m) and val_m > 1e-6:
                        results.append((qto_name, q_name, val_m))
    return results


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
    is_approved_baseline: bool = False,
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
    base_ev_prefix = f"ev-ifc-{ifc_path.stem}-{design_revision}".replace(" ", "_")
    ev_geom_id = f"{base_ev_prefix}-geom"
    ev_qto_id = f"{base_ev_prefix}-qto"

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

    now_ts = datetime.now(timezone.utc)
    ev_items: List[Evidence] = [
        Evidence(
            evidence_id=ev_geom_id,
            source_type="ifc",
            source_id=resolved_source_id,
            source_revision=design_revision,
            extraction_method="ifc_parser",
            confidence=0.98,
            uncertainty_mm=uncertainty_mm,
            coordinate_frame="world",
            timestamp=now_ts,
            status="active",
        ),
        Evidence(
            evidence_id=ev_qto_id,
            source_type="schedule",
            source_id=f"{resolved_source_id}#Qto",
            source_revision=design_revision,
            extraction_method="ifc_parser",
            confidence=0.95,
            uncertainty_mm=0.0,
            coordinate_frame="world",
            timestamp=now_ts,
            status="active",
        ),
    ]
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

        asset_id = str(sv_pset.get("AssetId") or f"ifc-{prod.GlobalId}")
        if asset_id in seen_asset_ids:
            asset_id = f"{asset_id}-{prod.id()}"
        seen_asset_ids.add(asset_id)

        tag = str(sv_pset.get("Tag") or getattr(prod, "Tag", None) or prod.Name or prod.GlobalId[:8])
        level_id = _find_storey_id(prod, storey_map, default_level_id)

        extracted = _extract_parametric_geometry(prod, unit_scale)
        if extracted is None:
            extracted = _extract_tessellated_geometry(prod, asset_type, geom_settings)
        if extracted is None:
            skipped.append(f"{ifc_cls}:{prod.GlobalId} (no extractable 3D geometry)")
            continue
        geom, geom_quality = extracted

        claims: List[PropertyClaim] = []
        if isinstance(geom, CylinderSegment3D):
            # Always preserve the independent geometric solid length claim
            claims.append(
                PropertyClaim(
                    claim_id=f"clm-{asset_id}-len-geom",
                    property_name="length_m",
                    value=round(geom.length_m, 6),
                    unit="m",
                    origin="measured",
                    evidence_id=ev_geom_id,
                )
            )
            # Also preserve explicit IFC Qto length claims independently (so conflicts quarantine!)
            for q_idx, (qto_set, q_field, q_len_m) in enumerate(
                _extract_ifc_length_quantities(prod, unit_scale)
            ):
                claims.append(
                    PropertyClaim(
                        claim_id=f"clm-{asset_id}-len-qto-{q_idx}",
                        property_name="length_m",
                        value=round(q_len_m, 6),
                        unit="m",
                        origin="schedule",
                        evidence_id=ev_qto_id,
                    )
                )
            claims.append(
                PropertyClaim(
                    claim_id=f"clm-{asset_id}-dia",
                    property_name="diameter_mm",
                    value=round(geom.diameter_mm, 3),
                    unit="mm",
                    origin="measured",
                    evidence_id=ev_geom_id,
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
                    evidence_id=ev_geom_id,
                )
            )

        meta: Dict[str, str] = {
            "ifc_class": ifc_cls,
            "ifc_global_id": str(prod.GlobalId),
            "geometry_quality": geom_quality,
        }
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

    store = EvidenceStore(items=ev_items)
    design = DesignGraph(
        project_id=resolved_project_id,
        design_revision=design_revision,
        is_approved_baseline=is_approved_baseline,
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
