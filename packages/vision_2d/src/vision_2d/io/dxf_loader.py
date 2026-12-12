"""
Read a DXF's model space into plain primitives with their layer and block, in drawing units (y up).

Block references are expanded (nested ones too), keeping the chain of block names so a line inside a
"DOOR-900" block can be told from a wall line. Dynamic blocks are stored under anonymous names (*U6); their
original name ("Window") is read back from the block record. Entities on layer 0 inside a block take the layer of the
block reference, as AutoCAD draws them. Dimensions are expanded too but marked, so they are drawn on the
review page and never become walls. Paper space, XREF contents and proxy objects (AutoCAD Architecture
walls) aren't read: they're counted in `skipped` so the extractor can say so.

ezdxf (MIT) does the parsing; `ezdxf.recover` copes with the slightly broken files many CAD tools write.
"""
import math
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

P = Tuple[float, float]

ARC_SAGITTA = 0.002          # flattening tolerance as a share of the arc radius
MAX_DEPTH = 8                # nested block references deeper than this are skipped (cyclic or broken files)
CHAR_WIDTH = 0.6             # average character width / text height, for text without font metrics

INSUNITS_METRES = {1: 0.0254, 2: 0.3048, 4: 0.001, 5: 0.01, 6: 1.0, 14: 0.1}
INSUNITS_NAMES = {0: "unitless", 1: "inches", 2: "feet", 4: "millimetres", 5: "centimetres", 6: "metres",
                  14: "decimetres"}


@dataclass
class Item:
    layer: str
    handle: str
    blocks: Tuple[str, ...] = ()          # block names from the outermost reference inwards
    owner: Optional[str] = None           # handle of the outermost block reference
    dimension: bool = False               # part of a DIMENSION entity


@dataclass
class CadLine(Item):
    a: P = (0.0, 0.0)
    b: P = (0.0, 0.0)


@dataclass
class CadArc(Item):
    center: P = (0.0, 0.0)
    radius: float = 0.0
    start: P = (0.0, 0.0)
    end: P = (0.0, 0.0)
    sweep: float = 0.0                     # degrees
    points: List[P] = field(default_factory=list)   # flattened, for drawing and the bbox


@dataclass
class CadText(Item):
    text: str = ""
    lines: List[Tuple[str, P]] = field(default_factory=list)   # (line text, left-bottom of the line)
    height: float = 0.0
    rotation: float = 0.0                  # degrees
    attrib: Optional[str] = None           # ATTRIB tag, for block attributes


@dataclass
class CadFill(Item):
    points: List[P] = field(default_factory=list)   # closed outline
    solid: bool = False                    # a solid hatch / SOLID; False = pattern hatch or closed polyline


@dataclass
class CadInsert(Item):
    name: str = ""
    insert: P = (0.0, 0.0)
    rotation: float = 0.0
    attribs: Dict[str, str] = field(default_factory=dict)
    bbox: Optional[Tuple[float, float, float, float]] = None   # of its expanded geometry
    arcs: List["CadArc"] = field(default_factory=list)          # arcs inside it (a door's swing)


@dataclass
class CadDrawing:
    insunits: int = 0
    measurement: Optional[int] = None      # $MEASUREMENT: 0 imperial, 1 metric
    lines: List[CadLine] = field(default_factory=list)
    arcs: List[CadArc] = field(default_factory=list)
    texts: List[CadText] = field(default_factory=list)
    fills: List[CadFill] = field(default_factory=list)
    inserts: List[CadInsert] = field(default_factory=list)
    layers: Dict[str, int] = field(default_factory=dict)          # layer -> entities read on it
    block_names: Dict[str, int] = field(default_factory=dict)     # block -> references
    skipped: Dict[str, int] = field(default_factory=dict)         # entity type -> count not read
    xrefs: List[str] = field(default_factory=list)

    @property
    def declared_metres_per_unit(self) -> Optional[float]:
        return INSUNITS_METRES.get(self.insunits)


