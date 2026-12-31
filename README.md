# pdf_fabrication_interpreter

Converts a structural-steel fabrication PDF into an auditable **IFC Fabrication
Manufacturing View (FMV)** draft. Default schema is **IFC2X3**; IFC4 is also
supported.

This is an evidence-to-fabrication-model workflow. It is **not** a claim that a
PDF can be safely turned into fabrication-ready IFC or DSTV/NC1. Every number in
the output carries the PDF objects that prove it, and anything unproven is
labelled and blocked rather than guessed.

## Install

```bash
python -m pip install ifcopenshell pymupdf pdfplumber pydantic shapely numpy
```

## Run

```bash
python -m src.cli "Merk B50 - MERK.pdf" --out examples/B50 --schema IFC2X3
```

Options: `--schema {IFC2X3,IFC4}`, `--page N`, `--author NAME`, `--reviewer NAME`.

`--reviewer` attempts NC approval. It refuses any part that still carries a
blocker, so on a drawing with an unknown status nothing is approved.

## Notation profiles

Every fabricator writes the same facts with different words: a plate is `PLT` on
one issuer's sheets and `BL` on another's, a piece mark is `Merk` here and `Poz`
there. Those live in `rules/notation/*.yaml`, one file per issuer, each extending
the default rather than replacing it.

```bash
python -m src.cli sheet.pdf --out ./out --notation eltel_pl
```

Without the flag the profile is detected from the sheet's own words, scored on
what each profile *adds*. Nothing scoring, or a tie, settles on the default and
says so in the evidence rather than adopting a vocabulary it cannot justify.

A word it does not recognise becomes a question rather than a guess. Answer it
once in the review page - "the column headed *Ilość* holds the quantity" - and
it is written to the decisions file and applied **before** the sheet is read next
time, because not recognising a word is what stopped the sheet being read.

## Review page

```bash
python -m src.review ./out --pdfs ./drawings --to ./out/review.html
```

One page for the job, built from the bundle and changing nothing in it. Every
open question carries a crop of the drawing with the figures it is about circled
- B10's shows 6118 and 6099 side by side in the parts list, which is the whole
argument. Title-block unknowns are answered once for all the sheets; conflicts
are answered per sheet. Answering writes `decisions.json`, which the next run
reads with `--decisions`.

## Reviewer decisions

Some things the drawing genuinely does not say, and on a set of sheets it is the
same handful every time. `--decisions FILE` reads answers recorded earlier so the
next run inherits them:

```bash
python -m src.cli ./drawings --out ./out --jobs 0 --decisions job.json
```

Three job-wide title-block answers took the MERK set from **212 blockers to 32**
and 50 parts from blocked to releasable. What is left is the real engineering:
15 open conflicts and 17 sheets with no resolved scale.

A decision is never evidence. It records who answered and when, it never rewrites
what the sheet says - the title block still reads `XXX` and the bundle still
reports that - and it carries the value the engine held at the time, so it is
refused, loudly, if the drawing changes under it. Without the file nothing
changes at all, which is what keeps the review step optional.

## Welds are optional

`--no-welds` skips weld generation. Parts, holes, copes and end cuts are
unaffected, and the evidence file records `welds_skipped` rather than reporting
none — a zero in the welds column is a finding, an absence of one is not the
same thing. Worth 0.6-19% of a single conversion, and it keeps the output to
just the geometry when that is all the question is.

## Batch

Give the positional argument a **folder** and every PDF in it is converted in
one process:

```bash
python -m src.cli ./drawings --out ./out --jobs 0
```

`--jobs 0` uses every core; `--jobs 1` (the default) keeps a single process.
Each drawing gets a sub-folder named after it, beside a `batch_summary.csv`
carrying one row per sheet, and the console prints the same one line each:

```
drawing            s part  val cand base  hole  weld  needs attention
Merk B50 - MERK 0.24    2    1    0    1     4    16  3 blockers
Merk C3 - MERK  0.75    9    0    4    5    48    56  6 IFC issues; 1 open conflicts
```

Batch only saves start-up, never work: the model it writes is identical to
converting each sheet on its own, which `tests/test_batch_mode.py` asserts. A
sheet that fails is reported in its row and the run continues, so the exit code
is `1` if anything failed, `0` if nothing did, and `2` for a bad invocation.

The per-part overrides (`--stations`, `--end-cut`, `--plate-holes` and the rest)
describe one drawing's own parts and are **refused** on a folder rather than
being applied to every sheet in it.

## Output bundle

