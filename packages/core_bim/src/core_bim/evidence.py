"""Immutable evidence records and store (source, revision, method, confidence, uncertainty)."""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from geometry.primitives import AABB3D

SourceType = Literal[
    "pdf",
    "dxf",
    "dwg",
    "ifc",
    "lidar",
    "rgb_video",
    "schedule",
    "boq_submission",
    "manual",
]
ExtractionMethod = Literal[
    "vector_cad",
    "ifc_parser",
    "schedule_parser",
    "lidar_ransac",
    "ml_2d",
    "ml_3d",
    "manual_review",
    "synthetic",
]
EvidenceStatus = Literal["active", "superseded", "quarantined"]
ProvenanceOrigin = Literal["measured", "derived", "schedule", "assumed", "user"]


class SheetRegion(BaseModel):
    """Exact 2D drawing sheet reference (sheet ID, page index, optional bbox in sheet units)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    sheet_id: str = Field(min_length=1)
    page: int = Field(default=1, ge=1)
    bbox: Optional[Tuple[float, float, float, float]] = None

    @field_validator("bbox")
    @classmethod
    def _finite_bbox(
        cls, v: Optional[Tuple[float, float, float, float]]
    ) -> Optional[Tuple[float, float, float, float]]:
        if v is None:
            return None
        if not all(math.isfinite(x) for x in v):
            raise ValueError("SheetRegion bbox must contain finite coordinates")
        if v[0] > v[2] or v[1] > v[3]:
            raise ValueError("SheetRegion bbox requires x0 <= x1 and y0 <= y1")
        return v


class Evidence(BaseModel):
    """Traceable provenance record backing any design claim or physical observation.
    Note: Engineering `allowed_tolerance_mm` belongs strictly on rules, NEVER on Evidence.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    evidence_id: str = Field(min_length=1)
    source_type: SourceType
    source_id: str = Field(min_length=1)
    source_revision: str = Field(min_length=1)
    extraction_method: ExtractionMethod
    confidence: float
    uncertainty_mm: Optional[float] = None
    coordinate_frame: Optional[str] = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    sheet_ref: Optional[SheetRegion] = None
    point_cloud_bbox: Optional[AABB3D] = None
    reviewer_id: Optional[str] = None
    status: EvidenceStatus = "active"
    supersedes_evidence_id: Optional[str] = None

    @field_validator("confidence", mode="before")
    @classmethod
    def _valid_confidence(cls, v: object) -> float:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"confidence must be a strict numeric float, got {v!r}")
        val = float(v)
        if not math.isfinite(val) or val < 0.0 or val > 1.0:
            raise ValueError(f"confidence must be finite and within [0.0, 1.0], got {val}")
        return val

    @field_validator("uncertainty_mm", mode="before")
    @classmethod
    def _valid_uncertainty(cls, v: object) -> Optional[float]:
        if v is None:
            return None
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"uncertainty_mm must be a strict numeric float, got {v!r}")
        val = float(v)
        if not math.isfinite(val) or val < 0.0:
            raise ValueError(f"uncertainty_mm must be finite and >= 0.0, got {val}")
        return val


class EvidenceStore(BaseModel):
    """Append-only store of Evidence items; preserves superseded evidence for audit trail."""

    model_config = ConfigDict(extra="forbid")

    items: List[Evidence] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_store(self) -> "EvidenceStore":
        by_id: Dict[str, Evidence] = {}
        for ev in self.items:
            if ev.evidence_id in by_id:
                raise ValueError(f"Duplicate evidence_id in EvidenceStore: {ev.evidence_id!r}")
            by_id[ev.evidence_id] = ev
        for ev in self.items:
            if ev.supersedes_evidence_id is not None:
                if ev.supersedes_evidence_id == ev.evidence_id:
                    raise ValueError(f"Evidence {ev.evidence_id!r} cannot supersede itself")
                if ev.supersedes_evidence_id not in by_id:
                    raise ValueError(
                        f"Evidence {ev.evidence_id!r} supersedes nonexistent evidence "
                        f"{ev.supersedes_evidence_id!r}"
                    )
        return self

    def by_id(self) -> Dict[str, Evidence]:
        return {ev.evidence_id: ev for ev in self.items}

    def get(self, evidence_id: str) -> Evidence:
        return self.by_id()[evidence_id]

    def superseded_ids(self) -> set[str]:
        superseded = {ev.evidence_id for ev in self.items if ev.status == "superseded"}
        for ev in self.items:
            if ev.supersedes_evidence_id is not None and ev.status == "active":
                superseded.add(ev.supersedes_evidence_id)
        return superseded

    def is_active(self, evidence_id: str) -> bool:
        ev = self.get(evidence_id)
        return ev.status == "active" and evidence_id not in self.superseded_ids()
