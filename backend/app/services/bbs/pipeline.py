"""DXF file(s) -> BBSResult + Excel. Used by the API worker and the CLI."""
from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Literal, Optional

from pydantic import BaseModel, Field

from .compute.beams import beam_members
from .compute.columns import column_members
from .compute.slabs import slab_members
from .compute.slab_panels import slab_panel_members
from .compute.two_way import two_way_members
from .dxf.panels import drawing_materials, read_slab_plan
from .dxf.rules import stirrup_rule
from .config import settings
from .conventions import get_conventions
from .dxf.index import DxfIndex, load_dxf
from .dxf.levels import describe as describe_level, floor_levels, framing_level, storey_height, toc as toc_level
from .dxf.plan_counts import beam_counts, column_counts, slab_panel_counts
from .dxf.paperspace import paper_sheets
from .dxf.sheets import _mark_superseded, find_sheets
from .dxf.textdump import horizontal_scale
from .excel import write_xlsx
from .coverage import build_coverage
from .foundation_run import run_foundations
from .extract.beam_set import read_sheet as code_beam_sheet
from .extract.beams import extract_beam_sheet, find_rows
from .extract.column_table import resolve_detail_ties, table_entries
from .extract.columns import extract_column_sheets
from .extract.notes import read_notes
from .extract.slabs import extract_slab_sheet
from .extract.tiling import grid_tiles
from .llm.client import ClaudeExtractor, Usage
from .models import BBSResult, ReviewItem, SheetInfo

log = logging.getLogger(__name__)
Progress = Callable[[str, float], None]


class JobOptions(BaseModel):
    project: str = ""
    subtitle: str = Field("", description="Printed under the sheet headings, e.g. '6TH FLOOR ROOF'")
    elements: list[Literal["beams", "slab", "columns", "raft", "pedestals", "footings", "walls", "others"]] = \
        ["beams", "slab", "columns", "raft", "pedestals", "footings", "others"]
    sheet_ids: Optional[list[str]] = Field(None, description="Use exactly these sheets (ids from a sheets listing, e.g. cli --sheets-only), e.g. ['F1-S15','F2-S49']")
    title_filter: Optional[str] = Field(None, description="Regex on sheet titles for beam/slab/framing sheets, e.g. 'SEVENTH FLOOR'")
    column_band: str = Field("", description="Which storey of the column schedule, e.g. '6th floor (band 5TH TO 7TH FLOOR)'")
    column_layout_filter: Optional[str] = Field(None, description="Regex on titles of column layout plans to count columns from, e.g. '5TH.*7TH'")
    conventions_preset: str = "is_code_default"
    conventions: dict = Field(default_factory=dict, description="Overrides, e.g. {'floor_height_mm': 3200, 'column_lap_d': 36}")
    beam_counts: dict[str, int] = Field(default_factory=dict, description="Override member counts, e.g. {'B22': 1}")
    beam_reader: Literal["auto", "code", "claude"] = Field(
        "auto", description="auto: beam elevations drawn as geometry are read in code (no Claude call) when the code "
                            "reader reads most of a sheet, else by Claude; code / claude: always that reader")
    column_counts: dict[str, int] = Field(default_factory=dict)
    footing_counts: dict[str, int] = Field(default_factory=dict, description="Override footing counts, e.g. {'F3': 10}")
    drop_sets_older_than_days: int = 365


def load_all(paths: list[str], progress: Progress | None = None):
    indexes, sheets = {}, []
    for k, p in enumerate(paths, 1):
        if progress:
            progress(f"reading {Path(p).name}", 0.02 + 0.1 * (k - 1) / len(paths))
        idx = load_dxf(p)
        fid = f"F{k}"
        indexes[fid] = idx
        for s in file_sheets(idx):
            s.id = f"{fid}-{s.id}"
            if s.superseded_by:
                s.superseded_by = f"{fid}-{s.superseded_by}"
            sheets.append(s)
    return indexes, sheets


