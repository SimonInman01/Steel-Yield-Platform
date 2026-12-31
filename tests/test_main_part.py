"""Which row of the schedule is the piece everything else is fitted to.

The datum sits on this part. Get it wrong and nothing downstream can be
right: the length reconciliation is asked to explain steel that is not
there, every station is measured from the wrong zero, and the ordinate
placer has no member to place anything against.

It has been got wrong twice, both times by falling through to whichever row
the schedule happened to list first:

**SP8** - a 295 mm assembly built from plates alone. A 110 mm plate was
called the main part and the reconciliation was left with 185 mm of nothing
to account for.

**VS21-0097's KOLOM columns** - a 500 mm base plate was called the main
piece of an 11,690 mm column, on all five sheets. The reader had read the
column correctly and named it; it simply was not the first row. With the
datum on the base plate not one fitting could be placed, which showed up as
a flat 0 % placement score against the detailer's own model.

The rule that fixes both is one fact about steel: **a fitting cannot be
longer than the thing it is fitted to.** The main piece spans the assembly,
less whatever sits on its ends; everything else spans part of it. So the
longest row is the only one that *can* be the main piece.
"""

from __future__ import annotations

import pytest

from src.fabrication_schema import Assembly, Part


def _part(mark, length, kind="PLATE"):
    return Part(part_mark=mark, assembly_mark="A1", part_type=kind,
                manufacturing_length_mm=length)


def _asm(parts, overall=None, mark="A1"):
    return Assembly(assembly_mark=mark, parts=parts, overall_length_mm=overall)


# -- what the schedule says outright wins ----------------------------------

def test_a_row_typed_as_the_main_member_wins_however_short():
    """A stated fact outranks a derived one, even an odd-looking stated fact.

    Deriving over the top of the schedule would be the reader overruling the
    sheet, which is the opposite of the job.
    """
    asm = _asm([_part("P1", 5000.0), _part("M1", 300.0, "MAIN_MEMBER")])
    assert asm.main_part.part_mark == "M1"


def test_the_row_carrying_the_assembly_mark_wins_over_a_longer_row():
    asm = _asm([_part("P1", 5000.0), _part("A1", 300.0)])
    assert asm.main_part.part_mark == "A1"


# -- the two defects this rule exists for ----------------------------------

def test_the_base_plate_is_not_the_main_piece_of_a_column():
    """VS21-0097 K323: the column is the last row, the base plate the first."""
    asm = _asm([
        _part("P388", 500.0),                     # base plate, listed first
        _part("P1324", 219.0),
        _part("PT2", 238.0),
        _part("Pr1909", 700.0, "SECONDARY_MEMBER"),
        _part("Pr2136", 11650.0, "SECONDARY_MEMBER"),   # the column
    ], overall=11690.0)
    assert asm.main_part.part_mark == "Pr2136"


def test_an_assembly_of_plates_alone_still_finds_its_member():
    """SP8: 288 | 7 under an envelope of 295, and the 110 is a fitting."""
    asm = _asm([_part("F2", 110.0), _part("F1", 288.0), _part("F3", 7.0)],
               overall=295.0)
    assert asm.main_part.part_mark == "F1"


# -- the envelope checks the reading ---------------------------------------

def test_a_row_longer_than_the_envelope_cannot_be_the_piece_inside_it():
    """A misread length must not drag the datum onto itself.

    12,000 mm inside an 11,690 mm assembly is not a long main piece, it is a
    wrong number, and the next-longest row is the better reading.
    """
    asm = _asm([_part("BAD", 12000.0), _part("Pr1", 11650.0, "SECONDARY_MEMBER")],
               overall=11690.0)
    assert asm.main_part.part_mark == "Pr1"


def test_the_envelope_rounding_is_not_treated_as_an_overrun():
    """Printed to the millimetre on both sides, so a millimetre is printing."""
    asm = _asm([_part("M", 295.6), _part("F", 110.0)], overall=295.0)
    assert asm.main_part.part_mark == "M"


def test_without_an_envelope_the_longest_row_still_wins():
    asm = _asm([_part("P1", 500.0), _part("Pr1", 11650.0, "SECONDARY_MEMBER")])
    assert asm.main_part.part_mark == "Pr1"


# -- rows that say nothing ------------------------------------------------

def test_a_row_with_no_length_is_passed_over_not_preferred():
    """A part the reader could not measure is not evidence about anything."""
    asm = _asm([_part("NOLEN", None), _part("Pr1", 11650.0, "SECONDARY_MEMBER")],
               overall=11690.0)
    assert asm.main_part.part_mark == "Pr1"


