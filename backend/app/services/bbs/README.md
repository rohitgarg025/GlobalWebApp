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
| Drawing register | `bbs_drawings.drawing_revision_id` (optional) | For picking a DWG already in the register (UI to follow) |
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
- DWG upload, ODA conversion, audit, XREF and proxy warnings, beam elevations read into members

Not yet:

- **Golden tests against 10 past company BBS sheets.** Company data can't go in this public
  repo. Put the sheets as JSON (format in `tests/test_bbs_golden.py`) in a private folder and set
  `BBS_GOLDEN_DIR`.
- Sheet classification beyond "beam elevation", schedules and tables, notes → settings, columns,
  footings and slabs from drawings, SVG previews with source highlighting (`source_handles`
  are empty until the extractors record entity handles)
- PDF export, consultant profile suggestions, example library, LLM gateway, evaluation set
- Company BBS template for the Excel export (the layout follows IS 2502 until the template arrives)

## Defaults to confirm with the structural engineer

Covers beam 25 / column 40 / footing 50 / slab 20 mm; M25, Fe500; laps max(Ld, 30φ) tension and
max(Ld,c, 24φ) compression; bend deductions 1d/2d/3d/4d; 180° hook 9d; link hooks 135° with
max(6d, 65 mm) (IS 13920:2016); simplified link formula; 12 m stock; 5 mm rounding; extra top
bars 0.33 × clear span from the support face; first link 50 mm from the face; beam and slab end
legs D − 2c; top-storey column legs 12φ; shape codes 00/11/21/41/51.
