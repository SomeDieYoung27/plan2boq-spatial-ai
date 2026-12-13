"""Hybrid 2D vector CAD (DXF) & vector PDF extraction into typed `core_bim` assets with
immutable sheet, scale, and revision `Evidence` lineage.

Never discards exact CAD/PDF vector coordinates; flags raster-only PDFs or uncalibrated
drawings explicitly for ML perception / human review instead of silently emitting empty passes.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core_bim.evidence import Evidence, SheetRegion
from core_bim.graph import DesignAsset, PropertyClaim
from geometry.primitives import BoxSolid3D, CylinderSegment3D, Point3D

from .io.dxf_loader import CadDrawing, CadLine, CadText, INSUNITS_METRES, read_dxf
from .io.loader import PageVectors, Segment, Word, open_page
from .io.scale import METRES_PER_POINT_AT_1_1, detect_scale, ratio_to_mpu

_DIA_RE = re.compile(
    r"(?:\bDN\s*(\d{2,4})\b|\b(\d{2,4})\s*NB\b|[Øø]\s*(\d{2,4})\b|\bDIA\.?\s*(\d{2,4})\s*(?:MM)?\b)",
    re.IGNORECASE,
)
_TAG_RE = re.compile(r"\b([A-Z]{2,5}-[A-Z0-9]{2,6}(?:-[A-Z0-9]{1,4})?)\b")
_ELEV_RE = re.compile(r"\b(?:EL|ELEV|Z)\s*[:=]?\s*[+]?\s*(\d+(?:\.\d+)?)\s*(mm|m)?\b", re.IGNORECASE)
_REV_RE = re.compile(r"\bREV(?:ISION)?[\s:\-]*([A-Z0-9]+)\b", re.IGNORECASE)
_PIPE_LAYER_RE = re.compile(r"(pipe|chw|mep|hvac|hydronic|plumb|water|steam|cond)", re.IGNORECASE)
_ROOM_LAYER_RE = re.compile(r"(room|wall|arch|struct|enclosure|boundary)", re.IGNORECASE)
_EQUIP_LAYER_RE = re.compile(r"(equip|pump|chiller|ahu|swgr|switchgear|xfmr|panel)", re.IGNORECASE)


@dataclass(frozen=True)
class DrawingSheetInput:
    """One 2D drawing sheet (DXF or PDF) with explicit document & revision metadata."""

    path: Path
    sheet_id: str
    source_revision: str = "REV-1"
    discipline: str = "mechanical"
    page_index: int = 0  # 0-based page index for PDFs
    unit_scale_to_m: Optional[float] = None  # explicit override for DXF units -> metres
    scale_ratio: Optional[float] = None  # explicit override for PDF drawing scale (e.g. 50 for 1:50)
    default_pipe_elevation_m: float = 2.8
    default_room_height_m: float = 4.0
    status: str = "active"  # "active" | "superseded"
    supersedes_sheet_id: Optional[str] = None


@dataclass(frozen=True)
class SheetExtractionReport:
    """Structured extraction & document-classification diagnostics for a single 2D sheet."""

    sheet_id: str
    source_path: str
    source_revision: str
    status: str
    document_kind: str  # "vector_dxf" | "vector_pdf" | "raster_only_pdf"
    requires_ml_or_review: bool
    scale_source: str  # "dxf_insunits" | "explicit_override" | "pdf_title_block" | "pdf_dimensions" | "uncalibrated"
    metres_per_unit: Optional[float]
    scale_ratio: Optional[float]
    vector_segment_count: int
    text_annotation_count: int
    pipes_extracted: int
    rooms_extracted: int
    equipment_extracted: int
    warnings: List[str] = field(default_factory=list)


@dataclass
class ExtractedSheetPayload:
    report: SheetExtractionReport
    evidence: Evidence
    assets: List[DesignAsset]


def _parse_diameter_mm(text: str) -> Optional[float]:
    m = _DIA_RE.search(text)
    if not m:
        return None
    for grp in m.groups():
        if grp is not None:
            val = float(grp)
            if 10.0 <= val <= 2000.0:
                return val
    return None


def _parse_tag(text: str) -> Optional[str]:
    for m in _TAG_RE.finditer(text.upper()):
        cand = m.group(1)
        if cand.startswith("REV-"):
            continue
        return cand
    return None


def _parse_elevation_m(text: str) -> Optional[float]:
    m = _ELEV_RE.search(text)
    if not m:
        return None
    val = float(m.group(1))
    unit = (m.group(2) or "").lower()
    if unit == "mm" or (unit == "" and val > 50.0):
        return val / 1000.0
    return val


def _pt_seg_dist(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 <= 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _merge_collinear_segments_2d(
    segments: Sequence[Tuple[Tuple[float, float], Tuple[float, float]]],
    angle_tol_deg: float = 2.0,
    gap_tol_m: float = 0.05,
    perp_tol_m: float = 0.03,
) -> List[Tuple[Tuple[float, float], Tuple[float, float]]]:
    """Merge collinear touching/nearly-touching 2D vector segments into continuous pipe runs."""
    if not segments:
        return []
    cos_min = math.cos(math.radians(angle_tol_deg))
    remaining = list(segments)
    merged: List[Tuple[Tuple[float, float], Tuple[float, float]]] = []

    while remaining:
        ax, ay = remaining[0][0]
        bx, by = remaining[0][1]
        remaining.pop(0)
        if math.hypot(bx - ax, by - ay) < 1e-6:
            continue
        changed = True
        while changed:
            changed = False
            dx, dy = bx - ax, by - ay
            L = math.hypot(dx, dy)
            ux, uy = dx / L, dy / L
            next_rem: List[Tuple[Tuple[float, float], Tuple[float, float]]] = []
            for p, q in remaining:
                sdx, sdy = q[0] - p[0], q[1] - p[1]
                sL = math.hypot(sdx, sdy)
                if sL < 1e-6:
                    continue
                sux, suy = sdx / sL, sdy / sL
                if abs(ux * sux + uy * suy) < cos_min:
                    next_rem.append((p, q))
                    continue
                # Perpendicular distance from p and q to line (a, u)
                perp_p = abs((p[0] - ax) * (-uy) + (p[1] - ay) * ux)
                perp_q = abs((q[0] - ax) * (-uy) + (q[1] - ay) * ux)
                if max(perp_p, perp_q) > perp_tol_m:
                    next_rem.append((p, q))
                    continue
                tp = (p[0] - ax) * ux + (p[1] - ay) * uy
                tq = (q[0] - ax) * ux + (q[1] - ay) * uy
                lo, hi = min(tp, tq), max(tp, tq)
                if hi < -gap_tol_m or lo > L + gap_tol_m:
                    next_rem.append((p, q))
                    continue
                new_lo = min(0.0, lo)
                new_hi = max(L, hi)
                ax, ay = ax + new_lo * ux, ay + new_lo * uy
                bx, by = ax + (new_hi - new_lo) * ux, ay + (new_hi - new_lo) * uy
                dx, dy = bx - ax, by - ay
                L = math.hypot(dx, dy)
                ux, uy = dx / L, dy / L
                changed = True
            remaining = next_rem
        merged.append(((ax, ay), (bx, by)))
    return merged


def _build_pipe_assets(
    segments_m: Sequence[Tuple[Tuple[float, float], Tuple[float, float]]],
    annotations_m: Sequence[Tuple[str, float, float]],
    sheet: DrawingSheetInput,
    evidence_id: str,
    calibrated: bool,
) -> List[DesignAsset]:
    """Convert calibrated 2D pipe segments + nearby text annotations into typed `DesignAsset`s."""
    merged = _merge_collinear_segments_2d(segments_m)
    assets: List[DesignAsset] = []
    used_tags: set[str] = set()

    for idx, (a, b) in enumerate(merged):
        length_m = math.hypot(b[0] - a[0], b[1] - a[1])
        if length_m < 0.20:
            continue
        # Canonicalize endpoint order for deterministic asset comparison
        if (b[0], b[1]) < (a[0], a[1]):
            a, b = b, a

        # Associate nearby annotations within 1.2 m of segment
        nearby: List[Tuple[float, str]] = []
        for txt, tx, ty in annotations_m:
            d = _pt_seg_dist(tx, ty, a[0], a[1], b[0], b[1])
            if d <= 1.2:
                nearby.append((d, txt))
        nearby.sort(key=lambda pair: pair[0])

        tag: Optional[str] = None
        diameter_mm: Optional[float] = None
        elev_m: Optional[float] = None
        for _, txt in nearby:
            if tag is None:
                cand_tag = _parse_tag(txt)
                if cand_tag and cand_tag not in used_tags:
                    tag = cand_tag
            if diameter_mm is None:
                diameter_mm = _parse_diameter_mm(txt)
            if elev_m is None:
                elev_m = _parse_elevation_m(txt)

        if tag is None:
            tag = f"PIPE-{sheet.sheet_id.upper()}-{idx + 1:02d}"
        used_tags.add(tag)

        z_m = elev_m if elev_m is not None else sheet.default_pipe_elevation_m
        z_origin = "measured" if elev_m is not None else "assumed"
        dia_val = diameter_mm if diameter_mm is not None else 100.0
        dia_origin = "measured" if diameter_mm is not None else "assumed"
        len_origin = "measured" if calibrated else "assumed"

        safe_tag = re.sub(r"[^a-zA-Z0-9_-]+", "-", tag).lower()
        asset_id = f"asset-2d-{safe_tag}"

        claims = [
            PropertyClaim(
                claim_id=f"clm-len-{sheet.sheet_id}-{sheet.source_revision}-{idx + 1}",
                property_name="length_m",
                value=round(length_m, 4),
                unit="m",
                origin=len_origin,
                evidence_id=evidence_id,
            ),
            PropertyClaim(
                claim_id=f"clm-dia-{sheet.sheet_id}-{sheet.source_revision}-{idx + 1}",
                property_name="diameter_mm",
                value=round(dia_val, 2),
                unit="mm",
                origin=dia_origin,
                evidence_id=evidence_id,
            ),
            PropertyClaim(
                claim_id=f"clm-el-{sheet.sheet_id}-{sheet.source_revision}-{idx + 1}",
                property_name="elevation_m",
                value=round(z_m, 3),
                unit="m",
                origin=z_origin,
                evidence_id=evidence_id,
            ),
        ]
        assets.append(
            DesignAsset(
                asset_id=asset_id,
                asset_type="pipe_run",
                tag=tag,
                level_id="L1",
                coordinate_frame="world",
                geometry=CylinderSegment3D(
                    start=Point3D(x=round(a[0], 4), y=round(a[1], 4), z=round(z_m, 4)),
                    end=Point3D(x=round(b[0], 4), y=round(b[1], 4), z=round(z_m, 4)),
                    radius_m=round(dia_val / 2000.0, 5),
                ),
                claims=claims,
                metadata={
                    "source_sheet": sheet.sheet_id,
                    "elevation_origin": z_origin,
                    "diameter_origin": dia_origin,
                    "geometry_quality": "exact_parametric" if calibrated else "assumed",
                },
            )
        )
    return assets


def _bbox_from_points(pts: Sequence[Tuple[float, float]]) -> Tuple[float, float, float, float]:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def extract_dxf_sheet(sheet: DrawingSheetInput) -> ExtractedSheetPayload:
    """Extract exact vector geometry and text annotations from a DXF modelspace drawing."""
    drawing: CadDrawing = read_dxf(str(sheet.path))
    warnings: List[str] = []

    if sheet.unit_scale_to_m is not None:
        if not math.isfinite(sheet.unit_scale_to_m) or sheet.unit_scale_to_m <= 0.0:
            raise ValueError(f"unit_scale_to_m must be finite and positive, got {sheet.unit_scale_to_m}")
        mpu = float(sheet.unit_scale_to_m)
        scale_source = "explicit_override"
        calibrated = True
    elif drawing.declared_metres_per_unit is not None:
        mpu = float(drawing.declared_metres_per_unit)
        scale_source = "dxf_insunits"
        calibrated = True
    else:
        mpu = 0.001  # standard CAD fallback (mm) — explicitly marked uncalibrated / assumed!
        scale_source = "uncalibrated"
        calibrated = False
        warnings.append("DXF $INSUNITS is unitless (0) and no unit_scale_to_m override was provided; quantities marked assumed.")

    # Compute sheet bounding box for SheetRegion provenance
    all_pts: List[Tuple[float, float]] = []
    for ln in drawing.lines:
        all_pts.extend([ln.a, ln.b])
    for fl in drawing.fills:
        all_pts.extend(fl.points)
    bbox = _bbox_from_points(all_pts) if all_pts else (0.0, 0.0, 1.0, 1.0)
    if bbox[2] <= bbox[0] or bbox[3] <= bbox[1]:
        bbox = (bbox[0], bbox[1], bbox[0] + 1.0, bbox[1] + 1.0)

    ev_id = f"ev-2d-{sheet.sheet_id.lower()}-{sheet.source_revision.lower()}"
    ev = Evidence(
        evidence_id=ev_id,
        source_type="dxf",
        source_id=sheet.sheet_id,
        source_revision=sheet.source_revision,
        extraction_method="vector_cad",
        confidence=0.98 if calibrated else 0.55,
        uncertainty_mm=1.0 if calibrated else None,
        coordinate_frame="world",
        timestamp=datetime.now(timezone.utc),
        sheet_ref=SheetRegion(sheet_id=sheet.sheet_id, page=1, bbox=bbox),
        status="superseded" if sheet.status == "superseded" else "active",
    )

    annotations_m: List[Tuple[str, float, float]] = []
    for txt in drawing.texts:
        if txt.dimension:
            continue
        if txt.lines:
            for line_str, pos in txt.lines:
                if line_str.strip():
                    annotations_m.append((line_str.strip(), pos[0] * mpu, pos[1] * mpu))
        elif txt.text.strip():
            annotations_m.append((txt.text.strip(), 0.0, 0.0))

    pipe_segs: List[Tuple[Tuple[float, float], Tuple[float, float]]] = []
    room_pts: List[Tuple[float, float]] = []
    equip_boxes: List[Tuple[str, Tuple[float, float, float, float]]] = []

    for ln in drawing.lines:
        if ln.dimension:
            continue
        a_m = (ln.a[0] * mpu, ln.a[1] * mpu)
        b_m = (ln.b[0] * mpu, ln.b[1] * mpu)
        if _PIPE_LAYER_RE.search(ln.layer):
            pipe_segs.append((a_m, b_m))
        elif _ROOM_LAYER_RE.search(ln.layer):
            room_pts.extend([a_m, b_m])

    # Check closed fills/polylines for rooms and equipment envelopes
    equip_idx = 0
    for fl in drawing.fills:
        if fl.dimension or len(fl.points) < 3:
            continue
        pts_m = [(p[0] * mpu, p[1] * mpu) for p in fl.points]
        if _ROOM_LAYER_RE.search(fl.layer):
            room_pts.extend(pts_m)
        elif _EQUIP_LAYER_RE.search(fl.layer):
            equip_idx += 1
            equip_boxes.append((f"EQ-{sheet.sheet_id.upper()}-{equip_idx:02d}", _bbox_from_points(pts_m)))

    assets: List[DesignAsset] = []
    rooms_count = 0
    if len(room_pts) >= 3:
        x0, y0, x1, y1 = _bbox_from_points(room_pts)
        sx, sy = x1 - x0, y1 - y0
        if sx >= 0.5 and sy >= 0.5:
            rooms_count = 1
            assets.append(
                DesignAsset(
                    asset_id=f"asset-2d-room-{sheet.sheet_id.lower()}",
                    asset_type="room",
                    tag=f"ROOM-{sheet.sheet_id.upper()}",
                    level_id="L1",
                    coordinate_frame="world",
                    geometry=BoxSolid3D(
                        center=Point3D(x=round(0.5 * (x0 + x1), 4), y=round(0.5 * (y0 + y1), 4), z=round(0.5 * sheet.default_room_height_m, 4)),
                        size_x=round(sx, 4),
                        size_y=round(sy, 4),
                        size_z=round(sheet.default_room_height_m, 4),
                    ),
                    metadata={"geometry_quality": "exact_parametric" if calibrated else "assumed"},
                    claims=[
                        PropertyClaim(
                            claim_id=f"clm-area-{sheet.sheet_id}-{sheet.source_revision}",
                            property_name="area_m2",
                            value=round(sx * sy, 4),
                            unit="m2",
                            origin="measured" if calibrated else "assumed",
                            evidence_id=ev_id,
                        )
                    ],
                )
            )

    for eq_tag, (x0, y0, x1, y1) in equip_boxes:
        sx, sy = x1 - x0, y1 - y0
        if sx >= 0.1 and sy >= 0.1:
            assets.append(
                DesignAsset(
                    asset_id=f"asset-2d-{eq_tag.lower()}",
                    asset_type="equipment",
                    tag=eq_tag,
                    level_id="L1",
                    coordinate_frame="world",
                    geometry=BoxSolid3D(
                        center=Point3D(x=round(0.5 * (x0 + x1), 4), y=round(0.5 * (y0 + y1), 4), z=0.6),
                        size_x=round(sx, 4),
                        size_y=round(sy, 4),
                        size_z=1.2,
                    ),
                    metadata={"geometry_quality": "bounding_envelope"},
                    claims=[],
                )
            )

    pipe_assets = _build_pipe_assets(pipe_segs, annotations_m, sheet, ev_id, calibrated=calibrated)
    assets.extend(pipe_assets)

    report = SheetExtractionReport(
        sheet_id=sheet.sheet_id,
        source_path=str(sheet.path),
        source_revision=sheet.source_revision,
        status=ev.status,
        document_kind="vector_dxf",
        requires_ml_or_review=not calibrated,
        scale_source=scale_source,
        metres_per_unit=mpu,
        scale_ratio=None,
        vector_segment_count=len(drawing.lines),
        text_annotation_count=len(annotations_m),
        pipes_extracted=len(pipe_assets),
        rooms_extracted=rooms_count,
        equipment_extracted=len(equip_boxes),
        warnings=warnings,
    )
    return ExtractedSheetPayload(report=report, evidence=ev, assets=assets)


def _has_pdf_image_xobjects(path: Path, page_index: int) -> bool:
    """Check via pypdfium2 whether the PDF page contains embedded raster image objects."""
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    doc = pdfium.PdfDocument(str(path))
    try:
        page = doc[page_index]
        try:
            count = raw.FPDFPage_CountObjects(page.raw)
            for i in range(count):
                obj = raw.FPDFPage_GetObject(page.raw, i)
                if raw.FPDFPageObj_GetType(obj) == raw.FPDF_PAGEOBJ_IMAGE:
                    return True
            return False
        finally:
            page.close()
    finally:
        doc.close()


def _is_colored_pipe_stroke(seg: Segment) -> bool:
    """Identify colored MEP/chilled-water pipe strokes vs black/gray architectural walls."""
    if seg.color is None:
        return False
    r, g, b = seg.color
    # Non-achromatic stroke (e.g. blue CHW supply, cyan/teal return, red fire, green condenser)
    return max(r, g, b) - min(r, g, b) >= 35


def extract_pdf_sheet(sheet: DrawingSheetInput) -> ExtractedSheetPayload:
    """Extract exact vector geometry from a PDF sheet via pypdfium2 (Apache/BSD, zero AGPL).

    Explicitly detects raster-only scanned PDFs and flags `requires_ml_or_review=True` rather
    than silently returning zero pipes as a clean drawing!
    """
    page: PageVectors = open_page(str(sheet.path), sheet.page_index)
    has_images = _has_pdf_image_xobjects(sheet.path, sheet.page_index)
    warnings: List[str] = []

    is_raster_only = len(page.segments) < 4 and (has_images or len(page.words) == 0)
    ev_id = f"ev-2d-{sheet.sheet_id.lower()}-{sheet.source_revision.lower()}"
    page_bbox = (0.0, 0.0, max(1.0, float(page.width)), max(1.0, float(page.height)))

    if is_raster_only:
        warnings.append(
            "PDF page contains no vector CAD paths (raster/scanned sheet detected); "
            "routed to ML perception / human review."
        )
        ev = Evidence(
            evidence_id=ev_id,
            source_type="pdf",
            source_id=sheet.sheet_id,
            source_revision=sheet.source_revision,
            extraction_method="vector_cad",
            confidence=0.1,
            uncertainty_mm=None,
            coordinate_frame="world",
            timestamp=datetime.now(timezone.utc),
            sheet_ref=SheetRegion(sheet_id=sheet.sheet_id, page=sheet.page_index + 1, bbox=page_bbox),
            status="superseded" if sheet.status == "superseded" else "active",
        )
        report = SheetExtractionReport(
            sheet_id=sheet.sheet_id,
            source_path=str(sheet.path),
            source_revision=sheet.source_revision,
            status=ev.status,
            document_kind="raster_only_pdf",
            requires_ml_or_review=True,
            scale_source="uncalibrated",
            metres_per_unit=None,
            scale_ratio=None,
            vector_segment_count=len(page.segments),
            text_annotation_count=len(page.words),
            pipes_extracted=0,
            rooms_extracted=0,
            equipment_extracted=0,
            warnings=warnings,
        )
        return ExtractedSheetPayload(report=report, evidence=ev, assets=[])

    # Scale calibration: explicit override -> automatic title-block/dimension detection
    if sheet.scale_ratio is not None:
        if not math.isfinite(sheet.scale_ratio) or sheet.scale_ratio <= 0.0:
            raise ValueError(f"scale_ratio must be finite and positive, got {sheet.scale_ratio}")
        ratio = float(sheet.scale_ratio)
        mpu = ratio_to_mpu(ratio)
        scale_source = "explicit_override"
        calibrated = True
    else:
        scale_res = detect_scale(page)
        if scale_res.metres_per_unit is not None and scale_res.metres_per_unit > 0.0:
            mpu = float(scale_res.metres_per_unit)
            ratio = scale_res.ratio
            scale_source = f"pdf_{scale_res.source}"
            calibrated = not scale_res.not_to_scale
            if scale_res.not_to_scale:
                warnings.append("Drawing marked Not-To-Scale (N.T.S.); extracted dimensions marked assumed.")
        else:
            ratio = 100.0
            mpu = ratio_to_mpu(ratio)
            scale_source = "uncalibrated"
            calibrated = False
            warnings.append("Could not detect PDF drawing scale from title block or dimensions; marked assumed.")

    ev = Evidence(
        evidence_id=ev_id,
        source_type="pdf",
        source_id=sheet.sheet_id,
        source_revision=sheet.source_revision,
        extraction_method="vector_cad",
        confidence=0.95 if calibrated else 0.45,
        uncertainty_mm=2.0 if calibrated else None,
        coordinate_frame="world",
        timestamp=datetime.now(timezone.utc),
        sheet_ref=SheetRegion(sheet_id=sheet.sheet_id, page=sheet.page_index + 1, bbox=page_bbox),
        status="superseded" if sheet.status == "superseded" else "active",
    )

    # Convert PDF y-down coordinates into engineering y-up metres
    h_pt = float(page.height)
    # Group words on the same horizontal text line so "CHW-HDR-01 DN200" stays together
    line_groups: List[List[Word]] = []
    for w in sorted(page.words, key=lambda x: (round(x.top / 4.0), x.x0)):
        placed = False
        for grp in line_groups:
            last = grp[-1]
            if abs(w.center[1] - last.center[1]) <= 6.0 and (w.x0 - last.x1) <= 24.0:
                grp.append(w)
                placed = True
                break
        if not placed:
            line_groups.append([w])

    annotations_m: List[Tuple[str, float, float]] = []
    for grp in line_groups:
        txt = " ".join(w.text for w in grp).strip()
        if not txt:
            continue
        cx = 0.5 * (grp[0].x0 + grp[-1].x1) * mpu
        cy = (h_pt - 0.5 * (grp[0].top + grp[-1].bottom)) * mpu
        annotations_m.append((txt, cx, cy))

    colored_segs: List[Tuple[Tuple[float, float], Tuple[float, float]]] = []
    black_segs: List[Tuple[Tuple[float, float], Tuple[float, float]]] = []
    for seg in page.segments:
        a_m = (seg.a[0] * mpu, (h_pt - seg.a[1]) * mpu)
        b_m = (seg.b[0] * mpu, (h_pt - seg.b[1]) * mpu)
        if math.hypot(b_m[0] - a_m[0], b_m[1] - a_m[1]) < 0.15:
            continue
        if _is_colored_pipe_stroke(seg):
            colored_segs.append((a_m, b_m))
        else:
            black_segs.append((a_m, b_m))

    # Room envelope from outer architectural black segments (if present)
    assets: List[DesignAsset] = []
    rooms_count = 0
    if len(black_segs) >= 4:
        pts_b = [p for seg in black_segs for p in seg]
        x0, y0, x1, y1 = _bbox_from_points(pts_b)
        sx, sy = x1 - x0, y1 - y0
        if sx >= 1.0 and sy >= 1.0:
            rooms_count = 1
            assets.append(
                DesignAsset(
                    asset_id=f"asset-2d-room-{sheet.sheet_id.lower()}",
                    asset_type="room",
                    tag=f"ROOM-{sheet.sheet_id.upper()}",
                    level_id="L1",
                    coordinate_frame="world",
                    geometry=BoxSolid3D(
                        center=Point3D(x=round(0.5 * (x0 + x1), 4), y=round(0.5 * (y0 + y1), 4), z=round(0.5 * sheet.default_room_height_m, 4)),
                        size_x=round(sx, 4),
                        size_y=round(sy, 4),
                        size_z=round(sheet.default_room_height_m, 4),
                    ),
                    metadata={"geometry_quality": "exact_parametric" if calibrated else "assumed"},
                    claims=[
                        PropertyClaim(
                            claim_id=f"clm-area-{sheet.sheet_id}-{sheet.source_revision}",
                            property_name="area_m2",
                            value=round(sx * sy, 4),
                            unit="m2",
                            origin="measured" if calibrated else "assumed",
                            evidence_id=ev_id,
                        )
                    ],
                )
            )

    pipe_assets = _build_pipe_assets(colored_segs, annotations_m, sheet, ev_id, calibrated=calibrated)
    assets.extend(pipe_assets)

    report = SheetExtractionReport(
        sheet_id=sheet.sheet_id,
        source_path=str(sheet.path),
        source_revision=sheet.source_revision,
        status=ev.status,
        document_kind="vector_pdf",
        requires_ml_or_review=not calibrated,
        scale_source=scale_source,
        metres_per_unit=mpu,
        scale_ratio=ratio,
        vector_segment_count=len(page.segments),
        text_annotation_count=len(annotations_m),
        pipes_extracted=len(pipe_assets),
        rooms_extracted=rooms_count,
        equipment_extracted=0,
        warnings=warnings,
    )
    return ExtractedSheetPayload(report=report, evidence=ev, assets=assets)


def extract_sheet(sheet: DrawingSheetInput) -> ExtractedSheetPayload:
    """Dispatch a single DXF or PDF sheet to the appropriate exact vector extractor."""
    suffix = Path(sheet.path).suffix.lower()
    if suffix == ".dxf":
        return extract_dxf_sheet(sheet)
    if suffix == ".pdf":
        return extract_pdf_sheet(sheet)
    raise ValueError(f"Unsupported 2D drawing format {suffix!r}; supported formats are .dxf and .pdf")
