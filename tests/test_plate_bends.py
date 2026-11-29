"""A folded plate, found by its face not staying in one plane.

The test is deliberately not "is a bend line drawn". A bend line is this
issuer's convention - a long-short-short-short chain line - and another
issuer will draw something else, or nothing. The geometry is not a
convention: seen on edge, a flat plate is one straight strip and a folded
one kinks.

Poz 150 of SC34 Wieżyczka is the worked example and every figure here was
measured off the drawing, not taken from the schedule - which is what lets
the schedule check it: the legs add to 400.06 against a scheduled 401, and
the strip measures 7.97 mm against a scheduled BL8.

Four things were wrong on the way, and each reads perfectly while being
wrong:

**A column of lines is not a strip.** Taking every long stroke beside the
part gave a 220 mm leg that was a dimension extension line and a 90 degree
bend that was the cap across the end of the view.

**Legs of one fold meet.** Summing every parallel pair in the column added
the formed plate to the flat outline drawn beside it: 804 mm of developed
length on a 401 mm plate.

**Line style is not the shape.** 150's leaning leg has one solid face and
one dashed, so separating solid from dashed cut the strip in half and lost
the leg that proves it is bent.

**One view cannot prove flat.** A fold about the axis you are looking along
does not show, so a straight strip means "no fold about this axis", never
"this plate is flat".
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import plate_bends as pb  # noqa: E402


def _sheet():
    pdf = next(Path(r"C:\Users\s.inman\PDF to IFC").glob("*00007655*.pdf"), None)
    if pdf is None:
        pytest.skip("the SC34 drawings are not on this machine")
    import pymupdf

    return pymupdf.open(pdf)[0]


def _label(poz: str):
    from src.eltel_sheet import _strings, part_labels

    page = _sheet()
    for rec in part_labels(_strings(page)):
        if rec.get("poz") == poz:
            return page, rec
    pytest.skip(f"Poz {poz} is not on this copy of the sheet")


def test_a_folded_plate_is_read_from_its_edge_view():
    from src.eltel_sheet import PLATE_SCALE_MM_PER_PT as SC

    page, rec = _label("150")
    got = pb.beside(page, rec, SC, thickness_mm=8.0, dimensions_mm=(401.0, 190.0))
    assert got["bent"] is True, got["why"]
    assert len(got["bends"]) == 1
    bend = got["bends"][0]
    assert abs(bend["angle_deg"] - 4.65) < 0.1, "the sheet prints 4.6 degrees"
    assert abs(bend["after_mm"] - 200.63) < 1.0


def test_the_schedule_is_free_to_disagree_and_does_not():
    """Nothing here was taken from the schedule, so this is a real check."""
    from src.eltel_sheet import PLATE_SCALE_MM_PER_PT as SC

    page, rec = _label("150")
    got = pb.beside(page, rec, SC, thickness_mm=8.0, dimensions_mm=(401.0, 190.0))
    assert abs(got["thickness_mm"] - 8.0) < 1.0, "BL8, measured"
    assert abs(got["developed_mm"] - 401.0) < 2.0, "the two legs are the blank"


def test_a_straight_strip_is_not_called_flat():
    """The overclaim that would put a folded plate on a machine as flat."""
    assert "PLATE_IS_FLAT" not in pb.read.__doc__ if pb.read.__doc__ else True
    src = (ROOT / "src" / "plate_bends.py").read_text(encoding="utf-8")
    assert "PLATE_IS_FLAT" not in src, (
        "one edge view cannot establish that a plate is flat - a fold about "
        "the axis being looked along does not show")
    assert "NO_FOLD_IN_THIS_VIEW" in src


def test_the_legs_of_one_fold_have_to_meet():
    """Two strips in a column are two pieces, not one plate with two legs."""
    src = (ROOT / "src" / "plate_bends.py").read_text(encoding="utf-8")
    assert "def chains_of" in src
    page, rec = _label("150")
    from src.eltel_sheet import PLATE_SCALE_MM_PER_PT as SC

    got = pb.beside(page, rec, SC, thickness_mm=8.0, dimensions_mm=(401.0, 190.0))
    assert got["developed_mm"] < 500, (
        "the formed plate and the flat outline beside it were added together")


def test_the_bend_reaches_the_model_and_the_gate_stops_it():
    from src.dstv_nc1 import refusals
    from src.read_drawing import read

    pdf = next(Path(r"C:\Users\s.inman\PDF to IFC").glob("*00007655*.pdf"), None)
    if pdf is None:
        pytest.skip("the SC34 drawings are not on this machine")
    project = read(pdf).project
    part = next(p for s in project.sheets for a in s.assemblies
                for p in a.parts if p.part_mark == "150")
    assert len(part.features.bend_features) == 1
    bend = part.features.bend_features[0]
    assert bend.along == "WIDTH"
    assert abs(bend.angle_deg - 4.65) < 0.1
    assert bend.leg_mm and abs(sum(bend.leg_mm) - 401.0) < 2.0

    asm = next(a for s in project.sheets for a in s.assemblies
               if any(p.part_mark == "150" for p in a.parts))
    why = refusals(part, asm, project)
    assert any("fold" in r for r in why), (
        "a bent plate cut flat is scrap, and DSTV has no block for forming")


def test_a_plate_whose_edge_view_was_never_found_is_also_refused():
    """Not knowing is a refusal too, not a pass."""
    from src.dstv_nc1 import refusals
    from src.read_drawing import read

    pdf = next(Path(r"C:\Users\s.inman\PDF to IFC").glob("*00007655*.pdf"), None)
    if pdf is None:
        pytest.skip("the SC34 drawings are not on this machine")
    project = read(pdf).project
    part = next(p for s in project.sheets for a in s.assemblies
                for p in a.parts if p.part_mark == "153")
    asm = next(a for s in project.sheets for a in s.assemblies
               if any(p.part_mark == "153" for p in a.parts))
    assert not part.features.bend_features
    assert any("folded was not established" in r
               for r in refusals(part, asm, project))
