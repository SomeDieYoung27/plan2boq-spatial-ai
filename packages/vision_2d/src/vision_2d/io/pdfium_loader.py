"""
Read one PDF page into the same PageVectors as loader.load_page, with pypdfium2 (Apache/BSD) instead of
pdfplumber. pdfplumber parses the content stream in pure Python: a structural layout with 1.6 million
path points took 83 s; pdfium (C++) reads it in about 3 s.

Coordinates match pdfplumber's: PDF points, origin at the top-left of the page as displayed (crop box,
page /Rotate applied), y down.
"""
import ctypes
import math
from typing import List, Optional, Tuple

from .loader import Arc, Box, PageVectors, Polygon, Segment, Word

Point = Tuple[float, float]
Matrix = Tuple[float, float, float, float, float, float]   # a b c d e f, PDF convention
IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
WORD_TOLERANCE = 3.0   # pt; pdfplumber's default x/y tolerance for grouping characters into words


def _mul(m: Matrix, n: Matrix) -> Matrix:
    """m then n: a point p goes to n(m(p))."""
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return (a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D, e * A + f * C + E, e * B + f * D + F)


def _apply(m: Matrix, x: float, y: float) -> Point:
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)


class _Display:
    """PDF user space -> displayed page coordinates (top-left origin, rotation applied)."""

    def __init__(self, crop: Tuple[float, float, float, float], rotation: int):
        self.x0, self.y0, self.x1, self.y1 = crop
        self.w, self.h = self.x1 - self.x0, self.y1 - self.y0
        self.rotation = rotation % 360

    @property
    def size(self) -> Tuple[float, float]:
        return (self.h, self.w) if self.rotation in (90, 270) else (self.w, self.h)

    def __call__(self, x: float, y: float) -> Point:
        u, v = x - self.x0, self.y1 - y        # unrotated, y down
        if self.rotation == 90:
            return (self.h - v, u)
        if self.rotation == 180:
            return (self.w - u, self.h - v)
        if self.rotation == 270:
            return (v, self.w - u)
        return (u, v)


def _matrix(raw, obj) -> Matrix:
    fs = raw.FS_MATRIX()
    if not raw.FPDFPageObj_GetMatrix(obj, ctypes.byref(fs)):
        return IDENTITY
    return (fs.a, fs.b, fs.c, fs.d, fs.e, fs.f)


def _paths(raw, page: PageVectors, obj, m: Matrix, disp: _Display):
    x, y = ctypes.c_float(), ctypes.c_float()
    fill_mode, stroke = ctypes.c_int(), ctypes.c_int()
    raw.FPDFPath_GetDrawMode(obj, ctypes.byref(fill_mode), ctypes.byref(stroke))
    filled = fill_mode.value != 0
    stroke_width = ctypes.c_float()
    width = float(stroke_width.value) if raw.FPDFPageObj_GetStrokeWidth(obj, ctypes.byref(stroke_width)) else 0.0
    color = _stroke_color(raw, obj) if stroke.value else None
    subpaths: List[List[Point]] = []
    start = current = None
    pending: List[Point] = []   # bezier points collected for the current curve
    points: List[Point] = []
    for k in range(raw.FPDFPath_CountSegments(obj)):
        seg = raw.FPDFPath_GetPathSegment(obj, k)
        raw.FPDFPathSegment_GetPoint(seg, ctypes.byref(x), ctypes.byref(y))
        p = disp(*_apply(m, x.value, y.value))
        kind = raw.FPDFPathSegment_GetType(seg)
        if kind == raw.FPDF_SEGMENT_MOVETO:
            if points:
                subpaths.append(points)
            start = current = p
            points = [p]
            pending = []
        elif kind == raw.FPDF_SEGMENT_LINETO and current is not None:
            page.segments.append(Segment(current, p, width, color))
            current = p
            points.append(p)
        elif kind == raw.FPDF_SEGMENT_BEZIERTO and current is not None:
            pending.append(p)
            if len(pending) == 3:   # two control points, then the end point
                pts = [current] + pending
                xs, ys = [q[0] for q in pts], [q[1] for q in pts]
                page.arcs.append(Arc(current, p, (min(xs), min(ys), max(xs), max(ys)), (pending[0], pending[1]),
                                     color))
                current = p
                points.append(p)
                pending = []
        if raw.FPDFPathSegment_GetClose(seg) and current is not None and start is not None:
            if current != start:
                page.segments.append(Segment(current, start, width, color))
            current = start
    if points:
        subpaths.append(points)
    if filled:
        for pts in subpaths:
            box = _as_box(pts)
            if box:
                page.boxes.append(Box(*box, filled=True))
            elif len(pts) >= 3:
                page.polygons.append(Polygon(pts))


def _stroke_color(raw, obj):
    r, g, b, a = ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint()
    if not raw.FPDFPageObj_GetStrokeColor(obj, ctypes.byref(r), ctypes.byref(g), ctypes.byref(b), ctypes.byref(a)):
        return None
    return (r.value, g.value, b.value)


