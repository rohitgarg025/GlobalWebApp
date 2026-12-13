# BBS module: DXF → bar bending schedule (Excel)

Users upload a floor's structural drawings as DXF on the Bar Bending Schedule screen; this
package reads them and writes the BBS in the Global Buildestate site format, with a
"Review Items" sheet listing everything that needs a check.

| File | Role |
|---|---|
| `pipeline.py` | `run()`: DXF files + `JobOptions` → `BBSResult` + `BBS.xlsx`; `summarise()` for the API |
| `dxf/` | ezdxf index of texts, dimensions, leaders; sheet borders/title blocks; plan member counts; rendering |
| `extract/` | what Claude is asked per beam row / slab tile / column schedule, and the checks on its answers |
| `llm/` | Claude client (structured outputs, prompt caching, audit log, mock mode) and prompts |
| `compute/`, `conventions.py` | cut lengths, laps, rings, ties, chairs, weights |
| `excel.py` | the workbook |
| `jobs.py` | `bbs_jobs` rows + a thread pool in the API process; files in `BBS_DIR/jobs/<id>/` |
| `cli.py` | `python -m app.services.bbs.cli a.dxf b.dxf --out out --title-filter "SEVENTH FLOOR" ...` |

API (`app/routers/bbs.py`, needs the `bbs` module): `POST /api/bbs/projects/{id}/jobs` (multipart
`files` + `options` JSON), `GET /api/bbs/projects/{id}/jobs`, `GET /api/bbs/jobs/{id}`,
`GET /api/bbs/jobs/{id}/bbs.xlsx`, `GET /api/bbs/jobs/{id}/audit.zip`, `DELETE /api/bbs/jobs/{id}`,
`GET /api/bbs/conventions`.

## How it works

```
DXF ──► index (texts, dims, leaders, geometry)      code, ezdxf
    ──► sheets: borders, title blocks, revisions     code
    ──► member counts from framing / layout plans    code
    ──► legends + notes                              Claude Haiku 5.5 (text only)
    ──► reinforcement read per beam row / tile       Claude Opus 5.5 (image + exact text dump)
    ──► cut lengths, laps, rings, weights            code (bbs/compute, bbs/conventions.py)
    ──► Excel in site format + Review Items          code
```

Each part does the job it is good at:

- **Claude reads the drawing.** Each request gets rendered images of one row of beam
  elevations (or one tile of a slab plan or column schedule). It also gets an exact text dump
  of every text, dimension and leader in that region, with model coordinates. Claude returns
  a strictly typed JSON (structured outputs) describing bars and their extents. It never
  computes weights.
- **Code does the arithmetic.** Lengths come from the coordinates Claude returns, scaled by
  the drawing's own dimension values. Laps over the 12 m stock length, bends, rings, ties and
  weights all follow `conventions.py`. Members are counted from plan labels in code, not
  from images.
- **Everything uncertain goes to the "Review Items" sheet:** low-confidence reads, missing
  legend codes, differing plan counts, assumed bar layouts and skipped copies of a drawing.
- **Every Claude call is logged** to the job folder (images, prompt, response), so any figure
  can be traced back. Download the logs from `/api/bbs/jobs/{id}/audit.zip` ("Reading log" in the app).

## Foundations (raft, pedestals, footings, pit / STP walls)

Elements `raft`, `pedestals`, `footings` and `walls` (`foundation_run.py`). What can be measured
from the plan is done in code (`dxf/outline.py`, no Claude):

| What | How |
|---|---|
| Sheet kinds | `raft_mesh` (TOP 'n' BOTTOM THRU.), `raft_bottom_extra`, `raft_top_extra`, `raft_section`, `footing_detail`, `foundation_layout`, `wall_detail`, `pedestal_detail` from the title |
| Raft outline | largest closed shape on a FOOT/RAFT/FDN layer of the through-mesh plan |
| Lift pits | closed (or 4-point open) shapes on PIT / RCC_WALL / SUMP layers inside the raft; outer face only |
| Through mesh | legend rows `Raft R/F Thru Top/Bott. @ "X" Dir.  16#@200c/c THRU.` (pit rows likewise) |
| Mesh bars | each bar line at the spacing is cut by the raft less pits: cover at both ends, edge leg where it meets the raft edge (`raft_edge_leg`), lapped at `raft_lap_d`, grouped into "Part-n" rows by cut length |
| Coded zones | CODE table (`F  32#@200c/c Layer I + 32#@200c/c Layer II`) + closed shapes holding one code letter; named after the nearest column mark |
| Pedestals | zones covered by a hatch whose HATCH LEGEND label says PEDESTAL get main bars: run + 2 x (slope over the drop + Ld + 10d) |
| Footing numbers | F-marks on the foundation (or raft) plan |

Plans drawn once per layer are matched to each other through labels that appear once on both
copies (`shift_between`). Claude reads the rest: notes (raft depth, cover, laps, typical pedestal
detail), extra bars drawn as callouts on the extra plans (coded zones are skipped), footing
details and pit / STP wall sections. A footing seen on the plan with no detail is listed on
Review Items, not guessed.

