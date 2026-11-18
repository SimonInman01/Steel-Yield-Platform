"""Turning what the reader refused into a question a person can answer.

The first version of the review page listed the reader's own validation
messages and called that a worklist. It was not one, and the fabricator said so
plainly: "I do not understand the interface and what I can do to resolve the
discrepancy."

The message was written for the reader's audit, in the reader's terms:

    PLATE_OUTLINE_IS_THE_GROSS_BLANK: no plate detail matched this designation

That states a fact and asks nothing. These tests hold the difference between a
complaint and a question - what happened, what it costs, and options that are
concrete enough to choose between.
"""

from __future__ import annotations

import pytest

from editor.model_load import Part
from editor.resolve import as_dict, questions_for


def _plate(**kw) -> Part:
    base = dict(part_mark="576", assembly_mark="00007662", parent_mark=None,
                part_type="PLATE", designation="BL10*330-429", length_mm=429.0,
                thickness_mm=10.0, width_mm=330.0, quantity=2,
                profile_family="PLT", profile_width_mm=330.0,
                messages=["PLATE_OUTLINE_IS_THE_GROSS_BLANK: no plate detail "
                          "matched this designation; corner mitres and holes "
                          "are not read"])
    base.update(kw)
    return Part(**base)


DETAILS = [
    {"width_mm": 428.6, "height_mm": 100.0, "holes": 2, "ink": [10, 10, 60, 30]},
    {"width_mm": 371.9, "height_mm": 100.0, "holes": 2, "ink": [10, 40, 60, 60]},
    {"width_mm": 42.5, "height_mm": 42.4, "holes": 2, "ink": [10, 70, 30, 90]},
]


# -- a question, not a complaint ------------------------------------------

def test_a_question_says_what_happened_in_plain_words():
    q = questions_for(_plate(), DETAILS)[0]
    assert q.heading.endswith("?")
    assert "BL10*330-429" in q.happened
    assert "PLATE_OUTLINE" not in q.happened


def test_a_question_says_what_is_wrong_with_the_part_as_it_stands():
    """Without this a reviewer cannot tell whether it matters."""
    q = questions_for(_plate(), DETAILS)[0]
    assert "mitre" in q.costs or "chamfer" in q.costs


def test_the_reader_s_own_words_are_kept_but_not_the_headline():
    q = questions_for(_plate(), DETAILS)[0]
    assert q.raw.startswith("PLATE_OUTLINE_IS_THE_GROSS_BLANK")


# -- the options ----------------------------------------------------------

def test_there_is_always_something_to_choose():
    """A question with no options is a complaint with a question mark."""
    for q in questions_for(_plate(), DETAILS):
        assert q.options


def test_a_candidate_detail_is_offered_with_its_measured_size():
    """"Pick the right one" is not answerable. The reviewer compares the size
    the designation states against the size each candidate measures."""
    q = questions_for(_plate(), DETAILS)[0]
    labels = [o.label for o in q.options]
    assert any("429" in s and "100" in s for s in labels)


def test_a_candidate_points_at_ink_so_it_can_be_shown():
    q = questions_for(_plate(), DETAILS)[0]
    offered = [o for o in q.options if o.key.startswith("detail:")]
    assert offered and all(o.ink for o in offered)


def test_nothing_is_preselected():
    """On 576 the closest candidate by size belongs to 1556. A tool that
    guessed would have said so confidently and been wrong."""
    q = questions_for(_plate(), DETAILS)[0]
    assert not any(getattr(o, "chosen", False) for o in q.options)


def test_no_detail_drawn_is_always_an_answer():
    """Often the true one. Without it the reviewer is forced to pick a wrong
    detail or leave the question open forever."""
    q = questions_for(_plate(), DETAILS)[0]
    assert any(o.key == "no_detail" for o in q.options)


def test_an_option_that_teaches_a_rule_is_marked_as_one():
    """The distinction this whole tool turns on: fixing a part against
    teaching the issuer."""
    q = questions_for(_plate(), DETAILS)[0]
    assert any(o.teaches for o in q.options)


def test_a_wildly_wrong_size_is_not_offered():
    """A shortlist of everything is not a shortlist. The 42 x 42 detail is
    nowhere near a 429 x 330 plate and offering it wastes the only thing this
    page is asking the reviewer for - their judgement."""
    q = questions_for(_plate(), DETAILS)[0]
    offered = [o.key for o in q.options if o.key.startswith("detail:")]
    assert "detail:10,70" not in offered          # the 42.5 x 42.4 one
    assert "detail:10,10" in offered              # the 428.6 x 100 one


# -- other kinds ----------------------------------------------------------

def test_an_unknown_message_still_becomes_an_answerable_question():
    """A message nobody has written a handler for must not vanish, and must
    not leave a dead card with no way forward."""
    p = _plate(messages=["SOMETHING_NEW: a thing that has not been seen"])
    q = questions_for(p, DETAILS)[0]
    assert q.options and q.raw.startswith("SOMETHING_NEW")


