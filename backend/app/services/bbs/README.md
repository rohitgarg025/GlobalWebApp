# BBS module

Turns a project's structural drawings into an engineer-approved bar bending schedule (BBS).
AI never calculates: drawings are *read* into facts, and every quantity comes from the pure
engine in `calc/`, which follows IS 456, IS 2502, SP 34, IS 13920 and IS 1786.

## Where things are

| Path | What |
|---|---|
| `calc/` | The calculation engine. Pure Python, no database, no AI. `MemberSpec` + `BbsSettings` → `BarRow`s with a trace. `ENGINE_VERSION` is stored on every run |
| `calc/rules.py` | Ld, laps, bend deductions, hooks, spacing counts, rounding, laps over stock length |
| `calc/shapes.py` | Straight, L, U, crank, link, bent, ring, chair: dimensions, cut length, SVG sketch |
| `calc/members.py` | Detailing per member type: footing, raft, pedestal, pit, column, wall, beam (incl. continuous), slab, staircase, generic site-BBS rows |
| `drawings.py` | Upload (SHA-256 reuse), Drawing Register, the reading pipeline per drawing |
| `convert.py` | DWG → DXF: ODA File Converter under `xvfb-run`, LibreDWG fallback |
| `tasks.py` | Background work in the API process, tracked in `bbs_tasks` |
| `ai_reader.py` | Splits a drawing into readable parts; Claude reads them (notes first, then parts in parallel with the drawing's context); validation; merging into members |
| `llm.py` | The only Claude gateway: prepare (cache, budget) → send (any thread) → record (cost log) |
| `specs.py` | A drawing's specs: its notes, else another drawing's notes, else IS defaults — each with its source |
| `service.py` | Members and their facts (merge, conflicts, status), BBS runs, approval |
| `attention.py` | What a drawing / the project gives: totals, assumptions, missing details; answers; issuing |
| `xlsx.py` | Excel in the company BBS format (+ Specs & Assumptions, To Check, Not Included) |
| `app/routers/bbs.py` | API under `/api/bbs` — only what the app uses |
| `flutter_app/lib/screens/bbs/` | One page: add drawings → each drawing's BBS, and all drawings together |

## Mapping to the existing app

| Needed | Uses | Notes |
|---|---|---|
| Users | `auth_users` | Foreign keys on every "by" column |
| Projects | `projects` | Every BBS record has `project_id`; archived projects are read-only |
| Roles | `auth_roles.modules` | `bbs` uses the module; `bbs_approve` may issue a BBS |
| Consultants, project settings | `bbs_consultants`, `bbs_consultant_profiles`, `bbs_project_settings` | Tables kept for their data; the app no longer uses them (specs come from the drawings) |
| Files | `BBS_DIR` on the data disk | The app has no file table; paths stored relative to `BBS_DIR` |
| Drawing register | `bbs_drawings.drawing_revision_id` (optional) | Drawings tab → "From Drawing Register" copies the chosen DWG revision and reads it |
| Background jobs | `bbs_tasks` (the PRD's `bbs_job`) | Named to avoid confusion with the legacy `bbs_jobs` table |
| Legacy `bbs_jobs` | Kept, unused | Holds schedules from the old screen; drop it in a later migration once no longer needed |

All new tables are prefixed `bbs_`, created by migration `0002` (reversible, seeds
`bbs_requirements`). JSON columns are JSONB on PostgreSQL and JSON on SQLite.

## How a drawing is read

1. DWG → DXF (ODA File Converter), audit, XREF/proxy warnings. Units come from the drawing's own
   dimensions when its header disagrees (an mm drawing saved as inches).
2. Parts — two methods, chosen per drawing (`bbs_drawings.read_method`, default
   `BBS_READER_DEFAULT`; admins can pick one at upload):
   - **cluster** (default): model-space items — texts, dimensions and the drawn reinforcement
     (polylines / lines on rebar-like layers, with leg lengths and bends) — are grouped into drawing
     details by proximity (25 × text height, grid hash + union-find). Each detail stays whole in one
     call; small neighbouring details share a call (≤ `BBS_PART_ITEMS`); an oversized one is split
     as below. `BBS_LLM_MODEL_FAST` (Sonnet) reads each detail; a doubtful answer (low confidence,
     members mostly missing) is read again with `BBS_LLM_MODEL` (Opus). On two real drawings this
     needed 10–30 % fewer calls and split half as many beam marks from their own callouts.
   - **standard**: as follows.
   Standard parts: the model space is read region by region — the windows the paper-space viewports show
   (view centre + view target), plus any model content outside them — and each region is split
   into parts no longer than 300 text heights a side (≤ 2,500 items, ≤ `BBS_LLM_MAX_PARTS` = 40
   calls per drawing) so text stays legible in the image. Each paper layout is read on its own for
   its title block, notes and tables. The drawing lists what was read ("Claude read model space in
   N parts …"). **Read again** on a done drawing replaces that drawing's earlier facts (a user's
   corrections stay).
   The title block and general notes are read first; then the model-space parts are read
   `BBS_LLM_PARALLEL` (4) at a time, busiest first, each given the drawing's context (title,
   grades, covers, lap table). If Claude can't be used the drawing fails with the reason and
   **Try again** — there is no rule-based fallback (it could only find beams).
3. **Claude** gets each part as a rendered image plus every text, block attribute and dimension
   with its CAD handle and position (dimensions converted to mm in code). It answers in the
   engine's vocabulary — member type, geometry keys, bar-group roles — with values **as drawn**
   and the handles it read them from. It never subtracts covers, adds laps or works out lengths.
   When the BBS needs a value the sheet doesn't state (span, support width, link zone, extra-bar
   length), Claude estimates it — from the grid, the sheet's typical details or notes, or IS / SP 34
   practice — and says how (`basis` / `assumed_basis`). It never assumes a bar dia or number that
   nothing on the sheet gives; that goes in the member's missing list.
