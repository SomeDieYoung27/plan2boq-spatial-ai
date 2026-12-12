"""Pure-Python Excel exporter (zero Django): BOQ Reconciliation, Priced BOM, Audit Findings & Decisions."""
from __future__ import annotations

import io
from collections import defaultdict
from decimal import Decimal
from typing import Dict, List, Tuple

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from audit_engine.mode_b import RULE_BOQ_RECON
from audit_engine.models import AuditReport
from core_bim.contracts import AuditInputBundle
from core_bim.projection import project_quantities
from geometry.primitives import CylinderSegment3D

BOLD = Font(bold=True)
TITLE_FONT = Font(bold=True, size=13)
HEADER_FILL = PatternFill("solid", fgColor="1E293B")
HEADER_FONT = Font(bold=True, color="FFFFFF")
PASS_FILL = PatternFill("solid", fgColor="DCFCE7")
REVIEW_FILL = PatternFill("solid", fgColor="FEF3C7")
FAIL_FILL = PatternFill("solid", fgColor="FEE2E2")
THIN = Side(style="thin", color="CBD5E1")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical="top")


def _style_header(ws, row: int, titles: List[str], widths: List[int]) -> None:
    for col, (title, width) in enumerate(zip(titles, widths), start=1):
        cell = ws.cell(row=row, column=col, value=title)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.border = BOX
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.freeze_panes = ws.cell(row=row + 1, column=1)


def _disposition_fill(disp: str):
    if disp == "pass":
        return PASS_FILL
    if disp == "review":
        return REVIEW_FILL
    return FAIL_FILL


