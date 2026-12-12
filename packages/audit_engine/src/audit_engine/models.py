"""Strict AuditFinding, CostImpact, ReviewerDecision, and AuditReport contracts."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from geometry.primitives import Point3D
from geometry.uncertainty import Disposition

AuditMode = Literal["mode_a", "mode_b", "mode_c", "mode_d"]


class CostImpact(BaseModel):
    """Attached ONLY when an explicit rate source, currency, and effective date exist."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    amount: Decimal
    currency: str = Field(min_length=3, max_length=6)
    rate_source: str = Field(min_length=1)
    effective_date: date
    basis: str = Field(min_length=1)


class ReviewerDecision(BaseModel):
    """Human reviewer disposition stored strictly separate from deterministic AuditFinding."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    finding_id: str = Field(min_length=1)
    reviewer_id: str = Field(min_length=1)
    decision: Literal["accepted", "overridden", "dismissed"]
    note: str = ""
    design_revision: Optional[str] = None
    run_id: Optional[str] = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AuditFinding(BaseModel):
    """Reproducible, evidence-linked physical or quantity verification finding."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    finding_id: str = Field(min_length=1)
    rule_id: str = Field(min_length=1)
    rule_version: str = Field(min_length=1)
    mode: AuditMode
    asset_id: str = Field(min_length=1)
    related_asset_ids: List[str] = Field(default_factory=list)
    design_revision: str = Field(min_length=1)
    evidence_ids: List[str] = Field(default_factory=list)
    expected_value: Optional[float] = None
    observed_value: Optional[float] = None
    unit: str = Field(min_length=1)
    uncertainty_mm: Optional[float] = None
    location: Optional[Point3D] = None
    disposition: Disposition
    summary: str = Field(min_length=1)
    cost_impact: Optional[CostImpact] = None


class AuditReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str
    design_revision: str
    engine_version: str = "0.1.2"
    findings: List[AuditFinding] = Field(default_factory=list)
    reviewer_decisions: List[ReviewerDecision] = Field(default_factory=list)

    def by_rule(self, rule_id: str) -> List[AuditFinding]:
        return [f for f in self.findings if f.rule_id == rule_id]

    def by_asset(self, asset_id: str) -> List[AuditFinding]:
        return [f for f in self.findings if f.asset_id == asset_id]

    def affecting_asset(self, asset_id: str) -> List[AuditFinding]:
        return [
            f
            for f in self.findings
            if f.asset_id == asset_id or asset_id in f.related_asset_ids
        ]

    def counts(self) -> dict[str, int]:
        return {
            "pass": sum(1 for f in self.findings if f.disposition == "pass"),
            "review": sum(1 for f in self.findings if f.disposition == "review"),
            "fail": sum(1 for f in self.findings if f.disposition == "fail"),
        }