def file_sheets(idx) -> list[SheetInfo]:
    """Sheets of one file. Files laid out in paper space give one sheet per drawing viewport, titled from
    its title block (SH1); model-space drawing that sits in no viewport is kept as an off-sheet entry so it
    is reported, never read (SH8). Files without paper-space sheets are split in model space."""
    ms = find_sheets(idx)
    ps = paper_sheets(idx)
    if ps:
        for s in ms:
            if not any(_box_share(s.bbox, p.bbox) > 0.2 or _box_share(p.bbox, s.bbox) > 0.2 for p in ps) and s.n_entities >= 200:
                s.off_sheet = True
                s.id = "M" + s.id[1:]
                ps.append(s)
        _mark_superseded([s for s in ps if not s.off_sheet])
        out = ps
    else:
        out = ms
    # a raft drawing set calls its extra plans just "TOP EXTRA ... PLAN": with raft sheets and no floor
    # framing plan in the same file, those extras are the raft's
    kinds = {s.kind for s in out}
    if any(k.startswith("raft_") for k in kinds) and "framing_plan" not in kinds:
        for s in out:
            if s.kind in ("slab_bottom_extra", "slab_top_extra"):
                s.kind, s.kind_source = s.kind.replace("slab_", "raft_"), s.kind_source + "+set"
    for s in out:
        texts = sorted(t.text for t in idx.texts_in(*s.bbox))
        s.content_sig = hashlib.sha1("\n".join(texts).encode()).hexdigest()[:12]
        s.level = describe_level(s.title)
    return out


def _box_share(a, b) -> float:
    """Share of box a inside box b."""
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return ix * iy / max((a[2] - a[0]) * (a[3] - a[1]), 1e-9)


def _date(s: SheetInfo):
    try:
        return datetime.strptime(s.date, "%d.%m.%Y")
    except ValueError:
        return None


def _identity(s: SheetInfo) -> tuple[str, str]:
    """Sheet identity (IN3): drawing number and title, spacing and case ignored. Never the file name."""
    return re.sub(r"[\s_]", "", s.drawing_no.upper()), re.sub(r"\W", "", (s.title or "").upper())


def _one_issue(chosen: list[SheetInfo]) -> tuple[list[SheetInfo], list[ReviewItem]]:
    """The same drawing uploaded twice (two files issued at different times, IN4): use one issue, never both.
    The later revision, then the later date, is used; the other is listed with both issues' revision and date
    so the user can confirm or pick it with sheet_ids. With the same revision and date it cannot be told which
    is current: the later upload is used and the item says so."""
    from .dxf.sheets import _rev_key
    review: list[ReviewItem] = []
    groups = defaultdict(list)
    for s in chosen:
        if s.drawing_no:
            groups[_identity(s)].append(s)
    drop = set()
    for g in groups.values():
        files = defaultdict(list)
        for s in g:
            m = re.match(r"(F\d+)-", s.id)          # ids are F<upload>-<sheet>
            files[m.group(1) if m else ""].append(s)
        if len(files) < 2:
            continue
        key = {f: max(_rev_key(s) for s in ss) for f, ss in files.items()}
        order = sorted(files, key=lambda f: (key[f], int(re.sub(r"\D", "", f) or 0)))
        use = order[-1]
        tie = key[order[-2]] == key[use]
        for f in order[:-1]:
            drop |= {s.id for s in files[f]}
        desc = "; ".join(f"{f}: {files[f][0].revision or 'no rev'} {files[f][0].date or 'no date'} "
                         f"({', '.join(s.id for s in files[f])})" for f in order)
        s0 = files[use][0]
        review.append(ReviewItem(element="general", severity="check", ref=s0.id,
                                 text=f"{s0.drawing_no} '{s0.title}' is in {len(files)} uploads - {desc}. Used {use} "
                                      + ("(same revision and date: cannot tell which is current - confirm)" if tie
                                         else "(latest revision / date)")
                                      + ". The issues are never combined; pass sheet_ids to use another."))
    return [s for s in chosen if s.id not in drop], review


