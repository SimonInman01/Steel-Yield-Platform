"""A bite out of an edge, told apart from a corner cut off one.

The distinction is an operation, not a label. A corner relief leaves one edge
and arrives at the adjacent one; a notch leaves an edge and comes back to the
**same** edge, with full-width material either side of it. The machine drives
in, runs along and drives out.

F4083 is the worked example and it is real: a 103.20 x 38.73 bite out of the
top edge of a 262.20 x 146 plate, starting 79.50 along. Its figures here come
from the part's own NC1 in the test corpus, which is a *check* on the reading
and never a source for it - the same standing rule as everywhere in this work.

The corpus test at the end is the one that earns its keep. Running the
detector over every contour in 928 NC1 files says two things a handful of
fixtures cannot: that it finds the notches that are there, and - far more
easily got wrong - that it does not invent them on the 1,900 contours that
have none.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from src.geometry_reconstruct import (corner_features_from_outline,
                                      notches_from_outline)

# F4083, exactly as its NC1 states it, repeated vertices and all.
F4083 = [(0.0, 0.0), (262.20, 0.0), (262.20, 146.0), (182.70, 146.0),
         (182.70, 107.27), (182.70, 107.27), (79.50, 107.27), (79.50, 107.27),
         (79.50, 146.0), (0.0, 146.0), (0.0, 0.0)]
F4083_L, F4083_W = 262.20, 146.0


def _corpus() -> Path | None:
    for root in (Path(os.environ.get("NC_TEST_FILES", "")),
                 Path(r"C:\Users\s.inman\PDF to IFC\Test Files\NC - Copy")):
        # Path("") is the current directory and passes is_dir(), so an unset
        # environment variable quietly selected the repository root and this
        # test skipped itself while looking as though it had run.
        if root and str(root) != "." and root.is_dir() and any(root.glob("*.nc1")):
            return root
    return None


# -- the worked example ---------------------------------------------------

def test_a_bite_out_of_an_edge_is_read_as_a_notch():
    got = notches_from_outline(F4083, F4083_L, F4083_W)
    assert len(got) == 1
    n = got[0]
    assert n["edge"] == "TOP"
    assert n["start_mm"] == 79.50
    assert n["length_mm"] == 103.20
    assert n["depth_mm"] == 38.73


def test_the_repeated_vertices_an_exporter_writes_do_not_confuse_it():
    """F4083's NC1 states two of its vertices twice. Real files do this."""
    clean = [p for i, p in enumerate(F4083) if i == 0 or p != F4083[i - 1]]
    assert len(clean) < len(F4083)
    assert (notches_from_outline(clean, F4083_L, F4083_W)
            == notches_from_outline(F4083, F4083_L, F4083_W))


def test_a_notch_is_not_reported_as_a_corner_cut():
    """The two readers must not both claim the same geometry."""
    assert corner_features_from_outline(F4083, F4083_L, F4083_W) == []


def test_a_corner_cut_is_not_reported_as_a_notch():
    """1557: two 90 x 90 chamfers and no bite anywhere."""
    pts = [(0.0, 100.0), (0.0, 90.0), (90.0, 0.0),
           (281.9, 0.0), (371.9, 90.0), (371.9, 100.0)]
    assert notches_from_outline(pts, 372.0, 100.0) == []
    assert len(corner_features_from_outline(pts, 372.0, 100.0)) == 2


# -- what must not be mistaken for one -----------------------------------

def test_a_plain_rectangle_has_no_notch():
    """Every rectangle has an 'excursion' if you walk the long way round it."""
    assert notches_from_outline(
        [(0, 0), (100, 0), (100, 50), (0, 50)], 100.0, 50.0) == []


def test_an_irregular_gusset_is_not_a_notch():
    """F1072: six vertices, no two parallel, and nothing bitten out."""
    pts = [(0.0, 0.0), (326.35, 0.0), (320.52, 100.41),
           (31.16, 151.76), (0.0, 56.74)]
    assert notches_from_outline(pts, 326.35, 151.76) == []


def test_the_body_of_the_part_is_not_an_excursion():
    """Walking from one end of an edge to the other the long way reaches the
    opposite edge, which is how the rest of the plate would read as a bite."""
    pts = [(0.0, 0.0), (200.0, 0.0), (200.0, 100.0), (0.0, 100.0)]
    assert notches_from_outline(pts, 200.0, 100.0) == []


