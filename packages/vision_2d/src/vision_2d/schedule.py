"""Deterministic pipe/equipment schedule parser emitting traceable `PropertyClaim` entries
for cross-sheet Plan-vs-Schedule Mode B verification."""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Optional, Sequence

from core_bim.evidence import Evidence, SheetRegion
from core_bim.graph import PropertyClaim


@dataclass(frozen=True)
class SchedulePipeRow:
    """One parsed row from a pipe schedule table."""

    tag: str
    diameter_mm: Optional[float] = None
    length_m: Optional[float] = None
    system: Optional[str] = None
    material: Optional[str] = None


@dataclass(frozen=True)
class ParsedSchedule:
    evidence: Evidence
    rows: List[SchedulePipeRow]
    claims_by_tag: Dict[str, List[PropertyClaim]]


def parse_pipe_schedule_csv(
    csv_text: str,
    sheet_id: str = "M-501",
    source_revision: str = "REV-1",
    status: str = "active",
) -> ParsedSchedule:
    """Parse a CSV pipe schedule (`tag,diameter_mm,length_m,system,material`) into traceable
    schedule `Evidence` and `PropertyClaim` objects keyed by uppercase pipe tag."""
    ev_id = f"ev-sched-{sheet_id.lower()}-{source_revision.lower()}"
    ev = Evidence(
        evidence_id=ev_id,
        source_type="schedule",
        source_id=sheet_id,
        source_revision=source_revision,
        extraction_method="schedule_parser",
        confidence=0.99,
        uncertainty_mm=0.0,
        coordinate_frame="world",
        timestamp=datetime.now(timezone.utc),
        sheet_ref=SheetRegion(sheet_id=sheet_id, page=1, bbox=(0.0, 0.0, 1000.0, 1000.0)),
        status="superseded" if status == "superseded" else "active",
    )

    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    rows: List[SchedulePipeRow] = []
    claims_by_tag: Dict[str, List[PropertyClaim]] = {}

    for row_idx, raw in enumerate(reader, start=1):
        norm = {k.strip().lower(): (v.strip() if v is not None else "") for k, v in raw.items() if k}
        tag = norm.get("tag", "").upper()
        if not tag:
            continue
        dia_s = norm.get("diameter_mm") or norm.get("dn") or ""
        len_s = norm.get("length_m") or ""
        dia = float(dia_s) if dia_s else None
        length = float(len_s) if len_s else None
        rows.append(
            SchedulePipeRow(
                tag=tag,
                diameter_mm=dia,
                length_m=length,
                system=norm.get("system") or None,
                material=norm.get("material") or None,
            )
        )
        claims: List[PropertyClaim] = []
        if dia is not None:
            claims.append(
                PropertyClaim(
                    claim_id=f"clm-sched-dia-{sheet_id}-{source_revision}-{row_idx}",
                    property_name="diameter_mm",
                    value=dia,
                    unit="mm",
                    origin="schedule",
                    evidence_id=ev_id,
                )
            )
        if length is not None:
            claims.append(
                PropertyClaim(
                    claim_id=f"clm-sched-len-{sheet_id}-{source_revision}-{row_idx}",
                    property_name="length_m",
                    value=length,
                    unit="m",
                    origin="schedule",
                    evidence_id=ev_id,
                )
            )
        claims_by_tag.setdefault(tag, []).extend(claims)

    return ParsedSchedule(evidence=ev, rows=rows, claims_by_tag=claims_by_tag)
