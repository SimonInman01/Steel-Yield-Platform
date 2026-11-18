"""End copes: the notch cut into a flange at a member end.

B50 came out square-ended for as long as this was missing, and its end plates
were welded round a bottom flange that is not there at the end - 939 mm of weld
against an actual 759 mm. The cope is drawn on every sheet that has one, so the
failure was in reading it, not in the drawing.

A cope is read from the contour alone. A dimension line sits at exactly the cope
depth and runs exactly its length, so on the horizontal stroke alone the two are
indistinguishable; these tests pin the three readings that have to agree.
"""

from __future__ import annotations

import pytest

from src.fabrication_schema import ProfileDef
from src.geometry_reconstruct import find_end_copes
from src.pdf_vector import LineObj

BLACK = (0.0, 0.0, 0.0)
BLUE = (0.2, 0.2, 0.6)          # Tekla draws dimension lines in this
SCALE = 2.0                     # points per mm, kept round for legibility


def _profile(depth=200.0, width=100.0):
    return ProfileDef(designation="IPE200", raw_text="IPE200", family="IPE",
                      resolved=True, depth_mm=depth, width_mm=width,
                      flange_thickness_mm=8.5, web_thickness_mm=5.6)


def _elevation(length_mm=1000.0, depth_mm=200.0, cope=None, colour=BLACK):
    """A member elevation: two flange faces a catalogue depth apart.

    ``cope`` is ``(flange, end, length_mm, depth_mm)``; without it the member is
    square at both ends.
    """
    x0, y_top = 100.0, 500.0
    x1 = x0 + length_mm * SCALE
    y_bot = y_top + depth_mm * SCALE
    lines: list[LineObj] = []
    n = [0]

    def add(xa, ya, xb, yb, col=colour):
        n[0] += 1
        lines.append(LineObj(id=f"l{n[0]:03d}", x0=xa, y0=ya, x1=xb, y1=yb, colour=col))

    top_a, top_b = x0, x1
    bot_a, bot_b = x0, x1
    if cope:
        flange, end, L, d = cope
        cut = L * SCALE
        if flange == "TOP":
            top_a, top_b = (x0 + cut, x1) if end == "START" else (x0, x1 - cut)
            y_cut = y_top + d * SCALE
            xv = top_a if end == "START" else top_b
            add(xv, y_top, xv, y_cut)                       # closing vertical
            add(min(xv, x0 if end == "START" else x1), y_cut,
                max(xv, x0 if end == "START" else x1), y_cut)   # cut face
        else:
            bot_a, bot_b = (x0 + cut, x1) if end == "START" else (x0, x1 - cut)
            y_cut = y_bot - d * SCALE
            xv = bot_a if end == "START" else bot_b
            add(xv, y_bot, xv, y_cut)
            add(min(xv, x0 if end == "START" else x1), y_cut,
                max(xv, x0 if end == "START" else x1), y_cut)
    add(top_a, y_top, top_b, y_top)
    add(bot_a, y_bot, bot_b, y_bot)
    return lines, (x0, y_top, x1, y_bot)


def test_a_square_ended_member_has_no_copes():
    lines, band = _elevation()
    assert find_end_copes(lines, band, SCALE, _profile()) == []


@pytest.mark.parametrize("flange", ["TOP", "BOTTOM"])
@pytest.mark.parametrize("end", ["START", "FINISH"])
def test_a_cope_is_read_on_either_flange_at_either_end(flange, end):
    lines, band = _elevation(cope=(flange, end, 72.0, 105.0))
    found = find_end_copes(lines, band, SCALE, _profile())
    assert len(found) == 1
    c = found[0]
    assert (c["flange"], c["end"]) == (flange, end)
    assert c["length_mm"] == pytest.approx(72.0, abs=0.1)
    assert c["depth_mm"] == pytest.approx(105.0, abs=0.1)