def test_a_notch_at_an_end_is_measured_across_the_width():
    """On an end the edge runs across, so start and length do too.

    Naming these after the part's length reads correctly on a long edge and
    silently wrongly on an end, which is a notch in the wrong place.
    """
    pts = [(0.0, 0.0), (200.0, 0.0), (200.0, 30.0), (160.0, 30.0),
           (160.0, 70.0), (200.0, 70.0), (200.0, 100.0), (0.0, 100.0)]
    got = notches_from_outline(pts, 200.0, 100.0)
    assert len(got) == 1
    n = got[0]
    assert n["edge"] == "FINISH"
    assert n["start_mm"] == 30.0 and n["length_mm"] == 40.0
    assert n["depth_mm"] == 40.0


def test_two_notches_on_one_edge_are_both_found():
    pts = [(0.0, 0.0), (300.0, 0.0), (300.0, 100.0),
           (250.0, 100.0), (250.0, 70.0), (200.0, 70.0), (200.0, 100.0),
           (100.0, 100.0), (100.0, 60.0), (50.0, 60.0), (50.0, 100.0),
           (0.0, 100.0)]
    got = notches_from_outline(pts, 300.0, 100.0)
    assert [(n["start_mm"], n["length_mm"], n["depth_mm"]) for n in got] == [
        (50.0, 50.0, 40.0), (200.0, 50.0, 30.0)]


# -- against the whole corpus --------------------------------------------

def _contours(path: Path):
    num = re.compile(r"-?\d+\.\d+")
    out, cur = [], None
    for ln in path.read_text(encoding="latin-1").splitlines():
        s = ln.strip()
        if s in ("ST", "BO", "AK", "IK", "SC", "SI", "EN"):
            cur = s
            if s == "AK":
                out.append([])
            continue
        if cur == "AK" and s:
            v = num.findall(ln)
            if len(v) >= 3:
                out[-1].append((float(v[0]), float(v[1])))
    return [c for c in out if len(c) >= 5]


def test_the_corpus_reads_the_way_it_was_agreed_to():
    """162 notches on 62 parts in 1,927 real contours, and none invented.

    The second half is the part that matters. A detector that fires on the
    1,700 plain rectangles would be useless and would look fine on fixtures.

    Most of these are beam end notches - the web cut back against the flange
    so the beam fits past another member - which is what the fabricator's own
    definition names: removal of partial surface from a web or flange.
    """
    root = _corpus()
    if root is None:
        pytest.skip("the NC test corpus is not on this machine")
    files = sorted(root.glob("*.nc1"))
    if len(files) < 100:
        pytest.skip(f"only {len(files)} NC1 files found")

    notched, total = {}, 0
    for f in files:
        for pts in _contours(f):
            total += 1
            x0 = min(p[0] for p in pts)
            y0 = min(p[1] for p in pts)
            L = max(p[0] for p in pts) - x0
            W = max(p[1] for p in pts) - y0
            got = notches_from_outline([(x - x0, y - y0) for x, y in pts], L, W)
            if got:
                notched.setdefault(f.stem, []).extend(got)

    assert total > 1500, f"only {total} contours read - is the corpus complete?"
    assert len(notched) == 62, f"{len(notched)} parts notched"
    assert sum(len(v) for v in notched.values()) == 162

    # The two checked by hand against their own NC1.
    n = notched["F4083"][0]
    assert (n["edge"], n["start_mm"], n["length_mm"], n["depth_mm"]) == \
        ("TOP", 79.50, 103.20, 38.73)
    # M1025: a double notch at each end of a UB254*146*37 web, 70 x 20.
    assert sorted((x["edge"], x["end"], x["start_mm"], x["length_mm"],
                   x["depth_mm"]) for x in notched["M1025"]) == [
        ("BOTTOM", "FINISH", 5046.10, 70.0, 20.0),
        ("BOTTOM", "START", 0.0, 70.0, 20.0),
        ("TOP", "FINISH", 5046.10, 70.0, 20.0),
        ("TOP", "START", 0.0, 70.0, 20.0)]


def test_a_notch_and_a_corner_cut_do_not_claim_the_same_steel():
    """They are different operations and must not both be reported.

    This was wrong, and the cause was not the classifier: a repeated vertex
    makes a genuine corner look collinear, so merging collinear points deleted
    the inner corners of every notch and the web then read as four chamfers.
    56 of the corpus contours were double-claimed, and 105 chamfers were
    invented. The few that remain are parts that genuinely have one of each,
    or a raked end that reads as a very deep chamfer - a known limit, not a
    duplicate.
    """
    root = _corpus()
    if root is None:
        pytest.skip("the NC test corpus is not on this machine")
    both = []
    for f in sorted(root.glob("*.nc1")):
        for pts in _contours(f):
            x0 = min(p[0] for p in pts)
            y0 = min(p[1] for p in pts)
            L = max(p[0] for p in pts) - x0
            W = max(p[1] for p in pts) - y0
            base = [(x - x0, y - y0) for x, y in pts]
            if (notches_from_outline(base, L, W)
                    and corner_features_from_outline(base, L, W)):
                both.append(f.stem)
    assert both == ["F4100", "M2088", "M4053"], both


