"""The angle a member's ends are cut at, read off its drawn end lines.

A rolled member with a bevelled end is drawn with that end leaning, so the
angle is in the ink at full precision. These tests hold the three things
that were got wrong on the way to reading it.

**The ink, not the printed figure.** M1077 prints "2.4" on its face and its
end lines lean 3.32 degrees, which is what its NC export says it is - that
figure belongs to something else on the sheet. M1057 is the opposite: it
prints "2.4" and is drawn, and exported, dead square. Reading the words
would have got both wrong, in opposite directions.

**Black only.** The leader pointing at a bevelled end is drawn parallel to
it, so the sheet carries grey lines at exactly the bevel angle. Taking any
sloped line reads the annotation instead of the part.

**Which end, by where it stands.** A lone bevel defaulted to the start put
five members' cuts on the wrong end with the right angle, which is a part
sawn back to front.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import regress  # noqa: E402

from src.member_bevels import candidates, end_bevels  # noqa: E402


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


def test_a_beam_bevelled_at_both_ends():
    """M1074: 3.316 degrees at each end, and its NC export agrees."""
    cuts = end_bevels(_page("M1074 - Beam.pdf"))
    assert set(cuts) == {"START", "FINISH"}
    assert cuts["START"]["lean_deg"] == pytest.approx(3.316, abs=0.01)
    assert cuts["FINISH"]["lean_deg"] == pytest.approx(3.316, abs=0.01)


def test_the_drawn_angle_beats_the_printed_one():
    """M1077 prints 2.4 and is cut at 3.32. The NC export says 3.316."""
    cuts = end_bevels(_page("M1077 - Beam.pdf"))
    assert cuts["START"]["lean_deg"] == pytest.approx(3.316, abs=0.01)
    assert cuts["START"]["lean_deg"] != pytest.approx(2.4, abs=0.1)


def test_a_square_ended_member_is_square_however_it_is_annotated():
    """M1057 prints 2.4 at both ends and is drawn square at both.

    Its NC export records no end angle either, so the annotation is not a
    cut - and a reader that believed the words would have bevelled a part
    that nobody asked to be bevelled.
    """
    assert end_bevels(_page("M1057 - Beam.pdf")) == {}


def test_the_leader_drawn_parallel_to_the_bevel_is_not_the_bevel():
    """M1057 carries grey lines leaning 2.43 degrees and no black ones.

    This is the whole reason for taking black ink only: the annotation
    leader is drawn at the angle it is annotating.
    """
    import math

    page = _page("M1057 - Beam.pdf")
    assert not candidates(page)
    grey = 0
    for item in page.get_drawings():
        if item.get("color") == (0.0, 0.0, 0.0):
            continue
        for shape in item["items"]:
            if shape[0] != "l":
                continue
            a, b = shape[1], shape[2]
            if math.hypot(b.x - a.x, b.y - a.y) < 12:
                continue
            lean = 90.0 - (math.degrees(math.atan2(b.y - a.y,
                                                   b.x - a.x)) % 180.0)
            if abs(abs(lean) - 2.43) < 0.1:
                grey += 1
    assert grey >= 2, "expected the annotation leaders to lean at the bevel"


def test_a_lone_bevel_goes_to_the_end_it_stands_at():
    """M4021 is cut at its finish only, and was reported as a start cut."""
    cuts = end_bevels(_page("M4021 - Column shaft.pdf"))
    assert set(cuts) == {"FINISH"}
    assert cuts["FINISH"]["lean_deg"] == pytest.approx(3.316, abs=0.01)


def test_the_bevels_reach_the_part():
    """Through the dispatch, as features, with a plane and a station."""
    from src.read_drawing import read

    part = read(_pdfs() / "M1074 - Beam.pdf").project.sheets[0] \
        .assemblies[0].parts[0]
    cuts = {c.end: c for c in part.features.end_cuts}
    assert set(cuts) == {"START", "FINISH"}
    assert cuts["START"].x_at_centre == pytest.approx(0.0)
    assert cuts["FINISH"].x_at_centre == pytest.approx(4216.4)
    # Out of the member at each end, in the length-and-depth plane.
    assert cuts["START"].normal[0] < 0 and cuts["FINISH"].normal[0] > 0
    assert cuts["START"].normal[1] == 0.0


def test_a_plates_angled_edge_is_not_an_end_cut():
    """It belongs to the outline. F1072's NC export carries no end angle."""
    from src.read_drawing import read

    part = read(_pdfs() / "F1072 - Plate.pdf").project.sheets[0] \
        .assemblies[0].parts[0]
    assert part.part_type == "PLATE"
    assert not part.features.end_cuts


def test_the_corpus_is_never_told_the_wrong_angle():
    """Across every member sheet: it may miss one, it may not invent one.

    The measure that matters for something that cuts steel. A bevel the
    reader does not find is a gap a person can see; a bevel it reports
    wrongly is a part sawn to the wrong angle.
    """
    result = regress.score()
    if "error" in result:
        pytest.skip(result["error"])
    totals = result["totals"]
    assert totals["bevels_matched"] == totals["model_bevels"], \
        "the reader claimed a bevel the NC1 does not confirm"
    assert totals["bevels_matched"] >= 70
