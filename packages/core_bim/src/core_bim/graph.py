"""Strict versioned 3-graph spatial verification contract (Pydantic v2).

Separates:
1. DesignGraph       — what should exist (per design revision / approved baseline)
2. ObservationGraph  — what was observed at timestamp T (distinct observation_id)
3. AssetIdentityGraph — persistent asset_id reconciled across evidence, design revisions & observations

Enforces strict invariants BEFORE Pydantic coercion:
- Rejects duplicate IDs (levels, assets, claims, connections, observations, evidence)
- Rejects dangling references and cross-project mismatches (design & capture project_id)
- Rejects strings, booleans, NaN/Inf, and non-positive numbers on dimensional properties
- Never upgrades a bare numeric value silently to measured / confidence=1.0
- Separates physical containment from logical connectivity
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from geometry.frames import FrameRegistry
from geometry.primitives import Geometry3D

from .evidence import EvidenceStore, ProvenanceOrigin

SCHEMA_VERSION = "0.1.1"

AssetType = Literal[
    "room",
    "slab",
    "wall",
    "pipe_run",
    "elbow",
    "valve",
    "pump",
    "equipment",
    "penetration",
    "switchgear",
    "cable_tray",
    "duct",
    "clearance_zone",
]
SensorTier = Literal["visual", "calibrated", "survey_controlled"]

POSITIVE_DIMENSION_PROPS = frozenset(
    {
        "length_m",
        "diameter_mm",
        "outer_diameter_mm",
        "width_m",
        "height_m",
        "thickness_m",
        "area_m2",
        "volume_m3",
    }
)

_EXPECTED_UNITS_BY_PROP: Dict[str, frozenset[str]] = {
    "length_m": frozenset({"m", "mm", "cm", "ft", "in"}),
    "width_m": frozenset({"m", "mm", "cm", "ft", "in"}),
    "height_m": frozenset({"m", "mm", "cm", "ft", "in"}),
    "thickness_m": frozenset({"m", "mm", "cm", "ft", "in"}),
    "diameter_mm": frozenset({"mm", "m", "cm", "in"}),
    "outer_diameter_mm": frozenset({"mm", "m", "cm", "in"}),
    "area_m2": frozenset({"m2", "sqft", "sft"}),
    "volume_m3": frozenset({"m3", "cft"}),
}


class LevelDef(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    level_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    elevation_m: float
    floor_to_floor_m: Optional[float] = None

    @field_validator("elevation_m", mode="before")
    @classmethod
    def _finite_elev(cls, v: Any) -> float:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"elevation_m must be a strict numeric float, got {v!r}")
        val = float(v)
        if not math.isfinite(val):
            raise ValueError(f"elevation_m must be finite, got {val!r}")
        return val

    @field_validator("floor_to_floor_m", mode="before")
    @classmethod
    def _pos_f2f(cls, v: Any) -> Optional[float]:
        if v is None:
            return None
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"floor_to_floor_m must be a strict numeric float, got {v!r}")
        val = float(v)
        if not math.isfinite(val) or val <= 0.0:
            raise ValueError(f"floor_to_floor_m must be finite and > 0, got {val}")
        return val


class PropertyClaim(BaseModel):
    """Explicitly sourced property assertion. Strictly validates types BEFORE Pydantic coercion."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    claim_id: str = Field(min_length=1)
    property_name: str = Field(min_length=1)
    value: Union[float, str]
    unit: str = Field(min_length=1)
    origin: ProvenanceOrigin
    evidence_id: str = Field(min_length=1)

    @model_validator(mode="before")
    @classmethod
    def _validate_raw_before_coercion(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            raise ValueError("PropertyClaim must be a structured mapping, not a bare value")
        raw_val = data.get("value")
        prop_name = data.get("property_name")
        unit = str(data.get("unit", "")).strip().lower()

        # Never accept bools anywhere (Python bool is a subclass of int!)
        if isinstance(raw_val, bool):
            raise ValueError(f"PropertyClaim.value cannot be a boolean ({raw_val!r})")

        if prop_name in POSITIVE_DIMENSION_PROPS:
            if not isinstance(raw_val, (int, float)):
                raise ValueError(
                    f"Dimensional property {prop_name!r} requires a strict finite positive number, "
                    f"got {type(raw_val).__name__} ({raw_val!r})"
                )
            val = float(raw_val)
            if not math.isfinite(val) or val <= 0.0:
                raise ValueError(
                    f"Dimensional property {prop_name!r} must be finite and > 0, got {raw_val!r}"
                )
            allowed_units = _EXPECTED_UNITS_BY_PROP.get(prop_name)
            if allowed_units is not None and unit not in allowed_units:
                raise ValueError(
                    f"Incompatible unit {unit!r} for dimensional property {prop_name!r}; "
                    f"expected one of {sorted(allowed_units)}"
                )
        elif isinstance(raw_val, (int, float)):
            if not math.isfinite(float(raw_val)):
                raise ValueError(f"Numeric PropertyClaim.value must be finite, got {raw_val!r}")
        elif isinstance(raw_val, str):
            if not raw_val.strip():
                raise ValueError("Categorical PropertyClaim.value cannot be blank")
        else:
            raise ValueError(f"Unsupported PropertyClaim.value type: {type(raw_val).__name__}")
        return data


class LogicalConnection(BaseModel):
    """Schematic port-to-port connectivity (distinct from physical containment & routed length)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    connection_id: str = Field(min_length=1)
    from_asset_id: str = Field(min_length=1)
    from_port: str = Field(min_length=1)
    to_asset_id: str = Field(min_length=1)
    to_port: str = Field(min_length=1)
    medium: str = Field(min_length=1)
    evidence_ids: List[str] = Field(min_length=1)

    @model_validator(mode="after")
    def _no_self_port_loop(self) -> "LogicalConnection":
        if self.from_asset_id == self.to_asset_id and self.from_port == self.to_port:
            raise ValueError(f"LogicalConnection {self.connection_id!r} connects a port to itself")
        return self


class DesignAsset(BaseModel):
    """Persistent designed physical asset within a DesignGraph revision."""

    model_config = ConfigDict(extra="forbid")

    asset_id: str = Field(min_length=1)
    asset_type: AssetType
    tag: str = Field(min_length=1)
    level_id: str = Field(min_length=1)
    coordinate_frame: str = Field(min_length=1)
    geometry: Geometry3D
    contained_in_asset_id: Optional[str] = None
    claims: List[PropertyClaim] = Field(default_factory=list)
    metadata: Dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_asset(self) -> "DesignAsset":
        if self.contained_in_asset_id == self.asset_id:
            raise ValueError(f"Asset {self.asset_id!r} cannot physically contain itself")
        seen_claims = set()
        for c in self.claims:
            if c.claim_id in seen_claims:
                raise ValueError(f"Duplicate claim_id {c.claim_id!r} on asset {self.asset_id!r}")
            seen_claims.add(c.claim_id)
        return self


class DesignGraph(BaseModel):
    """What SHOULD exist according to a specific design revision or approved baseline."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    project_id: str = Field(min_length=1)
    design_revision: str = Field(min_length=1)
    is_approved_baseline: bool = False
    levels: List[LevelDef] = Field(min_length=1)
    assets: List[DesignAsset] = Field(default_factory=list)
    logical_connections: List[LogicalConnection] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_graph(self) -> "DesignGraph":
        level_ids = set()
        for lv in self.levels:
            if lv.level_id in level_ids:
                raise ValueError(f"Duplicate level_id: {lv.level_id!r}")
            level_ids.add(lv.level_id)

        asset_ids = set()
        all_claim_ids = set()
        for a in self.assets:
            if a.asset_id in asset_ids:
                raise ValueError(f"Duplicate asset_id in DesignGraph: {a.asset_id!r}")
            asset_ids.add(a.asset_id)
            if a.level_id not in level_ids:
                raise ValueError(
                    f"Asset {a.asset_id!r} references nonexistent level_id {a.level_id!r}"
                )
            for c in a.claims:
                if c.claim_id in all_claim_ids:
                    raise ValueError(f"Duplicate claim_id across DesignGraph: {c.claim_id!r}")
                all_claim_ids.add(c.claim_id)

        for a in self.assets:
            if a.contained_in_asset_id is not None and a.contained_in_asset_id not in asset_ids:
                raise ValueError(
                    f"Asset {a.asset_id!r} references nonexistent container "
                    f"{a.contained_in_asset_id!r}"
                )

        conn_ids = set()
        for conn in self.logical_connections:
            if conn.connection_id in conn_ids:
                raise ValueError(f"Duplicate connection_id: {conn.connection_id!r}")
            conn_ids.add(conn.connection_id)
            if conn.from_asset_id not in asset_ids or conn.to_asset_id not in asset_ids:
                raise ValueError(
                    f"LogicalConnection {conn.connection_id!r} references nonexistent asset"
                )
        return self

    def asset_by_id(self) -> Dict[str, DesignAsset]:
        return {a.asset_id: a for a in self.assets}


class Observation(BaseModel):
    """Timestamped sensor/field observation with distinct observation_id != asset_id."""

    model_config = ConfigDict(extra="forbid")

    observation_id: str = Field(min_length=1)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    sensor_tier: SensorTier
    matched_asset_id: Optional[str] = None
    candidate_asset_ids: List[str] = Field(default_factory=list)
    coordinate_frame: Optional[str] = None
    geometry: Optional[Geometry3D] = None
    observed_claims: List[PropertyClaim] = Field(default_factory=list)
    registration_residual_mm: Optional[float] = None
    occlusion_ratio: float = 0.0
    uncertainty_mm: Optional[float] = None
    evidence_ids: List[str] = Field(min_length=1)

    @field_validator("occlusion_ratio", mode="before")
    @classmethod
    def _valid_occlusion(cls, v: Any) -> float:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"occlusion_ratio must be a strict numeric float, got {v!r}")
        val = float(v)
        if not math.isfinite(val) or val < 0.0 or val > 1.0:
            raise ValueError(f"occlusion_ratio must be in [0.0, 1.0], got {val}")
        return val

    @field_validator("registration_residual_mm", "uncertainty_mm", mode="before")
    @classmethod
    def _non_neg_optional(cls, v: Any) -> Optional[float]:
        if v is None:
            return None
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"Metric uncertainty/residual must be numeric, got {v!r}")
        val = float(v)
        if not math.isfinite(val) or val < 0.0:
            raise ValueError(f"Metric uncertainty/residual must be finite and >= 0, got {val}")
        return val

    @property
    def is_ambiguous(self) -> bool:
        return self.matched_asset_id is None and len(self.candidate_asset_ids) > 1