4. Code checks every group: it must cite a handle that exists on the sheet or give its estimate's
   basis, use a role that member type has, and a standard dia; anything else is dropped and listed.
5. Parts of one drawing are merged per member (one size, each bar group once — as often as any one
   part shows it). Estimated sizes are stored as `geometry_assumed` facts, estimated groups carry
   `assumed`; anything read or entered by a user replaces an estimate.
6. Members link across drawings (same type, mark and floor). Two drawings that give a different
   size, or detail a bar group differently, make the member a Conflict; what a sheet says is missing
   keeps it Partial until a later drawing adds to it.
7. **Draft BBS:** the engine runs straight away on every Ready member the drawing describes
   (`bbs_runs.source_drawing_id`); Read again replaces that draft, an approved BBS is never touched.
   Rows built on estimates carry an `assumed` / `assumed_geometry` review flag, so they must be
   checked before approval.
8. **Specs are per drawing** (`specs.py`): the drawing's general notes (`bbs_drawings.notes_json`),
   else another drawing of the project with notes, else IS defaults — each spec says which. The
   drawing's BBS and Excel ("Specs & Assumptions" sheet) use them. The project settings API still
   exists but the app no longer shows it.
9. **Per drawing** (`attention.py`): `GET /drawings/{id}/result` (specs, totals, members,
   assumptions, missing), `POST /drawings/{id}/bbs-xlsx`, `POST /drawings/{id}/issue` (bbs_approve).
   The app's page is the drawings list, each with its result; no Settings / Schedules / Members tabs.
   Project level (`attention.py`): `GET /projects/{id}/overview` gives the project's totals (by dia
   and element) and the "Needs attention" list — estimates, engine checks, members waiting for a
   drawing, and conflicts. Answers (`POST /members/{id}/confirm`, `/choose`) are stored as user
   facts (a confirmed engine check as an `accepted_flag` fact), so they survive re-reading and
   every later BBS. `POST /projects/{id}/issue` (bbs_approve) approves the project BBS as the
   next issued revision once the list is clear. Members / Schedules / Settings are "Advanced
   tools" for approvers and admins.
10. **Download BBS (Excel)** (`POST /projects/{id}/bbs-xlsx`): one fresh draft run of every Ready
   member in the project, exported at once. Draft workbooks say DRAFT on every sheet, shade rows
   with open flags (estimates, low confidence) and add **To Check** and **Not Included** sheets.

Parts with no bar callouts, sizes or notes are not sent; the busiest parts are read first and
reading stops at `BBS_LLM_DRAWING_BUDGET_USD` (default 5) per drawing.

Claude calls are cached by a hash of their full input, logged with tokens and cost
(`bbs_llm_calls`), and stop at `BBS_LLM_MONTHLY_BUDGET_USD`. Without an API key or budget the
rule-based beam reader runs instead. Smoke test on the server:
`python -m app.services.bbs.ai_reader some-drawing.dwg`.

## Element types the engine details

Beams, columns, footings, rafts (with chairs), **pedestals** (raft drops: interior, edge, corner,
combined, top-only; PD bars, slope ties, bottom extras, top pedestal U-bars and side ties), slabs,
**walls** (verticals lapped at construction lifts, horizontals anchored into returns), **pits and
sumps** (base mat, perimeter verticals, RG rings with a closing lap, cover slab), and a general
**bars** group that takes a site BBS row's fields (spread length, covers deducted, +1, faces,
laps) for anything else. Shapes: S, L, U, CR, ST, PD, RG, CH.

## Background work

There is no Redis or Celery: the infrastructure is unchanged. Work runs in a small thread pool inside
the API process (like the rest of the app), with conversion limited to one at a time, and is
tracked in `bbs_tasks`. Work interrupted by a restart is marked failed at start-up so it can be
retried. Tasks take ids and write their own status, so moving to Celery later only means
replacing `tasks.submit`.

