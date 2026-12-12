"""
OCR for drawings whose text is drawn as outlines (RapidOCR: Apache-2.0, ONNX models bundled).

Many CAD exports turn text into vector shapes. The page then has no words for the steps that need them:
schedule tables, room names (TERRACE / BALCONY for parapets), sheet titles, discipline keywords. This
renders the page, reads it with RapidOCR and returns the text as Words in page points, skipping anything
that is already real text. Dimension text is left to the real text layer where there is one; OCR'd
numbers are fine for schedules but too coarse to measure a scale from.

Optional: if RapidOCR or its OpenCV dependency can't load (e.g. a Linux server without libGL), OCR is
off and everything else works as before. TAKEOFF_OCR = "off" turns it off on purpose.
"""
import logging
import os
from functools import lru_cache
from typing import List, Optional, Sequence

from .loader import Word

logger = logging.getLogger(__name__)

RENDER_SCALE = 2.5        # px per pt; small schedule text needs ~12 px glyphs
MAX_RENDER_PX = 5000
MIN_SCORE = 0.5
# The bundled model reads Chinese too; drawings here are English, so anything else is a misread
_ALLOWED = set(chr(c) for c in range(32, 127)) | set("’‘′″“”×–—°½¼¾")


@lru_cache(maxsize=1)
def _engine():
    try:
        from rapidocr_onnxruntime import RapidOCR
        return RapidOCR()
    except Exception as exc:  # noqa: BLE001 - missing package, missing libGL, broken model: OCR is optional
        logger.warning("OCR unavailable: %s", exc)
        return None


def ocr_enabled() -> bool:
    if os.environ.get("TAKEOFF_OCR", "auto").lower() == "off":
        return False
    return _engine() is not None


def _overlaps(w: Word, real: Sequence[Word]) -> bool:
    cx, cy = w.center
    for r in real:
        if r.x0 - 1 <= cx <= r.x1 + 1 and r.top - 1 <= cy <= r.bottom + 1:
            return True
        rx, ry = r.center
        if w.x0 <= rx <= w.x1 and w.top <= ry <= w.bottom:
            return True
    return False


def _split(text: str, x0: float, top: float, x1: float, bottom: float, upright: bool) -> List[Word]:
    """One OCR line -> words, positions shared out by character count."""
    parts = text.split()
    if len(parts) <= 1:
        return [Word(text.strip(), x0, top, x1, bottom, upright)] if text.strip() else []
    total = sum(len(p) for p in parts) + len(parts) - 1
    words, pos = [], 0
    for p in parts:
        a, b = pos / total, (pos + len(p)) / total
        if upright:
            words.append(Word(p, x0 + (x1 - x0) * a, top, x0 + (x1 - x0) * b, bottom, True))
        else:
            words.append(Word(p, x0, bottom - (bottom - top) * b, x1, bottom - (bottom - top) * a, False))
        pos += len(p) + 1
    return words


def ocr_words(path: str, page_index: int, existing: Sequence[Word] = ()) -> List[Word]:
    """Words read from the rendered page that aren't already in `existing` (the PDF's real text)."""
    engine = _engine() if ocr_enabled() else None
    if engine is None:
        return []
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(path)
    try:
        page = doc[page_index]
        w, h = page.get_size()
        scale = min(RENDER_SCALE, MAX_RENDER_PX / max(w, h, 1.0))
        image = page.render(scale=scale).to_numpy()
    finally:
        doc.close()
    return ocr_image(image, scale, existing, where=f"page {page_index + 1} of {path}")


def ocr_image(image, scale: float, existing: Sequence[Word] = (), where: str = "") -> List[Word]:
    """Words read off a rendered image (`scale` px per pt; a scanned page's straightened render), as page Words."""
    engine = _engine() if ocr_enabled() else None
    if engine is None:
        return []
    if getattr(image, "ndim", 3) == 2:      # a grey render: the engine wants three channels
        import numpy as np
        image = np.repeat(image[..., None], 3, axis=2)
    try:
        result, _ = engine(image)
    except Exception as exc:  # noqa: BLE001 - a failed OCR pass must not fail the upload
        logger.warning("OCR failed on %s: %s", where or "an image", exc)
        return []
    out: List[Word] = []
    for box, text, score in result or []:
        if float(score) < MIN_SCORE or not str(text).strip() or not set(str(text)) <= _ALLOWED:
            continue
        xs = [p[0] / scale for p in box]
        ys = [p[1] / scale for p in box]
        x0, x1, top, bottom = min(xs), max(xs), min(ys), max(ys)
        upright = not ((bottom - top) > 1.8 * (x1 - x0) and len(str(text).strip()) > 2)
        for word in _split(str(text), x0, top, x1, bottom, upright):
            if not _overlaps(word, existing):
                word.ocr = True
                out.append(word)
    return out


def words_from_json(rows: Optional[list]) -> List[Word]:
    """Words stored on a sheet (analysis["ocr_words"]) back into Word objects."""
    return [Word(r[0], r[1], r[2], r[3], r[4], bool(r[5]), ocr=True) for r in rows or [] if len(r) >= 6]


def words_to_json(words: Sequence[Word]) -> list:
    return [[w.text, round(w.x0, 2), round(w.top, 2), round(w.x1, 2), round(w.bottom, 2), w.upright] for w in words]
