"""Scoring an assembly against the detailer's own model.

The harness this tests answers three questions that fail for three different
reasons, so it must never answer them with one number. A reader that names
every part on the sheet and places none of them is a cutting list, and that
is worth saying out loud rather than averaging away.

The cases here are the ones that bit while the harness was being written:

**Bolts are not parts.** Tekla writes site fixings into the assembly as
``IfcDiscreteAccessory`` children. Counting them turns a sixteen-piece
column into a forty-eight-piece one and makes a correct reading look like it
missed two thirds of the steel. They are excluded and reported separately.

**Six cleats are one part.** The model lists six identical cleats as six
children; the drawing schedules them once and writes a quantity. The
inventory therefore compares *types*, and the count is a separate question.

**A part on the origin has not been placed.** Nothing on a column sits at
the column's own zero, so an exact zero is the reader declining to say, not
the reader saying nought. Scoring it as a position would read 0 % as 100 %
on the one assembly where it matters most.

**One mark can name two assemblies.** K323 names two columns in this
export. Pairing by mark rather than by drawing would score one sheet against
the other one's steel, and the difference would look like a reader fault.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import assembly_check as ac                                 # noqa: E402


# -- one spelling for one section ------------------------------------------

@pytest.mark.parametrize("raw, want", [
    ("PLT20*500", "PL20*500"),      # the reader's spelling
    ("PL20*500", "PL20*500"),       # Tekla's
    ("PL 20 * 500", "PL20*500"),
    ("PL20x500", "PL20*500"),
    ("PL15*213.22", "PL15*213.22"), # a raked plate keeps its hundredths
    ("PL20*500.0", "PL20*500"),     # and a whole number loses its nought
    ("KK250/8", "KK250/8"),         # left alone: not a plate
    ("UNP240", "UNP240"),
    ("ipe300", "IPE300"),
    (None, ""),
])
def test_one_spelling_for_one_section(raw, want):
    assert ac.normalise(raw) == want


def test_two_sections_are_not_flattened_together():
    """A normaliser clever enough to rewrite a family is dangerous.

    ``UNP240`` and ``UNP220`` differ by one digit and are different steel.
    Nothing here may bring them together.
    """
    assert ac.normalise("UNP240") != ac.normalise("UNP220")
    assert ac.normalise("PL15*185") != ac.normalise("PL15*195.5")


# -- a part sitting on the origin has not been placed ----------------------

def test_the_assembly_origin_is_not_a_position():
    assert not ac._placed((0.0, 0.0, 0.0))
    assert ac._placed((11650.0, 0.0, 0.0))
    assert ac._placed((-20.0, 0.0, 0.0))


def test_a_crossways_offset_is_not_an_answer_to_where_along():
    """The reading is member-local with x along the length, and only x places
    a fitting. The other two say where it sits across the section.

    This bit the moment the main member was identified: with the column's own
    section in hand the reader could finally say where each plate sits across
    it, and fourteen plates whose station was still unknown arrived carrying
    a y offset. Scored as positions they were fourteen wrong answers, which
    reads as a reader that got worse at the exact point it got better.
    """
    assert not ac._placed((0.0, -35.0, 0.0))
    assert not ac._placed((0.0, 0.0, 125.0))
    assert ac._placed((3120.0, -35.0, 0.0))


# -- a shared mark is reported, never averaged -----------------------------

def _asm(ident, parts):
    return {"id": ident, "parts": parts, "fixings": 0, "main": None}


def _part(code, length, local=(0.0, 0.0, 0.0), mark="x"):
    return {"code": ac.normalise(code), "raw_code": code, "role": "", "mark": mark,
            "length_mm": length, "weight_kg": 0.0,
            "origin": local, "local": local}


def test_a_mark_naming_one_assembly_carries_no_note():
    truth, note = ac.one_truth([_asm(46, [_part("PL20*500", 500.0)])])
    assert truth["id"] == 46
    assert note is None


def test_the_same_steel_under_one_mark_is_said_to_be_the_same():
    both = [_asm(46, [_part("PL20*500", 500.0)]),
            _asm(332, [_part("PL20*500", 500.0)])]
    truth, note = ac.one_truth(both)
    assert truth["id"] == 46
    assert "same steel" in note
    assert "#46" in note and "#332" in note


def test_different_steel_under_one_mark_is_not_quietly_averaged():
    both = [_asm(46, [_part("PL20*500", 500.0)]),
            _asm(332, [_part("PL20*500", 500.0), _part("UNP240", 700.0)])]
    _truth, note = ac.one_truth(both)
    assert "DIFFERENT" in note


# -- the score itself ------------------------------------------------------

def _mine(code, length, placements, mark="P1"):
    return {"code": ac.normalise(code), "raw_code": code, "mark": mark,
            "length_mm": length, "placements": placements,
            "placement_status": "UNRESOLVED"}


def _score(monkeypatch, mine, truth_parts, fixings=0):
    monkeypatch.setattr(ac, "reading_of", lambda _pdf: (mine, None))
    truth = {"parts": truth_parts, "fixings": fixings, "main": None}
    return ac.score(Path("nowhere.pdf"), truth)


def test_six_cleats_are_one_part_and_six_pieces(monkeypatch):
    got = _score(monkeypatch,
                 [_mine("PLT15*185", 219.0, [(0.0, 0.0, 0.0)] * 6)],
                 [_part("PL15*185", 218.8) for _ in range(6)])
    assert got["types_theirs"] == 1
    assert len(got["matched"]) == 1
    assert got["instances_seen"] == 6
    assert got["instances_right"] == 6


def test_a_length_within_the_printed_rounding_is_the_same_part(monkeypatch):
    """218.8 modelled, 219 read. The sheet prints to the millimetre."""
    got = _score(monkeypatch,
                 [_mine("PLT15*185", 219.0, [(0.0, 0.0, 0.0)])],
                 [_part("PL15*185", 218.8)])
    assert len(got["matched"]) == 1
    assert not got["missed"]


def test_a_length_outside_it_is_a_different_part(monkeypatch):
    got = _score(monkeypatch,
                 [_mine("PLT10*200", 460.0, [(0.0, 0.0, 0.0)])],
                 [_part("PL10*200", 205.2)])
    assert not got["matched"]
    assert len(got["missed"]) == 1
    assert len(got["invented"]) == 1


def test_a_named_part_with_no_instance_is_found_but_not_counted(monkeypatch):
    """The column is named and never built. Inventory yes, pieces no.

    This is the whole reason the two questions are asked apart. Reporting
    one number would show the reader at roughly half marks on an assembly
    whose every part it correctly identified.
    """
    got = _score(monkeypatch,
                 [_mine("KK250/8", 11650.0, [])],
                 [_part("KK250/8", 11650.0)])
    assert len(got["matched"]) == 1          # named
    assert got["instances_right"] == 0       # never built
    assert got["placed_right"] == 0


# The two models do not share a frame. The reader works in member-local
# millimetres with **x along the length**; the detailer works in the
# building's, where this column's length runs up **z**. So a truth assembly
# here spreads along z and a reading carries its station in x, which is what
# the real files look like - and comparing the two as raw triples asks
# whether a column is a beam. It answers no every time, which is how a
# placement right to ten millimetres scored as a miss.
def _column_truth(station, code="PL20*238", length=238.0):
    """One fitting at ``station`` up a column, plus the column itself."""
    return [_part("KK250/8", 11650.0, local=(0.0, 0.0, 0.0), mark="Pr2136"),
            _part(code, length, local=(0.0, 0.0, station), mark="f1")]


def test_the_member_axis_is_taken_from_how_the_fittings_spread():
    """Up the column, not across it. Read from the steel, never assumed."""
    assert ac.member_axis(_column_truth(11430.0)) == 2          # z
    sideways = [_part("PL", 100.0, local=(x, 0.0, 0.0)) for x in (0.0, 5000.0)]
    assert ac.member_axis(sideways) == 0                        # x


def test_a_part_left_on_the_origin_scores_no_placement(monkeypatch):
    got = _score(monkeypatch,
                 [_mine("PLT20*238", 238.0, [(0.0, 0.0, 0.0)])],
                 _column_truth(11430.0))
    assert got["placed_seen"] == 1
    assert got["unplaced"] == 1
    assert got["placed_right"] == 0


def test_a_part_put_where_the_detailer_put_it_scores(monkeypatch):
    """Read as x = 11430, modelled as z = 11430. The same place."""
    got = _score(monkeypatch,
                 [_mine("PLT20*238", 238.0, [(11430.0, 0.0, 0.0)])],
                 _column_truth(11430.0))
    assert got["placed_right"] == 1
    assert got["unplaced"] == 0


def test_the_printed_rounding_on_a_station_is_not_a_miss(monkeypatch):
    """PT2 reads 11690 against a modelled 11680 - half a plate thickness."""
    got = _score(monkeypatch,
                 [_mine("PLT20*238", 238.0, [(11690.0, 0.0, 0.0)])],
                 _column_truth(11680.0))
    assert got["placed_right"] == 1


def test_a_part_placed_somewhere_else_does_not_score(monkeypatch):
    """K323's P1328 read at D-D's 9170 while the plate sits at 3120."""
    got = _score(monkeypatch,
                 [_mine("PLT20*238", 238.0, [(9170.0, 0.0, 0.0)])],
                 _column_truth(3120.6))
    assert got["placed_right"] == 0
    assert got["wrong"] == 1
    assert got["unplaced"] == 0              # it said something, and was wrong


def test_the_main_piece_is_the_datum_and_is_not_scored_against_itself(monkeypatch):
    """It sits at nought in both models by definition."""
    truth = {"parts": _column_truth(11430.0), "fixings": 0, "main": "Pr2136"}
    monkeypatch.setattr(ac, "reading_of", lambda _pdf:
                        ([_mine("KK250/8", 11650.0, [(0.0, 0.0, 0.0)])], None))
    got = ac.score(Path("nowhere.pdf"), truth)
    assert len(got["matched"]) == 1          # found, and counted in inventory
    assert got["placed_seen"] == 0           # but never placement-scored
    assert got["unplaced"] == 0


def test_bolts_are_never_part_of_the_score(monkeypatch):
    """Fixings are carried as a count beside the score, never inside it."""
    got = _score(monkeypatch,
                 [_mine("PLT20*500", 500.0, [(0.0, 0.0, 0.0)])],
                 [_part("PL20*500", 500.0)], fixings=32)
    assert got["fixings"] == 32
    assert got["types_theirs"] == 1
    assert got["parts_theirs"] == 1


def test_a_part_the_model_does_not_have_is_named_not_ignored(monkeypatch):
    got = _score(monkeypatch,
                 [_mine("L60/10", 100.0, [], mark="P1496")],
                 [_part("PL20*500", 500.0)])
    assert [p["mark"] for _k, g in got["invented"] for p in g] == ["P1496"]


# -- pairing is by the drawing, never by the mark --------------------------

@pytest.mark.parametrize("name, want", [
    ("Merk K323 - KOLOM", "K323"),
    ("Merk L1175 - LIGGER", "L1175"),
    ("K323", "K323"),
])
def test_the_drawing_names_the_assembly(name, want):
    assert ac.mark_of(Path(f"{name}.pdf")) == want


# -- steel against steel, not insertion point against insertion point ------

def test_a_swept_thickness_is_anchored_at_its_near_face():
    """The writer runs the solid *from* the placement along the sweep axis.

    So a base plate written at -20 with its thickness along the member is 20
    mm of steel ending at the member's start, and the middle of it is -10.
    Comparing the placement itself against a detailer's insertion point
    compares two conventions and measures neither.
    """
    part = {"swept_mm": 20.0,
            "axes": [((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))]}
    assert ac.mine_station(part, 0, (-20.0, 0.0, 0.0)) == -10.0


def test_a_profile_centred_on_the_placement_is_already_the_middle():
    """Where the sweep runs across the member the placement is the midpoint.

    K324's P1317 stands 240 mm along the member with its 15 mm swept across
    it; the reader puts it at 2909.5 and the modelled steel runs 2790 to
    3030. Adding half a sweep there would move it off its own centre.
    """
    part = {"swept_mm": 15.0,
            "axes": [((0.0, 1.0, 0.0), (0.0, 0.0, 1.0))]}
    assert ac.mine_station(part, 0, (2909.5, 0.0, 0.0)) == 2909.5


def test_an_instance_with_no_frame_recorded_is_read_in_the_default_one():
    """The writer's own default is the thickness along the member."""
    part = {"swept_mm": 20.0, "axes": []}
    assert ac.mine_station(part, 0, (100.0, 0.0, 0.0)) == 110.0