def test_when_no_row_has_a_length_the_schedule_order_still_decides():
    """The old behaviour, kept for the case where nothing better exists."""
    asm = _asm([_part("A", None), _part("B", None)])
    assert asm.main_part.part_mark == "A"


def test_an_empty_assembly_has_no_main_part():
    assert _asm([]).main_part is None


# -- ties are not broken by length ----------------------------------------

def test_equal_longest_rows_prefer_the_member_over_the_plate():
    """Nothing in the lengths decides, so the type does, and only then order."""
    asm = _asm([_part("PL", 700.0), _part("Pr", 700.0, "SECONDARY_MEMBER")])
    assert asm.main_part.part_mark == "Pr"


def test_equal_longest_plates_fall_back_to_the_schedule_order():
    asm = _asm([_part("F1", 700.0), _part("F2", 700.0)])
    assert asm.main_part.part_mark == "F1"


# -- the single-part sheet is untouched ------------------------------------

@pytest.mark.parametrize("kind", ["PLATE", "MAIN_MEMBER", "SECONDARY_MEMBER"])
def test_one_row_is_the_main_part_whatever_it_is(kind):
    """264 single-part sheets go through this property and must not move."""
    asm = _asm([_part("M1073", 5313.6, kind)])
    assert asm.main_part.part_mark == "M1073"


# -- the identification is written onto the part --------------------------
#
# Identifying the main part was only half the fix. Everything downstream asks
# the *part* what it is, not the assembly who its main part is, and the one
# that matters is ``is_unplaced``: it exempts the main member from the origin
# rule, because the origin is what the main member *is*.
#
# K323 came out of the converter with its 11,650 mm column written as
# ``IFCMEMBER(..., 'SECONDARY_MEMBER / KK250/8 / POSITION UNRESOLVED - no
# geometry written')``. The datum part had been found, and then read as a
# fitting dumped on the datum. No solid for the column, and nothing for the
# fittings to weld to.

from src.pipeline import record_main_member                     # noqa: E402


def test_the_identified_member_is_written_up_as_the_main_member():
    asm = _asm([_part("P1", 500.0), _part("Pr2136", 11650.0, "SECONDARY_MEMBER")],
               overall=11690.0)
    note = record_main_member(asm)
    assert asm.main_part.part_mark == "Pr2136"
    assert asm.main_part.part_type == "MAIN_MEMBER"
    assert note["part"] == "Pr2136"
    assert note["length_mm"] == 11650.0


def test_the_column_stops_reading_as_a_fitting_left_on_the_origin():
    """The defect itself, in the terms the writer asks the question in."""
    from src.weld_rules import is_unplaced

    column = _part("Pr2136", 11650.0, "SECONDARY_MEMBER")
    column.instance_placements = [(0.0, 0.0, 0.0)]
    asm = _asm([_part("P1", 500.0), column], overall=11690.0)
    assert is_unplaced(column, 0) is True            # before
    record_main_member(asm)
    assert is_unplaced(column, 0) is False           # after


def test_a_stated_main_member_is_never_overruled():
    asm = _asm([_part("M1", 300.0, "MAIN_MEMBER"),
                _part("Pr9", 11650.0, "SECONDARY_MEMBER")])
    assert record_main_member(asm) is None
    assert asm.parts[1].part_type == "SECONDARY_MEMBER"


def test_an_assembly_of_plates_keeps_its_plate_a_plate():
    """SP8 is 295 mm of plates. Its main part is a plate and stays one.

    Retyping it would send it through the member openings and cope passes in
    the writer, which are not what a plate is built from.
    """
    asm = _asm([_part("F1", 295.0), _part("F2", 110.0)], overall=295.0)
    assert record_main_member(asm) is None
    assert asm.main_part.part_type == "PLATE"


def test_nothing_is_retyped_on_an_empty_assembly():
    assert record_main_member(_asm([])) is None


def test_the_retype_is_recorded_rather_than_done_silently():
    """A part changing its own type mid-run is exactly the thing a reader
    should have to show its working for."""
    asm = _asm([_part("Pr1909", 2400.0, "SECONDARY_MEMBER")], overall=2400.0)
    note = record_main_member(asm)
    assert "SECONDARY_MEMBER" in note["why"]
    assert note["envelope_mm"] == 2400.0
