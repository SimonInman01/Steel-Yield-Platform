"""A radiused corner is read as a radius, not flattened into a chamfer.

SP6 is the worked example and the only one in the drawing set: a 279 x 71.4 x
10 plate with a 15 mm radius at each end of one edge, each printed "R 15"
beside it. Modelled as a square-cornered rectangle it carries 966 mm3 of steel
that is not there and tells a fabricator to saw two corners that should be
profiled.

Three things had to be true before that could be read, and each is pinned
below because each was wrong first:

* **The outline has to be traced.** SP6's contour arrives as ten separate
  single-stroke paths that merely meet end to end. Read as paths there is no
  outline on the sheet.
* **Curves have to be sampled, not cornered.** A bezier's control points sit
  outside the curve, so a circle fitted to them is not the circle that was
  drawn.
* **The relief cannot be found by asking which vertices are "on the edge".**
  An arc tangent to an edge hugs it, so its first sampled points fall inside
  any tolerance loose enough for drawing precision, and the corner reads as
  having no relief at all.
"""

from __future__ import annotations

import math

import pytest

from src.geometry_reconstruct import corner_features_from_outline
from src.outline_trace import area, closed_loops, fit_circle, largest_loop

# SP6, in part millimetres: x along the length, y up from the base.
SP6_L, SP6_W = 279.0, 71.4


def _quarter(cx, cy, r, start_deg, end_deg, n=8):
    """Points along a quarter circle, the way a sampled bezier arrives."""
    out = []
    for i in range(n + 1):
        a = math.radians(start_deg + (end_deg - start_deg) * i / n)
        out.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return out


def _sp6_outline(r: float = 15.0):
    """The plate: square at the top, radiused at both bottom corners."""
    pts = [(0.0, SP6_W), (SP6_L, SP6_W)]
    pts += _quarter(SP6_L - r, r, r, 0, -90)          # finish bottom
    pts += _quarter(r, r, r, -90, -180)               # start bottom
    return pts


# -- what it must say -----------------------------------------------------

def test_a_radiused_corner_is_named_a_radius():
    got = corner_features_from_outline(_sp6_outline(), SP6_L, SP6_W)
    assert len(got) == 2
    assert {c["kind"] for c in got} == {"RADIUS"}
    assert {c["corner"] for c in got} == {"BOTTOM"}
    assert sorted(c["end"] for c in got) == ["FINISH", "START"]


def test_the_radius_itself_is_measured():
    for r in (8.0, 15.0, 25.0):
        got = corner_features_from_outline(_sp6_outline(r), SP6_L, SP6_W)
        assert all(abs(c["radius_mm"] - r) < 0.2 for c in got), r


def test_a_radius_still_reports_its_setback():
    """A radius sets a corner back by its own radius, and NC needs the figure."""
    got = corner_features_from_outline(_sp6_outline(15.0), SP6_L, SP6_W)
    for c in got:
        assert abs(c["along_mm"] - 15.0) < 0.3
        assert abs(c["across_mm"] - 15.0) < 0.3


def test_a_straight_clip_is_not_called_a_radius():
    """1557: two 90 x 90 chamfers, and they must stay chamfers."""
    pts = [(0.0, 100.0), (0.0, 90.0), (90.0, 0.0),
           (281.9, 0.0), (371.9, 90.0), (371.9, 100.0)]
    got = corner_features_from_outline(pts, 372.0, 100.0)
    assert [c["kind"] for c in got] == ["CHAMFER", "CHAMFER"]
    assert all(c["radius_mm"] is None for c in got)


def test_a_square_cornered_plate_has_neither():
    assert corner_features_from_outline(
        [(0, 0), (100, 0), (100, 50), (0, 50)], 100.0, 50.0) == []


def test_a_corner_that_is_neither_is_left_alone():
    """A wavy corner is not improved by being called the nearer of the two.

    Points that lie on no circle tangent to both edges and on no straight line
    between them describe something this cannot name, and naming it anyway
    would put a figure in the model that nothing on the sheet supports.
    """
    pts = [(0.0, 50.0), (100.0, 50.0), (100.0, 10.0), (90.0, 0.0),
           (30.0, 0.0), (22.0, 2.0), (18.0, 14.0), (6.0, 18.0), (0.0, 30.0)]
    got = corner_features_from_outline(pts, 100.0, 50.0)
    # The clean chamfer at the far end is read; the corner nobody can name is
    # passed over rather than guessed at.
    assert [(c["end"], c["kind"]) for c in got] == [("FINISH", "CHAMFER")], got


# -- the two mechanisms underneath ---------------------------------------

def test_separate_strokes_chain_into_one_closed_outline():
    """SP6's contour is ten paths that merely meet end to end."""
    square = [[(0.0, 0.0), (10.0, 0.0)], [(10.0, 10.0), (10.0, 0.0)],
              [(10.0, 10.0), (0.0, 10.0)], [(0.0, 10.0), (0.0, 0.0)]]
    loops = closed_loops(square)
    assert len(loops) == 1
    assert abs(abs(area(loops[0])) - 100.0) < 1e-9