def _missing_reinforcement(sel: dict, opt: JobOptions, slab_on_plan: set) -> list[ReviewItem]:
    """A framing / shuttering plan whose level has no reinforcement drawing (IN6): it still gives member
    counts and sizes, but no steel - name the drawing that is missing. Levels the titles do not name are
    not judged."""
    from .dxf.levels import same_level
    out = []
    plans = sel.get("framing_plan", [])
    checks = []
    if "beams" in opt.elements:
        checks.append(("beam", ["beam_detail"], "beam details (elevations)"))
    if "slab" in opt.elements:
        checks.append(("slab", ["slab_rf", "slab_bottom_extra", "slab_top_extra"], "slab reinforcement plan"))
    missing = defaultdict(list)               # (element, what, level) -> plans
    for p in plans:
        for element, kinds, what in checks:
            if element == "slab" and p.id in slab_on_plan:
                continue                    # slab steel is drawn on this plan itself
            others = [s for k in kinds for s in sel.get(k, [])]
            verdict = [same_level(p.title, s.title) for s in others]
            if any(v is True for v in verdict) or any(v is None for v in verdict) or same_level(p.title, p.title) is None:
                continue
            missing[(element, what, p.level or p.title)].append(p)
    for (element, what, level), ps in missing.items():
        out.append(ReviewItem(element=element, severity="check", ref=", ".join(p.id for p in ps),
                              text=f"No {what} uploaded for {level} (plans {', '.join(p.id for p in ps)}): they give "
                                   f"{element} counts and sizes only, no {element} steel. Missing drawing: {what}, {level}."))
    return out


_PART = re.compile(r"[\s\-]*(?:\(?\s*PART\s*[-\s]*\d+\s*\)?|-\s*\d+)\s*$", re.I)


def _merge_split_plans(chosen: list[SheetInfo]) -> tuple[list[SheetInfo], list[ReviewItem]]:
    """One plan drawn over two (or more) sheets whose views overlap (SH7: JWC 'EIGHTH FLOOR FRAMING PLAN-1'
    and '-2' share 3.4-8.3 m): read as one region, so every entity in the overlap is taken once. Sheets merge
    when they are of one kind, in one file, their titles match once the part suffix is removed, and their
    model areas overlap."""
    review: list[ReviewItem] = []
    groups = defaultdict(list)
    for s in chosen:
        base = _PART.sub("", s.title or "").strip()
        if base and base != (s.title or "").strip():
            groups[(s.id.split("-")[0], s.kind, base.upper())].append(s)
    merged_ids, new = set(), []
    for (_, _, base), ss in groups.items():
        if len(ss) < 2:
            continue
        # chains of overlapping boxes
        ss = sorted(ss, key=lambda s: (s.bbox[0], s.bbox[1]))
        clusters: list[list[SheetInfo]] = []
        for s in ss:
            for c in clusters:
                # parts of one plan carry different part numbers; equal titles are copies or other sheets
                if all(o.title != s.title for o in c) and any(_overlap(s.bbox, o.bbox) for o in c):
                    c.append(s)
                    break
            else:
                clusters.append([s])
        for c in clusters:
            if len(c) < 2:
                continue
            box = (min(s.bbox[0] for s in c), min(s.bbox[1] for s in c), max(s.bbox[2] for s in c), max(s.bbox[3] for s in c))
            first = c[0]
            m = first.model_copy(update=dict(id=first.id + "+" + "+".join(s.id.split("-", 1)[1] for s in c[1:]),
                                             bbox=box, title=_PART.sub("", first.title).strip(),
                                             n_entities=sum(s.n_entities for s in c),
                                             content_sig="+".join(s.content_sig for s in c)))
            merged_ids |= {s.id for s in c}
            new.append(m)
            ov = max(min(a.bbox[2], b.bbox[2]) - max(a.bbox[0], b.bbox[0]) for a in c for b in c if a is not b)
            review.append(ReviewItem(element="general", severity="info", ref=m.id,
                                     text=f"'{m.title}': {', '.join(s.title for s in c)} ({', '.join(s.id for s in c)}) "
                                          f"show one plan with views overlapping up to {ov:.0f} units: read once as {m.id}"))
    out = [s for s in chosen if s.id not in merged_ids] + new
    return out, review


def _overlap(a, b) -> bool:
    ox = min(a[2], b[2]) - max(a[0], b[0])
    oy = min(a[3], b[3]) - max(a[1], b[1])
    return ox > 0 and oy > 0.5 * min(a[3] - a[1], b[3] - b[1]) or oy > 0 and ox > 0.5 * min(a[2] - a[0], b[2] - b[0])


