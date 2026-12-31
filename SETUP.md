# Setting this up on another machine

Everything needed is in this folder, including the source drawings. Nothing
points at the machine it was built on - that was checked by copying it
somewhere else and running it there.

## 1. Python

Built and tested on **Python 3.14.7**, Windows. Anything from 3.11 should work
(`X | Y` type syntax, dataclasses), but 3.14 is what the 578 tests were run
against.

```bash
py -m pip install -r requirements.txt
```

## 2. Check it

```bash
py -m pytest -q
```

**578 passed.** Any *skip* means something was not found - the drawings, or a
built model. A skipped test looks exactly like a passing one, which is why the
count matters rather than the colour. `pytest -rs` gives the reasons.

## 3. Convert a drawing

```bash
py tools/build_eltel.py "drawings/<the pdf>" 00007662 out/00007662.ifc
```

That is the whole conversion: PDF in, IFC out, plus a
`*.Fabrication_Features.json` beside it carrying each feature's evidence.

Then, optionally:

```bash
py tools/review.py out/00007662.ifc          # review and correct it
py tools/trailer_load.py out/loads.html --all   # plan the trailer loads
py tools/register.py list                    # what is still open, across all sheets
```

On Windows `review.bat` runs the review tool without a terminal.

---

## DWG files (optional)

DXF is read with ezdxf (in requirements.txt). DWG is first converted to DXF
by LibreDWG's `dwg2dxf`, a separate GPL program - run, not linked, so it does
not change this project's licence; check before shipping it with the product.
Without it, DWG is shown greyed out in Steel Yield Quotes and refused with
this note. The reader looks for `dwg2dxf` on PATH, then in `~/.local/bin`.

macOS (Xcode command-line tools; no Homebrew needed):

    curl -O https://ftp.gnu.org/gnu/libredwg/libredwg-0.15.tar.xz
    tar xf libredwg-0.15.tar.xz && cd libredwg-0.15
    # configure insists on pkg-config; LibreDWG needs no package from it
    mkdir -p /tmp/pc && printf '#!/bin/sh\ncase "$1" in --version) echo 0.29.2;; --atleast-pkgconfig-version) ;; *) exit 1;; esac\n' > /tmp/pc/pkg-config && chmod +x /tmp/pc/pkg-config
    PATH=/tmp/pc:$PATH ./configure --prefix="$HOME/.local" --disable-bindings --disable-docs --disable-shared
    make -C src -j8 && make -C programs -j8 && make -C src install && make -C programs install

Windows: download the LibreDWG Windows build from the GNU site and put
`dwg2dxf.exe` on PATH.

A DXF/DWG is read as one of two things: **profiles** (cut parts at full
size - outline, holes, slots, cut-outs exact; thickness, grade, quantity
and mark from text on the part or the file name) or a **drawing sheet**
(dimensions, title block), which is drawn onto a PDF page at Tekla's PDF
size with its text as real text and read by the drawing reader.

## The pipeline

```
PDF ──► reader ──► fabrication model ──► IFC2X3
                         │                 + feature-evidence JSON
                         ▼
                   open questions
                         │
                    review tool ──► answers ──► register ──┐
                         ▲                                  │
                         └──────── re-read with answers ◄───┘
```

The model is never hand-edited. Answers go into the register and the reader is
**re-run** against them, so what comes out stays derived from the drawing plus
a record of what a person said about it.

## Where things are

```
src/
  eltel_sheet.py      the ELTEL part-sheet reader
  cli.py              the general reader (Tekla/MERK-style member sheets)
  vector_glyphs.py    reading text that was exported as geometry
  vector_chains.py    tick-bounded dimension chains
  mark_rules.py       which numbers are marks, per issuer
  issue_register.py   every open question, and what was decided
  review_answers.py   a reviewer's answers, fed back into the reading
  decisions.py        title-block and conflict answers (the older store)
  weights.py          what each piece weighs, and how sure anyone can be
  trailer.py          bundling and load planning
  drawings.py         finding the PDFs and built models wherever this copy lives
  ifc_fmv_writer.py   the IFC
  feature_evidence.py the per-feature sidecar the IFC points at

editor/               the review tool - two linked panes, part and sheet
  model_load.py       loads a model back out of IFC + sidecar
  faces.py            DSTV face views, true to scale
  resolve.py          turns a refusal into an answerable question
  server.py           records answers
  viewer.py           the review page
  load_view.py        the trailer plan view

tools/                command-line entry points
rules/                everything learned, per issuer. THE VALUABLE PART.
catalogues/           section properties, including mass per metre
drawings/             the source PDFs
tests/                578 of them
```

