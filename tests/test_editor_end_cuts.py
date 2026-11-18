"""A raked end reaches the reviewer, and says what about it was not read.

The same four links as the corner cuts - sidecar, loader, layout, page - and
one thing the corner cuts do not have: a fact the reader never established.

``end_cut_from_drawing`` measures the rake twice over, from the end ordinates
and from the printed callout, and refuses the cut unless the two agree. It
never reads the *direction*. The plane's normal is built as ``nz = -run`` with
run the difference of two numerically sorted ordinates, so the sign is fixed by
construction and the side the end leans towards is a convention the model
inherited - one the IFC's clipping plane obeys regardless.

Those tests matter most here. Drawing a convention and letting it read as a
measurement is worse than not drawing it, which is where this started.
"""

from __future__ import annotations

import math

import pytest

from editor.faces import RAKED_FACES, end_cut_polygon, to_svg
from editor.model_load import EndCut, Part


def _part(**kw) -> Part:
    base = dict(part_mark="C1", assembly_mark="C1", parent_mark=None,
                part_type="MAIN_MEMBER", designation="HEA240",
                length_mm=5785.0, thickness_mm=None, width_mm=None, quantity=1,
                profile_width_mm=240.0, profile_depth_mm=230.0,
                profile_family="I")
    base.update(kw)
    return Part(**base)


def _cut(**kw) -> EndCut:
    # C1 as the reader reads it: 9.382 deg, plane crossing the axis at 5766.
    base = dict(cut_id="C1-END-FINISH-1", end="FINISH", angle_deg=9.382,
                x_at_centre=5766.0, normal=(0.986625, 0.0, -0.163008))
    base.update(kw)
    return EndCut(**base)


# -- the geometry ---------------------------------------------------------

def test_the_drawn_end_reproduces_the_ordinates_it_was_read_from():
    """C1 prints 5747 and 5785 over a 230 deep section. Both must come back.

    This is the whole check: the figures on the sheet are the figures on the
    screen. An angle drawn from a rounded tangent would be close and wrong.
    """
    pts = end_cut_polygon(_cut(), length_mm=5785.0, depth_mm=230.0)
    xs = sorted({round(x, 1) for x, _ in pts})
    assert xs == [5747.0, 5785.0]


def test_the_wedge_is_as_deep_as_the_rake_runs():
    run = math.tan(math.radians(9.382)) * 230.0
    pts = end_cut_polygon(_cut(), 5785.0, 230.0)
    assert abs((max(x for x, _ in pts) - min(x for x, _ in pts)) - run) < 0.05


def test_a_start_rake_is_at_the_near_end():
    pts = end_cut_polygon(_cut(end="START", x_at_centre=19.0), 5785.0, 230.0)
    # Not exactly zero: the rake is derived from the angle as printed, so a
    # plane put at half the run lands a thousandth of a millimetre past the
    # datum. Worth a tolerance rather than a clamp - hiding it would hide a
    # real disagreement between the angle and the ordinates if one appeared.
    assert abs(min(x for x, _ in pts)) < 0.01
    assert max(x for x, _ in pts) <= 40.0


def test_flipping_the_normal_leans_the_end_the_other_way():
    """The flip a reviewer makes has to change the drawing, or it means nothing."""
    a = end_cut_polygon(_cut(normal=(0.986625, 0.0, -0.163008)), 5785.0, 230.0)
    b = end_cut_polygon(_cut(normal=(0.986625, 0.0, 0.163008)), 5785.0, 230.0)
    assert a[0] != b[0] and a[1] != b[1]
    # Same steel either way - only which flange keeps it changes.
    assert sorted({round(x, 1) for x, _ in a}) == sorted({round(x, 1) for x, _ in b})


# -- what it says about itself -------------------------------------------

def test_a_drawing_derived_rake_admits_the_direction_was_not_read():
    """The reader cannot know this, so the editor must not imply it does."""
    cut = _cut()
    assert cut.direction_read is False
    assert "direction not read" in cut.label


def test_a_detailer_stated_rake_does_not_claim_to_be_unread():
    """The --end-cut flag states the side outright, so that one is known."""
    from src.fabrication_schema import EndCut as SchemaCut
    from src.feature_evidence import _end_cut

    stated = _end_cut(SchemaCut(end="FINISH", normal=(1.0, 0.0, 0.2),
                                x_at_centre=100.0, angle_deg=11.0,
                                source="STATED_BY_THE_DETAILER"))
    assert stated["direction_read"] is True
    drawn = _end_cut(SchemaCut(end="FINISH", normal=(1.0, 0.0, -0.2),
                               x_at_centre=100.0, angle_deg=11.0,
                               source="DRAWING"))
    assert drawn["direction_read"] is False


