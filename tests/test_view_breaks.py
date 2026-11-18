"""Finding where a view has been broken.

Stated by the fabricator: a section is detected where each of the view's contour
vectors is broken, generally with a wavy or zigzag line.

It matters because a broken view may not be measured along. The page distance
between two features either side of a break is short by however much was taken
out, and no scale repairs that - so knowing the mark is there is what says "read
the printed dimensions instead". Inferring it from a length mismatch needs the
scale, and on a shortened sheet the scale is exactly what is not known yet.
"""

from __future__ import annotations

import pytest

from src.pdf_vector import LineObj
from src.view_breaks import (Break, find_breaks, is_shortened,
                             sections_between)

BLACK = (0.0, 0.0, 0.0)
BLUE = (0.2, 0.2, 0.6)


def _zigzag(x, y_top, y_bot, ident="z"):
    """The two parallel strokes of one break mark, as Tekla draws them."""
    dx, dy = -48.0, 40.0
    return [
        LineObj(id=f"{ident}a", x0=x, y0=y_top, x1=x + dx, y1=y_top + dy, colour=BLACK),
        LineObj(id=f"{ident}b", x0=x + 12, y0=y_top - 4, x1=x + 12 + dx,
                y1=y_top - 4 + dy, colour=BLACK),
    ]


def _contour(y, x0=200.0, x1=3000.0, ident="c"):
    return LineObj(id=ident, x0=x0, y0=y, x1=x1, y1=y, colour=BLACK)


def test_a_zigzag_pair_is_one_break():
    lines = [_contour(1000.0), _contour(1100.0), *_zigzag(1700.0, 1020.0, 1080.0)]
    breaks = find_breaks(lines)
    assert len(breaks) == 1
    # The mark's station is the centre of its two strokes, not either end.
    assert breaks[0].x == pytest.approx(1682.0, abs=6.0)


def test_an_unbroken_view_has_no_break():
    """P1, SP6 and B31 are short enough to draw whole. Reporting a break on them
    would stop them being measured for no reason."""
    assert find_breaks([_contour(1000.0), _contour(1100.0)]) == []


def test_one_cut_through_two_views_is_two_marks_at_the_same_station():
    """AN1 carries the break through its plan and its elevation - the member was
    shortened once, and every view of it is cut at the same place."""
    lines = [*_zigzag(1700.0, 1020.0, 1080.0, "top"),
             *_zigzag(1700.0, 1285.0, 1345.0, "front")]
    breaks = find_breaks(lines)
    assert len(breaks) == 2
    assert breaks[0].x == pytest.approx(breaks[1].x, abs=1.0)


def test_hatching_is_not_a_break():
    """A hatched section is parallel strokes as well, only many more of them.
    Read as breaks, C13 reported fourteen and C6 nineteen."""
    hatch = []
    for i in range(12):
        x = 900.0 + i * 14
        hatch.append(LineObj(id=f"h{i}", x0=x, y0=1000.0, x1=x + 30, y1=1030.0,
                             colour=BLACK))
    assert find_breaks(hatch) == []


def test_a_dimension_line_is_not_a_break():
    """Only the contour is the part. A slanted leader or extension line is not."""
    lines = [LineObj(id="d1", x0=1700.0, y0=1020.0, x1=1652.0, y1=1060.0, colour=BLUE),
             LineObj(id="d2", x0=1712.0, y0=1016.0, x1=1664.0, y1=1056.0, colour=BLUE)]
    assert find_breaks(lines) == []


def test_a_lone_slanted_stroke_is_not_a_break():
    """A break is a pair. One stroke is a rake, a cope edge or a weld leader."""
    assert find_breaks([LineObj(id="s", x0=1700.0, y0=1020.0,
                                x1=1652.0, y1=1060.0, colour=BLACK)]) == []


def test_a_view_is_known_to_be_shortened_from_the_mark_alone():
    lines = [_contour(1000.0), _contour(1100.0), *_zigzag(1700.0, 1020.0, 1080.0)]
    assert is_shortened(lines) is True
    assert is_shortened([_contour(1000.0)]) is False


def test_only_the_breaks_cutting_this_view_count():
    """A sheet's plan and elevation are cut at the same station but at different
    heights; a view is shortened by the mark that crosses *it*."""
    lines = [*_zigzag(1700.0, 1020.0, 1080.0, "top"),
             *_zigzag(1700.0, 1285.0, 1345.0, "front")]
    from src.view_breaks import breaks_in

    assert is_shortened(lines, band=(1000.0, 1120.0)) is True
    assert len(breaks_in(lines, band=(1000.0, 1120.0))) == 1
    assert len(breaks_in(lines, band=(1270.0, 1380.0))) == 1


# -- what the breaks are for ----------------------------------------------

def test_a_view_with_no_break_is_one_continuous_section():
    assert sections_between([], 200.0, 3000.0) == [(200.0, 3000.0)]


def test_each_break_starts_a_new_section():
    """Within a section the drawing was not cut, so page position and station
    still march together. That is what lets a hole be matched to a printed
    station without measuring the whole member."""
    breaks = [Break(x=1000.0, y0=0, y1=1), Break(x=2000.0, y0=0, y1=1)]
    assert sections_between(breaks, 200.0, 3000.0) == [
        (200.0, 1000.0), (1000.0, 2000.0), (2000.0, 3000.0)]


def test_a_break_outside_the_view_does_not_split_it():
    breaks = [Break(x=50.0, y0=0, y1=1), Break(x=9000.0, y0=0, y1=1)]
    assert sections_between(breaks, 200.0, 3000.0) == [(200.0, 3000.0)]
