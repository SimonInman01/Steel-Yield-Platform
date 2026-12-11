# Zonal Structural Drawing Interpreter: spec coverage

How the converter measures against `zonal-drawing-interpreter` (the PDF.md
spec), section by section. The readers covered are the three in `src/`:
`us_beam_sheet` and `us_column_sheet` (US Tekla, imperial), `au_beam_sheet`
(Eltham Steel, Australian metric) and `voortman_sheet` (Voortman weldments,
Inventor, metric). The spec file as supplied stops part-way
through section 6, so section 6 is covered as far as it goes.

**Covered:** done as the spec asks. **Differs:** done, deliberately another
way, for the reason given. **Partial:** some of it. **Not covered:** not
done.

## 1. Macro-zonal segmentation

| Spec | Status | How |
|---|---|---|
| Title block zone (`ZONE_HEADER`): drawing no., mark, scale, notes | Differs | Found by its content (`REV.` header, `DRAWING No.` label, matched on the vertical centre because the number is set larger), not a fixed `x > 0.55W, y > 0.75H` box. A fixed box cut off the section label on 101B13. |
| Default grade and hole size from general notes | Covered | `13/16Ø U.N.O` (US) fills a hole with no callout. Weld notes are read too (`ALL WELDS 6mm`, `1/4" FILLET (TYP)`), and a FIELD note is kept off shop joints. |
| BOM table by header keywords | Covered | US `BILL OF MATERIAL` (side rules), AU `MATERIAL LIST FOR WORKSHOP` (MARK/SECTION/GRADE/Qty/LENGTH columns), Voortman `No / Qty / Material / Version / Material description / Raw material` read upward from its header (grid lines first, words under the header where the frame's grid swallows the table). |
| Inline BOM fallback, no table | Not covered | Every sheet seen so far has a table; a sheet without one is refused with a reason. |
| Canvas: the rest | Covered | |

## 2. Views and positional linking

| Spec | Status | How |
|---|---|---|
| Elevation = widest cluster, aspect > 2.5 | Differs | By section shape instead: four steel lines spaced tf, d−2tf, tf at one scale (the profile's own proportions). Aspect ratio picks the wrong view on short members and between sections drawn wide. |
| Local datum at the member's corner | Covered | The tick printed `0`, else `RD`, else the member's extreme start. |
| Face zones o / v / u | Covered | DSTV faces; y measured as DSTV does (web up from the underside, flange from the −Y edge). |
| Sections by cut markers, station from the cut | Covered (US) | `A - A` labels, I-shape check, arrow direction gives which way it looks; one section cut at several stations places its plates at each. AU sheets have no sections. |
| Front/back from arrow direction | Covered | |
| Flange view above or below the front | Covered (AU) | Above = top flange `o`, below = bottom flange `u`; holes behind steel (broken crosses) and edge-on bars confirm the face. |

## 3. Break lines and true length

| Spec | Status | How |
|---|---|---|
| Detect breaks (gap in both outer lines) | Covered | A gap is a break only where the printed stations either side say length was taken out; Tekla draws some lines in pieces with no break. |
| `L_true` from the BOM | Covered | |
| Anchor segments by chain dimensions | Covered | Each piece reads stations from the nearest printed station on the same piece; never measured across a break. A piece with none borrows the other view's, only where every break lines up between the two views. |
| `X_true = SEG.x_true_start + dx` | Covered | Written to the unified JSON as `segments[].x_drawn` / `x_true`. |
| Raster PDFs | Not covered | The US/AU readers read vector PDFs. A scanned sheet is refused. |

## 4. Features

| Spec | Status | How |
|---|---|---|
| Round holes | Covered | True-size filled circles (Bézier or chord polygons) with a centre cross; holes behind steel as broken crosses; edge-on flange holes as bars. |
| Slots | Covered | Filled obrounds / `(w x l) SLOTS` callouts; written as IK inner contours (see 5A). A round callout drawn elongated is held for review, not guessed. |
| Callout regex (`4 NO. Ø22`, `M20`) | Covered | `n - dø` (AU), `nØ`, `13/16Ø` (US); callout counts are checked against holes found and a mismatch is an open conflict. |
| Gauge and pitch from dimension chains | Covered | Chains anchored at the steel edge, from either edge. |
| Snap an un-dimensioned hole to a standard gauge | Differs | Never snapped. A hole whose station or gauge is not printed keeps its drawn position, is marked REVIEW_REQUIRED and blocks NC release; the evidence gives its drawn distance from the cut end so a reviewer can confirm it. |
| Copes (length, depth, root radius) | Covered (US) | Radius read twice (floor and wall) and must agree. |
| Mitre / skew / raked ends | Covered | Each end is a set of cut planes: rake from the front view, plan skew or V from the flange view, a clipped corner as an extra plane, positioned from printed offsets and slope triangles (`1000/998`) where printed. |
| Flange notch (L-shaped) | Partial | Detected and raised as a conflict that blocks release; not yet cut in IFC or NC. |
| Web cutouts > 50 mm | Not covered | None on any sheet seen. |
| Attached parts (plates) bound to BOM marks | Covered (US); Partial (Voortman) | US: two views fuse a box, which must match the bill's size. Voortman: a weldment square to its plan view is placed by matching outlines to bill sizes, proved by printed stations and every bracketed reference; other weldments (stepped, folded, angled) are listed, not placed. |
| Weld callouts for attached parts | Covered (US) | Joints from plate contact, sized by symbol, then by a shop or general note, then the AWS minimum held for review. |

## 5A. DSTV NC1

| Spec | Status | How |
|---|---|---|
| `ST` header | Covered | Includes the cut angles (web / flange, start / end). |
| `AK` with copes, notches, skew cuts | Covered | Copes and every end-cut plane (rake, skew, V, clip) carried into the web and flange contours. Notches: no (see 4). |
| `IK` web openings | Not covered | Used for slots in plates. |
| `BO` holes, slots as `l` type | Differs | Round holes in `BO`. Slots are written as `IK` inner contours, because controllers disagree on whether a slotted `BO` is referenced from its centre or its end. |
| `SI` scribe marks for attached parts | Not covered | |
| Release gating | Added | Status lines (`**`) before `ST` say why a file is not approved; only an issued, revised, reviewer-approved sheet releases. |

## 5B. IFC

| Spec | Status | How |
|---|---|---|
| IFC4 | Differs | Default IFC2X3, the most widely read; `--schema IFC4` on the converter and on the app writes IFC4. |
| `IfcElementAssembly` with `IfcRelAggregates` | Covered | `PredefinedType` stays `NOTDEFINED`: IFC's assembly type list has no BEAM or COLUMN value. |
| Member by profile extrusion | Covered | `IfcIShapeProfileDef` / `IfcUShapeProfileDef` from the AISC or Australian catalogue. |
| Holes, slots, copes as `IfcOpeningElement` + `IfcRelVoidsElement` | Covered | |
| End cuts | Covered | `IfcBooleanClippingResult` per cut plane, now including plan skew (the plane's y-component was dropped before) and a blank run long enough for a skewed flange. |
| Welds via `IfcRelConnectsWithRealizingElements` | Partial | Welds are `IfcFastener` solids in the assembly, but not yet linked to the two parts they join. |
| Bolts as `IfcMechanicalFastener` | Not covered | Shop sheets carry holes, not bolts. |

## 6. Unified intermediate schema

| Spec | Status | How |
|---|---|---|
| `header`, `main_member`, `segments`, `features` | Covered | `<sheet>_Unified_Intermediate.json` beside each sheet's IFC: holes, slots, copes and end cuts as `HOLE / SLOT / COPE / SKEW_CUT`, each with its status and proof, plus secondary parts and welds. |

## Not in the spec, done anyway

* Multi-page PDFs split into one drawing per page, each listed and removable on its own.
* Revisions: older sheets of the same drawing are superseded and get no NC1; changes between revisions are listed.
* Part-mark clashes between current drawings.
* Every refusal is an open conflict that blocks NC release until answered.

## Drawing sources (dynamic reader choice)

Sheets arrive from several issuers, so the converter no longer decides by fixed
tests which reader a sheet goes to. Every page is ranked against the stored
drawing types in `rules/drawing_types/*.yaml` (`src/drawing_types.identify_page`):
a profile's `text_must` phrases are decisive, its `text_any` phrases and
title-block fields say how typical the sheet is, and its `reader:` names who
reads it. The best match's reader gets the sheet; if it declines, the next
candidate's does; a sheet no profile claims is offered to each app reader in
turn. The evidence JSON records the match, its grounds and any reader that
declined (`drawing_type`), and the app shows it.

| Source | Profile | Reader |
|---|---|---|
| US Tekla shop sheets (KERR2/ACY9) | `us_tekla_shop` | `us_beam_sheet` / `us_column_sheet` |
| Eltham Steel, Australian metric | `eltham_au` | `au_beam_sheet` |
| Voortman weldments (Inventor) | `voortman_weldment` | `voortman_sheet` |
| Dutch KOLOM / MERK, Polish ELTEL, bare Tekla | `kolom_nl`, `merk_nl`, `eltel_pl`, `tekla_bare` | layout pipeline (`src/cli.py`, via `src/pipeline_sheet.py`; repository only, not in the one-file build) |

A new issuer is added by writing its profile (how it is recognised, which
reader) — see the drawing-type-profile skill.

When a weldment's parts cannot all be placed from its views, they are no longer
dropped: each piece is drawn at its bill size, laid out side by side and marked
`LAID OUT … WHERE IT GOES ON THE ASSEMBLY WAS NOT READ`, with
`PART_PLACEMENT_LAID_OUT` blocking NC. Angles get an L section; folded plates
are drawn with one assumed 90° bend and blocked `FOLD_SHAPE_NOT_READ`;
connection nuts are drawn at their ISO 4032 size.

## Voortman weldments: how each layout is placed

| Layout | Example | Reader |
|---|---|---|
| Plan view with parts square to the page | 012-6345, 012-6355 | `voortman_sheet._solve_plan` |
| An angle drawn at 45° in its end section | 012-5965 | `voortman_sheet.angle_section` |
| Plan, front and end view | 012-6730 | `voortman_views.solve`: boxes where two views agree, completed from hidden (dashed) or single drawn edges; angles from the plan's long edges |
| A frame of profiled plates of one thickness (plan, front, end view, view from below) | 012-6873, 012-6741 | `voortman_frames.solve`: every plate as its edge-on band in two views (bands run through plates they cross; open ends run on hidden), or a face-on shape plus a band or tab; hidden end plates hung from the tab through the plate above them; one arrangement chosen for all plates at once, scored by the drawing it explains less the visible edges it predicts that are not drawn; profiles traced from the face-on view, nearest plate first |
| An open box of two folded U walls on angle feet | 012-6566 | `voortman_box.solve`: walls from the plan's thickness bands and the front's height, angles end-on in plan (posts) and from below (feet), base plate outline, cross plates as angled bands, doublers outside the walls; heights nothing shows inferred and noted: the base set 3 mm up into the walls for the weld, posts and cross plates standing on it; the bill's second base-size plate has no place in the views and is laid out beside the box |
| A base plate built up over Step 1..n sheets | 012-6325, 012-6316 | `voortman_plates.solve`: view scale from the base plate's drawn size, outline traced, cut-outs seen from both faces, parts on the face their step is drawn from, balloons for same-sized parts, step ordinates checked |

Positions from these readers are measured off the drawing and checked against
the printed figures; anything traced (base-plate outlines, holes) is held from
NC as drawn, not dimensioned. Still laid out, not placed: 5871, 6638 (a plate
the plan view does not show), 6315 (folded plates). A spot-welded nut (6873, 6741) is laid out beside its placed frame.

## NC1 files

Every part gets a complete NC1 file on every conversion, whatever is proven
about it: the bill's size, a traced outline, the holes that have a position,
an angle or tube under its own DSTV code, a folded plate as its flat blank.
The header always carries the release state (`NOT APPROVED FOR NC, do not cut
from this file` until a reviewer approves) and, under it, a `geometry:` line
for each thing in the file that is not proven. A file with any `geometry:` line
is never marked approved. Only bought-in fasteners and superseded revisions get
no file.

## What each import records (drawing-type profiles)

With `--learn FOLDER` on the command line, and always in the converter app
(into `<workspace>/drawing_types/`, seeded from the shipped profiles), each
sheet is identified against those profiles and what it showed is recorded into
its type:

* **by agreement** - what should hold on every sheet of the type
  (`title_block_scale_holds`, `steel_pen_pt`, `units`): a value not stored yet
  is taken, one that agrees is counted, one that disagrees is kept beside the
  stored value and **flagged on the sheet's page** for a person to check;
* **tallied** - what legitimately varies (`views_drawn_at`, `layout`,
  `bill_read_by`, `placed`): counted only, never flagged.

A sheet converted again is compared and flagged again but counted once. Nothing
recorded is used to read a sheet: a profile says what to expect, the sheet says
what is so. The shipped `rules/drawing_types` are never written by the app.