## Status against the PRD

Done (Phase 0 plus the start of Phase 1):

- Engine with shapes, trace, versioning; hand-calculated unit tests; golden-sheet harness
- Project settings, manual members, availability, conflicts, runs, overrides with reason codes,
  approval with locking and revisions, Excel export with approver, date, engine and revision
- DWG upload (several at once, drag and drop, while others process) or pick from the Drawing
  Register; ODA conversion, audit, XREF and proxy warnings, beam elevations read into members

Not yet:

- **Golden tests against 10 past company BBS sheets.** One (a raft mesh) is checked;
  nine more are needed. Company data can't go in this public repo: put the sheets as JSON (format
  in `tests/test_bbs_golden.py`) in a private folder and set `BBS_GOLDEN_DIR`.
- **Claude reading has not been run against the live API from here** (no key in this environment);
  run the smoke test above on the server with a real drawing before relying on it
- SVG previews with source highlighting (facts already carry the CAD handles to highlight)
- PDF export, consultant profile suggestions, example library (few-shot from corrections),
  evaluation set and CI

## Default rules (Indian standards)

Defaults follow the codes; where a code leaves a choice open the default is the usual Indian site
practice. **The drawing's general notes govern**: enter its covers, lap table and grades in the
project's Settings tab.

| Rule | Default | Basis |
|---|---|---|
| Exposure / covers | Moderate: beam, slab, staircase 30; column 40; footing, raft 50; earth-face walls 40 mm | IS 456 Table 3, Table 16, cl. 26.4.2.1–26.4.2.2 |
| Concrete / steel | M25 (other grades per member type allowed), Fe500D | IS 456 Table 5 (M25 minimum, moderate); IS 1786 |
| Development length | Ld = φ·0.87fy / 4τbd, τbd +60 % deformed, +25 % compression | IS 456 cl. 26.2.1 |
| Laps | Tension max(Ld, 30φ), compression max(Ld,c, 24φ); or the drawing's lap table by grade (e.g. 49d M25, 46d M30) | IS 456 cl. 26.2.5.1 |
| Bend deductions | 45° 1d, 90° 2d, 135° 3d, 180° 4d | IS 2502, SP 34 |
| Hooks | 180° hook 9d; stirrups/ties 135° with 6d ≥ 65 mm (10d ≥ 75 mm for the 1993 edition) | IS 2502; IS 13920:2016 |
| Beam end supports | 90° bend, leg = max(Ld + 10φ − (support − cover), 8φ) | IS 13920:2016 cl. 6.2.5 |
| Beam stirrups | First 50 mm from the face; closer spacing over 2d; flag if end zone > min(d/4, 6φ, 100) or middle > d/2 | IS 13920:2016 cl. 6.3.5 |
| Column ties | Confinement over lo = max(D, B, hc/6, 450) and through the joint; flag if > min(B/4, 6φ, 100); other ties ≤ min(least dimension, 16φ, 300) | IS 13920:2016 cl. 8; IS 456 cl. 26.5.3.2 |
| Column bars | Floor height + lap; top storey anchored Ld into the roof beam/slab (leg ≥ 12φ) | IS 456 cl. 26.2 |
| Slabs | Spacing ≤ 3d/300 main, 5d/450 distribution; bar ≤ D/8; cranks 0.42H | IS 456 cl. 26.3.3, 26.5.2.2; SP 34 |
| Extra top bars | 0.33 × clear span beyond the support face | SP 34 practice (set per drawing) |
| Footing / raft mesh | Bars ⌈(W − 2c)/s⌉ + 1, ends bent D − 2c unless the project sets a leg (site BBS used 200) | SP 34 practice |
| Stock, rounding, weight | 12 m bars, cut length to 5 mm, d²/162 kg/m | IS 1786 |
| Shape codes | S, L, U, CR, ST (company BBS) | IS 2502 shapes |

## Excel export

Same layout as the company's site-reviewed BBS workbooks: **Summary** (element × dia abstract,
dia-wise abstract with the 12 m bar requirement), **BBS** (a, b, c, bends, lap length, laps, cutting
length, total length, weight and weight by dia, sub-totals per element group, grand total),
**Inputs** (every setting with its code basis), **Notes & Checks** (resolved flags, engineer
edits) and **Shape Codes**. Every sheet shows the revision, approver, date and engine version.

## Checked against a company BBS

A complete site-reviewed raft and basement BBS (167 rows: raft mesh, top extras, every pedestal
type, lift pit, sumps, basement walls with lifts, step-zone bars, chairs) was rebuilt from member
descriptions as the drawings state them, with that project's settings (Fe550D, lap 49d M25 / 46d
M30, covers 50/40/25): every row is within 5 mm on cutting length with the same bar count, and the
total weight differs by 0.001 %. The case is kept outside this public repository; add it and further approved BBS to
the `BBS_GOLDEN_DIR` folder.