def select_sheets(sheets: list[SheetInfo], opt: JobOptions) -> tuple[dict[str, list[SheetInfo]], list[ReviewItem]]:
    review: list[ReviewItem] = []
    if opt.sheet_ids:
        chosen = [s for s in sheets if s.id in set(opt.sheet_ids)]
        missing = set(opt.sheet_ids) - {s.id for s in chosen}
        if missing:
            review.append(ReviewItem(element="general", text=f"Requested sheets not found: {sorted(missing)}"))
        chosen, rv_split = _merge_split_plans(chosen)
        review += rv_split
    else:
        for s in sheets:
            if s.off_sheet:
                review.append(ReviewItem(element="general", severity="check", ref=s.id,
                                         text=f"{s.id}: drawing in model space on no paper-space sheet ({s.n_entities} entities, "
                                              f"'{s.title or s.kind}') - not read; a stale copy? Pass sheet_ids to use it."))
        chosen = [s for s in sheets if not s.superseded_by and not s.off_sheet]
        chosen, rv_issues = _one_issue(chosen)
        review += rv_issues
        for s in sheets:
            if s.superseded_by:
                review.append(ReviewItem(element="general", severity="info", ref=s.id,
                                         text=f"{s.id} {s.drawing_no} {s.revision} {s.date} skipped: later revision {s.superseded_by}"))
        if opt.title_filter:
            rx = re.compile(opt.title_filter, re.I)
            chosen = [s for s in chosen if s.kind in ("column_schedule", "column_layout") or rx.search(s.title or "")]
        # column layout plans are floor-specific: only used when asked for
        lrx = re.compile(opt.column_layout_filter, re.I) if opt.column_layout_filter else None
        chosen = [s for s in chosen if s.kind != "column_layout" or (lrx and lrx.search(s.title or ""))]
        # identical copies of the same sheet: keep one
        groups = defaultdict(list)
        for s in chosen:
            if s.drawing_no:
                sub = re.search(r"SHEET\s*\d+\s*(OF\s*\d+)?", s.title.upper())
                # the same drawing number can sit on several different sheets (IN3): copies must match in content too
                groups[(re.sub(r"\s", "", s.drawing_no.upper()), sub.group(0) if sub else s.title, s.revision, s.date,
                        s.content_sig)].append(s)
        drop = set()
        for g in groups.values():
            if len(g) > 1:
                keep = min(g, key=lambda s: s.n_entities)
                drop |= {s.id for s in g if s is not keep}
                review.append(ReviewItem(element="general", severity="check", ref=keep.id,
                                         text=f"{len(g)} copies of {keep.drawing_no} '{keep.title}' found ({', '.join(s.id for s in g)}); "
                                              f"used {keep.id}. Pass sheet_ids to use another copy."))
        chosen = [s for s in chosen if s.id not in drop]
        chosen, rv_split = _merge_split_plans(chosen)
        review += rv_split
        for s in chosen:
            if s.view_note:
                review.append(ReviewItem(element="general", severity="check", ref=s.id, text=f"{s.id} '{s.title}': {s.view_note}"))
        # a numbered set 'SHEET n OF N': drop sheets of an older set with a different N
        of_rx = re.compile(r"(?:OF|TO)\s*(\d+)\)?", re.I)
        by_kind_sets = defaultdict(list)
        for s in chosen:
            mo = of_rx.search(s.title or "")
            if mo and _date(s):
                by_kind_sets[s.kind].append((_date(s), int(mo.group(1)), s))
        for kind, lst in by_kind_sets.items():
            newest_n = max(lst, key=lambda t: t[0])[1]
            for s in chosen:
                mo = of_rx.search(s.title or "")
                if s.kind == kind and mo and int(mo.group(1)) != newest_n:
                    drop.add(s.id)
                    review.append(ReviewItem(element="general", severity="info", ref=s.id,
                                             text=f"{s.id} '{s.title}' skipped: belongs to a set of {mo.group(1)} sheets, newest set has {newest_n}"))
        chosen = [s for s in chosen if s.id not in drop]
        # older drawing sets of the same kind
        by_kind = defaultdict(list)
        for s in chosen:
            by_kind[s.kind].append(s)
        for kind, ss in by_kind.items():
            ds = [d for s in ss if (d := _date(s))]
            if not ds:
                continue
            newest = max(ds)
            for s in ss:
                d = _date(s)
                if d and newest - d > timedelta(days=opt.drop_sets_older_than_days):
                    drop.add(s.id)
                    review.append(ReviewItem(element="general", severity="info", ref=s.id,
                                             text=f"{s.id} '{s.title}' dated {s.date} skipped as an older set (newest {kind} sheet {newest:%d.%m.%Y})"))
        chosen = [s for s in chosen if s.id not in drop]
    out = defaultdict(list)
    for s in chosen:
        out[s.kind].append(s)
    # floor sheets of several levels in one job (IN5): the totals would mix floors - say so
    floor_kinds = ("beam_detail", "framing_plan", "slab_rf", "slab_bottom_extra", "slab_top_extra")
    levels = defaultdict(list)
    for s in chosen:
        if s.kind in floor_kinds:
            tc = toc_level(s.title)
            lv = f"TOC {tc:+.0f}" if tc is not None else framing_level(s.title)
            levels[str(lv) if lv is not None else "?"].append(s)
    named = {k: v for k, v in levels.items() if k != "?"}
    if len(named) > 1:
        review.append(ReviewItem(element="general", severity="check",
                                 text="Sheets of several levels selected: " + "; ".join(
                                     f"{v[0].level or k} ({', '.join(s.id for s in v)})" for k, v in sorted(named.items()))
                                 + ". Each level is taken off, and the beam / slab totals add them up; use title_filter "
                                   "or sheet_ids for one level. Site BBS sheets name the floor below "
                                   "('Nth floor framing' = '(N-1)th floor roof')."))
    return out, review


