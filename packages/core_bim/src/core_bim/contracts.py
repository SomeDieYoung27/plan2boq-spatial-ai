"""Shared audit input, BOQ submission, rate quote, and independent benchmark manifest contracts.

Lives in `core_bim` so both `synthetic_gen` and real production adapters supply the exact same
interface to `audit_engine` without `audit_engine` ever importing `synthetic_gen`.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .graph import AssetIdentityGraph

SplitName = Literal["train", "val", "test"]


class SubmittedBoqLine(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    line_id: str = Field(min_length=1)
    asset_type: Literal["pipe_run", "valve", "pump", "equipment", "slab"]
    description: str = Field(min_length=1)
    submitted_quantity: Decimal
    unit: str = Field(min_length=1)
    system: str = "default"
    spec: str = "default"
    scope: str = "default"
    source_sheet_ids: List[str] = Field(default_factory=list)
    allocated_asset_ids: List[str] = Field(default_factory=list)


class SubmittedBoq(BaseModel):
    model_config = ConfigDict(extra="forbid")

    submission_id: str = Field(min_length=1)
    contractor_name: str = Field(min_length=1)
    lines: List[SubmittedBoqLine] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_line_ids(self) -> "SubmittedBoq":
        seen = set()
        for ln in self.lines:
            if ln.line_id in seen:
                raise ValueError(f"Duplicate BOQ line_id: {ln.line_id!r}")
            seen.add(ln.line_id)
        return self


class RateEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    asset_type: str = Field(min_length=1)
    unit: str = Field(min_length=1)
    unit_rate: Decimal
    currency: str = Field(min_length=3, max_length=6)
    rate_source: str = Field(min_length=1)
    effective_date: date


class AuditInputBundle(BaseModel):
    """Everything passed into audit_engine. Contains ZERO expected answers or defect manifests."""

    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(min_length=1)
    layout_family: str = Field(min_length=1)
    split: SplitName
    seed: int
    graph: AssetIdentityGraph
    submitted_boq: SubmittedBoq
    rates: Dict[str, RateEntry] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_project_identity(self) -> "AuditInputBundle":
        if self.graph.project_id != self.project_id:
            raise ValueError(
                f"AuditInputBundle project_id {self.project_id!r} does not match "
                f"graph.project_id {self.graph.project_id!r}"
            )
        return self


class ExpectedDefect(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_id: str = Field(min_length=1)
    asset_id: str = Field(min_length=1)
    expected_disposition: Literal["pass", "review", "fail"]
    reason: str = Field(min_length=1)
    evidence_ids: List[str] = Field(default_factory=list)


class ExpectedDefectManifest(BaseModel):
    """Independent ground-truth test manifest strictly separated from AuditInputBundle."""

    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(min_length=1)
    seed: int
    expected_items: List[ExpectedDefect] = Field(default_factory=list)
