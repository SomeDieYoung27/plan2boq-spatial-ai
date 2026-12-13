"""2D Engineering Drawing Perception (`vision_2d`): hybrid exact Vector CAD/PDF extraction
into `core_bim` `DesignGraph` with traceable sheet, scale, and revision lineage."""

from .extractors import (
    DrawingSheetInput,
    ExtractedSheetPayload,
    SheetExtractionReport,
    extract_dxf_sheet,
    extract_pdf_sheet,
    extract_sheet,
)
from .pipeline import Extraction2DResult, extract_2d_package_to_graph
from .schedule import ParsedSchedule, SchedulePipeRow, parse_pipe_schedule_csv

__all__ = [
    "DrawingSheetInput",
    "ExtractedSheetPayload",
    "Extraction2DResult",
    "ParsedSchedule",
    "SchedulePipeRow",
    "SheetExtractionReport",
    "extract_2d_package_to_graph",
    "extract_dxf_sheet",
    "extract_pdf_sheet",
    "extract_sheet",
    "parse_pipe_schedule_csv",
]
