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

## Options worth knowing

| option | what it does |
|---|---|
| `sheet_ids` | Use exactly these sheets (ids from analyze, e.g. `F1-S15`). Use it when a file holds marked-up copies of a drawing. |
| `title_filter` | Regex on sheet titles for beam, slab and plan sheets. Column schedules are kept, because a schedule covers every floor. |
| `column_band` | Which storey to take from the column schedule, in plain words. |
| `conventions_preset` | `is_code_default` (IS 456 / 13920 style) or `gbpl_site` (what your site engineers' BBS does: 36d column laps, 46d beam laps, no ties in the joint, 550 mm confining zone, chairs). |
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