def export_audit_workbook(bundle: AuditInputBundle, report: AuditReport) -> bytes:
    """Export a 4-sheet Excel workbook: BOQ Reconciliation, Priced BOM, Audit Findings, Decisions."""
    wb = Workbook()

    # Sheet 1: BOQ Reconciliation
    ws_boq = wb.active
    ws_boq.title = "BOQ Reconciliation"
    ws_boq.cell(row=1, column=1, value=f"Project: {bundle.project_id} ({report.design_revision})").font = TITLE_FONT
    ws_boq.cell(row=2, column=1, value=f"Contractor Submission: {bundle.submitted_boq.submission_id} — {bundle.submitted_boq.contractor_name}")
    _style_header(
        ws_boq,
        4,
        ["Line / Group", "Derived Qty", "Submitted Qty", "Variance", "Unit", "Verdict", "Cost Impact", "Evidence IDs", "Summary"],
        [24, 14, 14, 14, 8, 12, 18, 28, 56],
    )
    row = 5
    for f in report.by_rule(RULE_BOQ_RECON):
        variance = (
            round(f.observed_value - f.expected_value, 4)
            if f.expected_value is not None and f.observed_value is not None
            else None
        )
        cost_str = (
            f"{f.cost_impact.currency} {f.cost_impact.amount:,.2f} ({f.cost_impact.rate_source})"
            if f.cost_impact is not None
            else "—"
        )
        vals = [
            f.asset_id,
            f.expected_value,
            f.observed_value,
            variance,
            f.unit,
            f.disposition.upper(),
            cost_str,
            ", ".join(f.evidence_ids),
            f.summary,
        ]
        fill = _disposition_fill(f.disposition)
        for col, v in enumerate(vals, start=1):
            c = ws_boq.cell(row=row, column=col, value=v)
            c.border = BOX
            c.alignment = WRAP
            if col == 6:
                c.fill = fill
                c.font = BOLD
        row += 1

    # Sheet 2: Priced BOM (rolled up from deduplicated AssetIdentityGraph projection)
    ws_bom = wb.create_sheet("Priced BOM")
    ws_bom.cell(row=1, column=1, value=f"Material Take-Off / Priced BOM — {bundle.project_id}").font = TITLE_FONT
    ws_bom.cell(row=2, column=1, value="Quantities derived from deduplicated active design assets; unpriced items explicitly flagged.")
    _style_header(
        ws_bom,
        4,
        ["Asset Type", "Specification", "Quantity", "Unit", "Unit Rate", "Currency", "Extended Amount", "Rate Source", "Effective Date"],
        [18, 30, 14, 8, 14, 10, 18, 26, 15],
    )
    proj = project_quantities(bundle.graph)
    assets_by_id = bundle.graph.active_design().asset_by_id()
    bom_buckets: Dict[Tuple[str, str, str], Decimal] = defaultdict(Decimal)
    for prow in proj.rows:
        asset = assets_by_id.get(prow.asset_id)
        spec_label = "Standard"
        if asset is not None and isinstance(asset.geometry, CylinderSegment3D):
            spec_label = f"DN{round(asset.geometry.diameter_mm)} ({asset.metadata.get('service', 'piping')})"
        elif asset is not None and asset.metadata.get("ifc_class"):
            spec_label = asset.metadata["ifc_class"]
        bom_buckets[(prow.asset_type, spec_label, prow.unit)] += prow.quantity

    row = 5
    for (atype, spec_label, unit), qty in sorted(bom_buckets.items()):
        rate = bundle.rates.get(atype)
        if rate is not None and rate.unit.lower() == unit.lower():
            ext = (qty * rate.unit_rate).quantize(Decimal("0.01"))
            vals = [atype, spec_label, float(qty), unit, float(rate.unit_rate), rate.currency, float(ext), rate.rate_source, str(rate.effective_date)]
        else:
            vals = [atype, spec_label, float(qty), unit, "Rate Required", "—", "—", "Unpriced", "—"]
        for col, v in enumerate(vals, start=1):
            c = ws_bom.cell(row=row, column=col, value=v)
            c.border = BOX
            c.alignment = WRAP
        row += 1

    # Sheet 3: All Audit Findings (Modes A, B, C, D)
    ws_audit = wb.create_sheet("Audit Findings")
    ws_audit.cell(row=1, column=1, value=f"Deterministic Audit Findings — {bundle.project_id}").font = TITLE_FONT
    _style_header(
        ws_audit,
        3,
        ["Finding ID", "Mode", "Rule ID", "Asset ID", "Expected", "Observed", "Uncertainty (±mm)", "Unit", "Verdict", "3D Location (m)", "Evidence IDs", "Summary"],
        [28, 10, 28, 22, 12, 12, 16, 8, 12, 22, 28, 54],
    )
    row = 4
    for f in report.findings:
        loc_str = f"({f.location.x:.3f}, {f.location.y:.3f}, {f.location.z:.3f})" if f.location else "—"
        vals = [
            f.finding_id,
            f.mode.upper(),
            f.rule_id,
            f.asset_id,
            f.expected_value,
            f.observed_value,
            f.uncertainty_mm,
            f.unit,
            f.disposition.upper(),
            loc_str,
            ", ".join(f.evidence_ids),
            f.summary,
        ]
        fill = _disposition_fill(f.disposition)
        for col, v in enumerate(vals, start=1):
            c = ws_audit.cell(row=row, column=col, value=v)
            c.border = BOX
            c.alignment = WRAP
            if col == 9:
                c.fill = fill
                c.font = BOLD
        row += 1

    # Sheet 4: Reviewer Decisions (strictly separate from deterministic findings)
    ws_rev = wb.create_sheet("Reviewer Decisions")
    ws_rev.cell(row=1, column=1, value="Human Reviewer Decisions (Separated from Deterministic Findings)").font = TITLE_FONT
    _style_header(
        ws_rev,
        3,
        ["Finding ID", "Reviewer ID", "Decision", "Note", "Timestamp"],
        [28, 18, 14, 48, 26],
    )
    row = 4
    for dec in report.reviewer_decisions:
        vals = [dec.finding_id, dec.reviewer_id, dec.decision, dec.note, dec.timestamp.isoformat()]
        for col, v in enumerate(vals, start=1):
            c = ws_rev.cell(row=row, column=col, value=v)
            c.border = BOX
            c.alignment = WRAP
        row += 1

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