def test_a_dimension_line_at_the_cope_depth_is_not_a_cope():
    """The ambiguity this whole routine exists to resolve.

    A 105 mm dimension line standing off a flange face, with its extension line
    running the 72 mm back to the member end, draws the same L as a cope. Only
    its colour says otherwise, so a detector that ignores colour reads a notch
    into a beam that has none.
    """
    lines, band = _elevation()
    x0, y_top, _x1, y_bot = band
    lines += [
        LineObj(id="d1", x0=x0, y0=y_bot - 105 * SCALE,
                x1=x0 + 72 * SCALE, y1=y_bot - 105 * SCALE, colour=BLUE),
        LineObj(id="d2", x0=x0 + 72 * SCALE, y0=y_bot,
                x1=x0 + 72 * SCALE, y1=y_bot - 105 * SCALE, colour=BLUE),
    ]
    assert find_end_copes(lines, band, SCALE, _profile()) == []


def test_a_gap_with_no_closing_vertical_is_not_a_cope():
    """A flange run that simply stops - a view clipped at its edge, say - leaves
    a gap with nothing closing it. Reading that as a cope invents material
    removal from an absence of ink."""
    lines, band = _elevation()
    x0, y_top, x1, y_bot = band
    lines = [l for l in lines if not (abs(l.y0 - y_bot) < 0.1 and abs(l.y1 - y_bot) < 0.1)]
    lines.append(LineObj(id="b", x0=x0 + 144.0, y0=y_bot, x1=x1, y1=y_bot, colour=BLACK))
    assert find_end_copes(lines, band, SCALE, _profile()) == []


def test_a_section_elsewhere_on_the_sheet_is_not_part_of_the_member():
    """B50's A-A puts an IPE200 flange on exactly the elevation's levels, 162 mm
    clear of it. Taken as part of the member it moves the member's own end and
    the cope search starts from the wrong station."""
    lines, band = _elevation(cope=("BOTTOM", "START", 72.0, 105.0))
    x0, _y_top, _x1, y_bot = band
    far = x0 - 400.0
    lines.append(LineObj(id="sec", x0=far, y0=y_bot, x1=far + 200.0, y1=y_bot, colour=BLACK))
    found = find_end_copes(lines, band, SCALE, _profile())
    assert len(found) == 1
    assert found[0]["length_mm"] == pytest.approx(72.0, abs=0.1)


def test_a_shortened_view_does_not_read_its_break_as_a_cope():
    """A shortened elevation breaks each flange into pieces. The gap at the break
    is not a cope, and B50's is 5 mm wide - well inside anything a cope could be."""
    lines, band = _elevation(length_mm=1000.0)
    x0, y_top, x1, y_bot = band
    lines = [l for l in lines if l.id not in {"l001", "l002"}]
    mid = (x0 + x1) / 2.0
    for y in (y_top, y_bot):
        lines.append(LineObj(id=f"a{y}", x0=x0, y0=y, x1=mid - 5.0, y1=y, colour=BLACK))
        lines.append(LineObj(id=f"b{y}", x0=mid + 5.0, y0=y, x1=x1, y1=y, colour=BLACK))
    assert find_end_copes(lines, band, SCALE, _profile()) == []


def test_a_cut_through_the_whole_section_is_not_a_cope():
    """Depth equal to the section depth is the member stopping, not a relief."""
    lines, band = _elevation(cope=("BOTTOM", "START", 72.0, 200.0))
    assert find_end_copes(lines, band, SCALE, _profile()) == []


# -- the bundle has to carry it -------------------------------------------
#
# A feature the model holds but the evidence file never mentions cannot be
# reviewed, and review is the whole point of the bundle. Copes and the end-plate
# pairing were both being found and then going unreported.

@pytest.mark.skipif(not __import__("tests.conftest", fromlist=["B50_PDF"]).B50_PDF.is_file(),
                    reason="B50 reference PDF not available")
def test_the_evidence_file_reports_the_copes(tmp_path):
    import json

    from src.cli import convert
    from tests.conftest import B50_PDF

    result = convert(B50_PDF, tmp_path, schema="IFC2X3", author="pytest")
    evidence = json.load(open(result["outputs"]["Evidence JSON"], encoding="utf-8"))

    assert "copes" in evidence, "a reviewer cannot check what is not written down"
    copes = evidence["copes"]
    assert len(copes) == 2
    assert {c["flange"] for c in copes} == {"BOTTOM"}
    assert {c["length_mm"] for c in copes} == {72.0}
    assert {c["depth_mm"] for c in copes} == {105.0}
