# BBS module

Turns a project's structural drawings into an engineer-approved bar bending schedule (BBS).
AI never calculates: drawings are *read* into facts, and every quantity comes from the pure
engine in `calc/`, which follows IS 456, IS 2502, SP 34, IS 13920 and IS 1786.

## Where things are

| Path | What |
|---|---|
| `calc/` | The calculation engine. Pure Python, no database, no AI. `MemberSpec` + `BbsSettings` → `BarRow`s with a trace. `ENGINE_VERSION` is stored on every run |
| `calc/rules.py` | Ld, laps, bend deductions, hooks, spacing counts, rounding, laps over stock length |
| `calc/shapes.py` | Straight, L, U, crank, closed link: dimensions, cut length, SVG sketch |
| `calc/members.py` | Detailing rules per member type (beam, column, footing, slab, custom bars) |
| `service.py` | Settings, consultants, members and facts, availability, runs, overrides, approval, revisions |
| `drawings.py` | Upload (SHA-256 reuse), the processing pipeline, sheets, beam linking |
| `convert.py` | DWG → DXF: ODA File Converter under `xvfb-run`, LibreDWG fallback |
| `tasks.py` | Background work in the API process, tracked in `bbs_tasks` |
| `reader.py` | Beam elevation reader (span marks, callouts, stirrup zones) |
| `optimiser.py` | Cutting-stock optimiser (OR-Tools), kept for Phase 5 |
| `xlsx.py` | Excel export of approved runs |
| `app/routers/bbs.py` | API under `/api/bbs` |
| `flutter_app/lib/screens/bbs/` | Drawings, Members, Schedules (review), Settings |

## Mapping to the existing app

| Needed | Uses | Notes |
|---|---|---|
| Users | `auth_users` | Foreign keys on every "by" column |
| Projects | `projects` | Every BBS record has `project_id`; archived projects are read-only |
| Roles | `auth_roles.modules` | `bbs` uses the module; `bbs_approve` may approve; settings and consultant profiles are admin-only |
| Consultants | new `bbs_consultants` | The app had no consultant table; projects only have a free-text client name |
| Files | `BBS_DIR` on the data disk | The app has no file table; paths stored relative to `BBS_DIR` |
| Drawing register | `bbs_drawings.drawing_revision_id` (optional) | Drawings tab → "From Drawing Register" copies the chosen DWG revision and reads it |
| Background jobs | `bbs_tasks` (the PRD's `bbs_job`) | Named to avoid confusion with the legacy `bbs_jobs` table |
| Legacy `bbs_jobs` | Kept, unused | Holds schedules from the old screen; drop it in a later migration once no longer needed |

All new tables are prefixed `bbs_`, created by migration `0002` (reversible, seeds
`bbs_requirements`). JSON columns are JSONB on PostgreSQL and JSON on SQLite.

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
- Sheet classification beyond "beam elevation", schedules and tables, notes → settings, columns,
  footings and slabs from drawings, SVG previews with source highlighting (`source_handles`
  are empty until the extractors record entity handles)
- PDF export, consultant profile suggestions, example library, LLM gateway, evaluation set
- Pedestal (PD), ring (RG) and chair (CH) shapes from the company BBS, and wall detailing rules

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

The raft-mesh rows (27) of a site-reviewed company raft BBS were run through the engine with that
drawing's settings (Fe550D, lap 49d for M25, 50 mm cover, 200 mm legs): every row is within 5 mm on
cutting length with the same bar count, and the total weight differs by 0.003 % (the 5 mm
rounding). The case is kept outside this public repository; add it and further approved BBS to
the `BBS_GOLDEN_DIR` folder.