def test_a_chain_that_does_not_come_back_is_not_an_outline():
    """A dimension line meets a leader end to end too."""
    assert closed_loops([[(0.0, 0.0), (10.0, 0.0)],
                         [(10.0, 0.0), (10.0, 10.0)]]) == []


def test_a_curve_is_sampled_along_itself_not_at_its_control_points():
    """A bezier's control points sit outside the curve it draws.

    Fitting a circle to them gives a radius that is too large - the error is
    about 8% on a quarter circle, which would read a 15 mm radius as 16.3.
    """
    import pymupdf

    from src.outline_trace import segments

    k = 0.5522847498
    r = 15.0
    path = {"items": [("c", pymupdf.Point(r, 0.0), pymupdf.Point(r, r * k),
                       pymupdf.Point(r * k, r), pymupdf.Point(0.0, r))]}
    pts = segments([path])[0]
    got = fit_circle(pts)
    assert got is not None
    assert abs(got[2] - r) < 0.02, f"sampled radius {got[2]}"
    assert got[3] < 0.02, "the sampled points do not lie on one circle"


def test_fitting_the_control_points_instead_would_get_it_wrong():
    """Why the sampling exists, stated as a fact rather than a comment."""
    k = 0.5522847498
    r = 15.0
    ctrl = [(r, 0.0), (r, r * k), (r * k, r), (0.0, r)]
    got = fit_circle(ctrl)
    assert got is not None
    assert abs(got[2] - r) > 0.5, "control points happen to lie on the circle"


def test_the_tangent_points_are_not_mistaken_for_edge_vertices():
    """The fault that made this return nothing at all the first time.

    A 15 mm arc tangent to an edge has its first sampled point 0.29 mm off
    that edge - inside any tolerance loose enough for drawing precision. So
    the relief cannot be bounded by asking which vertices are on an edge.
    """
    arc = _quarter(15.0, 15.0, 15.0, -90, -180)
    off = min(abs(x) for x, _ in arc[1:-1])
    assert off < 1.5, f"nearest interior arc point is {off} mm off the edge"
    # And yet it is still read.
    got = corner_features_from_outline(_sp6_outline(), SP6_L, SP6_W)
    assert len(got) == 2


# -- against the sheet ----------------------------------------------------

def _sp6_pdf():
    import os
    from pathlib import Path

    roots = [Path(os.environ["PLOTFILES"])] if os.environ.get("PLOTFILES") else []
    roots += [Path(r"C:\TeklaStructuresModels"
                   r"\Reference DIGI-STEEL TEKLA-EXTEND-V11.0 1"
                   r"\Reference DIGI-STEEL TEKLA-EXTEND-V11.0\PlotFiles"),
              Path.home() / "OneDrive - Voortman Steel Group" / "Pictures" / "PlotFiles"]
    for root in roots:
        p = root / "Merk SP6 - MERK.pdf"
        if p.is_file():
            return p
    pytest.skip("Merk SP6 is not on this machine")


def test_sp6_reads_its_two_printed_radii():
    """End to end, against the figure printed on the sheet.

    This is the only corroborated radius in the set: the sheet prints R 15
    beside each corner, and the reading has to come back as 15.
    """
    pymupdf = pytest.importorskip("pymupdf")
    from src.pipeline import run

    project, _diag = run(_sp6_pdf(), schema="IFC2X3")
    cuts = [c for sh in project.sheets for a in sh.assemblies
            for p in a.parts for c in p.features.corner_cuts]
    assert len(cuts) == 2, f"expected two radii, read {len(cuts)}"
    for c in cuts:
        assert c.kind == "RADIUS"
        assert abs(c.radius_mm - 15.0) < 0.3, c.radius_mm
        assert c.corner == "BOTTOM"
    assert sorted(c.end for c in cuts) == ["FINISH", "START"]


def test_sp6s_outline_is_traced_rather_than_taken_from_the_schedule():
    """The rectangle it used to fall back to is a different plate."""
    pytest.importorskip("pymupdf")
    from src.pipeline import run

    project, _diag = run(_sp6_pdf(), schema="IFC2X3")
    part = project.sheets[0].assemblies[0].parts[0]
    contour = part.features.contours[0]
    assert contour.status == "OUTLINE_TRACED_FROM_THE_DRAWING"
    assert len(contour.points) > 8, "a traced arc has more than four corners"


def test_sp7_is_left_as_the_rectangle_it_is():
    """The neighbouring plate drawing has no radius and must not grow one."""
    pytest.importorskip("pymupdf")
    from src.pipeline import run

    pdf = _sp6_pdf().with_name("Merk SP7 - MERK.pdf")
    if not pdf.is_file():
        pytest.skip("Merk SP7 is not on this machine")
    project, _diag = run(pdf, schema="IFC2X3")
    cuts = [c for sh in project.sheets for a in sh.assemblies
            for p in a.parts for c in p.features.corner_cuts]
    assert cuts == []
