"""
Read one PDF page into plain vector primitives.

`open_page` / `iter_pages` use pypdfium2 (pdfium_loader.py): much faster on heavy pages. `load_page`
reads a pdfplumber (MIT) page into the same structures and is kept for comparison and older scripts.

All coordinates are PDF points with the origin at the top-left of the page, which is
what pdfplumber reports and what pdf.js uses for overlays.
"""
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

Point = Tuple[float, float]
Color = Tuple[int, int, int]   # stroke colour, 0-255 RGB (MEP layouts colour their runs by type)


@dataclass
class Segment:
    a: Point
    b: Point
    width: float = 0.0
    color: Optional[Color] = None


@dataclass
class Arc:
    """A Bezier curve (door swings, MEP runs). Walls only use its end points and control-point bbox."""
    start: Point
    end: Point
    bbox: Tuple[float, float, float, float]  # x0, top, x1, bottom
    ctrl: Optional[Tuple[Point, Point]] = None   # the two control points, for the curve's length
    color: Optional[Color] = None

    def length(self, steps: int = 16) -> float:
        """Length along the curve (flattened); the chord when the control points aren't known."""
        if not self.ctrl:
            return ((self.end[0] - self.start[0]) ** 2 + (self.end[1] - self.start[1]) ** 2) ** 0.5
        (x0, y0), (x1, y1), (x2, y2), (x3, y3) = self.start, self.ctrl[0], self.ctrl[1], self.end
        total, px, py = 0.0, x0, y0
        for i in range(1, steps + 1):
            t = i / steps
            u = 1 - t
            x = u * u * u * x0 + 3 * u * u * t * x1 + 3 * u * t * t * x2 + t * t * t * x3
            y = u * u * u * y0 + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t * t * t * y3
            total += ((x - px) ** 2 + (y - py) ** 2) ** 0.5
            px, py = x, y
        return total


@dataclass
class Box:
    x0: float
    top: float
    x1: float
    bottom: float
    filled: bool


@dataclass
class Polygon:
    """A filled closed path (solid columns, poché). Points in page points."""
    points: List[Point]

    @property
    def bbox(self) -> Tuple[float, float, float, float]:
        xs, ys = [p[0] for p in self.points], [p[1] for p in self.points]
        return min(xs), min(ys), max(xs), max(ys)

    @property
    def area(self) -> float:
        pts = self.points
        return abs(sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
                       for i in range(len(pts)))) / 2


@dataclass
class Word:
    text: str
    x0: float
    top: float
    x1: float
    bottom: float
    upright: bool = True   # False: the text runs vertically on the page
    ocr: bool = False      # read by OCR from the rendered page (text drawn as outlines)

    @property
    def center(self) -> Point:
        return ((self.x0 + self.x1) / 2, (self.top + self.bottom) / 2)


@dataclass
class PageVectors:
    width: float
    height: float
    rotation: int
    segments: List[Segment] = field(default_factory=list)
    arcs: List[Arc] = field(default_factory=list)
    boxes: List[Box] = field(default_factory=list)
    polygons: List[Polygon] = field(default_factory=list)
    words: List[Word] = field(default_factory=list)
    image_area_ratio: float = 0.0
    source: str = "vector"        # "scan": traced off a scanned drawing (scan.py), not the PDF's own lines
    tips: List[Tuple[float, float, str]] = field(default_factory=list)   # arrow tips traced off a scan (x, y, h|v)
    # a scan only: its ink mask (raster.InkMask, from the pixels traced) and what scan.look found (ScanInfo.as_dict)
    ink: Optional[object] = field(default=None, repr=False, compare=False)
    scan: Optional[dict] = field(default=None, repr=False, compare=False)

    @property
    def is_vector(self) -> bool:
        return len(self.segments) >= 20 and self.image_area_ratio < 0.5

    @property
    def readable(self) -> bool:
        """Lines to read: the PDF's own (vector), or traced off a scanned drawing."""
        return self.is_vector or self.source == "scan"

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)


