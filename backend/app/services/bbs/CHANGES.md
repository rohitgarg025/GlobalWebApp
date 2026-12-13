# BBS module: consolidated changes for accurate, generic BBS from DXF

Dec 12, 2026 · Global Buildestate Projects Pvt Ltd, GlobalWebApp (`backend/app/services/bbs`)

> **For Claude Code.** Work through "Order of work" one phase at a time, and run every benchmark after each change. A phase is finished only when its gate passes. When you finish an item, change its **Status** cell (To do → Done) and say which commit closed it.
>
> **Files you will need** are in `BBS_for_Claude_Code_all_projects.zip`, next to this file:
> - `commercial3/bbs_code_readers_on_6fd3b63.patch`: apply it first with `git apply` on `main` @ 6fd3b63 (phase 1). All 171 tests pass after applying it. It adds `dxf/convert.py`, `dxf/paperspace.py`, `dxf/dimbars.py`, `compute/flat_slab.py`, `extract/column_schedule.py`, `site_bbs.py`, `code_run.py`, the preset `gbpl_c3_site` and `tests/test_bbs_code_readers.py`.
> - `radisson/`: the Radisson prototype readers to port: `json_loader.py`, `extract_beams.py`, `compute_beams.py`, `slab_panels2.py`, `compute_slabs.py`, `radisson_ref_*.json`
> - `bits/`: the benchmarks `bits_site_partD.json` and `bits_site_RA02.json`
> - `commercial3/`: the benchmark `c3_site_benchmark.json` (site BBS per element and dia) and an example `storeys.json` for `code_run.py`
>
> Keep drawings and site workbooks out of the repo.

## Purpose and evidence

The BBS module becomes generic and accurate by doing three things.

- **Code reads every drawing convention seen so far.** Those conventions come from 4 consultants and 6 projects.
- **Every project-specific number lives in a preset.** Laps, covers, legs, chairs and unit weights are presets, not code.
- **Every change is measured** against site BBS workbooks that were checked against steel received.

This doc merges everything learned from BITS, JAG, DEN, JWC, Radisson and Commercial-3 into one change list for Claude Code. It replaces the separate project notes. Code checked: `main` @ 6fd3b63 (the BBS module is unchanged since 39f9e70) plus the Commercial-3 patch (not merged yet).