def test_a_part_with_nothing_wrong_asks_nothing():
    assert questions_for(_plate(messages=[]), DETAILS) == []


def test_a_settled_message_is_not_raised_as_a_question():
    """Reporting the normal case buries the real ones: naming every plate's
    missing balloon left four genuine questions among sixteen."""
    p = _plate(messages=["ASSEMBLY_MARK_FROM_ITS_BALLOON: 552"])
    assert questions_for(p, DETAILS) == []


def test_a_question_survives_being_made_into_json():
    d = as_dict(questions_for(_plate(), DETAILS)[0])
    assert d["heading"] and d["options"][0]["label"]
    assert isinstance(d["options"][0]["teaches"], bool)


# -- identity before geometry ---------------------------------------------
#
# The fabricator, on being shown a question about 577's outline:
#
#   "The problem solver needs to ask if the part relates to an assembly
#    which in this case it does on 577"
#
# The tool was asking about a plate's shape before establishing that the thing
# is a plate. An assembly's main plate is drawn in the assembly view, not as an
# isolated detail, so "no detail matched this designation" is the expected
# state for an assembly and a defect for a standalone plate. The same evidence
# means opposite things depending on an answer nobody had asked for.

ASSEMBLY_MSG = ("MARK_MAY_BE_AN_ASSEMBLY: 577 has 3 digits, which this "
                "issuer's stated convention calls an assembly, but it is "
                "modelled as a single part")


def _mark577(**kw) -> Part:
    return _plate(part_mark="577", designation="BL10*287-372", length_mm=372.0,
                  width_mm=287.0, profile_width_mm=287.0, **kw)


def _mark1557() -> Part:
    return _plate(part_mark="1557", designation="BL8*100-372", length_mm=372.0,
                  width_mm=100.0, profile_width_mm=100.0, messages=[])


def test_the_identity_question_is_asked_at_all():
    q = questions_for(_mark577(messages=[ASSEMBLY_MSG]), DETAILS,
                      [_mark1557()])[0]
    assert q.code == "MARK_MAY_BE_AN_ASSEMBLY"
    # The heading asks what sits *under* the mark. It used to read "is 577 an
    # assembly, or a plate on its own?", and "on its own" was taken to mean
    # "not nested under anything" - which is a different question, and true of
    # every mark on this sheet. One word, two axes.
    assert "hold other parts" in q.heading


def test_it_is_asked_before_anything_about_the_shape():
    """Both questions are open on 577. Asked together, a reviewer answers the
    outline one first and then finds the answer no longer applies."""
    p = _mark577(messages=[
        "PLATE_OUTLINE_IS_THE_GROSS_BLANK: no plate detail matched this "
        "designation; corner mitres and holes are not read",
        ASSEMBLY_MSG])
    asked = questions_for(p, DETAILS, [_mark1557()])
    assert [q.code for q in asked] == ["MARK_MAY_BE_AN_ASSEMBLY"]


def test_the_question_says_why_the_mark_looks_like_an_assembly():
    q = questions_for(_mark577(messages=[ASSEMBLY_MSG]), DETAILS,
                      [_mark1557()])[0]
    assert "3 digits" in q.happened or "digits" in q.happened


def test_a_part_of_the_same_length_is_offered_as_what_it_holds():
    """A sub-plate runs the length of the assembly it sits on. Checked, not
    assumed: 576 is 429 long and so is 1556; 577 is 372 and so is 1557."""
    q = questions_for(_mark577(messages=[ASSEMBLY_MSG]), DETAILS,
                      [_mark1557()])[0]
    assert any(o.key == "assembly_holding:1557" for o in q.options)


def test_a_part_of_a_different_length_is_not_offered():
    other = _plate(part_mark="1551", designation="BL20*180-209",
                   length_mm=209.0, messages=[])
    q = questions_for(_mark577(messages=[ASSEMBLY_MSG]), DETAILS,
                      [other])[0]
    assert not any(o.key.startswith("assembly_holding:") for o in q.options)


def test_standalone_is_always_an_answer():
    """578 and 579 have no length-matched sibling. Without this the question
    has no true answer available for them."""
    q = questions_for(_mark577(messages=[ASSEMBLY_MSG]), DETAILS, [])[0]
    assert any(o.key == "standalone_plate" for o in q.options)
    assert any(o.key == "assembly_other" for o in q.options)


def test_every_answer_to_it_teaches_a_rule():
    """What a mark means is a fact about the issuer, not about one part."""
    q = questions_for(_mark577(messages=[ASSEMBLY_MSG]), DETAILS,
                      [_mark1557()])[0]
    assert all(o.teaches for o in q.options)


def test_a_mark_already_settled_is_not_asked_again():
    """576's composition was confirmed by the fabricator. Asking again invites
    a different answer to a question that is closed."""
    settled = _plate(part_mark="576", messages=[])
    assert questions_for(settled, DETAILS, [_mark1557()]) == []