Checked against the Sky Port site BBS (Dec 2026, `gbpl_site`): raft through mesh 93.3 t vs
94.6 t, lift pit meshes 13.8 / 6.4 t vs 14.2 / 6.6 t, pedestal A13 rows equal to the mm.

## Any member, and the Coverage sheet

Sheets no specialised reader covers (sections, pit / wall / stair / tank details, general sheets)
are read by the any-member reader (`extract/generic.py`, element `others`): Claude returns
every bar set with its member, shape and dimensions; `compute/shapes.py` turns shapes into cut
lengths (straight, L, U, crank, ring, link, 180-degree hook, spiral) and `compute/generic.py` into
rows. Member numbers come from the drawing ("TYP. FOR 12 NOS"), else from plan labels, else 1
(flagged).

`coverage.py` lists every bar callout on the drawing (`dxf/details.py`) and whether it was taken
off: readers that report where they read (raft extras, any-member) are matched callout by
callout; schedule and legend readers cover their sheet. The workbook's Coverage sheet shows it.

`python -m app.services.bbs.benchmark BBS.xlsx site.json` scores a workbook against a site BBS
(tonnes per element and dia); add `--marks ref.json [--set NAME] [--sheet "Beam Steel"]` to score
each member mark too (count and kg, flagged past 2 %), so errors that offset each other show. The
unit weights are read from the workbook's own formulas (its preset), not one global table.

`python -m app.services.bbs.bench_all MANIFEST.json --record scores.jsonl` re-runs every benchmark
(code runs on the drawings, or workbooks from the web job), checks each element and dia against its
target and appends the scores with the git commit. A benchmark whose files are missing is reported as
skipped, never passed. The manifest format is in `bench_all.py`. Keep drawings, site files, manifests
and score records outside the repository.

## Code-only readers (added with Commercial-3)

Some consultants draw everything a BBS needs as geometry and dimension text, so it can be read
exactly by code, with no Claude call. These readers came out of Commercial-3 (Jagatpura, Vijaytech,
49 DWGs, 2,658 t site BBS) and are run with `code_run.py`:

    python -m app.services.bbs.code_run --preset gbpl_c3_site --floor FLOOR.dwg[:set] \
        --columns COLUMN_SCHEDULE.dwg --storeys storeys.json --out BBS.xlsx