| Tag | Project | Consultant | What we have | Site BBS | Drawings vs site today |
| --- | --- | --- | --- | --- | --- |
| COM3 | Commercial-3, Jagatpura (3 basements + 14 floors, flat slabs) | Vijaytech | 49 DWGs: whole building | 2,658 t, 2.1 % from steel received | typical floors −5.7 %, columns −13.7 %, footings −25 %, basements −31 % |
| RAD | Radisson Collection, Kukas | SG Structures | 3 DWGs: beams and slabs of 2 roofs | beams, slabs, footings | Haveli beams +1.9 % / +9.6 %; Palace beams +12.3 % (+3.4 % if the site's count of B6 is right); Palace slabs −2.3 %; Haveli slabs −11 to −13 % |
| BITS | BITS Pilani Academic Block | Mahimtura | raft and footings (6 sheets), general notes GN1–GN3 | RA-02, 324 t | Part D reference ready (50.8 t) |
| JWC | Jagatpura World Centre | Vijaytech | framing plans, flat slabs, beams | none | read for edge cases only |
| JAG | BST Hostel, Jagatpura | Vijaytech | raft, columns G+14, cores, beams | none | read for edge cases only |
| DEN | Geetanjali Dental College | SG Structures | columns, raft, footings | none | read for edge cases only |

Each item below names the projects it was seen in. **Seen with 2 or more consultants → a general fix in code.** Seen with one consultant → still a general fix when it is a drawing habit, but its values go in that project's preset. Never hard-code a project, a layer name or a number.

## Design principles

Generic comes from separating how a drawing is read (code) from what a project's numbers are (presets). Accuracy comes from benchmarks that are run after every change.

1. **Code reads, Claude fills gaps.**
   - When a convention is geometry plus text (dimension zones, schedule tables, layer-named bars), a code reader does it, exactly and the same on every run.
   - Claude classifies sheets that code can't place, turns notes and typical details into preset values, and reads drawings with no known convention.
   - Every Claude answer is marked and goes to Review Items.
2. **Conventions are detectors, not projects.** Each reader states what it needs to see (for example, a dimension with a bar spec whose line crosses dotted bars). It runs wherever that holds, and reports when it doesn't.
3. **Values live in presets.** Lap, cover, legs, bend deduction, chairs, ring pitch and unit weights are preset fields, per element. One preset holds what the drawings say ("as designed"); another holds site practice. Showing the gap between them is useful in itself.
4. **Layer names are roles.** Readers ask for roles (bar, extra bar, leader, beam edge, column, drop). A per-project map turns layer names into roles, and the job reports what matched each role.
5. **Fail loudly.**
   - An empty conversion, a reader that found nothing, or an outline much smaller than the plan stops the job or becomes a Review Item.
   - Never return a BBS with zero steel for an element, or a silent wrong one.
6. **Every number has a source.** Each row carries what it came from (drawing, preset, assumption, Claude) and its basis ("zone 5000 / 90 + 1").
7. **Site BBS is input and check.** Import it, audit it for its own mistakes, and turn it into a benchmark per element and per dia.
8. **Benchmarks gate every change.** No change goes in that moves an existing benchmark outside its target.

## Target pipeline

The job runs six stages. Each change below belongs to one of them, and its ID prefix names the stage.

```
1 · Input and identity (IN)        DWG → DXF, sheet identity, floors matched by TOC level, revisions asked
        ↓
2 · Sheets and plan regions (SH)   ◄┄┄ Claude, as fallback: classifies sheets code can't place
        ↓
3 · Bar notation (NT)
        ↓
4 · Element readers, code first    ◄┄┄ Claude, as fallback: rows code can't settle (every answer flagged)
    Foundations RF · Slabs SL · Beams BM · Columns CL · Counts PC
        ↓
5 · Compute with the preset        ◄── Preset + layer-role map (values per project; Claude may turn notes into preset values)
        ↓
6 · Output and checks              ◄─► Site BBS upload: audit its mistakes, benchmark each element
    BBS workbook, Review Items, Coverage; source + basis on every row;
    per-part comparison with the site BBS when one is uploaded
```

Claude enters only at the ┄ links. The preset and layer-role map feed every reader and the compute stage, and the site BBS closes the loop as an audit and a benchmark.

## Changes by stage

There are 68 changes, grouped by the stage of the job they belong to.

- **Status:** "In patch" means the Commercial-3 patch already has it, though it is not wired into the web job yet. The patch is merged on `claude/kind-hawking-gmksrc` in aa28323.
- **Was:** the old reference (A1 to I6 from the edge-case list, R1 to R16 from the Radisson notes).
- **Seen in:** the projects where the case appeared, which is also where its tests come from.

### 1. Input and file identity

| ID | Change | Seen in | Was | Status |
| --- | --- | --- | --- | --- |
| IN1 | Accept DWG. Convert with LibreDWG `dwg2dxf` 0.15 or later, run as a separate program (GPLv3). An empty or near-empty result stops the job with "export as DXF". | RAD, COM3 | H1, R1 | Done (e27711b): the web route and screen take .dwg and the job converts it (jobs.input_files); checked with LibreDWG 0.15 on the 3 RAD DWGs (entity counts equal to the supplied DXFs). COM3 DWGs not yet uploaded |
| IN2 | Fallback when the DXF loses its ENTITIES section: read `dwgread -O JSON` (model space = `entmode == 2`). | RAD | R1 | Done (e27711b): dxf/dwgjson.py rebuilds model space, paper space (viewports) and blocks; ensure_dxf uses it when dwg2dxf fails or keeps fewer than 20 entities. On the 3 RAD DWGs the rebuilt files match dwg2dxf entity for entity and give the same RAD beam scores and sheet counts. Hatches with no boundary and viewport clip boundaries are counted, not rebuilt |
| IN3 | Sheet identity = title + level (TOC) + drawing number. Never the file name ("whatsup", "Latest", "R4"). The same drawing number can sit on several sheets. | JWC, JAG, RAD | A9, A14, R12 | Partly done (4801e85): sheets with the same drawing number and title are copies only if their content matches |
| IN4 | Two uploads with the same identity: show both with their revision and date, and ask which is current. Never merge them. | JWC | A14 | Done (9ff888a): later revision / date used, the other issue dropped and both named on a check item; no in-app question step, the choice is changed with sheet_ids |
| IN5 | Floor naming: "Nth floor framing plan" is the site's "(N−1)th floor roof". Match floors by TOC level, and ask when unsure. | COM3 | I2 | Done (4848be8): levels from titles (floor and TOC), SG roof names = next floor framing, site names parsed; detail sheets pair with the plan of their level; mixed levels flagged. No in-app question: unknown levels go to Review Items |
| IN6 | A shuttering or GA plan with no bars: use it for member counts and sizes only, and name the reinforcement drawing that is missing. | RAD | H10, R16 | Done (efdc68c): one check item per level naming the missing beam details or slab reinforcement drawing |

### 2. Sheets and plan regions

| ID | Change | Seen in | Was | Status |
| --- | --- | --- | --- | --- |
| SH1 | Read paper-space layouts (title blocks, notes, blocks in paper space), and keep the model-space path for files drawn there. | BITS, JAG, JWC, COM3 | A1, A7 | Done (4801e85): the web job reads paper-space layouts, one sheet per viewport; model-space files as before |
| SH2 | Viewport → model box includes `view_target_point`, twist and clipping. Lengths come from model units and dimensions, never the viewport scale (1:90 to 1:148 on one layout). | BITS, JAG, JWC, COM3 | A2, A3 | Partly done (a6c4931): `paperspace.model_box` takes target, twist and a clip boundary; twisted / clipped views are flagged as bounding boxes. Lengths come from dims and model units (beam reader, plan counts). No twisted or clipped viewport in DEN, JAG, JWC or RAD: to check on BITS and COM3 |
| SH3 | Several sheets in one layout, in any order: match each viewport to its title block by geometry. | JWC, COM3 | A5 | Done (4801e85): each viewport gets the title column on its right whose height it spans |
| SH4 | Broader title-block anchors (`DRAWING TITLE :`, `SHEET TITLE:`, `DRG.<TAB>NO.`, `SHEET NO.:`), with tabs and spaces normalised. Two templates can appear in one project. | all | A6 | Partly done (4801e85): `SHEET TITLE:`, `DRG.<TAB>NO. - x`, `SHEET NO.`, revision and date lines; tabs normalised |
| SH5 | Classify each sheet or viewport by content, then title, then drawing number. A sheet can have several kinds. Titles are copied wrongly (COM3: two "bottom extra" titles, no "top"). | BITS, JWC, COM3 | A16 | Partly done (4801e85): a framing / shuttering title over beam elevations is classed by content (RAD Haveli LG); extra-reinforcement plan kinds added. 89ee161: per-face raft sheets classed raft_face; 'COLUMN BAR PLACING' (BITS R5, 19 sheets) and ring / core detail sheets (COM3 S-03, S-04) classed column_schedule; 339126d: a main mesh written "#10@300 C/C B/W AT T/B" (no "MAIN REINF") marks the framing plan, and a viewport holding both the framing plan and beam elevations (COM3 mumty) serves as both. |
| SH6 | Find sheet frames first and split by frames, not by gaps. Split a sheet with several plans into plan regions before reading. | DEN, BITS | A11, A12 | Partly done (4801e85, 1df8d2f): framed sheets taken out before islands; plans on one sheet found as regions (dxf/regions.py) and beam labels grouped per region |
| SH7 | One plan split over two sheets whose viewports overlap by 3.4–8.3 m: merge into one region and take each entity once. Watch for match lines. | JWC | A13 | Done (364338c): parts with a part suffix and overlapping views merge into one sheet over the union box (pipeline._merge_split_plans); JWC 8th floor: 5 pairs, overlaps 3.4–8.3 m |
| SH8 | Stale copies in model space that are on no sheet: ignore them and list them on Review Items. | JAG, JWC | A4 | Done (4801e85): model-space drawing in no viewport is listed on Review Items and not read |
| SH9 | A whole plan stored as one block insert (713 entities): explode the block's geometry, not just its text. | JWC | A15 | Done (a07c6a2): inserts of `explode_min` (100) entities or more are indexed entity by entity (dxf/index.py); JWC B-1 R4: 5 inserts, entities 828 → 2467, dims 643 → 815. Model-space drawing stored in blocks outside every viewport now shows on Review Items (JWC GF column schedule and beam details, Haveli R-1 architect's plans) |
| SH10 | Architectural background in structural sheets: ignore architectural layers, and require a member mark next to any size. | JAG | A8 | Done (a07c6a2): `ARCH_LAYERS` / `KEEP_LAYERS` in dxf/index.py (cut-outs, shafts, openings kept), overridable per call; the ignored layers are listed on Review Items; code readers already need a mark, and the Claude prompt now says so (JAG 1st floor: SS_FURNITURE 945, GLASS 72, …) |
| SH11 | Clamp arrowhead size in scaled blocks when rendering for Claude. | BITS | A10 | Done (6b4faa1): symbol blocks (≤ 20 entities) drawn at most 3 text heights, about the insertion point (dxf/render.py `_clamp_symbols`); not yet checked on BITS drawings |