def read_dxf(path: str) -> CadDrawing:
    from ezdxf import recover

    doc, _auditor = recover.readfile(path)
    drawing = CadDrawing(insunits=int(doc.header.get("$INSUNITS", 0) or 0),
                         measurement=doc.header.get("$MEASUREMENT"))
    xref_blocks = {b.name for b in doc.blocks if b.block is not None and b.block.is_xref}
    reader = _Reader(drawing, xref_blocks, _dynamic_names(doc))
    for entity in doc.modelspace():
        reader.add(entity, (), None, None, 0)
    return drawing


def _dynamic_names(doc) -> Dict[str, str]:
    """{"*U6": "Window"}: a dynamic block's copies point back to the block they were made from."""
    names = {}
    for block in doc.blocks:
        record = block.block_record
        if not block.name.startswith("*") or record is None or not record.has_xdata("AcDbBlockRepBTag"):
            continue
        try:
            handles = [v for code, v in record.get_xdata("AcDbBlockRepBTag") if code == 1005]
            original = doc.entitydb.get(handles[0]) if handles else None
            if original is not None and original.dxf.get("name"):
                names[block.name] = original.dxf.name
        except Exception:  # noqa: BLE001 - a broken back-link just leaves the anonymous name
            continue
    return names


class _Reader:
    def __init__(self, drawing: CadDrawing, xref_blocks, dynamic_names: Dict[str, str]):
        self.d = drawing
        self.xref_blocks = xref_blocks
        self.dynamic_names = dynamic_names

    def _layer(self, entity, parent_layer: Optional[str]) -> str:
        layer = entity.dxf.get("layer", "0") or "0"
        if layer == "0" and parent_layer:
            return parent_layer
        return layer

    def _count(self, layer: str):
        self.d.layers[layer] = self.d.layers.get(layer, 0) + 1

    def add(self, entity, blocks: Tuple[str, ...], owner: Optional[str], parent_layer: Optional[str], depth: int,
            dimension: bool = False):
        kind = entity.dxftype()
        layer = self._layer(entity, parent_layer)
        handle = entity.dxf.get("handle") or owner or ""
        base = dict(layer=layer, handle=handle, blocks=blocks, owner=owner, dimension=dimension)
        try:
            if kind == "LINE":
                a, b = entity.dxf.start, entity.dxf.end
                self.d.lines.append(CadLine(a=(a.x, a.y), b=(b.x, b.y), **base))
            elif kind in ("LWPOLYLINE", "POLYLINE"):
                if kind == "POLYLINE" and not (entity.is_2d_polyline or entity.is_3d_polyline):
                    self._skip(kind + " (mesh)")
                    return
                for part in entity.virtual_entities():
                    self.add(part, blocks, owner, layer, depth, dimension)
                if entity.is_closed:
                    pts = [(p[0], p[1]) for p in _polyline_points(entity)]
                    if len(pts) >= 3:
                        self.d.fills.append(CadFill(points=pts, solid=False, **base))
                return
            elif kind in ("ARC", "CIRCLE"):
                self._arc(entity, base)
            elif kind in ("ELLIPSE", "SPLINE"):
                pts = [(v.x, v.y) for v in entity.flattening(_span(entity) * ARC_SAGITTA or 0.01)]
                for a, b in zip(pts, pts[1:]):
                    self.d.lines.append(CadLine(a=a, b=b, **base))
            elif kind in ("TEXT", "ATTRIB", "MTEXT"):
                text = self._text(entity, base)
                if text is not None:
                    self.d.texts.append(text)
            elif kind == "HATCH":
                self._hatch(entity, base)
            elif kind in ("SOLID", "TRACE", "3DFACE"):
                pts = _solid_points(entity)
                if len(pts) >= 3:
                    self.d.fills.append(CadFill(points=pts, solid=True, **base))
            elif kind == "INSERT":
                self._insert(entity, blocks, owner, layer, depth, dimension)
                return
            elif kind in ("DIMENSION", "ARC_DIMENSION", "LARGE_RADIAL_DIMENSION", "LEADER", "MULTILEADER"):
                for part in entity.virtual_entities():
                    self.add(part, blocks, owner or handle, layer, depth + 1, dimension=True)
                return
            elif kind == "MLINE":
                for part in entity.virtual_entities():
                    self.add(part, blocks, owner, layer, depth, dimension)
                return
            elif kind in ("POINT", "VIEWPORT", "ATTDEF", "XLINE", "RAY", "WIPEOUT", "IMAGE"):
                return
            else:
                self._skip(kind)
                return
        except Exception:   # noqa: BLE001 - one broken entity shouldn't lose the drawing
            self._skip(kind + " (unreadable)")
            return
        self._count(layer)

    def _skip(self, kind: str):
        self.d.skipped[kind] = self.d.skipped.get(kind, 0) + 1

    def _arc(self, entity, base):
        r = float(entity.dxf.radius)
        if r <= 0:
            return
        ocs = entity.ocs()
        c = ocs.to_wcs(entity.dxf.center)
        if entity.dxftype() == "CIRCLE":
            pts = [(v.x, v.y) for v in entity.flattening(r * ARC_SAGITTA)]
            start = end = (c.x + r, c.y)
            sweep = 360.0
        else:
            pts = [(v.x, v.y) for v in entity.flattening(r * ARC_SAGITTA)]
            s, e = entity.start_point, entity.end_point
            start, end = (s.x, s.y), (e.x, e.y)
            sweep = (entity.dxf.end_angle - entity.dxf.start_angle) % 360 or 360.0
        self.d.arcs.append(CadArc(center=(c.x, c.y), radius=r, start=start, end=end, sweep=sweep, points=pts, **base))

    def _text(self, entity, base) -> Optional[CadText]:
        kind = entity.dxftype()
        if kind == "MTEXT":
            raw = entity.plain_text()
            height = float(entity.dxf.get("char_height", 0) or 0)
            rotation = float(entity.get_rotation())
            lines = [ln.strip() for ln in raw.split("\n") if ln.strip()]
            if not lines or height <= 0:
                return None
            ins = entity.dxf.insert
            width = max(len(ln) for ln in lines) * CHAR_WIDTH * height
            spacing = 1.667 * height * float(entity.dxf.get("line_spacing_factor", 1) or 1)
            total = height + spacing * (len(lines) - 1)
            ap = int(entity.dxf.get("attachment_point", 1) or 1)
            col, row = (ap - 1) % 3, (ap - 1) // 3          # 0 left/top .. 2 right/bottom
            left = -width * col / 2
            top = {0: 0.0, 1: total / 2, 2: total}[row]       # how far the insert sits above the block's top
            out = []
            for i, ln in enumerate(lines):
                w = len(ln) * CHAR_WIDTH * height
                x = left + (width - w) * col / 2
                y = top - height - i * spacing
                out.append((ln, _rotate((x, y), rotation, (ins.x, ins.y))))
            return CadText(text=" ".join(lines), lines=out, height=height, rotation=rotation, **base)
        text = entity.plain_text() if hasattr(entity, "plain_text") else entity.dxf.get("text", "")
        text = (text or "").strip()
        height = float(entity.dxf.get("height", 0) or 0)
        if not text or height <= 0:
            return None
        rotation = float(entity.dxf.get("rotation", 0) or 0)
        halign, valign = int(entity.dxf.get("halign", 0) or 0), int(entity.dxf.get("valign", 0) or 0)
        # left-aligned, "aligned" and "fit" text start at the insert; the other alignments at the align point
        use_align = (halign or valign) and halign not in (3, 5) and entity.dxf.hasattr("align_point")
        ref = entity.dxf.align_point if use_align else entity.dxf.insert
        width = len(text) * CHAR_WIDTH * height * float(entity.dxf.get("width", 1) or 1)
        x = {0: 0.0, 1: -width / 2, 2: -width, 3: 0.0, 4: -width / 2, 5: 0.0}.get(halign, 0.0)
        y = {0: 0.0, 1: 0.0, 2: -height / 2, 3: -height}.get(valign, 0.0)
        if halign == 4:
            y = -height / 2
        attrib = entity.dxf.get("tag") if kind == "ATTRIB" else None
        return CadText(text=text, lines=[(text, _rotate((x, y), rotation, (ref.x, ref.y)))], height=height,
                       rotation=rotation, attrib=attrib, **base)

    def _hatch(self, entity, base):
        from ezdxf import path as ezpath

        solid = bool(entity.dxf.get("solid_fill", 0))
        for p in ezpath.from_hatch(entity):
            pts = [(v.x, v.y) for v in p.flattening(max(_bbox_size(p) * 0.001, 1e-6))]
            if len(pts) >= 4:
                self.d.fills.append(CadFill(points=pts[:-1] if pts[0] == pts[-1] else pts, solid=solid, **base))

    def _insert(self, entity, blocks, owner, layer, depth, dimension):
        name = entity.dxf.get("name", "")
        if name in self.xref_blocks:
            self.d.xrefs.append(name)
            return
        if depth >= MAX_DEPTH:
            self._skip("INSERT (nested too deep)")
            return
        name = self.dynamic_names.get(name, name)
        self.d.block_names[name] = self.d.block_names.get(name, 0) + 1
        handle = entity.dxf.get("handle") or ""
        chain = blocks + (name,)
        top = owner or handle
        ins = entity.dxf.insert
        record = CadInsert(layer=layer, handle=handle, blocks=blocks, owner=owner, dimension=dimension, name=name,
                           insert=(ins.x, ins.y), rotation=float(entity.dxf.get("rotation", 0) or 0),
                           attribs={a.dxf.tag.upper(): (a.dxf.text or "").strip() for a in entity.attribs})
        first = (len(self.d.lines), len(self.d.arcs), len(self.d.fills))
        for part in entity.virtual_entities():
            self.add(part, chain, top, layer, depth + 1, dimension)
        for attrib in entity.attribs:
            if not attrib.is_invisible:
                self.add(attrib, chain, top, layer, depth + 1, dimension)
        pts = [p for ln in self.d.lines[first[0]:] for p in (ln.a, ln.b)]
        pts += [p for arc in self.d.arcs[first[1]:] for p in arc.points]
        pts += [p for f in self.d.fills[first[2]:] for p in f.points]
        if pts:
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            record.bbox = (min(xs), min(ys), max(xs), max(ys))
        record.arcs = self.d.arcs[first[1]:]
        self.d.inserts.append(record)
        self._count(layer)