def test_the_corpus_notches_are_all_sane():
    root = _corpus()
    if root is None:
        pytest.skip("the NC test corpus is not on this machine")
    for f in sorted(root.glob("*.nc1")):
        for pts in _contours(f):
            x0 = min(p[0] for p in pts)
            y0 = min(p[1] for p in pts)
            L = max(p[0] for p in pts) - x0
            W = max(p[1] for p in pts) - y0
            for n in notches_from_outline([(x - x0, y - y0) for x, y in pts], L, W):
                # A bite that reaches through the part is not a bite.
                limit = W if n["edge"] in ("TOP", "BOTTOM") else L
                assert 0 < n["depth_mm"] < limit, (f.stem, n)
                assert n["length_mm"] > 0, (f.stem, n)
                assert n["start_mm"] >= -1.0, (f.stem, n)


# -- a bite out of an edge that is not square to the part -----------------

#: Plate 1304 on SC34 Człon I, exactly as the sheet draws it: a tapered
#: gusset 399.18 long rising to an apex, with a half round relief cut into
#: the middle of its sloping bottom edge. The arc arrives as a polyline,
#: which is how a CAD export writes one.
SC34_1304 = [(0.0, 0.0), (189.59, 11.80), (190.73, 17.10), (194.40, 21.00),
             (199.59, 22.45), (204.78, 21.00), (208.44, 17.10),
             (209.59, 11.80), (399.18, 0.0), (399.18, 10.0),
             (199.59, 99.99), (0.0, 10.0)]
SC34_L, SC34_W = 399.18, 100.0


def test_a_tapered_edge_is_not_a_notch_in_itself():
    """The whole length of an edge is not a bite taken out of that edge.

    A tapered plate touches y=0 only at its two corners, so the search for
    vertices sitting *on* an edge found exactly those two and called
    everything between them one excursion. 1304 came back as a single notch
    399.18 mm long on a part 399.18 mm long - a bite with no material either
    side of it anywhere, which is the one thing a notch must have.
    """
    got = notches_from_outline(SC34_1304, SC34_L, SC34_W)
    assert not any(n["length_mm"] > 0.9 * SC34_L for n in got), got


def test_a_half_round_cut_into_a_sloping_edge_is_read():
    """The relief is the only thing cut into this plate, and it is central.

    Twenty millimetres across and ten deep: an R10 half round, at 189.59 on a
    399.18 plate, which puts its centre on the part's centre line.
    """
    got = notches_from_outline(SC34_1304, SC34_L, SC34_W)
    assert len(got) == 1, got
    n = got[0]
    assert n["edge"] == "BOTTOM"
    assert n["start_mm"] == 189.59
    assert n["length_mm"] == 20.0
    assert abs(n["depth_mm"] - 10.65) < 0.01
    assert n["radius_mm"] == 10.0
    assert abs((n["start_mm"] + n["length_mm"] / 2) - SC34_L / 2) < 0.1


def test_one_arc_is_reported_once():
    """An arc's shoulders are another pair of feet at equal depth.

    Each inner pair is a real excursion, so the half round was read three
    times over - 20.00 wide and 10.65 deep, then 17.71 and 5.35 inside it.
    The outer reading is the cut; the rest measure the same steel from
    further down it.
    """
    got = notches_from_outline(SC34_1304, SC34_L, SC34_W)
    spans = [(n["start_mm"], n["start_mm"] + n["length_mm"]) for n in got]
    for i, (a0, a1) in enumerate(spans):
        for j, (b0, b1) in enumerate(spans):
            assert i == j or not (a0 <= b0 and a1 >= b1), spans


def test_a_square_notch_keeps_no_radius():
    """A radius is said only where the outline curves through it."""
    pts = [(0.0, 0.0), (300.0, 0.0), (300.0, 100.0), (200.0, 100.0),
           (200.0, 70.0), (100.0, 70.0), (100.0, 100.0), (0.0, 100.0)]
    got = notches_from_outline(pts, 300.0, 100.0)
    assert len(got) == 1 and got[0]["radius_mm"] is None