### 3. Bar notation

One tokenizer is shared by every reader. It returns count, dia, spacing, legs, faces, face (top or bottom), both-ways and role. Its unit tests use real strings from all six projects.

| ID | Change | Seen in | Was | Status |
| --- | --- | --- | --- | --- |
| NT1 | One tokenizer for every form: `16#@200`, `#12@150`, `4#20`, `2-12#`, `2-20`, `T12@150`, `16T@150`, `10mm#@150c/c`, `10@125`, `#25@100C/C`, `5#10 Ext. at Equal Spacing`. | all | B2, R5 | Done (0e568e8): dxf/notation.py tokenizer used by every reader |
| NT2 | Font glyph codes (`16%%127@150%%128`, raw `\x7f` / `\x80`) mapped first. Today they make the reader see dia 27. | BITS | B1 | Done (0e568e8) |
| NT3 | Dia whitelist {6, 8, 10, 12, 16, 20, 25, 28, 32, 36, 40}. Anything else (`3-21# Cont.`) goes to Review Items. | BITS, JAG | B3 | Done (0e568e8): explicit off-list dia goes to issues and Review Items |
| NT4 | Several specs in one callout become separate bar runs: `2-25+2-20# Cont.`, `4-25#+4-20#`, `+1-16+1-12# Extra`, `32#@200+25#@200c/c`. | JAG, DEN, JWC, RAD, COM3 | B4 | Done (0e568e8) |
| NT5 | Specs written as dimension text overrides: strip MTEXT codes. The measurement is the distribution width (zones, rings) or the bar length. Count them on the Coverage sheet. | JAG, JWC, COM3 | B5, I1 | Done (c312526): dimension-text specs listed on the Coverage sheet |
| NT6 | Legs, faces and pins in the bar model: `6L-10@100C/C`, `4L-#10@100`, `2X4-10# S.F.R`, `2-12# SIDE FACE BAR`, `#10 shear pin`. | JWC, RAD, COM3 | B8 | Done (0e568e8): legs, faces, S.F.R and pins carried on each spec |
| NT7 | Layer-numbered bars: `(2ND)`, `(3RD)`, `(4TH) LAYER`. | BITS | B6 | Done (0e568e8) |
| NT8 | `#` meaning "number" (`BASEMENT #2 T.O.C.LVL.`) is never read as a bar: a bar needs a count, a spacing or bar context. | JWC | B7 | Done (0e568e8): every reader moved to the tokenizer |
| NT9 | Orphan ATTDEF entities in model space are text (slab tags `S1` with an empty value): index them, using the tag when the value is empty. | RAD | H7, R10 | Done (4c26413) |
| NT10 | Member marks in every form: `()`, `[]` and `{}` sizes, `AA` suffixes, `PB`, `S.B-`, `SB-`, `B-12AA(900XAS/SECTION)`, `%%U` and ✳ stripped. | JAG, JWC, RAD, COM3 | D7 | Done (4c26413, 8aac4e3): notation.member_marks in every reader; `P.B-1A` (dot inside a two-letter prefix) added |

### 4. Element readers: rafts and footings