def _rotate(p: P, degrees: float, origin: P) -> P:
    a = math.radians(degrees)
    c, s = math.cos(a), math.sin(a)
    return (origin[0] + p[0] * c - p[1] * s, origin[1] + p[0] * s + p[1] * c)


def _polyline_points(entity) -> List[P]:
    if entity.dxftype() == "LWPOLYLINE":
        ocs = entity.ocs()
        return [(v.x, v.y) for v in (ocs.to_wcs((x, y, entity.dxf.get("elevation", 0))) for x, y in
                                     entity.get_points("xy"))]
    return [(v.x, v.y) for v in entity.points_in_wcs()] if hasattr(entity, "points_in_wcs") else \
        [(v.dxf.location.x, v.dxf.location.y) for v in entity.vertices]


def _solid_points(entity) -> List[P]:
    vs = [entity.dxf.get(k) for k in ("vtx0", "vtx1", "vtx2", "vtx3")]
    vs = [v for v in vs if v is not None]
    if entity.dxftype() in ("SOLID", "TRACE") and len(vs) == 4:
        vs = [vs[0], vs[1], vs[3], vs[2]]     # SOLID stores its corners in Z order
    pts = []
    for v in vs:
        p = (v[0], v[1])
        if not pts or p != pts[-1]:
            pts.append(p)
    return pts


def _span(entity) -> float:
    try:
        pts = list(entity.flattening(1e9))
        xs, ys = [v.x for v in pts], [v.y for v in pts]
        return max(max(xs) - min(xs), max(ys) - min(ys))
    except Exception:  # noqa: BLE001
        return 1.0


def _bbox_size(p) -> float:
    pts = list(p.control_vertices())
    if not pts:
        return 1.0
    xs, ys = [v.x for v in pts], [v.y for v in pts]
    return max(max(xs) - min(xs), max(ys) - min(ys), 1e-6)


TOKEN = re.compile(r"[A-Z]+|\d+")


def tokens(name: str) -> List[str]:
    """'A-WALL-EXT', 'Door_900' -> ['A', 'WALL', 'EXT'], ['DOOR', '900']"""
    return TOKEN.findall((name or "").upper())