def _as_box(pts: List[Point]) -> Optional[Tuple[float, float, float, float]]:
    """An axis-aligned rectangle (4 corners, maybe repeating the first) -> x0, top, x1, bottom."""
    if len(pts) == 5 and math.dist(pts[0], pts[-1]) < 1e-6:
        pts = pts[:4]
    if len(pts) != 4:
        return None
    xs = sorted({round(p[0], 3) for p in pts})
    ys = sorted({round(p[1], 3) for p in pts})
    if len(xs) != 2 or len(ys) != 2:
        return None
    return xs[0], ys[0], xs[1], ys[1]


def _objects(raw, page: PageVectors, count_fn, get_fn, holder, m: Matrix, disp: _Display, images: list):
    for i in range(count_fn(holder)):
        obj = get_fn(holder, i)
        kind = raw.FPDFPageObj_GetType(obj)
        if kind == raw.FPDF_PAGEOBJ_PATH:
            _paths(raw, page, obj, _mul(_matrix(raw, obj), m), disp)
        elif kind == raw.FPDF_PAGEOBJ_FORM:
            _objects(raw, page, raw.FPDFFormObj_CountObjects, raw.FPDFFormObj_GetObject, obj,
                     _mul(_matrix(raw, obj), m), disp, images)
        elif kind == raw.FPDF_PAGEOBJ_IMAGE:
            l, b, r, t = ctypes.c_float(), ctypes.c_float(), ctypes.c_float(), ctypes.c_float()
            if raw.FPDFPageObj_GetBounds(obj, ctypes.byref(l), ctypes.byref(b), ctypes.byref(r), ctypes.byref(t)):
                # bounds are in the containing space; inside a form, map the corners through the form matrix
                corners = [disp(*_apply(m, px, py)) for px in (l.value, r.value) for py in (b.value, t.value)]
                xs, ys = [c[0] for c in corners], [c[1] for c in corners]
                images.append((min(xs), min(ys), max(xs), max(ys)))


def _words(raw, textpage, disp: _Display) -> List[Word]:
    """
    Characters -> words the way pdfplumber groups them: font (loose) character boxes, a new word at a
    space, at a change of direction, or when the next character is more than WORD_TOLERANCE away.
    """
    words: List[Word] = []
    cur = None   # [text, x0, top, x1, bottom, upright, last box]
    rect = raw.FS_RECTF()
    rot = math.radians(disp.rotation)

    def flush():
        nonlocal cur
        if cur and cur[0].strip():
            words.append(Word(cur[0], cur[1], cur[2], cur[3], cur[4], cur[5]))
        cur = None

    for i in range(raw.FPDFText_CountChars(textpage)):
        code = raw.FPDFText_GetUnicode(textpage, i)
        ch = chr(code) if code else ""
        if not ch or ch.isspace() or raw.FPDFText_IsGenerated(textpage, i) == 1:
            flush()
            continue
        if not raw.FPDFText_GetLooseCharBox(textpage, i, ctypes.byref(rect)):
            continue
        corners = [disp(px, py) for px in (rect.left, rect.right) for py in (rect.bottom, rect.top)]
        xs, ys = [c[0] for c in corners], [c[1] for c in corners]
        box = (min(xs), min(ys), max(xs), max(ys))
        angle = raw.FPDFText_GetCharAngle(textpage, i)
        angle = 0.0 if angle < 0 else angle - rot          # text direction on the displayed page
        upright = abs(math.sin(angle)) < 0.5
        if cur is not None:
            last = cur[6]
            if upright:    # along x, aligned in y
                gap = max(box[0] - last[2], last[0] - box[2])
                off = abs(box[1] - last[1])
            else:          # along y, aligned in x
                gap = max(box[1] - last[3], last[1] - box[3])
                off = abs(box[0] - last[0])
            if upright != cur[5] or gap > WORD_TOLERANCE or off > WORD_TOLERANCE:
                flush()
        if cur is None:
            cur = [ch, box[0], box[1], box[2], box[3], upright, box]
        else:
            cur[0] += ch
            cur[1], cur[2] = min(cur[1], box[0]), min(cur[2], box[1])
            cur[3], cur[4] = max(cur[3], box[2]), max(cur[4], box[3])
            cur[6] = box
    flush()
    return words


def load_page_pdfium(pdf_page) -> PageVectors:
    """`pdf_page` is a pypdfium2 PdfPage."""
    import pypdfium2.raw as raw

    crop = tuple(float(v) for v in pdf_page.get_cropbox())
    disp = _Display(crop, int(pdf_page.get_rotation() or 0))
    width, height = disp.size
    page = PageVectors(width=width, height=height, rotation=disp.rotation)
    images: list = []
    _objects(raw, page, raw.FPDFPage_CountObjects, raw.FPDFPage_GetObject, pdf_page.raw, IDENTITY, disp, images)
    textpage = pdf_page.get_textpage()
    try:
        page.words = _words(raw, textpage.raw, disp)
    finally:
        textpage.close()
    area = sum(max(0.0, (x1 - x0) * (b - t)) for x0, t, x1, b in images)
    page.image_area_ratio = min(1.0, area / max(width * height, 1.0))
    return page