| ID | Change | Seen in | Was | Status |
| --- | --- | --- | --- | --- |
| RF1 | Pick outlines by what they contain, not by size. Flag an outline much smaller than the plan. Today DEN's 105 m² footing is taken as a 3,550 m² raft, and BITS reads only the largest of 3 rafts. | BITS, DEN | C2 | Done (e8d7f80): outlines by content, dotted building line refused, several rafts each taken off, small outline flagged. DEN checked; BITS (3 rafts) not uploaded |
| RF2 | Raft and footings in one layout: classify each shape as raft, footing or combined footing. | BITS, JAG, DEN | C7 | Partly done (e8d7f80): each outline classed raft / combined footing / footing (preset raft_min_area_m2); footings listed, not yet sent to the footing reader |
| RF3 | Voids drawn as loose lines: polygonize them. X + `VOID` = an opening, deducted from the area. | BITS | C3 | Partly done (afb1a77): loose lines and open polylines on foundation / pit / void layers are closed into shapes (ends snapped to 5 mm); a shape inside a raft with an X across it or a VOID / OPENING / CUT OUT / SHAFT label is a void, deducted from the mesh with no pit mesh. Tested on synthetic drawings only; no change on JAG or DEN. Needs BITS. 89ee161: bars ending at a void get the edge legs (preset raft_void_legs, on by default): BITS Part D 16 mm -7 % -> -4 % |
| RF4 | One "local depth over a polygon" model for raft thickenings (`D=1200`), pedestals (`P.D=1050`) and slab drops (`D-450`). | BITS, JAG, DEN, JWC, COM3 | C4 | Partly in patch. bd07e0f: raft depth layout read by code (extract/raft_depths.py): 'RAFT DEPTH=' per raft, 'D=' zones on the closed outline the tag is in or next to (within 1.5 m), matched to each raft by area; BITS main raft 600 with 58 zones, Part D 1200 with 2 x D=1650. Used for raft legs, step-downs and chairs on per-face sheets; slab drops (COM3) still on their own reader |
| RF5 | Through mesh from plan notes and spec dimensions (`B/W AT BOTTOM`, `MAIN REINF. AT TOP & BOTTOM`, `#25@200 B/W AT TOP & BOTT.`), not only legend rows. | all | C8 | Partly in patch |
| RF6 | One sheet per face and direction (bottom X, bottom Y, top X, top Y): read face and direction, then combine into one element. | BITS, JWC | C9 | Done (89ee161): sheet kind raft_face from the title (face, direction); read by code (extract/raft_faces.py): the through-mesh note of each raft ('PROVIDE 16@200' + '@BTM IN X DIRN.') goes to the outline nearest it, each extra zone is a drawn bar + its distribution dimension (layer role 'distribution') + the nearest unused callout, (2ND)/(3RD) layer kept; faces of one raft combined, a face drawn twice taken once. Used by the web job and code_run --rafts. BITS Part D vs site RA-02: -2.8 % (10 mm +11 %, 12 mm +1 %, 16 mm -3.9 %, 20 mm -4.0 %); 3 Part D zones on the top-X sheet have no callout read. bd07e0f: depth now read from the depth layout sheet (no override); Part D -2.5 % |
| RF7 | Extra-bar extensions: use the dimension when given, else `Ld` for ends marked `Ld`. | BITS, JAG, DEN, JWC | C5 | Partly in patch |
| RF8 | Rotated grids (about 35°): cut mesh along the local grid direction, not drawing X / Y. | JAG | C1 | Partly done (f7e726e): mesh cut along the raft's own edge direction (test plan); JAG's raft edge is loose lines that do not close (RF3), so not checked there |
| RF9 | Separate bottom and top edge legs (site: 300 fixed bottom, D − 2c top). Top bars step down into deeper zones by `D_zone − c − D_raft + 300`. | BITS | – | Done (5638c5a, bd07e0f): legs per face; top bars step into deeper zones by D_zone - c - D_raft + 300 at each zone edge inside the raft (preset raft_step_faces, raft_step_extra_mm), flagged. BITS Part D 16 mm -3.9 % -> -3.3 % |
| RF10 | Chairs as a table by depth (depth → dia, height, number per m²) over each zone's net area. | BITS | – | Done (bd07e0f): chairs per depth zone from the preset table chairs_by_depth (dia, per m2, height or D - 2c - mesh dias, top bar and feet), else the drawing's chair note ('12T@1000'); own element, 'Chair Steel' sheet. BITS Part D: 803 + 40 chairs against site 804 + 41; bits_site top-and-feet length 1235 mm taken from the RA-02 Part D chair total (4.46 t), so the Part D weight is not an independent check |
| RF11 | Combined footings: add edge legs, lift pits, stitching slabs and column starters. COM3 footings are 25 % under without them. | COM3 | – | Partly done (0f440b3): COM3's combined footings (CF-1 to CF-4) are drawn as small rafts and are now read in code, not by Claude: outline and mark, own depth and deeper zones from the D-xxxx tags, the main mesh both faces both ways with the raft edge legs and step-downs, and the extra plan's zones (distribution dimension + drawn bar). COM3 footings: Claude read 58 t; code reads 254.8 t against the site's 308.2 t (−17.3 %): 25 mm 116 %, 32 mm 65 %, 20 mm 25 %, nothing in 8/10/12 mm. Still to do: bars shown only in sections (step faces, sides, sunk pits), lift pits, stitching slabs, column starters. |
| RF12 | Pour parts: let the user draw a part boundary or upload a key plan, so the job compares like with like (site BBS sheets are split by pour). | BITS | – | To do |

### 4. Element readers: slabs

| ID | Change | Seen in | Was | Status |
| --- | --- | --- | --- | --- |
| SL1 | Flat slab = main mesh (both ways) + bottom and top extra zones + drops. A spec dimension measures the width, and the dotted bars its line crosses give the lengths. A bar seen through two zones is counted once, with the larger count. | JWC, COM3 | C10, I1 | In patch |
| SL2 | Drops: an outline plus `D-xxx` text. Where the outline is loose lines, use the commonest size of that depth (flagged). Read drop bottom bars and shear pins from the typical shear-pin section instead of preset values (COM3 is about 3 t per floor under here). | JWC, COM3 | C4, I3 | Partly in patch |
| SL3 | Projections and cantilever strips as their own members: the site takes 3–10 t per floor. | COM3 | – | To do |
| SL4 | Two-way slabs on beam grids: read the slab tags, then find panel spans by casting rays from each tag to beam, wall and column edges. Flag panels that are not closed or not rectangular. | RAD | H7, R10 | Done (687d513): compute/two_way.py, spans by rays from each tag; shared spans counted once; unclosed and narrow spans listed |
| SL5 | Slab bar style as preset fields: alternate straight and cranked bars, crank extension 0.25L, binders 8@200. Group panels of the same mark and size, and report the count against the site's ("S5 × 62, 61 on site"). | RAD | H8, R10 | Done (687d513): preset fields slab_panel_reader / slab_bar_style / crank ratio / binders; panels of one type and size grouped with their count |
| SL6 | Each panel's spec pair (short / long span), with any conflict against the slab schedule sent to Review Items (S5: 8 mm on the drawing, 10 mm on site). | RAD | R10 | Partly done (687d513): spec pair per type from its sample panel (short / long), conflicts listed; no slab schedule in these drawings to check against |

