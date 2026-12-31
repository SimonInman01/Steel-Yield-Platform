"""An edge the exporter stopped drawing where a nearer part crosses it.

A hidden edge is drawn dashed and a crossed edge changes ink, and both of
those are already read. This is the third case and the quietest: where a part
stands in front of an edge, the exporter does not draw that edge dashed - it
**stops drawing it**. The edge arrives as two stubs sticking out either side
of the thing in front with nothing at all between them, and three sides plus
two stubs close nothing.

K345 is the sheet. It fixes a pair of UNP220 brackets to the column at each of
three stations, one on each long face, and the Bovenaanzicht and the
Onderaanzicht both draw all six: 220 mm along the member by the channel's
80 mm flange, every side of every one. A 199 x 175.5 stiffener stands across
the inner edge of each, leaving 9 mm of it either side and 53 pt of nothing in
between. The elevation draws the pair at a station on top of one another and
can only ever count one of them, so six brackets read as three and three sat
on the assembly origin.

What closes the gap is not a guess. It is the covering part's own outline,
which the sheet does draw - dashed, and already found - so the gap is exactly
as wide as the part standing in it.

**And the band that reads them has to be the right one.** K345 prints the last
ordinate of its Onderaanzicht along the member's own near face: a navy line
104 pt long lying on a black contour 2433 pt long, at the same y. The veto
that keeps a chain row out of a member band took the face with it, the band
came back 339 mm up the page, and the Onderaanzicht then disagreed with the
Bovenaanzicht about which face each bracket was on - twelve outlines for six
brackets, and the quantity cap declined the lot. That one is tested with the
other band rules, in ``test_long_views.py``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

pymupdf = pytest.importorskip("pymupdf")

from src.ordinate_placement import (plates_behind_a_nearer_part,  # noqa: E402
                                    plates_drawn_hidden)
from src.outline_trace import (_covers_the_gap,  # noqa: E402
                               _joined_behind_a_nearer_part, closed_loops,
                               loops_behind_a_nearer_part, segments)
from src.pdf_layout import build_layout  # noqa: E402
from src.pdf_vector import extract  # noqa: E402

SEARCH = [
    ROOT / "drawings",
    Path(r"C:\TeklaStructuresModels\VS21-0097 Nieuwbouw Engineering Center"
         r"\VS21-0097 Nieuwbouw Engineering Center\PlotFiles"),
    Path.home() / "OneDrive - Voortman Steel Group" / "Pictures" / "PlotFiles",
]

K345 = "Merk K345 - KOLOM.pdf"
#: K345's own solve, from the pipeline.
K345_SCALE = 0.26717296955214886
#: UNP220 seen end-on in a view that reads across the width: the channel's
#: 220 mm depth along the member by its 80 mm flange.
UNP220_PLAN_MM = (220.0, 80.0)


def sheet(name: str) -> Path:
    for root in SEARCH:
        if (root / name).is_file():
            return root / name
    pytest.skip(f"{name} is not on this machine")


def page(name: str):
    pg = pymupdf.open(sheet(name))[0]
    idx = extract(pg)
    return pg, idx, build_layout(idx)


def box(loop):
    xs = [p[0] for p in loop]
    ys = [p[1] for p in loop]
    return min(xs), min(ys), max(xs), max(ys)


def _stroke(ax, ay, bx, by):
    return {"items": [("l", pymupdf.Point(ax, ay), pymupdf.Point(bx, by))],
            "dashes": "[] 0", "color": (0.0, 0.0, 0.0)}


def _cut_rect(x0, y0, x1, y1, gap):
    """A rectangle whose bottom edge is two stubs with ``gap`` between them."""
    g0, g1 = gap
    return [_stroke(x0, y0, x1, y0),
            _stroke(x0, y0, x0, y1),
            _stroke(x1, y0, x1, y1),
            _stroke(x0, y1, g0, y1),
            _stroke(g1, y1, x1, y1)]


# -- what counts as covered -----------------------------------------------

def test_a_cover_spanning_the_gap_joins_it():
    assert _covers_the_gap("flat", 10.0, 90.0, 50.0,
                           [(9.5, 20.0, 90.5, 80.0)])


def test_a_cover_the_edge_runs_along_does_not():
    """Stopping on a cover's own border is two strokes meeting, not a part
    passing behind one. Joining those runs an outline along whatever it is
    standing on."""
    assert not _covers_the_gap("flat", 10.0, 90.0, 20.0,
                               [(9.5, 20.0, 90.5, 80.0)])


def test_a_cover_narrower_than_the_gap_does_not():
    assert not _covers_the_gap("flat", 10.0, 90.0, 50.0,
                               [(30.0, 20.0, 70.0, 80.0)])


def test_an_upright_edge_is_read_the_other_way_round():
    assert _covers_the_gap("upright", 10.0, 90.0, 50.0,
                           [(20.0, 9.5, 80.0, 90.5)])


def test_nothing_in_front_is_not_a_gap():
    assert not _covers_the_gap("flat", 10.0, 90.0, 50.0, [])


# -- joining the stubs ----------------------------------------------------

def test_two_stubs_either_side_of_a_cover_are_one_edge():
    inked = [((0.0, 0.0), (10.0, 0.0), "solid"),
             ((90.0, 0.0), (100.0, 0.0), "solid")]
    covers = [(9.5, -30.0, 90.5, 30.0)]
    runs = sorted(tuple(r) for r in _joined_behind_a_nearer_part(inked, covers))
    assert runs == [((0.0, 0.0), (100.0, 0.0))]


def test_a_gap_with_nothing_in_it_stays_a_gap():
    inked = [((0.0, 0.0), (10.0, 0.0), "solid"),
             ((90.0, 0.0), (100.0, 0.0), "solid")]
    runs = sorted(tuple(r) for r in _joined_behind_a_nearer_part(inked, ()))
    assert runs == [((0.0, 0.0), (10.0, 0.0)),
                    ((90.0, 0.0), (100.0, 0.0))]


def test_the_ink_change_join_is_kept_alongside_it():
    """An edge may be cut by one part and drawn dashed behind another on its
    way across the sheet."""
    inked = [((0.0, 0.0), (10.0, 0.0), "solid"),
             ((10.0, 0.0), (20.0, 0.0), "hidden"),
             ((20.0, 0.0), (30.0, 0.0), "solid"),
             ((90.0, 0.0), (100.0, 0.0), "solid")]
    covers = [(29.5, -30.0, 90.5, 30.0)]
    runs = sorted(tuple(r) for r in _joined_behind_a_nearer_part(inked, covers))
    assert runs == [((0.0, 0.0), (100.0, 0.0))]


# -- closing the outline --------------------------------------------------

def test_three_sides_and_two_stubs_close_with_the_cover():
    paths = _cut_rect(0.0, 0.0, 100.0, 60.0, gap=(10.0, 90.0))
    assert closed_loops(segments(paths)) == []
    got = loops_behind_a_nearer_part(paths, covers=[(9.5, 20.0, 90.5, 80.0)])
    assert len(got) == 1
    assert box(got[0]) == (0.0, 0.0, 100.0, 60.0)


def test_and_close_nothing_without_it():
    paths = _cut_rect(0.0, 0.0, 100.0, 60.0, gap=(10.0, 90.0))
    assert loops_behind_a_nearer_part(paths, covers=()) == []


# -- the sheet ------------------------------------------------------------

def _brackets(view_bbox, drawings):
    covers = [(r.x0, r.y0, r.x1, r.y1)
              for r in plates_drawn_hidden(drawings, view_bbox)]
    want_w, want_h = UNP220_PLAN_MM
    return sorted(
        round(r.x0, 1)
        for r in plates_behind_a_nearer_part(drawings, view_bbox, covers)
        if abs((r.x1 - r.x0) / K345_SCALE - want_w) <= 1.2
        and abs((r.y1 - r.y0) / K345_SCALE - want_h) <= 1.2)


@pytest.mark.parametrize("kind", ["TOP", "BOTTOM"])
def test_k345_draws_both_brackets_at_every_station(kind):
    """Two per station, three stations, in each of the two views that count
    pieces. The elevation draws the pair on top of one another and sees one."""
    pg, _idx, layout = page(K345)
    view = next(v for v in layout.views if v.kind == kind)
    found = _brackets(view.bbox, pg.get_drawings())
    assert len(found) == 6, found
    # Two outlines at each of the three stations, at the same page x.
    assert sorted({round(x) for x in found}) == [1120, 1949, 2623]


def test_the_stiffener_that_cuts_the_edge_is_itself_drawn():
    """The gap is measured, not assumed: a 199 x 175.5 plate drawn dashed
    stands in it."""
    pg, _idx, layout = page(K345)
    plan = next(v for v in layout.views if v.kind == "TOP")
    sizes = [(round((r.x1 - r.x0) / K345_SCALE, 1),
              round((r.y1 - r.y0) / K345_SCALE, 1))
             for r in plates_drawn_hidden(pg.get_drawings(), plan.bbox)]
    assert (199.4, 175.5) in sizes
    assert (199.4, 195.5) in sizes


def test_these_outlines_are_not_marked_hidden():
    """A part the view draws solid is a part the view faces, and the side
    test is entitled to ask which face it is on."""
    pg, _idx, layout = page(K345)
    plan = next(v for v in layout.views if v.kind == "TOP")
    covers = [(r.x0, r.y0, r.x1, r.y1)
              for r in plates_drawn_hidden(pg.get_drawings(), plan.bbox)]
    got = plates_behind_a_nearer_part(pg.get_drawings(), plan.bbox, covers)
    assert got
    assert all(not r.hidden for r in got)