| File | Contents |
|---|---|
| `*_Fabrication_Manufacturing_View_Draft.ifc` | The model. Assembly/part hierarchy, solids, materials, six property sets per part. |
| `*_Fabrication_Features.json` | Canonical feature model: contours, holes, datums, release states. |
| `*_Evidence_and_Validation.json` | Provenance, source-object index, scale anchors, dimensions, conflicts, blockers. |
| `*_Source_Evidence_Overlay.pdf` | The original sheet with consumed geometry marked. Green = validated hole, red = candidate. |
| `*_Validation_Report.md` | The human review document. |
| `*_NC_Release_Register.csv` | One row per part: geometry status, release state, candidate route, block reasons. |

## How it works

Stages follow the FMV skill definition.

| Stage | Module | What it establishes |
|---|---|---|
| 0 | `intake.py` | SHA-256, document control, VECTOR/RASTER/MIXED, language |
| 1 | `pdf_vector.py` | Source-object index (`text_*`, `line_*`, `circle_*`) |
| 2 | `pdf_layout.py` | Frame, title block, annotation zone, labelled views, key/value pairs |
| 2/3 | `schedule_extract.py`, `profile_normalise.py` | Cutting list; catalogue-resolved profiles and grades |
| 4 | `fabrication_schema.py` | Canonical pydantic model |
| 5 | `dimension_graph.py` | Every printed number as a semantic constraint |
| 6 | `conflict_engine.py` | Scoped notes, authority hierarchy, length reconciliation, mass cross-check |
| 7 | `geometry_reconstruct.py` | Scale calibration, contours, holes, part placement |
| 8 | `ifc_fmv_writer.py` | IFC2X3/IFC4 entities and property sets |
| 9 | `nc_release.py` | Geometry status, release gating, NC register |
| 10 | `validation.py`, `overlays.py` | Review package |

### Scale is solved per view, never assumed

The printed scale note is never used to resolve geometry. A sheet may also carry
**more than one scale** — B48 prints `Schaal: 1:15  1:20` — so scale is solved
independently for each view and a view that cannot corroborate its own scale is
not reconstructed. It never borrows another view's scale.

Scale is fitted from three independent anchor kinds:

- **HOLE** — circle diameter against a `Ø` callout
- **PROFILE** — parallel line separation against catalogue depth/width/web/flange
- **PLATE** — a rectangle whose *two* sides agree on one scale against the plate's
  nominal width and its schedule length

At least two independent kinds must agree or the scale is `UNRESOLVED` and no
geometry is built. Anchors are clustered, the cluster median taken, outliers
outside a tight band rejected and logged, then a least-squares fit through the
origin is made over the survivors. On B50 this converges on 1.604952 pt/mm with a
worst residual of **0.0014 mm** across 27 anchors, with 2 outliers rejected.

### Hole coordinates are cross-checked, never nudged

Holes come from native vector circle centres measured against the reconstructed
plate contour. The result is then compared with the explicit printed dimensions.
This comparison only *reports* — it never moves a coordinate, because a derived
value may not override an explicit one.

End-plate holes are usually dimensioned **from the member**, not from the plate
edge: B50 prints `10 | 80 | 10` across the IPE200 flange, B48 prints
`110 | 80 | 110` across the IPE300 depth. So once the plate-to-member offset is
proven, each distance is offered in both frames and the report names which
reference actually corroborated it, with the other value shown alongside.

### Geometry status and NC release are separate axes

A part can hold `VALIDATED_FEATURE_GEOMETRY` while NC stays `BLOCKED_RFI` on
document control. Holes are cut into the solid only when every hole on the part
is validated; candidate holes stay as metadata and the solid stays
`BASE_SOLID_ONLY`. `APPROVED_FOR_NC` is unreachable without `approve_for_nc()`
and a named reviewer, and that call refuses while any blocker remains.

## Worked example — B50

`examples/B50/` is generated from `Merk B50 - MERK.pdf` (Tekla, Dutch, A0 sheet,
native vector, 107 text / 525 line / 6 circle objects).

Reconstructed:

- Assembly **B50** ×6, envelope 2931 mm, 70.0 kg
- **B50** — IPE200, S275, 2911 mm, 65.1 kg → catalogue-resolved I-profile extrusion
- **F76** — PLT10\*150, S275, 210 mm, ×2, 4.9 kg → 150 × 210 closed contour,
  4 × Ø22 holes at (35, 95), (115, 95), (35, 175), (115, 175) plate-local
- Plate offset from member centre: dy 0.0 mm, dz **+65.0 mm**, proven by locating
  the IPE200 cross-section inside section A–A
- Resulting IFC envelope along X: **2931.0 mm**, model mass 69.89 kg
  (70.0 gross, less the four hole deductions)