def estimate(sel: dict[str, list[SheetInfo]], indexes: dict[str, DxfIndex], opt: JobOptions) -> dict:
    calls, img = 0, 0
    conv = get_conventions(opt.conventions_preset, opt.conventions)
    for s in sel.get("beam_detail", []) if "beams" in opt.elements else []:
        if opt.beam_reader == "code" or (opt.beam_reader == "auto"
                                         and code_beam_sheet(indexes[s.id.split("-")[0]], conv, s)[2]["usable"]):
            continue          # read in code: no Claude call
        n = len(find_rows(indexes[s.id.split("-")[0]], s))
        calls += n + 1
        img += 3 * n
    for k in (["slab_rf"] if "slab" in opt.elements else []) + (["column_schedule"] if "columns" in opt.elements else []):
        for s in sel.get(k, []):
            n = len(grid_tiles(indexes[s.id.split("-")[0]], s.bbox))
            calls += n + (1 if k == "slab_rf" else 0)
            img += n
    fk = {"raft": ["raft_top_extra", "raft_bottom_extra"], "footings": ["footing_detail"],
          "others": ["raft_section", "wall_detail", "pedestal_detail", "other"]}
    els = set(opt.elements) | ({"others"} if "walls" in opt.elements else set())
    for el, kinds in fk.items():
        if el not in els:
            continue
        for k in kinds:
            for s in sel.get(k, []):
                n = len(grid_tiles(indexes[s.id.split("-")[0]], s.bbox))
                calls += n
                img += n
    tokens_in = img * 4800 + calls * 14000
    tokens_out = calls * 6000
    return {"claude_calls": calls, "images": img, "est_input_tokens": tokens_in, "est_output_tokens": tokens_out,
            "est_cost_usd_opus_5_5": round(tokens_in * 4e-6 + tokens_out * 20e-6, 1)}