def test_the_sign_really_is_fixed_by_construction():
    """The premise of all of the above, held against the reader itself.

    If the reader ever learns to read the direction, this fails and the
    editor's "not read" wording has to go with it - which is the point of
    pinning it here rather than only asserting the wording.
    """
    from src.ordinate_placement import end_cut_from_drawing

    class T:
        def __init__(self, text):
            self.text = text

    cut = end_cut_from_drawing(
        [T("5747"), T("5785"), T("80.5°")], length_mm=5785.0, depth_mm=230.0)
    assert cut is not None
    assert cut["normal"][2] < 0, "the z sign is no longer fixed - revisit the editor"
    assert cut["normal"][1] == 0.0, "a rake across the flange would need another view"


# -- the drawing ----------------------------------------------------------

def test_the_rake_is_drawn_on_the_web_and_not_the_flanges():
    """The normal has no component across the width, so the flanges saw square."""
    svg = to_svg(_part(end_cuts=[_cut()]))
    assert svg.count("class='endcut'") == len(
        [f for f in _part().faces if f in RAKED_FACES])


def test_the_end_cut_carries_its_own_id_for_selection():
    svg = to_svg(_part(end_cuts=[_cut(cut_id="C1-END-FINISH-1")]))
    assert "data-id='C1-END-FINISH-1'" in svg
    assert "class='endplane'" in svg and "class='endwedge'" in svg


def test_a_square_ended_part_draws_no_rake():
    assert "class='endcut'" not in to_svg(_part())


# -- correcting one -------------------------------------------------------

def _schema_part():
    from src.fabrication_schema import EndCut as SchemaCut, Part as SchemaPart

    part = SchemaPart(part_mark="C1", assembly_mark="C1")
    part.features.end_cuts.append(SchemaCut(
        end="FINISH", normal=(0.986625, 0.0, -0.163008), x_at_centre=5766.0,
        angle_deg=9.382, source="DRAWING"))
    return part


def _answer(part, answered: str):
    from src.review_answers import Applied, Decision, _settle_end_cut

    done = Applied()
    _settle_end_cut(part, Decision(part=part.part_mark, question="END",
                                   answered=answered), done)
    return done


def test_a_reviewer_can_settle_which_flange_is_long():
    part = _schema_part()
    done = _answer(part, "flip:C1-END-FINISH-1")
    cut = part.features.end_cuts[0]
    assert cut.normal[2] > 0 and cut.source == "REVIEWER"
    assert done.used and not done.ignored
    assert any(m.startswith("END_CUT_DIRECTION_SET_BY_REVIEWER")
               for m in part.validation_messages)
    # Flipping settles the direction; it must not disturb the measured angle.
    assert cut.angle_deg == 9.382


def test_re_angling_moves_the_plane_with_the_angle():
    """A model that says one angle and cuts another is worse than either."""
    part = _schema_part()
    _answer(part, "rake:C1-END-FINISH-1@9.5")
    cut = part.features.end_cuts[0]
    assert cut.angle_deg == 9.5
    assert abs(abs(cut.normal[2]) - math.sin(math.radians(9.5))) < 1e-6
    assert abs(abs(cut.normal[0]) - math.cos(math.radians(9.5))) < 1e-6


def test_re_angling_keeps_the_side_it_was_leaning():
    part = _schema_part()
    _answer(part, "rake:C1-END-FINISH-1@9.5")
    assert part.features.end_cuts[0].normal[2] < 0


@pytest.mark.parametrize("bad", ["rake:C1-END-FINISH-1@90",
                                 "rake:C1-END-FINISH-1@-3",
                                 "rake:C1-END-FINISH-1@x",
                                 "flip:C1-END-START-7",
                                 "mitre:C1-END-FINISH-1"])
def test_an_answer_that_makes_no_sense_is_reported_not_swallowed(bad):
    part = _schema_part()
    done = _answer(part, bad)
    assert done.ignored and not done.used
    assert part.features.end_cuts[0].angle_deg == 9.382


def test_the_end_cut_code_reaches_the_handler():
    from src.fabrication_schema import Assembly
    from src.review_answers import Decision, apply

    part = _schema_part()
    done = apply(Assembly(assembly_mark="C1", parts=[part]),
                 [Decision(part="C1", question="END:C1-END-FINISH-1",
                           answered="flip:C1-END-FINISH-1")])
    assert done.used and not done.ignored


# -- the whole chain, on the sheet that has one --------------------------

def test_c1_reaches_the_page_with_its_raked_end():
    """C1 is the only drawing in the set with a rake, so it is the check.

    Skipped rather than failed where the model has not been built: the point
    is that a built model shows it, not that this machine has one.
    """
    from pathlib import Path

    from editor.model_load import load
    from editor.viewer import build as build_page

    hits = sorted(Path("examples/C1").glob("*Draft.ifc"))
    if not hits:
        pytest.skip("C1 has not been converted here")
    sheet = load(hits[0])
    ends = [(p, e) for p in sheet.parts for e in p.end_cuts]
    assert ends, "C1's raked end did not survive into the sidecar"
    page = build_page(sheet)
    for part, cut in ends:
        assert cut.cut_id in page, f"{part.part_mark}: {cut.cut_id} not on the page"
    assert "Raked ends" in page
    assert "class='endcut'" in page
