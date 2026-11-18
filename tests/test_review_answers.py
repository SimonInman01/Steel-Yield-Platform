"""Answers fed back into the reading.

A decision that does not change the next build is a note, not an answer. The
loop is: read the sheet the same way every time, then apply what a person said
about it as a separate visible layer - so the model stays derived from the
drawing plus a record, and never becomes a thing that was hand-edited into
shape.

The confusion that produced these tests is worth keeping. Asked whether 576,
577 and 578 were "standalone", the fabricator said yes to all three - having
already said 576 holds 1556 and 1558. Both were true: "standalone" meant *not
nested under another assembly*, while the question's wording meant *nothing
built onto it*. Two different axes, one word.
"""

from __future__ import annotations

import pytest

from src.review_answers import Decision, apply, latest, load
from src.fabrication_schema import (Assembly, ManufacturingFeatures, Part,
                                    ProfileDef, SourceEvidence)

EV = SourceEvidence(page=1, extraction_method="NATIVE_VECTOR",
                    confidence=1.0, raw_value="t")


def _part(mark, msgs=()) -> Part:
    return Part(part_mark=mark, assembly_mark="00007662", part_type="PLATE",
                ifc_class="IfcPlate",
                profile=ProfileDef(designation="BL10*330-429", raw_text="",
                                   family="PLT",
                                   ifc_profile_class="IfcRectangleProfileDef",
                                   dstv_code="B", resolved=True,
                                   thickness_mm=10.0, width_mm=330.0,
                                   depth_mm=330.0, evidence=EV),
                features=ManufacturingFeatures(), evidence=EV,
                validation_messages=list(msgs))


ASK = "MARK_MAY_BE_AN_ASSEMBLY: 577 has 3 digits..."
BLANK = "PLATE_OUTLINE_IS_THE_GROSS_BLANK: no plate detail matched..."


@pytest.fixture
def sheet():
    a = Assembly(assembly_mark="00007662", quantity=1)
    a.parts = [_part("577", [ASK]), _part("1557"), _part("578", [ASK]),
               _part("1558", [BLANK])]
    return a


def _d(part, q, answered, value=None):
    return Decision(part=part, question=q, answered=answered, value=value)


# -- an answer changes the next build -------------------------------------

def test_naming_what_an_assembly_holds_nests_it(sheet):
    apply(sheet, [_d("577", "MARK_MAY_BE_AN_ASSEMBLY", "assembly_holding:1557")])
    assert next(p for p in sheet.parts if p.part_mark == "1557").parent_mark == "577"


def test_an_answered_question_is_not_asked_again(sheet):
    """578 was answered and then asked again, because the confirmation was
    read back as a fresh complaint."""
    apply(sheet, [_d("578", "MARK_MAY_BE_AN_ASSEMBLY", "standalone_plate")])
    p = next(x for x in sheet.parts if x.part_mark == "578")
    assert not any(m.startswith("MARK_MAY_BE_AN_ASSEMBLY")
                   for m in p.validation_messages)


def test_the_answer_is_recorded_on_the_part_as_a_reviewer_s(sheet):
    """So it can never later be mistaken for something that was read."""
    apply(sheet, [_d("578", "MARK_MAY_BE_AN_ASSEMBLY", "standalone_plate")])
    p = next(x for x in sheet.parts if x.part_mark == "578")
    assert any("CONFIRMED_BY_REVIEWER" in m for m in p.validation_messages)


def test_a_plate_confirmed_square_cut_stops_being_a_question(sheet):
    apply(sheet, [_d("1558", "PLATE_OUTLINE_IS_THE_GROSS_BLANK", "no_detail")])
    p = next(x for x in sheet.parts if x.part_mark == "1558")
    assert not any(m.startswith("PLATE_OUTLINE_IS_THE_GROSS_BLANK")
                   for m in p.validation_messages)


def test_a_shape_on_another_drawing_blocks_the_part_from_nc(sheet):
    """Not a matter of opinion: a part whose shape is elsewhere cannot be cut
    from what is here."""
    apply(sheet, [_d("1558", "PLATE_OUTLINE_IS_THE_GROSS_BLANK",
                     "drawn_elsewhere")])
    p = next(x for x in sheet.parts if x.part_mark == "1558")
    assert "OUTLINE_IS_ON_ANOTHER_DRAWING" in p.nc_block_reasons


def test_several_children_can_be_named_at_once(sheet):
    sheet.parts.append(_part("1556"))
    apply(sheet, [_d("577", "MARK_MAY_BE_AN_ASSEMBLY", "assembly_other",
                     "1557 1556")])
    marks = {p.part_mark: p.parent_mark for p in sheet.parts}
    assert marks["1557"] == "577" and marks["1556"] == "577"


# -- what it refuses to do ------------------------------------------------

def test_an_answer_naming_a_part_that_is_not_here_is_reported(sheet):
    """The sheet may have been re-read since. Silently doing nothing would
    leave a reviewer believing they had settled it."""
    done = apply(sheet, [_d("577", "MARK_MAY_BE_AN_ASSEMBLY",
                            "assembly_holding:9999")])
    assert any("9999" in line for line in done.ignored)
    assert not done.used


def test_an_answer_for_a_mark_that_has_gone_is_reported(sheet):
    done = apply(sheet, [_d("999", "MARK_MAY_BE_AN_ASSEMBLY", "standalone_plate")])
    assert any("999" in line for line in done.ignored)


def test_an_answer_nothing_knows_how_to_apply_is_reported_not_dropped(sheet):
    done = apply(sheet, [_d("577", "SOMETHING_ELSE", "whatever")])
    assert done.ignored and not done.used


