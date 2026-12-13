"""Load a DXF once and build a light spatial index of everything the pipeline needs:
entity bounding boxes (for region rendering), texts, dimensions and leaders.

Large structural DXFs (100-250 MB, 100k+ entities) are normal; ezdxf's recover mode is used
because files exported from different CAD versions are often slightly broken."""
from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field

import numpy as np
import ezdxf
from ezdxf import bbox as ezbbox
from ezdxf import recover

log = logging.getLogger(__name__)
logging.getLogger("ezdxf").setLevel(logging.ERROR)

_MTEXT_CODES = re.compile(r"\\[A-Za-z][^;\\]*;|\\[PNnX~]|[{}]")


def clean_text(t: str) -> str:
    t = (t or "").replace("%%U", "").replace("%%u", "").replace("%%C", "Ø").replace("%%c", "Ø").replace("%%D", "°")
    t = _MTEXT_CODES.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip()


@dataclass
class TextItem:
    layer: str
    x: float
    y: float
    text: str
    height: float
    rot: float
    source: str = "TEXT"


@dataclass
class DimItem:
    layer: str
    text: str            # displayed text (override or measurement)
    value: float         # measured length in model units
    p1: tuple            # extension line origins
    p2: tuple
    p0: tuple            # dimension line location
    angle: float
    x: float = 0.0       # mid-point of the dimension line
    y: float = 0.0


@dataclass
class DxfIndex:
    path: str
    doc: object
    ents: list = field(default_factory=list)          # entity objects
    boxes: np.ndarray | None = None                   # (n, 4) x0 y0 x1 y1
    layers: list = field(default_factory=list)
    texts: list[TextItem] = field(default_factory=list)
    dims: list[DimItem] = field(default_factory=list)
    leaders: list[list[tuple]] = field(default_factory=list)
    hsegs: np.ndarray | None = None                   # (n, 3) y, x0, x1  horizontal line pieces
    vsegs: np.ndarray | None = None                   # (n, 3) x, y0, y1  vertical line pieces
    audit_errors: int = 0
    exploded: int = 0                                 # block inserts read entity by entity (SH9)
    ignored: dict = field(default_factory=dict)       # layer -> entities not indexed (architectural, SH10)

    # ------------------------------------------------------------------ queries
    def ents_in(self, x0, y0, x1, y1, max_rel_size: float = 4.0):
        b = self.boxes
        w = max(x1 - x0, 1.0)
        m = (b[:, 2] >= x0) & (b[:, 0] <= x1) & (b[:, 3] >= y0) & (b[:, 1] <= y1) & ((b[:, 2] - b[:, 0]) < max_rel_size * w)
        return [self.ents[i] for i in np.nonzero(m)[0]]

    def count_in(self, x0, y0, x1, y1) -> int:
        b = self.boxes
        return int(((b[:, 2] >= x0) & (b[:, 0] <= x1) & (b[:, 3] >= y0) & (b[:, 1] <= y1)).sum())

    def texts_in(self, x0, y0, x1, y1) -> list[TextItem]:
        return [t for t in self.texts if x0 <= t.x <= x1 and y0 <= t.y <= y1]

    def dims_in(self, x0, y0, x1, y1) -> list[DimItem]:
        return [d for d in self.dims if x0 <= d.x <= x1 and y0 <= d.y <= y1]

    def leaders_in(self, x0, y0, x1, y1):
        return [l for l in self.leaders if x0 <= l[0][0] <= x1 and y0 <= l[0][1] <= y1]


def _text_of(e) -> tuple[str, float, float, float, float] | None:
    t = e.dxftype()
    try:
        if t in ("TEXT", "ATTRIB", "ATTDEF"):
            p = e.dxf.align_point if e.dxf.get("halign", 0) and e.dxf.hasattr("align_point") else e.dxf.insert
            return e.dxf.text, p[0], p[1], e.dxf.get("height", 0) or 0, e.dxf.get("rotation", 0) or 0
        if t == "MTEXT":
            p = e.dxf.insert
            return e.plain_text(), p[0], p[1], e.dxf.get("char_height", 0) or 0, e.dxf.get("rotation", 0) or 0
    except Exception:
        return None
    return None