| File | What it reads |
|---|---|
| `dxf/convert.py` | DWG -> DXF with LibreDWG `dwg2dxf` (>= 0.15, set `BBS_DWG2DXF`); a near-empty result is an error asking for a DXF export |
| `dxf/dwgjson.py` | IN2 fallback: rebuild the DXF from `dwgread -O JSON` (model space, paper space, blocks) when dwg2dxf fails or loses the drawing (`BBS_DWGREAD`) |
| `dxf/paperspace.py` | sheets in paper space: viewport model boxes (with `view_target_point`), title blocks, and each viewport classified by its content (framing / beam / bottom extra / top extra) |
| `dxf/dimbars.py` | bar zones: a dimension whose text is a bar spec measures the distribution width; the drawn bars its dimension line crosses (dots) give the lengths; a bar seen through two zones is counted once with the larger count |
| `compute/flat_slab.py` | one flat-slab floor: main mesh both ways, bottom / top extras, drops (bottom mesh + shear pins), chairs (preset rate), beams from ring-zone dimensions and CONT / EXT callouts |
| `extract/column_schedule.py` | column schedule tables (SIZE / REINF. / RINGS per storey band) and ring sets measured from the ring detail panels |
| `extract/beam_elevations.py` | beam elevations drawn as geometry (SG Structures / Radisson): extent from the stirrup dimension chain by the label, sections from repeated labels, bars by layer role (`layer_roles` in the preset replaces a default), callouts tied to bars through leaders, supports from column / wall lines (cross beams when fewer than two), each elevation's notes on Review Items |
| `extract/beam_set.py` | one beam detail sheet with its framing plan (same TOC in the title): reader + plan counts + `compute/beams.py`; `code_run --beams FILE[:DETAIL[:PLAN]]` |
| `dxf/notation.py` | shared callout tokenizer: `2-16# Thru.`, `4-25#+4-20#`, `2X4-10# S.F.R`, stirrup specs `[2-L] 8#As per Sch.`, `6L-10@100C/C` |
| `site_bbs.py` | a site BBS workbook (columns found by header words, so GBPL, Radisson and BITS layouts; cut lengths in m are scaled): rows per element sheet, checks (rows vs the sheet's own total, copied sheets, fractional bars, blank lengths, blocks entered twice) and a benchmark JSON with per-mark totals |

Sheets in paper space (`dxf/paperspace.py: paper_sheets`, used by the web job): one sheet per drawing
viewport, titled from the title block on its right (`SHEET TITLE:` / `DRG. NO. - x` / revision / date).
Model-space drawing in no viewport is listed on Review Items and not read. Same drawing number and title
counts as a copy only when the content matches. `python -m app.services.bbs.sheet_report FILE.dxf ...`
lists every sheet and fails if one is dropped without a review line.

Commercial-3 results (from `Commercial3_BBS_from_drawings.xlsx`): typical floors 1-10 % under the
site BBS, columns about 10 % under (the site's column sheets also hold the staircases), basements and
footings 15-50 % under (podium, ramp and footing-edge steel are on drawings not read yet).
The flat-slab and column-schedule code readers are not wired into the web job yet. The beam elevation
reader is: with `beam_reader="auto"` (the default) a beam detail sheet it reads well skips Claude.

Radisson beams from the drawings (`code_run --beams`, preset `radisson_site`, counts from the framing
plan): Haveli LG roof 25.86 t vs 26.14 t reference (-1.1 %, 42 of 44 marks within 2 %); Palace GF roof
61.97 t vs 58.96 t (+5.1 %, 25 of 32). The Palace misses are mostly reference errors (see CHANGES.md).
Plan counts use each beam's elevation length: two labels of a mark on one line are the two ends of one
beam only when they are closer than the beam is long.

## Presets: values per element

Every number that differed between projects is a preset field, so the readers stay generic. Values
set per element: bend deduction (`bend_deduction_by_element`, e.g. raft 1d, column 2d), steel and
concrete grade, covers (beam top, slab top separate), laps, Ld rounding (`ld_rounding`: up or
nearest), raft edge legs per face (`raft_edge_leg_bottom_mm` / `_top_mm`), beam end leg
(`half_depth_plus`: D/2 + 50), inner-ring rule, side-face bars (include or report only), ring and tie
spacing when not drawn, column starter legs, slab bar style (alternate straight / cranked, binders),
chairs by depth and the bar-count rule. Wired into compute now: bend deduction per element, beam end
legs, raft legs per face and Ld rounding; the other new fields are read by the readers of phase 4.
Keep two presets where the site differs from the drawings ("as designed" and "site").

## Options worth knowing

| option | what it does |
|---|---|
| `sheet_ids` | Use exactly these sheets (ids from analyze, e.g. `F1-S15`). Use it when a file holds marked-up copies of a drawing. |
| `title_filter` | Regex on sheet titles for beam, slab and plan sheets. Column schedules are kept, because a schedule covers every floor. |
| `column_band` | Which storey to take from the column schedule, in plain words. |
| `conventions_preset` | `is_code_default` (IS 456 / 13920 style), `gbpl_site` (what your site engineers' BBS does: 36d column laps, 46d beam laps, no ties in the joint, 550 mm confining zone, chairs), `gbpl_c3_site` (Commercial-3), `bits_site` / `bits_designed` (BITS Pilani: site practice / general notes), `radisson_site` (Radisson Kukas). |
| `conventions` | Override any field in `conventions.py` (floor height, covers, lap d, hooks, bend deduction, stock length, chairs per m², …). |
| `beam_counts`, `column_counts` | Override member numbers after checking the plan. |

Settings (environment, see `backend/.env.example`): `ANTHROPIC_API_KEY`, `BBS_DIR`, `BBS_MODEL`,
`BBS_LIGHT_MODEL`, `BBS_EFFORT`, `BBS_MAX_CONCURRENCY`, `BBS_JOB_WORKERS` (keep 1 on a small server:
a 150 MB DXF needs 2–3 GB RAM while it is read), `BBS_MAX_UPLOAD_MB`.

## Cost

The analyze step prints an estimate. As a guide, one floor (2 beam sheets, 1 slab sheet,
20 column schedule sheets) is roughly 80–120 Claude calls on Opus 5.5, a few US dollars. Use
`sheet_ids` to skip column schedule sheets that do not hold the storey you need. Results are
deterministic only up to Claude's reading, so keep the audit zip with the issued BBS.

## Accuracy and known limits

- Reading is only as good as the drawing. Always check the Review Items sheet, and spot-check
  a few members against the drawing before issuing the BBS.
- Member counts come from plan labels: ceil(labels / 2) for each mark on each grid line.
  Confirm them, and pass `beam_counts` where needed.
- Slabs: panels that show only their mark are copied from the detailed panel with the same
  mark. Bars under walls, trimmers at openings, fin beams drawn only in sections, stairs and
  top temperature mesh are not taken off unless they are drawn as bar sets. These are listed
  on the Review Items sheet.
- Columns: the number of bars on each face is read from the section sketch. When it is not
  read, bars are shared out by side length (flagged).
- The first runs on a new consultant's drawing style should be compared with a manual BBS.
  The prompts in `llm/prompts.py` are the place to teach it a style.

## Tests

`python -m unittest discover -s tests` (`test_bbs_compute.py`, `test_bbs_pipeline.py`, `test_bbs_api.py`).
Claude is mocked: `BBS_MOCK_LLM=true` and `BBS_MOCK_DIR=<fixtures>` replay saved responses.