class ObservationGraph(BaseModel):
    """What WAS observed during a single site capture or inspection epoch."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    project_id: str = Field(min_length=1)
    capture_id: str = Field(min_length=1)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    observations: List[Observation] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_obs_ids(self) -> "ObservationGraph":
        seen = set()
        for o in self.observations:
            if o.observation_id in seen:
                raise ValueError(f"Duplicate observation_id: {o.observation_id!r}")
            seen.add(o.observation_id)
        return self


class AssetIdentityGraph(BaseModel):
    """Top-level reconciled container binding EvidenceStore, DesignGraphs, and ObservationGraphs."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    project_id: str = Field(min_length=1)
    frames: FrameRegistry
    evidence_store: EvidenceStore
    design_revisions: List[DesignGraph] = Field(min_length=1)
    active_design_revision: str = Field(min_length=1)
    observations: List[ObservationGraph] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_cross_references(self) -> "AssetIdentityGraph":
        ev_ids = set(self.evidence_store.by_id().keys())
        rev_map: Dict[str, DesignGraph] = {}
        all_asset_ids = set()

        for dg in self.design_revisions:
            if dg.project_id != self.project_id:
                raise ValueError(
                    f"DesignGraph revision {dg.design_revision!r} belongs to project "
                    f"{dg.project_id!r}, expected {self.project_id!r}"
                )
            if dg.design_revision in rev_map:
                raise ValueError(f"Duplicate design_revision: {dg.design_revision!r}")
            rev_map[dg.design_revision] = dg
            for asset in dg.assets:
                all_asset_ids.add(asset.asset_id)
                if not self.frames.has_frame(asset.coordinate_frame):
                    raise ValueError(
                        f"DesignAsset {asset.asset_id!r} references unregistered frame "
                        f"{asset.coordinate_frame!r}"
                    )
                for claim in asset.claims:
                    if claim.evidence_id not in ev_ids:
                        raise ValueError(
                            f"Claim {claim.claim_id!r} references missing evidence_id "
                            f"{claim.evidence_id!r}"
                        )
            for conn in dg.logical_connections:
                for eid in conn.evidence_ids:
                    if eid not in ev_ids:
                        raise ValueError(
                            f"LogicalConnection {conn.connection_id!r} references missing "
                            f"evidence_id {eid!r}"
                        )

        if self.active_design_revision not in rev_map:
            raise ValueError(
                f"active_design_revision {self.active_design_revision!r} not in design_revisions"
            )

        cap_ids = set()
        for og in self.observations:
            if og.project_id != self.project_id:
                raise ValueError(
                    f"ObservationGraph capture {og.capture_id!r} belongs to project "
                    f"{og.project_id!r}, expected {self.project_id!r}"
                )
            if og.capture_id in cap_ids:
                raise ValueError(f"Duplicate capture_id: {og.capture_id!r}")
            cap_ids.add(og.capture_id)
            for obs in og.observations:
                if obs.matched_asset_id is not None and obs.matched_asset_id not in all_asset_ids:
                    raise ValueError(
                        f"Observation {obs.observation_id!r} matched unknown asset_id "
                        f"{obs.matched_asset_id!r}"
                    )
                for cid in obs.candidate_asset_ids:
                    if cid not in all_asset_ids:
                        raise ValueError(
                            f"Observation {obs.observation_id!r} candidate references unknown "
                            f"asset_id {cid!r}"
                        )
                for eid in obs.evidence_ids:
                    if eid not in ev_ids:
                        raise ValueError(
                            f"Observation {obs.observation_id!r} references missing evidence_id {eid!r}"
                        )
                for claim in obs.observed_claims:
                    if claim.evidence_id not in ev_ids:
                        raise ValueError(
                            f"Observed claim {claim.claim_id!r} references missing evidence_id "
                            f"{claim.evidence_id!r}"
                        )
        return self

    def active_design(self) -> DesignGraph:
        for dg in self.design_revisions:
            if dg.design_revision == self.active_design_revision:
                return dg
        raise KeyError(self.active_design_revision)