def _dim_of(e) -> DimItem | None:
    try:
        meas = float(e.get_measurement())
    except Exception:
        meas = float("nan")
    raw = e.dxf.get("text", "") or ""
    mtxt = f"{meas:.0f}" if not math.isnan(meas) else ""
    if raw.strip() in ("", "<>"):
        shown = mtxt
    else:
        shown = clean_text(raw.replace("<>", mtxt))
        if re.search(r"[A-Za-z]", shown) and mtxt and mtxt not in shown:
            shown = f"{shown} [measured {mtxt}]"
    p0 = tuple(e.dxf.get("defpoint", (0, 0, 0)))[:2]
    p1 = tuple(e.dxf.get("defpoint2", (0, 0, 0)))[:2]
    p2 = tuple(e.dxf.get("defpoint3", (0, 0, 0)))[:2]
    tm = tuple(e.dxf.get("text_midpoint", p0))[:2]
    return DimItem(layer=e.dxf.layer, text=shown, value=meas, p1=p1, p2=p2, p0=p0,
                   angle=float(e.dxf.get("angle", 0) or 0), x=tm[0], y=tm[1])


# SH10: architectural background drawn into structural sheets (JAG: SS_FURNITURE, SS_DOOR, GLASS, sanitary
# fittings; RAD: I-FURN-FREE, FLOORING) carries no steel. Entities on these layers are not indexed. Cut-out,
# shaft and opening layers stay (they deduct from slabs) even when named after plumbing or electrics.
ARCH_LAYERS = (r"FURNITURE|\bFURN|SANITAR|PLUMBING(?!.*(CUT|SHAFT|OPEN))|\b[WRS]WP\b|GLASS|GLAZ|WINDOW|DOOR"
               r"|\bTILE|FLOORING|LANDSCAP|ARCHI|INTERIOR|WARDROBE")
KEEP_LAYERS = r"CUT\s*-?\s*OUT|SHAFT|OPENING"


