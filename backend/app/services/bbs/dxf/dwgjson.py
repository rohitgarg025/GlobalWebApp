"""IN2: rebuild a DXF from LibreDWG's `dwgread -O JSON` when `dwg2dxf` loses the drawing.

LibreDWG 0.13 wrote some AC1018 files with no ENTITIES section (Radisson R1); its JSON dump of the same
file still holds every object. This module turns that dump back into a DXF with ezdxf: model space
(`entmode == 2`), paper space (`entmode == 1`, viewports included) and block definitions (`entmode == 0`,
owned by a BLOCK_HEADER), which is what the readers use. Like dwg2dxf, dwgread runs as a separate program.

Entity types not rebuilt (hatches, splines, images, ...) are counted and reported, never dropped silently."""
from __future__ import annotations

import collections
import json
import math
import re
import subprocess
from pathlib import Path

import ezdxf

_LIN = ("DIMENSION_LINEAR", "DIMENSION_ALIGNED")


def _h(ref) -> int | None:
    """Absolute handle of a JSON handle reference [code, size, value(, absolute)]."""
    if not ref:
        return None
    return ref[3] if len(ref) > 3 else ref[2]


def _xy(p) -> tuple[float, float]:
    return float(p[0]), float(p[1])


def _clean(name: str) -> str:
    # names of anonymous / copied blocks can carry characters DXF does not allow in a block name
    return re.sub(r"[<>/\\\":;?*|=`]", "_", name) or "_"