def run(paths: list[str], opt: JobOptions, out_dir: Path, progress: Progress | None = None,
        llm: ClaudeExtractor | None = None) -> BBSResult:
    out_dir.mkdir(parents=True, exist_ok=True)
    progress = progress or (lambda msg, f: log.info("%3.0f%% %s", f * 100, msg))
    conv = get_conventions(opt.conventions_preset, opt.conventions)
    llm = llm or ClaudeExtractor(job_dir=out_dir, usage=Usage())
    indexes, sheets = load_all(paths, progress)
    sel, review = select_sheets(sheets, opt)
    res = BBSResult(project=opt.project, sheets=sheets, conventions=conv.name)
    res.review += review
    ix = lambda s: indexes[s.id.split("-")[0]]  # noqa: E731
    for fid, idx in indexes.items():
        if idx.ignored:
            top = sorted(idx.ignored.items(), key=lambda kv: -kv[1])
            res.review.append(ReviewItem(element="general", severity="info", ref=fid,
                                         text=f"{fid} {Path(idx.path).name}: {sum(idx.ignored.values())} entities on architectural "
                                              "layers not read (SH10): " + ", ".join(f"{k} ({v})" for k, v in top[:8])
                                              + (f" and {len(top) - 8} more" if len(top) > 8 else "")))

    # ---------------- beams
    if "beams" in opt.elements:
        bs = sel.get("beam_detail", [])
        # beam elevations drawn as geometry: read in code first; their lengths also settle the plan counts
        code_read: dict[str, tuple] = {}
        if opt.beam_reader != "claude":
            for s in bs:
                lines_c, rv_c, info_c = code_beam_sheet(ix(s), conv, s)
                if opt.beam_reader == "code" or info_c["usable"]:
                    code_read[s.id] = (lines_c, rv_c, info_c)
                elif info_c["groups"]:
                    res.review.append(ReviewItem(element="beam", severity="info", ref=s.id,
                                                 text=f"code reader read {info_c['read']} of {info_c['groups']} beam labels: "
                                                      "sheet read by Claude instead"))
        lengths = {m: L for v in code_read.values() for m, L in v[2]["totals"].items()}
        not_plan = [pt for v in code_read.values() for pt in v[2]["label_points"]]
        counts: dict[str, int] = {}
        where: dict[str, list[str]] = {}
        for p in sel.get("framing_plan", []):
            for mk, v in beam_counts(ix(p), p.bbox, lengths=lengths or None, exclude=not_plan or None).items():
                counts[mk] = counts.get(mk, 0) + v["count"]
                grids = sorted({a["grid"] for a in v["labels_at"] if "grid" in a})
                if grids:
                    where[mk] = where.get(mk, []) + grids
                for c in v["check"]:
                    res.review.append(ReviewItem(element="beam", severity="check", ref=p.id, text=f"{mk} on the plan: {c}"))
        if not sel.get("framing_plan"):
            if sel.get("beam_detail"):
                res.review.append(ReviewItem(element="beam", text="No framing plan selected: member counts not available (1 assumed)"))
        else:
            res.review.append(ReviewItem(element="beam", severity="assumption",
                                         text="Beam counts come from mark labels on the framing plan (end labels of one beam grouped). Confirm: "
                                              + ", ".join(f"{k}={v}" + (f" ({' '.join(where[k])})" if k in where else "")
                                                          for k, v in sorted(counts.items()))))
        counts.update({k.upper().replace("-", ""): v for k, v in opt.beam_counts.items()})
        rules_cache: dict = {}
        if not bs:
            res.review.append(ReviewItem(element="beam", severity="info", text="No beam detail sheet selected"))
        for k, s in enumerate(bs):
            progress(f"beams: {s.id} {s.title}", 0.15 + 0.35 * k / max(len(bs), 1))
            ixs = ix(s)
            if id(ixs) not in rules_cache:
                rules_cache[id(ixs)] = stirrup_rule(ixs)
            if s.id in code_read:
                lines, rv_c, info_c = code_read[s.id]
                res.review.append(ReviewItem(element="beam", severity="info", ref=s.id,
                                             text=f"read in code (no Claude call): {info_c['read']} of {info_c['groups']} beam labels"))
                mems, rv = beam_members(lines, [], counts, conv, info_c["hscale"], s.id, rule=rules_cache[id(ixs)])
                res.members += mems
                res.review += rv_c + rv
                (out_dir / f"{s.id}_beams.json").write_text(json.dumps([l.model_dump() for l in lines], indent=1))
                continue
            notes = read_notes(ix(s), s, llm)
            lines, issues = extract_beam_sheet(ix(s), s, llm, notes.stirrup_legend)
            hs = horizontal_scale(ix(s), s.bbox) or 1.0
            if abs(hs - 1) > 0.02:
                res.review.append(ReviewItem(element="beam", severity="assumption", ref=s.id,
                                             text=f"Elevations not to scale horizontally: lengths scaled by {hs:.3f} from dimension values"))
            rule = rules_cache[id(ixs)]
            mems, rv = beam_members(lines, notes.stirrup_legend, counts, conv, hs, s.id, rule=rule)
            res.members += mems
            res.review += rv + [ReviewItem(element="beam", text=i, ref=s.id) for i in issues]
            for n_ in notes.other_relevant_notes:
                res.review.append(ReviewItem(element="beam", severity="info", text=f"Drawing note: {n_}", ref=s.id))
            (out_dir / f"{s.id}_beams.json").write_text(json.dumps([l.model_dump() for l in lines], indent=1))

    # ---------------- slabs
    if "slab" in opt.elements:
        ss = sel.get("slab_rf", [])
        geo_done = set()
        # slab steel drawn on a plan (one bar per panel and direction, called out): counted from the
        # panel geometry, no Claude. Values: drawing > IS 456 > assumption.
        for s in ss + [f for f in sel.get("framing_plan", []) if f not in ss]:
            plan = read_slab_plan(ix(s), s.bbox)
            if plan is None:
                continue
            progress(f"slab panels: {s.id} {s.title}", 0.5)
            fck, fy, cov = drawing_materials(ix(s), s.bbox)
            user_cover = opt.conventions.get("slab_cover_mm")
            if conv.slab_panel_reader == "tags":
                mems, rv = two_way_members(ix(s), s.bbox, plan, conv, s.id, user_cover or cov)
            else:
                mems, rv = slab_panel_members(plan, conv, s.id, fck, fy, cov, user_cover)
            res.members += mems
            res.review += rv
            geo_done.add(s.id)
        slab_geo_done = set(geo_done)
        ss = [s for s in ss if s.id not in geo_done]
        if not ss and not geo_done:
            res.review.append(ReviewItem(element="slab", severity="info", text="No slab reinforcement sheet selected"))
        for k, s in enumerate(ss):
            progress(f"slab: {s.id} {s.title}", 0.5 + 0.2 * k / max(len(ss), 1))
            notes = read_notes(ix(s), s, llm)
            c2 = conv
            if notes.default_slab_thickness_mm and "slab_thickness_mm" not in opt.conventions:
                c2 = conv.model_copy(update={"slab_thickness_mm": notes.default_slab_thickness_mm})
            bars, issues = extract_slab_sheet(ix(s), s, llm, notes.slab_legend)
            mems, rv = slab_members(bars, notes.slab_legend, slab_panel_counts(ix(s), s.bbox), c2, s.id)
            res.members += mems
            res.review += rv + [ReviewItem(element="slab", text=i, ref=s.id) for i in issues]
            res.review.append(ReviewItem(element="slab", severity="assumption", ref=s.id,
                                         text="Not included unless drawn as bar sets: bars under walls, trimmer bars at openings, "
                                              "fin beams in sections, stair flights, top temperature mesh."))
            for n_ in notes.other_relevant_notes:
                res.review.append(ReviewItem(element="slab", severity="info", text=f"Drawing note: {n_}", ref=s.id))
            (out_dir / f"{s.id}_slab.json").write_text(json.dumps([b.model_dump() for b in bars], indent=1))

    res.review += _missing_reinforcement(sel, opt, slab_geo_done if "slab" in opt.elements else set())

    # ---------------- columns
    if "columns" in opt.elements:
        cs = sel.get("column_schedule", [])
        if not cs:
            res.review.append(ReviewItem(element="column", severity="info", text="No column schedule sheet selected"))
        else:
            progress(f"columns: {len(cs)} schedule sheet(s)", 0.72)
            if not opt.column_band:
                res.review.append(ReviewItem(element="column", text="column_band not given - the lowest band shown is taken off"))
            entries, legend, bands, issues = _columns_multi(cs, indexes, llm, opt)
            ccount: dict[str, int] = {}
            for p in sel.get("column_layout", []):
                for mk, v in column_counts(ix(p), p.bbox).items():
                    ccount[mk] = ccount.get(mk, 0) + v
            if not sel.get("column_layout") and not opt.column_counts:
                res.review.append(ReviewItem(element="column", text="No column layout plan used: column numbers taken as 1 per mark. "
                                             "Pass column_counts, or column_layout_filter / sheet_ids for the right floor's layout plan."))
            ccount.update({k.upper().replace("-", ""): v for k, v in opt.column_counts.items()})
            cconv, how = _column_height(conv, opt, indexes)
            res.review.append(ReviewItem(element="column", severity="info" if how.startswith("storey height") else "assumption", text=how))
            mems, rv = column_members(entries, legend, ccount, cconv)
            res.members += mems
            res.review += rv + [ReviewItem(element="column", text=i) for i in issues]
            res.review.append(ReviewItem(element="column", severity="info", text=f"Floor bands seen in the schedule: {bands}"))
            res.review.append(ReviewItem(element="column", severity="assumption",
                                         text=f"Column height {cconv.floor_height_mm:.0f} mm, lap {conv.column_lap_d:g}d, confining rule "
                                              f"{conv.column_confining_rule}, ties in joint: {conv.column_ties_in_joint}"))
            (out_dir / "columns.json").write_text(json.dumps([{"sheet": s_, **e.model_dump()} for e, s_ in entries], indent=1))

    # ---------------- foundations
    anchors: dict[str, list] = {}
    if set(opt.elements) & {"raft", "pedestals", "footings", "walls", "others"}:
        run_foundations(sel, ix, llm, opt, conv, res, out_dir, progress, anchors)

    # ---------------- coverage: every bar callout taken off or listed
    els = set(opt.elements) | ({"others"} if "walls" in opt.elements else set())
    res.coverage = build_coverage(sheets, {s.id for v in sel.values() for s in v}, indexes, els, anchors,
                                  produced={m_.sheet_id for m_ in res.members})
    missed = sum(len(r["missed"]) for r in res.coverage)
    if missed:
        res.review.append(ReviewItem(element="general", text=f"{missed} bar callout(s) on the drawing were not taken off - see the Coverage sheet"))

    res.usage = llm.usage.as_dict()
    progress("writing Excel", 0.95)
    write_xlsx(res, conv, str(out_dir / "BBS.xlsx"), opt.subtitle)
    (out_dir / "result.json").write_text(res.model_dump_json(indent=1))
    progress("done", 1.0)
    return res