def load_dxf(path: str, expand_block_text: bool = True, max_block_entities: int = 3000,
             explode_min: int = 100, explode_depth: int = 3,
             ignore_layers: str | None = ARCH_LAYERS, keep_layers: str | None = KEEP_LAYERS) -> DxfIndex:
    """Read the file and index it. Typical 150 MB file: 1-3 minutes, 1-3 GB RAM.

    SH9: a block insert of `explode_min` entities or more is a drawing stored as a block (JWC keeps a whole
    framing plan, 713 entities, in one insert): its geometry is indexed entity by entity, nested to
    `explode_depth`, with layer '0' taken from the insert as AutoCAD shows it. Smaller blocks are symbols
    (arrows, section marks, title blocks) and stay one entity, with their text read as before."""
    doc, auditor = recover.readfile(path)
    msp = doc.modelspace()
    idx = DxfIndex(path=path, doc=doc, audit_errors=len(auditor.errors))
    boxes = []
    hs, vs = [], []
    cache = ezbbox.Cache()

    def seg(a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        if abs(dy) <= 1e-3 * abs(dx) and abs(dx) > 0:
            hs.append((a[1], min(a[0], b[0]), max(a[0], b[0])))
        elif abs(dx) <= 1e-3 * abs(dy) and abs(dy) > 0:
            vs.append((a[0], min(a[1], b[1]), max(a[1], b[1])))


    def entities():
        stack = [(e, 0) for e in reversed(list(msp))]
        while stack:
            e, depth = stack.pop()
            if e.dxftype() == "INSERT" and depth < explode_depth and not skipped(e.dxf.get("layer", "0")):
                blk = doc.blocks.get(e.dxf.name)
                if blk is not None and len(blk) >= explode_min:
                    try:
                        parts = list(e.virtual_entities())
                    except Exception:
                        parts = None
                    if parts:
                        idx.exploded += 1
                        for v in parts:
                            if v.dxf.get("layer", "0") == "0":
                                v.dxf.layer = e.dxf.layer
                        for a in getattr(e, "attribs", []):
                            parts.append(a)
                        stack.extend((v, depth + 1) for v in reversed(parts))
                        continue
            yield e

    ign = re.compile(ignore_layers, re.I) if ignore_layers else None
    keep = re.compile(keep_layers, re.I) if keep_layers else None
    skip_cache: dict[str, bool] = {}

    def skipped(layer: str) -> bool:
        if layer not in skip_cache:
            skip_cache[layer] = bool(ign and ign.search(layer) and not (keep and keep.search(layer)))
        return skip_cache[layer]

    for e in entities():
        t = e.dxftype()
        if skipped(e.dxf.get("layer", "0")):
            idx.ignored[e.dxf.layer] = idx.ignored.get(e.dxf.layer, 0) + 1
            continue
        try:
            bb = ezbbox.extents([e], fast=True, cache=cache)
        except Exception:
            continue
        if not bb.has_data:
            continue
        idx.ents.append(e)
        idx.layers.append(e.dxf.layer)
        boxes.append((bb.extmin.x, bb.extmin.y, bb.extmax.x, bb.extmax.y))
        if t == "LINE":
            seg(e.dxf.start, e.dxf.end)
        elif t == "LWPOLYLINE":
            try:
                pts = [p[:2] for p in e.get_points("xy")]
                if e.closed and len(pts) > 2:
                    pts.append(pts[0])
                for a, b2 in zip(pts, pts[1:]):
                    seg(a, b2)
            except Exception:
                pass
        if t in ("TEXT", "MTEXT", "ATTRIB"):
            r = _text_of(e)
            if r and clean_text(r[0]):
                idx.texts.append(TextItem(e.dxf.layer, r[1], r[2], clean_text(r[0]), r[3], r[4], t))
        elif t == "ATTDEF":
            # NT9: attribute definitions left in model space show as text (RAD slab tags 'S5', thickness '150'):
            # the default value, or the tag when the value is empty, as AutoCAD displays it
            r = _text_of(e)
            if r:
                val = clean_text(r[0]) or clean_text(e.dxf.get("tag", ""))
                if val:
                    idx.texts.append(TextItem(e.dxf.layer, r[1], r[2], val, r[3], r[4], "ATTDEF"))
        elif t == "DIMENSION":
            d = _dim_of(e)
            if d:
                idx.dims.append(d)
        elif t in ("LEADER", "MULTILEADER"):
            try:
                pts = [tuple(v)[:2] for v in (e.vertices if t == "LEADER" else e.context.leaders[0].lines[0].vertices)]
                if len(pts) >= 2:
                    idx.leaders.append(pts)
            except Exception:
                pass
        elif t == "INSERT":
            for a in getattr(e, "attribs", []):
                r = _text_of(a)
                if r and clean_text(r[0]):
                    idx.texts.append(TextItem(e.dxf.layer, r[1], r[2], clean_text(r[0]), r[3], r[4], "ATTRIB"))
            if expand_block_text:
                try:
                    blk = doc.blocks.get(e.dxf.name)
                    if blk is not None and len(blk) <= max_block_entities and any(b.dxftype() in ("TEXT", "MTEXT") for b in blk):
                        for v in e.virtual_entities():
                            if v.dxftype() in ("TEXT", "MTEXT"):
                                r = _text_of(v)
                                if r and clean_text(r[0]) and not skipped(v.dxf.get("layer", "0")):
                                    idx.texts.append(TextItem(v.dxf.layer, r[1], r[2], clean_text(r[0]), r[3], r[4], "BLOCK"))
                except Exception:
                    pass
    idx.boxes = np.array(boxes, dtype=float) if boxes else np.zeros((0, 4))
    idx.hsegs = np.array(hs, dtype=float) if hs else np.zeros((0, 3))
    idx.vsegs = np.array(vs, dtype=float) if vs else np.zeros((0, 3))
    log.info("loaded %s: %d block inserts exploded", path, idx.exploded)
    log.info("loaded %s: %d entities, %d texts, %d dims, %d leaders", path, len(idx.ents), len(idx.texts), len(idx.dims), len(idx.leaders))
    return idx