def _path_segments(path, width) -> Tuple[List[Segment], List[Arc]]:
    segments, arcs = [], []
    start = current = None
    for op in path:
        kind = op[0]
        if kind == "m":
            start = current = tuple(op[1])
        elif kind == "l" and current is not None:
            nxt = tuple(op[1])
            segments.append(Segment(current, nxt, width))
            current = nxt
        elif kind == "c" and current is not None:
            pts = [current] + [tuple(p) for p in op[1:]]
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            arcs.append(Arc(current, pts[-1], (min(xs), min(ys), max(xs), max(ys))))
            current = pts[-1]
        elif kind == "h" and current is not None and start is not None and current != start:
            segments.append(Segment(current, start, width))
            current = start
    return segments, arcs


def _words(pdf_page) -> List[Word]:
    """Words in reading order, including vertical text (dimensions along vertical dimension lines)."""
    words = [Word(w["text"], w["x0"], w["top"], w["x1"], w["bottom"], True)
             for w in pdf_page.extract_words(keep_blank_chars=False, use_text_flow=False, extra_attrs=["upright"])
             if w.get("upright", True)]
    # Vertical text: the char matrix says which way it reads (b > 0: bottom-to-top).
    for reads_up in (True, False):
        def keep(obj, reads_up=reads_up):
            if obj.get("object_type") != "char" or obj.get("upright", True):
                return False
            return (obj["matrix"][1] > 0) == reads_up
        rotated = pdf_page.filter(keep)
        if not rotated.chars:
            continue
        for w in rotated.extract_words(keep_blank_chars=False, char_dir_rotated="btt" if reads_up else "ttb"):
            words.append(Word(w["text"], w["x0"], w["top"], w["x1"], w["bottom"], False))
    return words


def load_page(pdf_page) -> PageVectors:
    """`pdf_page` is a pdfplumber Page."""
    page = PageVectors(width=float(pdf_page.width), height=float(pdf_page.height),
                       rotation=int(pdf_page.rotation or 0))

    for line in pdf_page.lines:
        pts = line.get("pts") or [(line["x0"], line["top"]), (line["x1"], line["bottom"])]
        for a, b in zip(pts, pts[1:]):
            page.segments.append(Segment(tuple(a), tuple(b), float(line.get("linewidth") or 0)))

    for rect in pdf_page.rects:
        page.boxes.append(Box(rect["x0"], rect["top"], rect["x1"], rect["bottom"], bool(rect.get("fill"))))
        x0, t, x1, b = rect["x0"], rect["top"], rect["x1"], rect["bottom"]
        corners = [(x0, t), (x1, t), (x1, b), (x0, b)]
        for i in range(4):
            page.segments.append(Segment(corners[i], corners[(i + 1) % 4], float(rect.get("linewidth") or 0)))

    for curve in pdf_page.curves:
        width = float(curve.get("linewidth") or 0)
        path = curve.get("path")
        if path:
            segs, arcs = _path_segments(path, width)
        else:
            pts = [tuple(p) for p in curve.get("pts", [])]
            segs, arcs = [Segment(a, b, width) for a, b in zip(pts, pts[1:])], []
        page.segments.extend(segs)
        page.arcs.extend(arcs)
        pts = [tuple(p) for p in curve.get("pts", [])]
        if curve.get("fill") and len(pts) >= 3:
            page.polygons.append(Polygon(pts))

    page.words = _words(pdf_page)

    page_area = max(page.width * page.height, 1.0)
    image_area = sum(max(0.0, (im["x1"] - im["x0"]) * (im["bottom"] - im["top"])) for im in pdf_page.images)
    page.image_area_ratio = min(1.0, image_area / page_area)
    return page


def open_page(path: str, page_index: int) -> PageVectors:
    import pypdfium2 as pdfium

    from .pdfium_loader import load_page_pdfium

    doc = pdfium.PdfDocument(path)
    try:
        if page_index >= len(doc):
            raise IndexError(f"page {page_index + 1} does not exist ({len(doc)} pages)")
        return load_page_pdfium(doc[page_index])
    finally:
        doc.close()


def iter_pages(path: str, skip=()):
    """(page count, generator of PageVectors) for every page of a PDF; pages in `skip` yield None unread."""
    import pypdfium2 as pdfium

    from .pdfium_loader import load_page_pdfium

    doc = pdfium.PdfDocument(path)

    def pages():
        try:
            for i in range(len(doc)):
                yield None if i in skip else load_page_pdfium(doc[i])
        finally:
            doc.close()
    return len(doc), pages()