def json_to_dxf(json_path: str | Path, out_path: str | Path) -> dict:
    """Write a DXF rebuilt from a dwgread JSON dump. Returns counts: model, paper, blocks, skipped (by type)."""
    data = json.loads(Path(json_path).read_text(errors="replace"))
    objs = data.get("OBJECTS", [])
    layers = {_h(o["handle"]): o.get("name", "0") for o in objs if o.get("object") == "LAYER"}
    bh = {_h(o["handle"]): o for o in objs if o.get("object") == "BLOCK_HEADER"}
    vertices = collections.defaultdict(list)
    for o in objs:
        if o.get("entity") in ("VERTEX_2D", "VERTEX_3D") and "point" in o:
            vertices[_h(o.get("ownerhandle"))].append(o)

    doc = ezdxf.new("R2013", setup=True)
    for name in sorted(set(layers.values())):
        if name not in doc.layers:
            try:
                doc.layers.add(name)
            except ezdxf.DXFValueError:
                pass
    msp, psp = doc.modelspace(), doc.paperspace()
    blocks: dict[int, object] = {}
    for hnd, o in bh.items():
        nm = o.get("name", "")
        if nm.upper().startswith(("*MODEL_SPACE", "*PAPER_SPACE")):
            continue
        nm = _clean(nm)
        if nm in doc.blocks:
            nm = f"{nm}_{hnd}"
        blocks[hnd] = doc.blocks.new(nm, base_point=tuple(o.get("base_pt", (0, 0, 0)))[:3])

    counts = collections.Counter()
    skipped = collections.Counter()
    first_vp: set = set()

    def target(o):
        mode = o.get("entmode")
        if mode == 2:
            return msp, "model"
        if mode == 1:
            return psp, "paper"
        b = blocks.get(_h(o.get("ownerhandle")))
        return (b, "blocks") if b is not None else (None, None)

    for o in objs:
        t = o.get("entity")
        if not t or t in ("BLOCK", "ENDBLK", "SEQEND", "VERTEX_2D", "VERTEX_3D"):
            continue
        space, where = target(o)
        if space is None:
            continue
        att = {"layer": layers.get(_h(o.get("layer")), "0")}
        try:
            if t == "LINE":
                space.add_line(o["start"][:3], o["end"][:3], dxfattribs=att)
            elif t == "LWPOLYLINE":
                pts = o.get("points") or []
                bul = o.get("bulges") or []
                if len(pts) < 2:
                    continue
                pl = [(p[0], p[1], 0, 0, bul[i] if i < len(bul) else 0) for i, p in enumerate(pts)]
                space.add_lwpolyline(pl, format="xyseb", close=bool(o.get("flag", 0) & 512), dxfattribs=att)
            elif t in ("POLYLINE_2D", "POLYLINE_3D"):
                vs = vertices.get(_h(o["handle"]), [])
                if len(vs) < 2:
                    continue
                space.add_lwpolyline([_xy(v["point"]) for v in vs], close=bool(o.get("flag", 0) & 1), dxfattribs=att)
            elif t == "TEXT" or t == "ATTRIB":
                txt = o.get("text_value", "")
                e = space.add_text(txt, height=o.get("height", 1) or 1,
                                   rotation=math.degrees(o.get("rotation", 0) or 0), dxfattribs=att)
                e.dxf.insert = _xy(o["ins_pt"])
                if o.get("horiz_alignment") or o.get("vert_alignment"):
                    e.dxf.halign = o.get("horiz_alignment", 0)
                    e.dxf.valign = o.get("vert_alignment", 0)
                    if "alignment_pt" in o:
                        e.dxf.align_point = _xy(o["alignment_pt"])
            elif t == "MTEXT":
                xd = o.get("x_axis_dir", (1, 0, 0))
                space.add_mtext(o.get("text", ""), dxfattribs={
                    **att, "insert": tuple(o["ins_pt"])[:3], "char_height": o.get("text_height", 1) or 1,
                    "width": o.get("rect_width", 0) or 0, "attachment_point": o.get("attachment", 1) or 1,
                    "rotation": math.degrees(math.atan2(xd[1], xd[0]))})
            elif t == "CIRCLE":
                space.add_circle(o["center"][:3], o["radius"], dxfattribs=att)
            elif t == "ARC":
                space.add_arc(o["center"][:3], o["radius"], math.degrees(o["start_angle"]),
                              math.degrees(o["end_angle"]), dxfattribs=att)
            elif t == "ATTDEF":
                e = space.add_attdef(o.get("tag", "") or "_", text=o.get("default_value", ""),
                                     dxfattribs={**att, "height": o.get("height", 1) or 1,
                                                 "rotation": math.degrees(o.get("rotation", 0) or 0)})
                e.dxf.insert = _xy(o["ins_pt"])
            elif t == "HATCH":
                h = space.add_hatch(dxfattribs=att)
                if o.get("is_solid_fill"):
                    h.set_solid_fill(style=0)
                else:
                    h.set_pattern_fill("ANSI31", scale=1)
                n_paths = 0
                for pth in o.get("paths", []):
                    if pth.get("polyline_paths"):
                        h.paths.add_polyline_path([(v["point"][0], v["point"][1], v.get("bulge", 0))
                                                   for v in pth["polyline_paths"]], is_closed=bool(pth.get("closed", 1)))
                        n_paths += 1
                    elif pth.get("segs"):
                        ep = h.paths.add_edge_path()
                        for sg in pth["segs"]:
                            ct = sg.get("curve_type")
                            if ct == 1:
                                ep.add_line(_xy(sg["first_endpoint"]), _xy(sg["second_endpoint"]))
                            elif ct == 2:
                                ep.add_arc(_xy(sg["center"]), sg["radius"], math.degrees(sg["start_angle"]),
                                           math.degrees(sg["end_angle"]), ccw=bool(sg.get("is_ccw", 1)))
                            elif ct == 4 and sg.get("control_points"):
                                ep.add_spline(control_points=[_xy(c["point"]) for c in sg["control_points"]],
                                              knot_values=sg.get("knots"), degree=sg.get("degree", 3))
                        n_paths += 1
                if not n_paths:
                    space.delete_entity(h)
                    skipped["HATCH (no boundary)"] += 1
                    continue
            elif t == "POINT":
                space.add_point((o["x"], o["y"], o.get("z", 0)), dxfattribs=att)
            elif t == "ELLIPSE":
                space.add_ellipse(o["center"][:3], major_axis=o["sm_axis"][:3], ratio=o["axis_ratio"],
                                  start_param=o.get("start_angle", 0), end_param=o.get("end_angle", math.tau), dxfattribs=att)
            elif t == "SPLINE":
                cp = [(c["x"], c["y"], c.get("z", 0)) for c in o.get("ctrl_pts") or []]
                fp = [tuple(p)[:3] for p in o.get("fit_pts") or []]
                if len(cp) > o.get("degree", 3):
                    sp = space.add_open_spline(cp, degree=o.get("degree", 3), knots=o.get("knots") or None, dxfattribs=att)
                    if o.get("closed_b"):
                        sp.closed = True
                elif len(fp) >= 2:
                    space.add_spline(fp, degree=o.get("degree", 3), dxfattribs=att)
                else:
                    skipped["SPLINE (no points)"] += 1
                    continue
            elif t == "SOLID":
                space.add_solid([_xy(o[f"corner{i}"]) for i in (1, 2, 4, 3)], dxfattribs=att)
            elif t == "LEADER":
                pts = [tuple(p)[:3] for p in o.get("points", [])]
                if len(pts) >= 2:
                    space.add_leader(pts, dxfattribs=att)
            elif t in _LIN:
                txt = o.get("user_text") or "<>"
                p1, p2, base = _xy(o["xline1_pt"]), _xy(o["xline2_pt"]), _xy(o["def_pt"])
                if t == "DIMENSION_LINEAR":
                    d = space.add_linear_dim(base=base, p1=p1, p2=p2, angle=math.degrees(o.get("dim_rotation", 0) or 0),
                                             text=txt, dxfattribs=att)
                else:
                    d = space.add_aligned_dim(p1=p1, p2=p2, distance=math.dist(base, p2), text=txt, dxfattribs=att)
                d.render()
                d.dimension.dxf.text_midpoint = _xy(o.get("text_midpt", base))
                if o.get("act_measurement") is not None:
                    d.dimension.dxf.actual_measurement = float(o["act_measurement"])
            elif t == "INSERT" or t == "MINSERT":
                b = blocks.get(_h(o.get("block_header")))
                if b is None:
                    skipped["INSERT of a missing block"] += 1
                    continue
                sc = o.get("scale", (1, 1, 1))
                space.add_blockref(b.name, tuple(o["ins_pt"])[:3], dxfattribs={
                    **att, "xscale": sc[0], "yscale": sc[1], "zscale": sc[2] if len(sc) > 2 else 1,
                    "rotation": math.degrees(o.get("rotation", 0) or 0)})
            elif t == "VIEWPORT" and where == "paper":
                vp = space.add_viewport(center=_xy(o["center"]), size=(o["width"], o["height"]),
                                        view_center_point=_xy(o.get("VIEWCTR", (0, 0))),
                                        view_height=o.get("VIEWSIZE", o["height"]))
                vp.dxf.view_target_point = tuple(o.get("view_target", (0, 0, 0)))[:3]
                vp.dxf.view_twist_angle = math.degrees(o.get("VIEWTWIST", 0) or 0)
                if _h(o.get("clip_boundary")):
                    skipped["VIEWPORT clip boundary (view kept whole)"] += 1
                # the first viewport of a layout is the layout's own paper view (DXF id 1), as dwg2dxf writes it
                owner = _h(o.get("ownerhandle"))
                if owner not in first_vp:
                    first_vp.add(owner)
                    vp.dxf.id = 1
            else:
                skipped[t] += 1
                continue
            counts[where] += 1
        except Exception as exc:  # one odd object must not lose the file; it is counted
            skipped[f"{t} (unreadable: {type(exc).__name__})"] += 1
    doc.saveas(out_path)
    return {"model": counts["model"], "paper": counts["paper"], "blocks": counts["blocks"], "skipped": dict(skipped)}


def dwgread_to_dxf(exe: str, dwg: Path, out: Path, timeout_s: int = 600) -> dict:
    """Run `dwgread -O JSON` and rebuild a DXF at `out`."""
    js = out.with_suffix(".json")
    r = subprocess.run([exe, "-O", "JSON", "-o", str(js), str(dwg)], capture_output=True, text=True, timeout=timeout_s)
    if not js.exists() or js.stat().st_size == 0:
        tail = (r.stderr or r.stdout or "").strip().splitlines()[-3:]
        raise RuntimeError("dwgread failed: " + " | ".join(tail))
    try:
        return json_to_dxf(js, out)
    finally:
        js.unlink(missing_ok=True)