**`rules/` is the part that took the work.** The code can be rewritten. The
169 named glyph shapes, the marking convention, and the register of every
question asked and answered cannot be - not without someone sitting down with
the drawings again.

## Finding the drawings

By drawing number, nearest first:

1. `$FAB_DRAWINGS` if set - an explicit answer always wins
2. `drawings/` beside the package
3. the path recorded in a model, if it still exists
4. `~/Downloads`

Built models resolve the same way across `eltel_out/`, `built/`, `out/`, or
`$FAB_BUILT`. So a model carried to another machine still finds its sheet.

## State of the work

| | 00007662 | 00007663 |
|---|---|---|
| parts | 33 | 30 |
| holes | 186 | 183 |
| solids that build | 142/142 | 128/128 |
| open questions | 0 | 0 |

The register holds 12 issues across both, all closed: 8 answered by the
fabricator, 4 that stopped being raised once a bug was fixed.

Seven more sheets of the same issuer are in `drawings/` and have not been run.
Reading one cold is the honest measure of whether the rules are carrying: the
second sheet cost 10 new glyph shapes and 3 questions, and the marking
convention validated itself on a drawing it was never written for.

## Known and open

- **`L250*18` is not an EN 10056-1 section.** EN stops at 200x200. The mass
  used is a GOST 8509 figure, corroborated against the section formula but not
  read from a supplier's table. It is flagged provisional wherever it appears,
  and it is 1,243 kg of a 4,148 kg trailer load. Confirm it.
- **DSTV 8 is unconfirmed against a specification.** The `dstv-nc-writer`
  skill marks every field where revisions have differed. Nothing should be cut
  from it until that is settled.

## Standing constraints

The fabricator's, and not negotiable:

- **Reference exports are checks, never sources.** An NC1 or a supplied IFC
  may audit the drawing-derived model; it may never supply its geometry.
- **Do not scale. Use the dimensions given.** The printed value is the
  dimension; geometry is only ever asked whether it agrees.
- **NC output is an optional command**, never a stage of the pipeline, and
  only from `APPROVED_FOR_NC` features. A part that fails the gate is not
  written with its doubtful features quietly omitted.
- **The review tool teaches.** A correction fixes one part; an identification
  fixes every future sheet from that issuer. An identification that only
  changes the current model is a bug.

---

## The converter app (US, Australian and Voortman sheets)

For the ACY9 / KERR2 US Tekla sheets - single beams and column assemblies -
the Eltham Steel Australian beam sheets (UB / PFC, metric) and Voortman
weldment drawings there is a local app: drop PDFs in, get IFC and DSTV NC1 out, see each sheet in
3D with its NC programs and the evidence for every hole, slot, plate and weld.

```bash
py -m converter.server            # or double-click converter.bat on Windows
```

It opens in your browser at `http://127.0.0.1:8765/`. Nothing leaves the
machine: the server listens on the loopback address only, and everything it
writes goes under `%USERPROFILE%\ACY9_converter` (`--workspace DIR` to change).
Every drawing added is converted together, about a quarter of a second each,
because revisions and part marks are only checked across the whole set.
Downloads: per sheet IFC, evidence and NC register; per drawing an NC1 zip of
its current revision; everything as one zip.

Voortman sheets: the bill is read with the table's grid lines (pdfplumber)
and, where the drawing frame swallows the table, from the words under its
header row; the title block in full. A weldment laid out square in its plan
view (rails, cross members, end plates) is placed and checked against every
bracketed reference figure; any other weldment is a parts list, said so, and
gets no NC. A Voortman PDF of several sheets ("Sheet 1 / 4") is one drawing.

A multi-page PDF - a whole drawing set issued as one file - is split into one
drawing per page as it is added, named by page and drawing number. Each drawing
in the list has a ✕ to remove it (click twice), and each file that could not be
read has a Remove button. `--schema IFC4` writes IFC4 instead of IFC2X3.

Beside each sheet's IFC there is `<sheet>_Unified_Intermediate.json`, the
zonal-interpreter spec's schema. `docs/SPEC_COVERAGE.md` maps that spec,
section by section, to what the readers do.

Same conversion from the command line, without the app:

```bash
py tools/build_us_beams.py <folder of PDFs> --out <dir>
py tools/export_viewer.py <dir> <viewer folder>
```