### 4. Element readers: beams

| ID | Change | Seen in | Was | Status |
| --- | --- | --- | --- | --- |
| BM1 | A code-first beam elevation reader, with Claude only for rows it can't settle:\<br>• beam extent from the chain of stirrup or ring-zone dimensions\<br>• bars from layer roles, where a segment counts as horizontal when \|dx\| > 2\|dy\|\<br>• callouts linked to bars through leader lines\<br>• supports from column and wall lines | RAD, COM3, JWC | H2, R2 | Partly done (7a2f0b8, 7da4d05, 8aac4e3): code reader done and used by the web job ahead of Claude; sheets it reads poorly go to the Claude reader whole, not row by row. Span-by-span drawings (JAG: B-1A, B-1B, ... one stirrup dimension per span, written '#8@200C/C' without legs) are now read: span labels of one base mark joined across a drawn support into one beam, the 'Cont.' callout repeated at each span taken once, 2 legs assumed and flagged, count from the plan labels of the spans. JAG plinth 52 of 65 lines read, first floor 45 of 54; not scored (no JAG site BBS). 085e796: labels with the size unbracketed ('B-2A 230X600', JWC) read; stirrup dimensions that meet with no support at the joint are zones of one span (JWC: 10@100 over 1200 at the ends, 10@150 between). JWC 7th/8th/terrace 29/47, 35/53, 32/56 and ground 145/237 lines read - below the 80 % share, so those sheets still go to Claude. 880d8fa: LEADER arrow tip taken from its first vertex (JAG plinth leader misses 68 -> 2); bars drawn twice taken once; a sheet where most labels carry a span letter is span-by-span throughout, so a repeated 'Cont.' callout is one bar on every beam of it (JAG plinth 3.61 -> 3.29 t). No JAG site BBS exists: JAG checked by hand against the drawing only (PB2, PB51). c8b6324: the Claude reader's row bands took the wrong side of the labels on tightly packed sheets (JAG, two JWC sheets): Claude saw labels and dimensions but no bars. The side is now decided by where the stirrup dimensions sit; stirrups written without legs and no legend code take 2 legs, flagged. eb22acf: compared with the Claude reader on both JAG beam sheets (API key supplied by the user): through bars drawn on into the supports past the stirrup dimensions now run as drawn (agreement within 5 % per beam: plinth 25 -> 39 of 49, first floor 10 -> 33 of 44); bar sizes outside the standard list are never taken off, whichever reader read them (Claude read the drawing's '3-21#' as 487 kg of 21 mm) |
| BM2 | One mark, several sections (600×825 / 600×600; 230×600 + 450×600 6L): keep a list of sections per beam, each with its own rings. When two callouts share one drawn bar, count `n − n_other` over the larger one's section. | RAD | H4, R4 | Done (7a2f0b8) |
| BM3 | Multi-leg rings: report each inner ring as its own row. The inner-ring width is a preset rule (equal bays, or the site's fixed sizes: 4L = 425×550 + 145×550). | RAD, COM3 | R7 | Done (7a2f0b8): inner rings as rows; rules equal_bays / spanning_bays / fixed |
| BM4 | Side-face bars counted per face. A preset sets them to include or report only (sites often leave them out). | RAD, JWC | R8 | Done (7a2f0b8) |
| BM5 | Stirrups "As per Sch.": read the schedule when it is uploaded. Otherwise use the preset fallback (10 mm, 100 c/c over 2D, 200 in the middle), with every ring row flagged. | RAD, DEN | D4, R6 | Partly done (7a2f0b8): preset fallback, rows marked assumption; uploaded schedules not read |
| BM6 | Two different elevations under one mark: a Review Item with both weights and the one used. | RAD | H5 | Done (429dcfe): Review Item with both weights per member, the first elevation used |
| BM7 | No dimensions on an elevation: fall back to model units, and note it. | JAG | C6 | To do |

### 4. Element readers: columns and walls

| ID | Change | Seen in | Was | Status |
| --- | --- | --- | --- | --- |
| CL1 | Three column-schedule styles. A text table (SIZE / REINF. / RINGS per band) is read by code; sketch plus labels (DEN) and Westin's style go to the existing reader. | JAG, DEN, COM3 | D1 | Partly done (9a6a116): text-table style read in code (extract/column_table.py) and used by the job before Claude; JAG 1,300 cells read. Sketch style (DEN) and Westin go to Claude as planned; COM3 not uploaded |
| CL2 | Floor bands (single or grouped), and marks grouped in one header (`CA-2/CA-8/…`) split and checked against the plans. | JAG, DEN | D2, D3 | Partly done (9a6a116): single and grouped band labels (turned text) and grouped marks split; band picked by name or floor. Marks checked against the layout plans (blind to zero padding, C01 = C1): plan marks in no schedule entry and scheduled marks off the plan are both listed for review (99df25b). Not checked on DEN (its schedules go to Claude) |
| CL3 | Ring sets measured from the ring-detail panels (`R- (900X900) FOR 28 # BAR`: the rings and links inside the section). The panel finder read 8 of 19 panels: find sections by their bar dots and shape. | COM3 | I4 | Done (d6fa39c): a panel with no cover outline is read from the steel inside its frame; COM3 reads 19 of 19 panels (was 8), and the new ones fit the ring-length-to-perimeter ratios of those already read. COM3 columns 7th-8th +3.3 %, 11th-terrace +3.9 % (230x1500 walls now drawing-read, not estimated). |
| CL4 | Core and shear walls ("AS/PLAN"): vertical bars as scheduled, plus wall-end rings and links read from the core detail, not estimated. | COM3, JAG | I4 | Done (0a81af2): `core_details` groups the steel drawn beside each schedule column into rows, takes the nearest `Ring #d@s` / `Link #d@s` note (under or beside the row), splits rings (long pieces) from links (short) and gives each row to the storey cells next to it; details are keyed by cell position, as COM3 has two columns marked C-12. COM3 columns 7th-8th went from −10.1 % to +3.1 %, 11th-terrace from −10.2 % to +3.6 %. The site puts 2.6 t/storey in 10 mm, which the drawing does not show (cores are Ring #8 above the basements): 8 + 10 mm together are +9 % against the site. Links are taken at their drawn length, without hooks. |
| CL5 | Storey heights from the TOC levels on the framing plans, never constants. Ask for a missing level. | COM3 | – | Done (533d990): heights come from the level table on the framing plans ('Seventh FL. Level FFL +29200mm'); a storey is the next level up less its own, so unnumbered floors (Service) fall in place. code_run reads them for storeys given with a null height; the web job uses them for the floor asked for, and falls back to the preset only with a Review Item saying so. COM3: 7th-8th and 11th-terrace both read 3,500 mm, as the constant was, so scores are unchanged. |
| CL6 | Starters into footings: L-leg (300) and laps staggered in groups. | BITS | – | To do |
| CL7 | Transposed schedules, and cells off the header grid flagged. | BITS | D5, D6 | To do |
| CL8 | Tie spacing given by reference ("As per Detail 'A'"): follow the reference, or a Review Item if it is missing. | DEN | D4 | Done (4f77e2d): after either schedule reader, an entry whose ties read "as per detail X" takes the d@s notes around that detail's title (closest spacing = end zones, widest = middle), preferring the detail on the same sheet; a missing detail or one with no spacing is a Review Item and its ties are not taken off. DEN: Detail "A" reads 8@100 ends / 8@200 middle on all four schedule sheets. Not scored: DEN has no site BBS. |

### 4. Member counts from plans

| ID | Change | Seen in | Was | Status |
| --- | --- | --- | --- | --- |
| PC1 | The plan counter accepts every mark form in NT10. Today JWC beam counts are 0. | JAG, JWC, RAD, COM3 | D7 | Done (4c26413): JWC plans now count (8th floor 68 + 65, GF 363) |
| PC2 | Marks written on every span: group collinear labels of one mark into one beam, with the tolerance taken from the text height (about 3h). | RAD | H6, R9 | Done (7a2f0b8, 7411c7d): elevation length decides end labels; sizeless or stacked label groups go to Review Items (Haveli PB1) |
| PC3 | Count only inside the plan region, and list every counted member's grid location. Site counts disagree often (PB5, B13, B6, B7). | RAD | R9 | Partly done (7411c7d): grid names read from bubbles; no RAD/JWC/JAG/DEN plan has bubbles, so checked on a test plan only |

### 4. Elements with no reader yet (largest first)

COM3 has 232 t in sheets with no reader yet (walls, tanks, shaft, terrace columns), plus podium and ramp steel inside the basement sheets. Most of these need a section reader: walls and tanks are drawn as sections with notes, not as plan zones.

| ID | Element | Seen in | Site tonnes | Status |
| --- | --- | --- | --- | --- |
| NR1 | Retaining walls and their footings | COM3 | 91 t | To do |
| NR2 | STP and UG tank (walls, base, top) | COM3, DEN | 45 t | To do |
| NR3 | Staircases (flights, landings, landing beams) | COM3 | about 2 t per floor | To do |
| NR4 | Podium and ramp slabs and beams | COM3 | B1 is 80 t short | To do |
| NR5 | Lift pits, shafts, overhead tanks, mumty | COM3, BITS | shaft 11.5 t, OHWT 2.9 t | To do |

## Presets and rule values

Every rule that differed between projects goes in a preset field, set per element. Even one consultant changes values between projects: Vijaytech rounds Ld up on JAG and to the nearest on JWC. So each project's notes are read once and confirmed, never copied from another project's preset.

| Field (per element) | `gbpl_site` (today) | `bits_site` | `radisson_site` | `gbpl_c3_site` (in patch) | Note |
| --- | --- | --- | --- | --- | --- |
| Steel, concrete grade | per project | Fe550D, raft M40 (RFI) | Fe550D, M25 | Fe550, M35 | per member, from notes |
| Lap / Ld (× d) | column 36, beam 46, raft 50, footing 44 | 40 | 54 | 44 | default `is_code.ld_d()` with configurable rounding; use Ldc for compression laps when given |
| Which bars are lapped | all | all | all | columns: 12 / 16 mm only | site practice, checked against steel received |
| Cover: raft or footing | 50 | 50 (GN1 says 75) | – | 50 | separate faces |
| Cover: beam | – | 40 bottom and sides, 25 top | 25 | 25 |  |
| Cover: column / slab | 40 / 20 | 40 / 20 | – / – | 40 / 20 bottom, 15 top |  |
| Raft edge leg | 415 fixed | bottom 300 fixed, top D − 2c | – | – | split into bottom and top |
| Beam end leg | – | – | D/2 + 50 | – | new option |
| Bend deduction per 90° | 2d | raft 1d, column 2d | 2d | 2d | per element |
| Ring hooks | – | 10d each | 10d each, ring deduction 6 × 2d | 10d each |  |
| Ring / stirrup spacing when not drawn | – | Z1 100, Z2 200, 750 zones | 100 over 2D at each end, 200 in the middle | 100 per storey | always flagged |
| Chairs | 0.65 / m², 12 mm × 1360 | 1 / m² per depth zone, 12 mm in 600, 16 mm deeper | – | 2.3 kg / m² of slab | a table by depth |
| Unit weight 10 / 12 / 25 / 32 mm (kg/m) | 0.62 / 0.89 / 3.85 / 6.32 | 0.617 / 0.888 / 3.86 / 6.32 | 0.617 / 0.888 / 3.85 / 6.31 | 0.62 / 0.89 / 3.85 / 6.32 | per preset, not one global table |
| Side-face bars | – | – | site leaves out | – | include or report only |
| Slab bar style | – | – | alternate straight / cranked, crank 0.25L, binders 8@200 | flat slab: drop bottom #12@100, pins #10@200 | from the typical details |
| Bar count | – | ROUNDUP((W − 2c) / s) + 1 | rounded up | W / s + 1 | rounding rule per preset |
| Wastage | 3 % | 0 | 0 | 0 | on the Summary sheet |

Keep two presets per project where the site differs from the drawings: "as designed" (from the general notes) and "site". BITS shows why: cover 75 on GN1 against 50 on site.

## Site BBS, audit and benchmarks

A change is accepted only when every benchmark stays within its target: within 3 % per element and dia, and within 2 % per member mark where nothing is flagged.

**Site BBS as an upload.** `site_bbs.py` (in the patch) reads GBPL-format workbooks. Extend it to the Radisson and BITS layouts, whose header rows and columns differ. Then:

- show the per-element and per-part difference beside the BBS
- show the audit
- write a benchmark file

**Audit checks.** These are the site's own mistakes found so far. Each must be caught before a site sheet is used as the truth.

| Check | Found in | Effect |
| --- | --- | --- |
| Rows don't add up to the sheet's own total | COM3 7th floor roof (rows 122.3 t, total 91.1 t); COM3 5th floor (total row double, 185.6 t); COM3 3rd floor rework | up to 31 t |
| A sheet copied from another | RAD Haveli Part-2 slab = Part-1 (68 of 68 rows) | 13.6 t |
| Blank or wrong cut length | RAD B25 thru bars 636 mm; B21 given B18's length (2,960 vs 4,540) | about 0.5 t |
| One member entered twice, or under the wrong mark | RAD second "PB9" is PB10; COM3 grid-strip blocks repeated with identical rows | to check |
| Fractional bar counts | RAD, COM3 B3 and 5th floor | small |
| Members on the drawing but not taken off | RAD Palace B7A, B19–B31 (24.9 t); Palace slabs S3, S6, S7 | large |
| Member counts that differ from the plan | RAD PB5, B13, B6, B7 / B7A | 2–3 t |
| Claimed vs received | COM3 2,657.7 t claimed, 2,713.4 t received | 55.7 t, 53 t of it 12 mm |

**Benchmarks.** Each one is re-run after every change. Scores are tonnes per element and dia, plus per member mark (an extension to `benchmark.py`, so that offsetting errors show).

| Benchmark | Elements | Reference | Today (code readers) |
| --- | --- | --- | --- |
| Westin, Sky Port | existing | in repo | baseline |
| BITS Part D | raft, 1,267.5 m², one 425 m² cutout | site RA-02, 50.84 t | -2.5 % (code, bd07e0f): 10 mm +11 %, 12 mm +1 %, 16 mm -3.3 %, 20 mm -4.0 % |
| RAD Haveli LG roof | beams + slabs | drawing-checked reference (site errors removed) | beams Part-1 +1.9 % vs site |
| RAD Palace GF roof | beams + slabs | drawing-checked reference | slabs −2.3 % vs site |
| RAD beam marks | nos and kg per mark | `radisson_ref_beam_marks.json` | B2, B19, B30, B3 / B4 within 1 % |
| COM3 typical floors (13) | flat slabs, drops, beams | site sheets, checked against receipts | −5.7 % (individual floors +2 % to −10.5 %) |
| COM3 more floors (code, 339126d) | 5th, 6th, mumty, B1, B2, B3 roofs | site sheets | 5th −16.3 %, 6th +19.4 %, mumty −81.1 % (main mesh drawn with no bar: not taken), B1 −50.7 % (podium, NR4), B2 −19.4 %, B3 −15.5 % |
| COM3 columns (16 storeys) | columns, cores | site sheets less staircases | −13.7 %; 7th-8th +3.1 %, 11th-terrace +3.6 % with core details (code, CL4) |
| COM3 basements, footings | slabs, combined footings | site sheets | −31 %, −25 %; footings −17.3 % in code (RF11) |

Site sheets are split by pour part and floor name, not by drawing. The benchmark needs that mapping as an input (RF12, IN5), or it compares unlike things.

## Order of work

The work runs in five phases, and a phase ends only when its benchmark gate passes. Baseline comes first so that every later change is measured.

| Phase | Work | Gate (the phase ends only when this passes) | Status |
| --- | --- | --- | --- |
| 1 · Baseline | Merge the COM3 patch; add preset fields per element; site BBS import for all layouts; score benchmarks per mark | Scores recorded for BITS, RAD, COM3, Westin, Sky Port | Code done (aa28323, 5638c5a). Scores recorded for RAD and COM3 (2026-12-13, scores.jsonl outside the repo): COM3 8th floor roof +0.1 % total but 8 mm 31 %, 10 mm 66 %, 16 mm 167 % of site; 11th floor roof -7.1 %; 7th floor roof -43.6 % against a site element whose rows (122.3 t) don't match its own total (91.1 t) - the 7th and 11th framing drawings are the same design and read the same 69.0 t; columns 7th-8th -10.1 %, 11th-terrace -10.2 % (no 10 mm read: the site takes 2.6 t of 10 mm every upper storey, the core details show 8 mm rings above the 3rd floor). BITS Part D raft -2.8 % (89ee161; RA-02 as a whole needs pour parts, RF12). Westin and Sky Port: no drawings or site workbooks supplied |
| 2 · Input and sheets (IN, SH) | DWG, identity, paper space, frames, regions, split plans; code readers wired into the web job | Every sheet of the six projects classified; none silently dropped | In progress. All six projects: 170 sheets, 168 titled (2 DEN frames are empty borders), 10 'other' (3 general-note sheets, 2 BITS chair sheets, 3 JWC cut-out plans, the 2 empty DEN frames), none silent (sheet_report.py, 2026-12-13). Beam elevation and per-face raft code readers wired into the web job (7da4d05, 89ee161); flat-slab and column-schedule code readers not yet |
| 3 · Notation and counts (NT, PC) | One tokenizer with unit tests from all six projects; plan counts with the grid location of every member | Plan counts equal the drawing's on RAD and COM3 | Code done (0e568e8, 4c26413, 7411c7d, c312526). Gate not passed: RAD Palace plan counts match on every mark the reference checks (B17 and B30 differ where the drawing disagrees with the reference); RAD Haveli matches except PB5 (reference) and PB1, now listed for checking (two sizeless "PB1" labels stacked in a stair bay: the drawing does not say one beam or two). COM3 not uploaded. Grid locations (PC3) untested on a real plan: none of RAD, JWC, JAG, DEN has grid bubbles |
| 4 · Element readers (SL, BM, CL, RF) | Slabs and beams first (most tonnage), then columns, cores and foundations | COM3 floors and RAD roofs within 3 % per dia; BITS Part D within 2 % | In progress. RAD roofs: Haveli slabs pass (-0.5 %, every dia within 1.5 %); Palace slabs within 1 % on 8 / 10 mm, 12 mm 0.91 t vs 2.31 t (the site sheet has 0.44 t for S2, the only 12 mm slab drawn; the reference's spec table for Palace is not in the inputs: open question). Beams: every per-dia difference comes from waived reference marks (PB5, B2, B6/B6A/B6B) or Haveli PB1. COM3 and BITS not uploaded |
| 5 · Section readers (NR) | Retaining walls, tanks, stairs, podium and ramp, lift pits and shafts | COM3 whole building within 3 % of the site BBS | To do |

Phase 1, site BBS on the real Radisson workbooks (ea0f548): the Radisson layout reads (member rows, one block per member, the sheet's own unit weights and totals). Totals match the doc (Haveli beams 11.12 / 13.52 t, slabs 13.58 t). Per mark against the drawing-checked reference, the site sheet shows every known error: PB5 2 of 4, B13 2 of 3, PB9 x4 (PB10 entered as PB9), B21 -39 %, B25 -42 %. New audit finds: the Haveli Part-B footing total sums rows 332-708 only, leaving 14.2 t out (footings are 187.3 t by rows, not 173 t). Not scored yet: a run from the RAD drawings needs the beam reader of phase 4 or Claude (no API key in this session).

Phase 1 detail (5638c5a):
- Preset fields per element: every row of "Presets and rule values" is a field. Wired into compute: bend deduction per element, beam end leg D/2 + 50, raft edge legs per face, Ld rounding. The others are declared for the phase-4 readers. New presets `bits_site`, `bits_designed` (GN1 cover 75), `radisson_site`.
- Site BBS import: columns are found by header words, with GBPL offsets as fallback. Two-row headers are joined and metres are scaled. Tested on synthetic Radisson-style sheets only, so it still needs checking on the real Radisson and BITS workbooks.
- Per-mark scoring: `benchmark.py --marks`, and `bench_all.py` re-runs every benchmark and records the scores with the commit.

Within phase 4, slabs and beams go first because they carry most of the tonnage on every project with a site BBS (COM3 typical floors are 1,104 t of 2,658 t). Re-run every benchmark after each change, not only the one being worked on.

## Still needed from site

These inputs would close the biggest remaining gaps. The most valuable one is a section-drawn element with a site BBS (walls, tanks or stairs), because no reader exists for those yet.

- [ ] **COM3:**
  - retaining-wall, STP / UG tank and staircase drawings, checked against their site sheets
  - which of the two "Ground floor roof" sets is the GF roof and which is the 1st floor roof
  - why columns above 16 mm have no laps (couplers?)
- [ ] **RAD:**
  - stirrup schedule ST-SLD-DRH-00
  - Haveli GF roof beam details and slab reinforcement (only the shuttering plan came)
  - footing drawings for the 173 t footing BBS
  - answers on the PB5, B13, B6 and B7 counts, which B6B elevation applies, and whether S5 is 8 or 10 mm
- [ ] **BITS:**
  - column drawings `10382/AC/COL/01-05, /07`
  - chair heights in deep zones
  - raft cover (50 or 75)
  - the Part A boundary
- [ ] **JWC:** a site BBS (beams and flat slabs by the same consultant as COM3, so it would test whether the readers carry over), plus B-1 beam details and which B-1 issue is current.
- [ ] **DEN:** general notes `ST/RA/GC/00` and any site BBS.

### Radisson beams from the drawings (7a2f0b8)

Code-first reader + plan counts, preset `radisson_site`, scored with `bench_all` against the
drawing-checked reference:

- Haveli LG roof: 25.86 t vs 26.14 t (-1.1 %); 42 of 44 marks within 2 %. The 12 mm dia is 13 % under
  only because of PB5: the plan has two 17.6 m beams labelled at both ends, the site BBS also says 2,
  and the reference says 4. PB1 reads 3 (two small "PB1" labels in the stair bay of the second wing).
- Palace GF roof: 61.97 t vs 58.96 t (+5.1 %); 25 of 32 marks within 2 %. Compared bar by bar with
  the prototype that made the reference, the reference is wrong on: B6 / B6A / B6B (8-leg rings
  with no inner rings; bars agree within 0.2 %), B2 (8 bars run the full length where the drawing
  has 2, plus 4 over the 450 section), B5 (one drawn top extra missed), B7A (2-16 extras missed).
  B30 reads 1 (one 72.7 m line with a label at each end); the reference has 2.
- The reference should be corrected before these two count as gates. Until then the manifest waives the
  marks above with their reasons (`mark_waivers`, 6a7bd4d): Palace passes with waivers (-0.5 % on the rest);
  Haveli is +0.3 % on the rest but fails on PB1, a real miss (two small "PB1" labels in a stair bay counted
  as a third beam).
- Phase 3 (7411c7d): the Haveli PB1 stair-bay labels carry no size and sit stacked 1.1 m apart over two 600 mm
  stubs, with no counterpart in the other wing. The drawing does not settle one beam, two or none, so the
  count stays at 3 and the job lists it for checking. Palace B17 (4c26413): the detail sheet's
  "B17/B18(230X600)" elevation is now read and the plan draws B17 twice; the reference has no B17, so the
  manifest waives it.

