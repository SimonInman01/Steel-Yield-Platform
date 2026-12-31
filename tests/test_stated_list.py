"""The cutting list the sheet prints about itself.

Eighty-one per cent of this corpus states its own mark, section, grade and
length in ordinary extractable text, and none of it was read. The sheets fell
through to the single-part detail reader, which knows flats and nothing else,
and a 178 mm universal beam came back as a plate several metres thick.

These tests hold three things:

- the table is read, and read by column rather than by order;
- the sheet's printed statement outranks anything measured off its views;
- a reader handed a section it cannot read is dropped rather than believed.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import regress  # noqa: E402

from src.stated_list import read as read_stated  # noqa: E402


def _pdfs() -> Path:
    found = regress.corpus()
    if found is None:
        pytest.skip("the drawing/NC1 test corpus is not on this machine")
    return found[0]


def _page(name: str):
    import pymupdf

    path = _pdfs() / name
    if not path.is_file():
        pytest.skip(f"{name} is not in this copy of the corpus")
    return pymupdf.open(path)[0]


def test_a_beam_sheet_states_its_own_section():
    """Mark, section, grade, quantity and length, printed by the issuer."""
    stated = read_stated(_page("M1052 - Beam.pdf"))
    assert len(stated.rows) == 1
    row = stated.rows[0]
    assert row.mark == "M1052"
    assert row.designation == "UB178*102*19"
    assert row.grade == "S355-JR"
    assert row.quantity == 1
    assert row.length_mm == pytest.approx(5313.6)
    assert row.family == "UB"
    assert row.dstv_code == "I"           # what a machine reads it as


def test_the_general_notes_are_read_as_one_value_each():
    """A greedy match ran the grade through the rest of the notes.

    The spans are joined with spaces to search, so "STEEL GRADE: S275"
    followed by "N.T.S." and "ALL HOLES: 22.0" came back as a grade of
    "S275 N.T.S. / ALL HOLES 22.0 PRIMER" - which is not a grade, and would
    have been written into a model as one.
    """
    stated = read_stated(_page("F4004 - Angle.pdf"))
    assert stated.grade == "S275"
    assert stated.hole_diameter_mm == pytest.approx(22.0)
    assert stated.finish == "GALV"


def test_a_plates_width_comes_out_of_its_name():
    """PLT12*151.8 is a PLT12 that happens to be 151.8 wide.

    A flat is not a catalogued section. It is a catalogued thickness cut to
    whatever width is wanted, so the thickness names it and the width is a
    dimension of the part, like its length. Leaving the width in the name
    states it twice and matches no catalogue and no machine file.
    """
    row = read_stated(_page("F1072 - Plate.pdf")).rows[0]
    assert row.designation == "PLT12"
    assert row.width_mm == pytest.approx(151.8)
    assert row.stated_designation == "PLT12*151.8"


def test_the_revision_block_is_not_read_as_a_part():
    """"Rev By Date Details" sits just above the table on every sheet here.

    Read by position alone it is a row, and it produced a part called Rev
    made of a section called Date. A row has to look like a section and
    state a length before it is one.
    """
    for name in ("F1072 - Plate.pdf", "M1052 - Beam.pdf",
                 "M4110 - Channel.pdf"):
        rows = read_stated(_page(name)).rows
        assert len(rows) == 1, f"{name} read {len(rows)} rows"
        assert rows[0].mark.upper() not in ("REV", "BY", "DATE", "DETAILS")


def test_every_sheet_with_a_table_reads_exactly_one_part():
    """Across the corpus: no sheet gains a phantom row, none loses its own."""
    import pymupdf

    seen = bad = 0
    for pdf in sorted(_pdfs().glob("*.pdf")):
        stated = read_stated(pymupdf.open(pdf)[0])
        if not stated:
            continue
        seen += 1
        if len(stated.rows) != 1 or not stated.rows[0].length_mm:
            bad += 1
    assert seen >= 200, f"only {seen} sheets read a table"
    assert bad == 0, f"{bad} sheets read something other than one part"


def test_the_sheets_word_outranks_the_measured_view():
    """A beam sheet comes back as that beam, not as the plate it was read as.

    The detail reader does not fail on a beam - it pairs two views that are
    not the part's and returns a plate, which is not a slightly wrong answer
    but an answer about a different object.
    """
    from src.read_drawing import read

    out = read(_pdfs() / "M1052 - Beam.pdf")
    part = out.project.sheets[0].assemblies[0].parts[0]
    assert part.profile.designation == "UB178*102*19"
    assert part.profile.dstv_code == "I"
    assert part.material.grade == "S355-JR"
    assert part.manufacturing_length_mm == pytest.approx(5313.6)


def test_a_flat_keeps_its_geometry_and_gains_the_stated_words():
    """The overlay corrects a flat's name and grade without losing its holes.

    F1001 is read from its views - it prints no cutting list - so this is
    the other side of the rule: where the sheet says nothing, nothing is
    overwritten.
    """
    from src.read_drawing import read

    out = read(_pdfs() / "F1001 - .pdf")
    part = out.project.sheets[0].assemblies[0].parts[0]
    # Four drilled holes, and the slot between them that the hole finder
    # never saw: it is drawn as eighteen straight segments and fits no
    # circle. Found by its shape instead - one radius from a line segment.
    round_holes = [h for h in part.features.holes if h.kind == "ROUND"]
    slots = [h for h in part.features.holes if h.kind == "SLOT"]
    assert len(round_holes) == 4
    assert len(slots) == 1
    assert part.profile.designation.startswith(("FLT", "PLT"))