def test_no_decisions_changes_nothing(sheet):
    done = apply(sheet, [])
    assert not done.used and not done.ignored
    assert all(p.parent_mark is None for p in sheet.parts)


# -- a changed mind -------------------------------------------------------

def test_the_last_answer_given_is_the_one_that_stands():
    rows = [_d("578", "MARK_MAY_BE_AN_ASSEMBLY", "assembly_holding:1558"),
            _d("578", "MARK_MAY_BE_AN_ASSEMBLY", "standalone_plate")]
    assert latest(rows)[("578", "MARK_MAY_BE_AN_ASSEMBLY")].answered == \
        "standalone_plate"


def test_both_answers_stay_in_the_record(tmp_path):
    """A changed mind should be visible, not overwritten."""
    import yaml
    from src.review_answers import load
    (tmp_path / "S.yaml").write_text(yaml.safe_dump([
        {"part": "578", "question": "MARK_MAY_BE_AN_ASSEMBLY",
         "answered": "assembly_holding:1558"},
        {"part": "578", "question": "MARK_MAY_BE_AN_ASSEMBLY",
         "answered": "standalone_plate"}]), encoding="utf-8")
    assert len(load("S", tmp_path)) == 2


def test_a_sheet_nobody_has_reviewed_loads_empty(tmp_path):
    assert load("nothing", tmp_path) == []


# -- corrections: moving, adding, removing a hole -------------------------
#
# Asked "if I wanted to move or add a missing detail in an assembly how is
# this done", the answer was that it could not be. These are corrections and
# not identifications - they settle one hole on one part and teach nothing -
# which is why they are handled apart from the questions.
#
# Every change keeps what it replaced. A hole read at one station and moved to
# another carries both: the reading is still evidence even when it was wrong,
# and the difference is how anyone judges whether the reader is improving.

from src.fabrication_schema import Hole  # noqa: E402


def _with_hole(mark="552", **kw):
    p = _part(mark)
    p.features.holes.append(Hole(
        feature_id="H001", diameter_mm=22.0, x_mm=100.0, y_mm=70.0, face="v",
        coordinate_status="CHAIN_STATION_AND_HEEL_GAUGE",
        evidence=SourceEvidence(page=1, extraction_method="NATIVE_VECTOR",
                                confidence=1.0,
                                raw_value="station 100 from the chain")))
    return p


@pytest.fixture
def one_hole():
    a = Assembly(assembly_mark="00007662", quantity=1)
    a.parts = [_with_hole()]
    return a


def test_a_hole_can_be_moved(one_hole):
    apply(one_hole, [_d("552", "HOLE", "move:H001@250,140")])
    h = one_hole.parts[0].features.holes[0]
    assert (h.x_mm, h.y_mm) == (250.0, 140.0)


def test_a_moved_hole_says_it_was_moved(one_hole):
    """Left saying it came from a chain, a corrected hole is indistinguishable
    from one the reader got right."""
    apply(one_hole, [_d("552", "HOLE", "move:H001@250,140")])
    assert one_hole.parts[0].features.holes[0].coordinate_status == \
        "MOVED_BY_REVIEWER"


def test_a_move_keeps_what_it_replaced(one_hole):
    apply(one_hole, [_d("552", "HOLE", "move:H001@250,140")])
    msg = next(m for m in one_hole.parts[0].validation_messages
               if m.startswith("HOLE_MOVED_BY_REVIEWER"))
    assert "was read at 100, 70" in msg
    assert "station 100 from the chain" in msg


def test_a_hole_can_be_added(one_hole):
    apply(one_hole, [_d("552", "HOLE", "add:o,400,35,18")])
    added = [h for h in one_hole.parts[0].features.holes
             if h.coordinate_status == "ADDED_BY_REVIEWER"]
    assert len(added) == 1
    assert (added[0].face, added[0].x_mm, added[0].diameter_mm) == ("o", 400.0, 18.0)


def test_an_added_hole_says_it_is_not_from_the_drawing(one_hole):
    """It has no drawing evidence, and a model that cannot tell the difference
    between what was read and what was typed is not auditable."""
    apply(one_hole, [_d("552", "HOLE", "add:v,400,35,18")])
    added = next(h for h in one_hole.parts[0].features.holes
                 if h.coordinate_status == "ADDED_BY_REVIEWER")
    assert "not read from the drawing" in added.evidence.raw_value
    assert added.evidence.extraction_method == "DERIVED"


def test_a_hole_can_be_removed(one_hole):
    apply(one_hole, [_d("552", "HOLE", "remove:H001")])
    assert one_hole.parts[0].features.holes == []


def test_removing_says_who_said_it_was_not_there(one_hole):
    apply(one_hole, [_d("552", "HOLE", "remove:H001")])
    assert any(m.startswith("HOLE_REMOVED_BY_REVIEWER")
               for m in one_hole.parts[0].validation_messages)


def test_moving_a_hole_that_is_not_there_is_reported(one_hole):
    done = apply(one_hole, [_d("552", "HOLE", "move:H999@250,140")])
    assert any("H999" in line for line in done.ignored)
    assert not done.used


def test_a_position_that_is_not_a_position_is_refused(one_hole):
    done = apply(one_hole, [_d("552", "HOLE", "move:H001@somewhere")])
    assert done.ignored and not done.used
    assert one_hole.parts[0].features.holes[0].x_mm == 100.0


def test_an_add_that_is_not_four_fields_is_refused(one_hole):
    done = apply(one_hole, [_d("552", "HOLE", "add:v,400")])
    assert done.ignored and len(one_hole.parts[0].features.holes) == 1
