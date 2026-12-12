"""Strict versioned 3-graph spatial verification contract (Pydantic v2).

Separates:
1. DesignGraph       — what should exist (per design revision / approved baseline)
2. ObservationGraph  — what was observed at timestamp T (distinct observation_id)
3. AssetIdentityGraph — persistent asset_id reconciled across evidence, design revisions & observations

Enforces strict invariants:
- Rejects duplicate IDs (levels, assets, claims, connections, observations, evidence)
- Rejects dangling references (nonexistent levels, hosts, assets, evidence, coordinate frames)
- Rejects non-finite values, impossible dimensions (<= 0), and out-of-range confidence
- Never upgrades a bare numeric value silently to measured / confidence=1.0
- Separates physical containment from logical connectivity
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from geometry.frames import FrameRegistry
from geometry.primitives import Geometry3D

from .evidence import EvidenceStore, ProvenanceOrigin

SCHEMA_VERSION = "0.1.0"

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


class LevelDef(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    level_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    elevation_m: float
    floor_to_floor_m: Optional[float] = None

    @field_validator("elevation_m")
    @classmethod
    def _finite_elev(cls, v: float) -> float:
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(float(v)):
            raise ValueError(f"elevation_m must be finite, got {v!r}")
        return float(v)

    @field_validator("floor_to_floor_m")
    @classmethod
    def _pos_f2f(cls, v: Optional[float]) -> Optional[float]:
        if v is None:
            return None
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(float(v)):
            raise ValueError(f"floor_to_floor_m must be finite, got {v!r}")
        if float(v) <= 0.0:
            raise ValueError(f"floor_to_floor_m must be > 0, got {v}")
        return float(v)


class PropertyClaim(BaseModel):
    """Explicitly sourced property assertion. Rejects bare floats with implicit provenance."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    claim_id: str = Field(min_length=1)
    property_name: str = Field(min_length=1)
    value: Union[float, str]
    unit: str = Field(min_length=1)
    origin: ProvenanceOrigin
    evidence_id: str = Field(min_length=1)

    @model_validator(mode="after")
    def _check_value(self) -> "PropertyClaim":
        if isinstance(self.value, bool):
            raise ValueError("PropertyClaim.value cannot be a boolean")
        if isinstance(self.value, (int, float)):
            val = float(self.value)
            if not math.isfinite(val):
                raise ValueError(f"PropertyClaim {self.claim_id!r} has non-finite value {val!r}")
            if self.property_name in POSITIVE_DIMENSION_PROPS and val <= 0.0:
                raise ValueError(
                    f"PropertyClaim {self.claim_id!r} for {self.property_name!r} must be > 0, got {val}"
                )
        return self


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
    timestamp: datetime = Field(default_factory=lambda: datetime(2026, 12, 12, tzinfo=timezone.utc))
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

    @field_validator("occlusion_ratio")
    @classmethod
    def _valid_occlusion(cls, v: float) -> float:
        if not math.isfinite(v) or v < 0.0 or v > 1.0:
            raise ValueError(f"occlusion_ratio must be in [0.0, 1.0], got {v}")
        return float(v)

    @field_validator("registration_residual_mm", "uncertainty_mm")
    @classmethod
    def _non_neg_optional(cls, v: Optional[float]) -> Optional[float]:
        if v is None:
            return None
        if not math.isfinite(v) or v < 0.0:
            raise ValueError(f"Metric uncertainty/residual must be finite and >= 0, got {v}")
        return float(v)

    @property
    def is_ambiguous(self) -> bool:
        return self.matched_asset_id is None and len(self.candidate_asset_ids) > 1


class ObservationGraph(BaseModel):
    """What WAS observed during a single site capture or inspection epoch."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    project_id: str = Field(min_length=1)
    capture_id: str = Field(min_length=1)
    timestamp: datetime = Field(default_factory=lambda: datetime(2026, 12, 12, tzinfo=timezone.utc))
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
