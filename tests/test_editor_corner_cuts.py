"""A clipped corner survives the trip from the reader to the reviewer's screen.

The cuts were read, typed and written into the IFC, and none of that put one in
front of anybody: the editor is where a misread feature gets corrected, and it
had no idea they existed. The chain is four links - the reader writes the
evidence sidecar, the sidecar is loaded, the part is laid out flat, the page is
built - and a break in any one of them is silent, because an absent feature
looks exactly like a part that has none.

So each link is tested on its own, and then the whole chain on a real sheet.

The conventions being defended, because they are decisions rather than
discoveries:

  START is the datum end, drawn at the left; FINISH is the far end.
  HEEL is the edge the hole gauge is measured from, drawn at the top; TOE is
  the opposite edge. TOP and BOTTOM mean the same two edges for a part that
  has no heel.

Get either backwards and the cut is drawn at the wrong end of the part, which
is a different part - so they are pinned here rather than left to the drawing
code to assert by being written down once.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from editor.faces import corner_polygon, face_for_cut, to_svg
from editor.model_load import CornerCut, Part, load_sidecar


def _part(**kw) -> Part:
    base = dict(part_mark="560", assembly_mark="A", parent_mark=None,
                part_type="SECONDARY_MEMBER", designation="L90*6..3444",
                length_mm=3444.0, thickness_mm=6.0, width_mm=None, quantity=2,
                profile_width_mm=90.0, profile_depth_mm=90.0,
                profile_family="L")
    base.update(kw)
    return Part(**base)


def _cut(**kw) -> CornerCut:
    base = dict(cut_id="560-CUT-1", end="FINISH", corner="TOE",
                along_mm=20.0, across_mm=20.0, face="DRILLED_LEG")
    base.update(kw)
    return CornerCut(**base)


# -- where a cut sits on the face -----------------------------------------
#
# One test per corner. A single test over all four would pass while two of them
# were swapped, because the set of triangles would be the same set.

def test_a_start_heel_clip_is_at_the_top_left():
    pts = corner_polygon(_cut(end="START", corner="HEEL", along_mm=50.0,
                              across_mm=30.0), length_mm=1000.0, depth_mm=90.0)
    assert (0.0, 0.0) in pts          # the corner itself
    assert (50.0, 0.0) in pts         # 50 along the top edge
    assert (0.0, 30.0) in pts         # 30 down the near end


def test_a_start_toe_clip_is_at_the_bottom_left():
    pts = corner_polygon(_cut(end="START", corner="TOE", along_mm=50.0,
                              across_mm=30.0), length_mm=1000.0, depth_mm=90.0)
    assert (0.0, 90.0) in pts
    assert (50.0, 90.0) in pts
    assert (0.0, 60.0) in pts         # 30 up from the toe


def test_a_finish_heel_clip_is_at_the_top_right():
    pts = corner_polygon(_cut(end="FINISH", corner="HEEL", along_mm=50.0,
                              across_mm=30.0), length_mm=1000.0, depth_mm=90.0)
    assert (1000.0, 0.0) in pts
    assert (950.0, 0.0) in pts        # 50 back from the far end
    assert (1000.0, 30.0) in pts


def test_a_finish_toe_clip_is_at_the_bottom_right():
    pts = corner_polygon(_cut(end="FINISH", corner="TOE", along_mm=50.0,
                              across_mm=30.0), length_mm=1000.0, depth_mm=90.0)
    assert (1000.0, 90.0) in pts
    assert (950.0, 90.0) in pts
    assert (1000.0, 60.0) in pts


def test_top_and_bottom_mean_the_same_edges_as_heel_and_toe():
    """A plate has no heel, and the two namings must not disagree."""
    L, d = 1000.0, 90.0
    assert (corner_polygon(_cut(corner="TOP"), L, d)
            == corner_polygon(_cut(corner="HEEL"), L, d))
    assert (corner_polygon(_cut(corner="BOTTOM"), L, d)
            == corner_polygon(_cut(corner="TOE"), L, d))


def test_the_two_legs_of_one_clip_are_its_printed_figures():
    """20 x 20 has to come back as 20 and 20, whichever corner it is on.

    The drawing dimensions a clip along and across from its own end, so the
    figures are the same at every corner and only the direction changes. A
    polygon built by subtracting in the wrong direction still looks like a
    triangle, and its legs would no longer be what the sheet prints.
    """
    for end in ("START", "FINISH"):
        for corner in ("HEEL", "TOE"):
            (xc, yc), (xa, _), (_, ya) = corner_polygon(
                _cut(end=end, corner=corner, along_mm=20.0, across_mm=45.0),
                length_mm=3444.0, depth_mm=90.0)
            assert abs(abs(xa - xc) - 20.0) < 1e-9, (end, corner)
            assert abs(abs(ya - yc) - 45.0) < 1e-9, (end, corner)


# -- which view carries it ------------------------------------------------

def test_the_drilled_leg_is_the_view_that_carries_the_holes():
    assert face_for_cut(_part(), _cut(face="DRILLED_LEG")) == "v"


def test_the_second_leg_is_not_drawn_on_the_drilled_leg():
    """Mark 560 is clipped 20 x 20 on one leg and 50 x 50 on the other.

    Put both on one view and the part reads as having two clips on the same
    corner of the same leg, which is a different part.
    """
    part = _part()
    assert face_for_cut(part, _cut(face="SECOND_LEG")) != "v"
    assert face_for_cut(part, _cut(face="SECOND_LEG")) in part.faces


def test_a_cut_is_never_put_on_a_view_the_part_does_not_draw():
    """A plate draws one view. A cut assigned to a face it has not got is lost.

    Silently: the drawing loop skips any cut whose face does not match the view
    being drawn, so a bad mapping does not raise - it just produces a part with
    no clips on it.
    """
    plate = _part(part_type="PLATE", profile_family=None, width_mm=170.0)
    for face in ("DRILLED_LEG", "SECOND_LEG", None, "h"):
        assert face_for_cut(plate, _cut(face=face)) in plate.faces


# -- the drawing ----------------------------------------------------------

def test_the_cut_is_drawn_and_carries_its_own_id():
    """Selection is by ``data-id``, shared with the table row."""
    part = _part(corner_cuts=[_cut(cut_id="560-CUT-FINISH-TOE-1")])
    svg = to_svg(part)
    assert "class='cut'" in svg
    assert "data-id='560-CUT-FINISH-TOE-1'" in svg


def test_both_legs_of_an_angle_draw_their_own_clip():
    part = _part(corner_cuts=[
        _cut(cut_id="a", face="DRILLED_LEG", along_mm=20.0, across_mm=20.0),
        _cut(cut_id="b", face="SECOND_LEG", along_mm=50.0, across_mm=50.0)])
    svg = to_svg(part)
    assert svg.count("class='cut'") == 2


def test_a_part_with_no_cuts_draws_none():
    assert "class='cut'" not in to_svg(_part())


def test_the_clip_is_big_enough_to_see():
    """A 20 mm clip on a 3.4 m angle must not come out as a few pixels.

    The view is scaled from the depth rather than the length precisely so that
    small features stay legible; if that ever changes, a clip is the first
    thing to vanish and nobody would notice from the numbers.
    """
    import re

    part = _part(corner_cuts=[_cut(along_mm=20.0, across_mm=20.0)])
    svg = to_svg(part)
    # " d='" with the leading space: "data-kind='" also ends in "d='".
    d = svg.split("class='cut'")[1].split(" d='")[1].split("'")[0]
    pairs = re.findall(r"(-?\d+\.\d+),(-?\d+\.\d+)", d)
    xs = [float(a) for a, _ in pairs]
    ys = [float(b) for _, b in pairs]
    assert max(xs) - min(xs) >= 8.0, "the clip is too narrow to click"
    assert max(ys) - min(ys) >= 8.0, "the clip is too shallow to click"


# -- the sidecar, which is where this chain was broken --------------------

def test_the_evidence_sidecar_carries_the_cuts():
    """The link that was missing: the reader wrote them, the sidecar did not.

    Built from the schema objects rather than from a file, so this fails on the
    writer rather than on whatever happens to be in the output directory.
    """
    from src.fabrication_schema import (Assembly, CornerCut as SchemaCut,
                                        DrawingSheet, FabricationProject,
                                        Part as SchemaPart, Provenance,
                                        SourceEvidence)
    from src.feature_evidence import build

    part = SchemaPart(part_mark="560", assembly_mark="A")
    part.features.corner_cuts.append(SchemaCut(
        end="FINISH", corner="TOE", along_mm=20.0, across_mm=20.0,
        face="DRILLED_LEG",
        evidence=SourceEvidence(page=1, raw_value="diagonal at the finish end",
                                note="read from the leg view")))
    project = FabricationProject(sheets=[DrawingSheet(
        sheet_id="S",
        provenance=Provenance(source_file="s.pdf", source_path="s.pdf",
                              sha256="0" * 64, file_size=1, page_count=1),
        assemblies=[Assembly(assembly_mark="A", parts=[part])])])

    got = build(project)["sheets"][0]["assemblies"][0]["parts"][0]["corner_cuts"]
    assert len(got) == 1
    assert got[0]["end"] == "FINISH" and got[0]["corner"] == "TOE"
    assert got[0]["along_mm"] == 20.0 and got[0]["across_mm"] == 20.0
    assert got[0]["face"] == "DRILLED_LEG"
    # The ink and the words it was read from, or a reviewer can see the value
    # but never how it was arrived at.
    assert got[0]["evidence"]["raw_value"] == "diagonal at the finish end"


def test_the_loader_gives_every_cut_a_distinct_handle():
    """Two clips on one part must not share an id, or selection picks both."""
    from editor.model_load import _part as load_part

    d = {"part_mark": "560", "corner_cuts": [
        {"end": "FINISH", "corner": "TOE", "along_mm": 20.0, "across_mm": 20.0,
         "face": "DRILLED_LEG"},
        {"end": "FINISH", "corner": "TOE", "along_mm": 50.0, "across_mm": 50.0,
         "face": "SECOND_LEG"}]}
    cuts = load_part(d).corner_cuts
    assert len({c.cut_id for c in cuts}) == 2


# -- the whole chain, on a sheet that really has them ---------------------

def _built():
    from src.drawings import built_models
    hits = built_models()
    if not hits:
        pytest.skip("no built model to load - run tools/build_eltel.py once")
    return load_sidecar(hits[0])


def test_a_real_sheet_reaches_the_page_with_its_cuts():
    """End to end: reader, sidecar, loader, layout, page.

    The count is not pinned here - ``tests/test_expectations.py`` does that
    against the reader. What is pinned is that whatever the reader found
    arrives in the page a reviewer opens, which is the thing that was broken.
    """
    from editor.viewer import build as build_page

    sheet = _built()
    cuts = [(p, c) for p in sheet.parts for c in p.corner_cuts]
    if not cuts:
        pytest.skip("the built model predates corner cuts - rebuild it")

    page = build_page(sheet)
    for part, cut in cuts:
        assert cut.cut_id in page, f"{part.part_mark}: {cut.cut_id} not on the page"
    # Drawn, not merely listed in the data.
    assert page.count("class='cut'") >= len(cuts)
    assert "Clipped corners" in page


# -- correcting one -------------------------------------------------------
#
# Showing a cut that cannot be corrected is half a tool. These are the two
# ways the reader gets a clip wrong, and they are different mistakes: one is
# "that is not a clip at all", the other is "it is a clip, but not that size".

def _schema_part():
    from src.fabrication_schema import CornerCut as SchemaCut, Part as SchemaPart

    part = SchemaPart(part_mark="560", assembly_mark="A")
    part.features.corner_cuts.append(SchemaCut(
        end="FINISH", corner="TOE", along_mm=19.9, across_mm=19.9,
        face="DRILLED_LEG"))
    part.features.corner_cuts.append(SchemaCut(
        end="FINISH", corner="HEEL", along_mm=49.9, across_mm=49.9,
        face="SECOND_LEG"))
    return part


def _answer(part, answered: str):
    from src.review_answers import Applied, Decision, _settle_cut

    done = Applied()
    _settle_cut(part, Decision(part=part.part_mark, question="CUT",
                               answered=answered), done)
    return done


def test_the_editor_and_the_model_form_the_same_cut_id():
    """The one way a correction can be lost without anybody noticing.

    The editor matches a correction to a cut by id. If the id the sidecar
    carries and the id the correction is matched against are formed in two
    places, they drift, the answer resolves to nothing, and it is *ignored* -
    which prints no error on the page.
    """
    from src.fabrication_schema import corner_cut_id
    from src.feature_evidence import _corner_cut
    from editor.model_load import _corner_cut as load_cut

    for n, cut in enumerate(_schema_part().features.corner_cuts, 1):
        written = _corner_cut(cut, "560", n)
        assert written["cut_id"] == corner_cut_id("560", cut, n)
        assert load_cut(written, "560", n).cut_id == written["cut_id"]


def test_a_misread_clip_can_be_removed():
    """An arrowhead read as a clip. This happened, seven times over."""
    part = _schema_part()
    done = _answer(part, "remove:560-CUT-FINISH-TOE-1")
    assert len(part.features.corner_cuts) == 1
    assert part.features.corner_cuts[0].corner == "HEEL", "removed the wrong one"
    assert done.used and not done.ignored
    # What was removed, and what it had been read as, stays on the part.
    assert any(m.startswith("CORNER_CUT_REMOVED_BY_REVIEWER")
               for m in part.validation_messages)


def test_a_clip_can_be_corrected_to_its_printed_figures():
    part = _schema_part()
    _answer(part, "resize:560-CUT-FINISH-TOE-1@20,20")
    cut = part.features.corner_cuts[0]
    assert (cut.along_mm, cut.across_mm) == (20.0, 20.0)
    assert cut.source == "REVIEWER"
    # The reading it replaced is kept: the gap between 19.9 and 20 is how
    # anyone judges later whether the reader is getting better.
    assert any("was read at 19.9 x 19.9" in m for m in part.validation_messages)


def test_correcting_one_clip_leaves_the_other_alone():
    part = _schema_part()
    _answer(part, "resize:560-CUT-FINISH-HEEL-2@50,50")
    along = [(c.along_mm, c.across_mm) for c in part.features.corner_cuts]
    assert along == [(19.9, 19.9), (50.0, 50.0)]


def test_an_answer_naming_no_cut_is_reported_not_swallowed():
    part = _schema_part()
    done = _answer(part, "remove:560-CUT-START-TOE-9")
    assert not done.used and done.ignored
    assert len(part.features.corner_cuts) == 2


def test_a_clip_cannot_be_resized_to_nothing():
    """Zero is not a small clip, it is a square corner - a different answer."""
    part = _schema_part()
    done = _answer(part, "resize:560-CUT-FINISH-TOE-1@0,20")
    assert done.ignored and part.features.corner_cuts[0].along_mm == 19.9


def test_each_cut_gets_its_own_question_code():
    """Answers are keyed (part, question), so one code per part loses one.

    A reviewer correcting both legs of mark 560 under a shared "CUT" code
    would silently discard the first correction when making the second.
    """
    from src.review_answers import Decision, latest

    ds = [Decision(part="560", question="CUT:560-CUT-FINISH-TOE-1",
                   answered="resize:560-CUT-FINISH-TOE-1@20,20"),
          Decision(part="560", question="CUT:560-CUT-FINISH-HEEL-2",
                   answered="resize:560-CUT-FINISH-HEEL-2@50,50")]
    assert len(latest(ds)) == 2


def test_both_cut_codes_reach_the_handler():
    """``apply`` dispatches on the question, and the code is now per cut."""
    from src.fabrication_schema import Assembly
    from src.review_answers import Decision, apply

    part = _schema_part()
    done = apply(Assembly(assembly_mark="A", parts=[part]),
                 [Decision(part="560", question="CUT:560-CUT-FINISH-TOE-1",
                           answered="remove:560-CUT-FINISH-TOE-1")])
    assert done.used and not done.ignored
    assert len(part.features.corner_cuts) == 1


def test_a_corrected_clip_is_not_put_back_in_front_of_the_reviewer():
    """A message recording a settled thing is not an open question."""
    from editor.model_load import Part

    p = Part(part_mark="560", assembly_mark="A", parent_mark=None,
             part_type="SECONDARY_MEMBER", designation="L", length_mm=1.0,
             thickness_mm=1.0, width_mm=1.0, quantity=1,
             messages=["CORNER_CUT_RESIZED_BY_REVIEWER: x to 20 x 20",
                       "CORNER_CUT_REMOVED_BY_REVIEWER: y",
                       "ANGLE_END_NOT_READ: START"])
    assert p.open_questions == ["ANGLE_END_NOT_READ: START"]