def _column_height(conv, opt, indexes):
    """CL5: the storey height of the floor asked for, from the floor levels written on the drawings
    (level of the floor above less its own); the preset constant only when no level is found or the
    height was given as an override."""
    if "floor_height_mm" in opt.conventions:
        return conv, f"storey height {conv.floor_height_mm:.0f} mm as given"
    if not opt.column_band:
        return conv, f"no floor asked for: storey height is the preset's {conv.floor_height_mm:.0f} mm"
    lv, notes = floor_levels([t for ix_ in indexes.values() for t in ix_.texts])
    name = opt.column_band.split("(")[0]
    parts = re.split(r"\s+TO\s+", name.upper(), maxsplit=1)
    frm, to = (parts[0], parts[1]) if len(parts) == 2 else (parts[0], None)
    H, how = storey_height(lv, frm, to)
    if H is None or H <= 0:
        return conv, (f"storey height not found from the drawing levels ({how}): the preset's {conv.floor_height_mm:.0f} mm "
                      f"is used - give floor_height_mm if it differs") + ("; " + "; ".join(notes) if notes else "")
    return conv.model_copy(update={"floor_height_mm": H}), f"storey height {H:.0f} mm from {how}" + ("; " + "; ".join(notes) if notes else "")


def _columns_multi(cs, indexes, llm, opt):
    """Column schedule sheets spread over several files."""
    by_file = defaultdict(list)
    for s in cs:
        by_file[s.id.split("-")[0]].append(s)
    entries, legend, bands, issues = [], {}, set(), []
    for fid, ss in by_file.items():
        # CL1: schedules written as a text table are read in code; the rest go to Claude
        got = table_entries(indexes[fid], ss, opt.column_band)
        if got:
            e, notes, b, ids = got
            entries += e
            bands |= set(b)
            issues += notes
            ss = [s for s in ss if s.id not in ids]
            if not ss:
                continue
        e, lg, b, i = extract_column_sheets(indexes[fid], ss, llm, opt.column_band or "the lowest floor band shown")
        entries += e
        legend.update(lg)
        bands |= set(b)
        issues += i
    # CL8: ties given as "as per detail X" take that detail's spacings, read from the same file
    for fid, ss in by_file.items():
        mine = [x for x in entries if isinstance(x, tuple) and str(x[1]).split("-")[0] == fid]
        issues += resolve_detail_ties(mine, legend, indexes[fid], [s.bbox for s in ss])
    return entries, legend, sorted(bands), issues


def summarise(res: BBSResult, opt: JobOptions) -> dict:
    conv = get_conventions(opt.conventions_preset, opt.conventions)
    tot = defaultdict(lambda: defaultdict(float))
    for m_ in res.members:
        for r in m_.rows:
            tot[m_.element][r.dia] += r.kg(conv)
    return {"totals_kg": {el: {str(d): round(v, 1) for d, v in sorted(dd.items())} | {"total": round(sum(dd.values()), 1)}
                          for el, dd in tot.items()},
            "grand_total_mt": round(sum(sum(dd.values()) for dd in tot.values()) / 1000, 3),
            "wastage_pct": conv.wastage_pct,
            "grand_total_with_wastage_mt": round(sum(sum(dd.values()) for dd in tot.values()) * (1 + conv.wastage_pct / 100) / 1000, 3),
            "members": len(res.members), "review_items": len(res.review), "claude_usage": res.usage}