Validation results:

- Scale corroborated by all three anchor kinds
- **10 of 10** hole checks corroborated by printed dimensions (35, 80, 95, Ø22)
- Length reconciliation `2911 + 10 + 10 = 2931` → not a conflict; the two values
  are stored separately as member length and assembly envelope
- Mass cross-check: B50 65.18 vs 65.1 kg (0.1 %), F76 4.95 vs 4.9 kg (0.9 %)

Findings the drawing actually contains:

| Finding | Handling |
|---|---|
| `Status:` field present but **empty** | `DRAWING_STATUS_UNKNOWN` — release blocker |
| `Uitvoeringsklasse: XXX` | `EXECUTION_CLASS_UNRESOLVED` — placeholder, not a class |
| No explicit revision field; `Tekening: A [B.50]` | Revision left `UNRESOLVED`; the possible `A` is raised as an RFI candidate, never adopted |
| General note says `S235JR`, schedule says `S275` | Conflict logged, resolved to **S275** by authority (SCHEDULE rank 4 > GENERAL_NOTE rank 5) |
| Note also names `S355J2H` / `S275J0H` | Scoped to hollow sections — correctly **not** applied to the IPE or the plate |

Outcome: F76 reaches `VALIDATED_FEATURE_GEOMETRY`, both parts sit at
`BLOCKED_RFI`, and NC output is blocked. That is the correct result for this
sheet — the geometry is sound, the document control is not.

## Second worked example — B48

`examples/B48/` is generated from `Merk B48 - MERK.pdf`. It is the generalisation
test: 179 text / 1563 line / 54 circle objects, four views, two sections.

- Assembly **B48** ×1, envelope 5318 mm, 229.9 kg
- **B48** — IPE300, S275, 5298 mm, 223.8 kg
- **F74** — PLT10\*150, S275, 260 mm, ×2, 4 × Ø22, offset dz **−15.0 mm**
- Resulting IFC envelope **5318.0 mm**, model mass 229.93 kg

Three assumptions that held for B50 broke on B48, and each was a real defect:

| B48 feature | What broke | Fix |
|---|---|---|
| `B - B` section label sits *inside* the title block band | "title block is below all views" collapsed the band; nothing was extracted at all | Title-block content is now identified by *what it is* — known key vocabulary, schedule header signature, prose notes — and excluded by object id, not by a y threshold |
| Sheet border lines assigned to views | View bboxes spanned the whole page | Geometry outside the frame is excluded from view assignment |
| `Schaal: 1:15  1:20` | One sheet scale was assumed | Scale is solved per view; unresolved views are not reconstructed |

The per-view solve lands on A–A = 0.534983 and B–B = 0.401240 pt/mm — a ratio of
**4:3**, matching the printed 1:15 and 1:20 independently of the note.

## Deliberate limitations

- **Hole face semantics are unresolved.** The plate's hole pattern is proven in
  plane, but which face is the machining datum is not derivable from one section,
  so `HOLE_FACE_SEMANTICS_UNRESOLVED` blocks NC.
- **The second end plate is not proven to be un-mirrored.** Its along-member
  position follows from the length chain; mirroring about its own plane does not.
  Recorded in `Pset_FabricationInstance`.
- **Validated holes are written as profile inner curves**, not
  `IfcOpeningElement`. Geometrically exact and robust across IFC2X3 viewers; the
  full hole semantics live in `Pset_FabricationFeatures` and the features JSON.
- **No OCR path is exercised** by this example. The raster fallback is dependency-
  optional and OCR confidence is never treated as engineering authority.
- **The output is not a buildingSMART Reference View.** It is a documented custom
  exchange profile (`LogicSteel Fabrication Manufacturing View v0.1`) built from
  standard IFC entities.
- **`V-632` / `V-325` / `V-807` routes are candidates only**, emitted from
  `rules/machine_capabilities.yaml`. They are not machine instructions.

## Tests

```bash
python -m pytest tests -q
```

The unit tests run anywhere; the drawing-backed tests skip unless the client
drawings are present, and the locations of the two reference drawings can be
overridden with the `B50_PDF` and `B48_PDF` environment variables.

`tests/ui` drives the Steel Yield screens in a real browser: sign-in and
two-factor, users, a quote from upload to Won, material nesting, stock,
reserving, a batch cut, and settings. They need Playwright and Chrome or Edge,
and skip without them:

```bash
python -m pip install playwright      # uses the installed Chrome or Edge
SY_UI_HEADED=1 python -m pytest tests/ui -q   # SY_UI_HEADED=1 to watch them
```
