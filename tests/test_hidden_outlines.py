"""A part drawn behind the steel in front of it, and the row that dates it.

Two faults, both of which left K323's six P1324 packers on the assembly
origin although the sheet draws every one of them in full.

**A hidden outline is an outline.** A fitting on the far face is drawn
dashed, and the dashed copy is the complete one: where the part passes behind
something, the solid copy stops and only the hidden one carries on. K323
packs a 185 x 219 plate under each of three UNP240 brackets, one on the
column's upper face and one on its lower - three in the Bovenaanzicht, three
in the Onderaanzicht, all six on edge in the elevation - and nothing here
walked a dashed stroke, so six pieces of steel read as none.

The two pools are walked **separately**. Where a part is drawn twice, once
solid and once dashed, the copies run alongside each other and a chain
started in one wanders into the other, so pooling them closes neither.

**And a view that draws a piece dashed is looking through the steel at it.**
Asking whether the underside "faces" a plate standing above the column
refuses the one outline that says which face it is on, and splits one plate
into two: K323's P1308 then had two outlines against a scheduled quantity of
one and was declined.

**Then the row.** A sheet carries an ordinate row per view and per feature
group, and a plate falls where it falls. Reading every outline off the first
row on the sheet reads some of them across a view break: C10's middle F7 came
out 2825, measured 500 mm back from a far tick, where the sheet prints 2325
on a row of its own with the tick at the plate.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

pymupdf = pytest.importorskip("pymupdf")

from src.geometry_reconstruct import RectCandidate  # noqa: E402
from src.ordinate_placement import (OrdinateChain, chain_at,  # noqa: E402
                                    find_ordinate_chains,
                                    plates_drawn_hidden)
from src.outline_trace import closed_loops, hidden_loops, segments  # noqa: E402
from src.pdf_layout import build_layout  # noqa: E402
from src.pdf_vector import extract  # noqa: E402

SEARCH = [
    ROOT / "drawings",
    Path(r"C:\TeklaStructuresModels\VS21-0097 Nieuwbouw Engineering Center"
         r"\VS21-0097 Nieuwbouw Engineering Center\PlotFiles"),
    Path(r"C:\TeklaStructuresModels\Reference DIGI-STEEL TEKLA-EXTEND-V11.0 1"
         r"\Reference DIGI-STEEL TEKLA-EXTEND-V11.0\PlotFiles"),
    Path.home() / "OneDrive - Voortman Steel Group" / "Pictures" / "PlotFiles",
]

K323 = "Merk K323 - KOLOM.pdf"
#: K323's own solve, from the pipeline.
K323_SCALE = 0.16030107712022
#: P1324 is PL15*185, 219 long: 35.07 x 29.65 pt at that scale.
P1324_MM = (219.0, 185.0)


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


def mm(loop):
    x0, y0, x1, y1 = box(loop)
    return (x1 - x0) / K323_SCALE, (y1 - y0) / K323_SCALE


# -- the hidden pool ------------------------------------------------------

def test_only_dashed_grey_strokes_are_hidden():
    """A teal dashed leader and a navy dimension line are not steel."""
    square = [("l", pymupdf.Point(0, 0), pymupdf.Point(10, 0)),
              ("l", pymupdf.Point(10, 0), pymupdf.Point(10, 10)),
              ("l", pymupdf.Point(10, 10), pymupdf.Point(0, 10)),
              ("l", pymupdf.Point(0, 10), pymupdf.Point(0, 0))]
    grey = {"items": square, "dashes": "[ 4 4 ] 0", "color": (0.44, 0.42, 0.44)}
    teal = {"items": square, "dashes": "[ 8 8 ] 0", "color": (0.0, 0.5, 0.5)}
    solid = {"items": square, "dashes": "[] 0", "color": (0.0, 0.0, 0.0)}
    assert len(hidden_loops([grey])) == 1
    assert hidden_loops([teal]) == []
    assert hidden_loops([solid]) == []


def test_the_dashed_copy_closes_where_the_solid_one_does_not():
    """K323's first P1324: solid strokes do not close, dashed ones do."""
    pg, _idx, _layout = page(K323)
    win = (1348.0, 1370.0, 1398.0, 1412.0)
    paths = pg.get_drawings()

    def inside(s):
        return all(win[0] <= x <= win[2] and win[1] <= y <= win[3]
                   for x, y in s)

    solid = [p for p in paths
             if (p.get("dashes") or "[] 0").startswith("[]")
             and (p.get("color") is None or max(p["color"]) < 0.2)]
    plate = (round(P1324_MM[0]), round(P1324_MM[1]))

    walked_solid = [loop for loop in closed_loops(
        [s for s in segments(solid) if inside(s)])
        if tuple(round(v) for v in mm(loop)) == plate]
    assert walked_solid == [], (
        "the solid strokes should not close round P1324 - its far edge stops "
        "either side of where the bracket crosses it")

    walked_hidden = [loop for loop in hidden_loops(paths, win)
                     if tuple(round(v) for v in mm(loop)) == plate]
    assert len(walked_hidden) == 1


def test_the_pools_are_not_pooled():
    """Chaining solid and dashed together closes neither."""
    pg, _idx, _layout = page(K323)
    win = (1348.0, 1370.0, 1398.0, 1412.0)
    paths = pg.get_drawings()

    def inside(s):
        return all(win[0] <= x <= win[2] and win[1] <= y <= win[3]
                   for x, y in s)

    plate = (round(P1324_MM[0]), round(P1324_MM[1]))
    both = [s for s in segments(paths) if inside(s)]
    assert [loop for loop in closed_loops(both)
            if tuple(round(v) for v in mm(loop)) == plate] == []


def test_k323_draws_all_six_packers():
    """Three in the Bovenaanzicht, three in the Onderaanzicht, six on edge."""
    pg, _idx, layout = page(K323)
    paths = pg.get_drawings()
    faces = {}
    for kind in ("TOP", "BOTTOM"):
        view = next((v for v in layout.views if v.kind == kind and v.bbox),
                    None)
        assert view is not None, f"K323 has no {kind} view"
        faces[kind] = [r for r in plates_drawn_hidden(paths, view.bbox)
                       if abs(r.w / K323_SCALE - P1324_MM[0]) <= 1.2
                       and abs(r.h / K323_SCALE - P1324_MM[1]) <= 1.2]
    assert len(faces["TOP"]) == 3
    assert len(faces["BOTTOM"]) == 3
    # The same three stations seen from either side.
    assert ([round(r.x0, 1) for r in sorted(faces["TOP"], key=lambda r: r.x0)]
            == [round(r.x0, 1)
                for r in sorted(faces["BOTTOM"], key=lambda r: r.x0)])


def test_the_plate_on_edge_is_too_thin_for_a_rectangle_floor():
    """15 mm is 2.4 pt: a 3 pt floor throws away the view that says which face."""
    pg, _idx, layout = page(K323)
    elev = next(v for v in layout.views if v.kind == "FRONT")
    paths = pg.get_drawings()
    on_edge = [r for r in plates_drawn_hidden(paths, elev.bbox)
               if abs(r.w / K323_SCALE - P1324_MM[0]) <= 1.2
               and abs(r.h / K323_SCALE - 15.0) <= 1.2]
    assert len(on_edge) == 6
    assert all(r.h < 3.0 for r in on_edge)
    assert plates_drawn_hidden(paths, elev.bbox, min_pt=3.0) != \
        plates_drawn_hidden(paths, elev.bbox)


def test_a_hidden_outline_is_marked_as_one():
    pg, _idx, layout = page(K323)
    elev = next(v for v in layout.views if v.kind == "FRONT")
    got = plates_drawn_hidden(pg.get_drawings(), elev.bbox)
    assert got and all(r.hidden for r in got)
    assert RectCandidate(0.0, 0.0, 1.0, 1.0, []).hidden is False


# -- the row that dates an outline ---------------------------------------

def test_the_row_with_a_tick_at_the_outline_wins():
    far = OrdinateChain(ticks=[(0.0, 0.0), (1325.0, 1009.8), (3325.0, 1816.3)],
                        scale=0.8, row_y=209.5)
    near = OrdinateChain(ticks=[(0.0, 0.0), (2325.0, 1415.0)],
                         scale=0.8, row_y=931.5)
    assert chain_at([far, near], 1415.0) is near
    assert chain_at([far, near], 1009.8) is far
    assert chain_at([], 100.0) is None
    assert chain_at([None], 100.0) is None


def test_c10_reads_its_three_f7_on_the_printed_grid():
    """1325, 2325, 3325 - each a printed ordinate with its tick at the plate."""
    pg, idx, _layout = page("Merk C10 - MERK.pdf")
    scale = 0.8024745221567795
    chains = find_ordinate_chains(idx.lines, idx.texts, scale, 6668.0)
    # The three F7 outlines, by the page x the reader finds them at.
    for page_x, want in ((1009.77, 1325.0), (1415.02, 2325.0),
                         (1816.26, 3325.0)):
        row = chain_at(chains, page_x)
        assert row is not None
        got, _basis = row.to_mm(page_x)
        assert abs(got - want) <= 0.5, f"{page_x} read {got}, printed {want}"
    # And the first row on the sheet is the one that gets the middle wrong.
    assert abs(chains[1].to_mm(1415.02)[0] - 2825.0) <= 1.0


# -- a view that draws a piece dashed is looking through the steel --------

def test_a_hidden_outline_speaks_for_the_far_side():
    """The underside draws P1308 through the member; it is still one plate."""
    from src.ordinate_placement import _draws, _LongView

    under = _LongView("BOTTOM", 1, 1.0, (1, -1.0),
                      (0.0, 0.0, 100.0, 100.0), 50.0, [])
    solid = RectCandidate(10.0, 10.0, 20.0, 20.0, [])
    dashed = RectCandidate(10.0, 10.0, 20.0, 20.0, [], hidden=True)
    above = (26.0, 140.0)          # a plate wholly on the far side

    assert not _draws([(under, solid)], *above, {1})
    assert _draws([(under, dashed)], *above, {1})
    # With only one view across that axis it draws everything either way.
    assert _draws([(under, solid)], *above, set())


def test_k323_reads_its_base_plate_stiffener_as_one_piece():
    """P1308 is drawn solid in the elevation and dashed in the Onderaanzicht."""
    pg, _idx, layout = page(K323)
    paths = pg.get_drawings()
    under = next(v for v in layout.views if v.kind == "BOTTOM")
    edge_on = [r for r in plates_drawn_hidden(paths, under.bbox)
               if abs(r.w / K323_SCALE - 200.0) <= 1.2
               and abs(r.h / K323_SCALE - 10.0) <= 1.2]
    assert len(edge_on) == 1
    assert edge_on[0].hidden


# -- one edge, two inks ---------------------------------------------------

def _rect(x0, y0, x1, y1, pieces, tol=0.0):
    """A rectangle whose edges are cut into stretches with alternating ink."""
    out = []
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    for (ax, ay), (bx, by) in zip(corners, corners[1:]):
        for i in range(pieces):
            t0, t1 = i / pieces, (i + 1) / pieces
            out.append({
                "items": [("l",
                           pymupdf.Point(ax + (bx - ax) * t0,
                                         ay + (by - ay) * t0),
                           pymupdf.Point(ax + (bx - ax) * t1,
                                         ay + (by - ay) * t1))],
                "dashes": "[] 0" if i % 2 == 0 else "[ 4 4 ] 0",
                "color": (0.0, 0.0, 0.0) if i % 2 == 0 else (0.44, 0.42, 0.44),
            })
    return out


def test_an_edge_carries_on_through_a_change_of_ink():
    """Neither pool closes it; following the edge through the change does."""
    from src.outline_trace import loops_across_an_ink_change

    paths = _rect(0.0, 0.0, 100.0, 60.0, pieces=3)
    solid = [p for p in paths if p["dashes"] == "[] 0"]
    assert closed_loops(segments(solid)) == []
    assert hidden_loops(paths) == []
    got = loops_across_an_ink_change(paths)
    assert len(got) == 1
    assert box(got[0]) == (0.0, 0.0, 100.0, 60.0)


def test_two_stretches_of_one_ink_are_two_strokes():
    """A tail of the same ink off a corner must not be swallowed."""
    from src.outline_trace import _joined_across_the_ink_change

    inked = [((0.0, 0.0), (10.0, 0.0), "solid"),
             ((10.0, 0.0), (20.0, 0.0), "hidden"),
             ((20.0, 0.0), (30.0, 0.0), "solid"),
             ((30.0, 0.0), (33.0, 0.0), "solid")]     # the tail
    runs = sorted(tuple(r) for r in _joined_across_the_ink_change(inked))
    assert runs == [((0.0, 0.0), (30.0, 0.0)), ((30.0, 0.0), (33.0, 0.0))]


def test_k323_closes_its_three_stub_plates():
    """429 x 465, 441 x 465 and 352 x 465, each drawn solid-dashed-solid."""
    from src.ordinate_placement import plates_drawn_across_an_ink_change

    pg, _idx, layout = page(K323)
    elev = next(v for v in layout.views if v.kind == "FRONT")
    got = plates_drawn_across_an_ink_change(pg.get_drawings(), elev.bbox)
    sizes = sorted((round(r.w / K323_SCALE), round(r.h / K323_SCALE),
                    round(r.x0, 1)) for r in got)
    for want in ((429, 465, 1339.0), (441, 465, 1837.2), (352, 465, 2337.3)):
        assert any(abs(w - want[0]) <= 1 and abs(h - want[1]) <= 1
                   and abs(x - want[2]) <= 0.2 for w, h, x in sizes), want
    # Not hidden: the elevation draws them solid for part of their run.
    assert all(not r.hidden for r in got)


def test_the_solid_walk_alone_cannot_close_a_stub_plate():
    pg, _idx, _layout = page(K323)
    win = (1833.0, 928.0, 1912.0, 1010.0)
    solid = [p for p in pg.get_drawings()
             if (p.get("dashes") or "[] 0").startswith("[]")
             and (p.get("color") is None or max(p["color"]) < 0.2)]
    segs = [s for s in segments(solid)
            if all(win[0] <= x <= win[2] and win[1] <= y <= win[3]
                   for x, y in s)]
    assert [lp for lp in closed_loops(segs)
            if round((box(lp)[2] - box(lp)[0]) / K323_SCALE) == 441] == []


# -- an edge drawn twice over part of its length --------------------------

def test_the_walk_tries_the_other_way_out_of_a_corner():
    """A short run lying along a longer one from the same corner.

    Greedy chaining takes one of them and whether anything closes is then a
    coin toss. Both shapes occur: on K323's cleat the short run is the same
    edge drawn twice and must be stepped over, on K352's P1322 it *is* the
    plate's side and must be taken.
    """
    from src.outline_trace import closed_loops_backtracking

    square = [[(0.0, 0.0), (100.0, 0.0)],
              [(100.0, 0.0), (100.0, 60.0)],
              [(100.0, 60.0), (0.0, 60.0)],
              [(0.0, 60.0), (0.0, 0.0)]]
    decoy = [(0.0, 0.0), (0.0, 140.0)]        # a longer edge from one corner

    # Offered first, the decoy is what a greedy walk takes.
    got = closed_loops_backtracking([decoy] + square)
    assert len(got) == 1
    xs = [p[0] for p in got[0]]
    ys = [p[1] for p in got[0]]
    assert (min(xs), min(ys), max(xs), max(ys)) == (0.0, 0.0, 100.0, 60.0)


def test_a_start_that_closes_nothing_consumes_nothing():
    """Greedy chaining spends strokes on a chain that never closes."""
    from src.outline_trace import closed_loops_backtracking

    stray = [(-50.0, 0.0), (0.0, 0.0)]
    square = [[(0.0, 0.0), (100.0, 0.0)],
              [(100.0, 0.0), (100.0, 60.0)],
              [(100.0, 60.0), (0.0, 60.0)],
              [(0.0, 60.0), (0.0, 0.0)]]
    assert len(closed_loops_backtracking([stray] + square)) == 1


def test_a_loop_does_not_pass_through_the_same_corner_twice():
    """A part's outline is a simple closed curve.

    K352 draws P1321 against the side of an IPE300 bracket, the two sharing
    an edge. The walk went down the bracket's own 310 mm edge, turned back
    up the plate's, round three of the plate's sides, returned to the corner
    it had started from and carried on round the bracket - closing an honest
    513 x 310 outline with the plate's edges spliced into it as a spur. The
    plate's strokes were then spent and it closed nothing.
    """
    from src.outline_trace import closed_loops_backtracking

    # Two rectangles sharing the edge x = 100, drawn as the sheet draws them:
    # the bracket's side runs the full height, the plate's only part of it.
    bracket = [[(100.0, 0.0), (100.0, 300.0)],
               [(100.0, 300.0), (400.0, 300.0)],
               [(400.0, 300.0), (400.0, 0.0)],
               [(400.0, 0.0), (100.0, 0.0)]]
    plate = [[(100.0, 100.0), (100.0, 300.0)],
             [(100.0, 300.0), (0.0, 300.0)],
             [(0.0, 300.0), (0.0, 100.0)],
             [(0.0, 100.0), (100.0, 100.0)]]
    got = closed_loops_backtracking(bracket + plate)
    boxes = sorted(box(lp) for lp in got)
    assert boxes == [(0.0, 100.0, 100.0, 300.0), (100.0, 0.0, 400.0, 300.0)]


def test_an_edge_lying_inside_a_longer_one_is_kept():
    """Every cleat's top edge runs along the member's own face."""
    from src.outline_trace import _joined_across_the_ink_change

    inked = [((0.0, 0.0), (900.0, 0.0), "solid"),    # the member's face
             ((400.0, 0.0), (500.0, 0.0), "hidden")]  # a cleat's top edge
    runs = sorted(tuple(r) for r in _joined_across_the_ink_change(inked))
    assert runs == [((0.0, 0.0), (900.0, 0.0)),
                    ((400.0, 0.0), (500.0, 0.0))]


def test_k323_draws_all_twenty_nine_cleats():
    """15 on the upper face, 14 on the lower - the sheet's own count."""
    from src.ordinate_placement import (chain_at, find_ordinate_chains,
                                        member_band, plates_on_the_member_face,
                                        plates_drawn_across_an_ink_change,
                                        plates_drawn_hidden, _match)
    from src.geometry_reconstruct import rectangles_by_view

    pg, idx, layout = page(K323)
    paths = pg.get_drawings()
    chains = find_ordinate_chains(idx.lines, idx.texts, K323_SCALE, 11650.0)
    elev = next(v for v in layout.views if v.kind == "FRONT")
    band = member_band(idx.lines, K323_SCALE, 250.0, elev.bbox,
                       avoid_y=[c.row_y for c in chains])
    rects = ([r for rs in rectangles_by_view(idx, layout).values() for r in rs
              if elev.bbox[0] <= r.x0 and r.x1 <= elev.bbox[2]
              and elev.bbox[1] <= r.y0 and r.y1 <= elev.bbox[3]]
             + plates_on_the_member_face(idx.lines, band, elev.bbox)
             + plates_drawn_hidden(paths, elev.bbox)
             + plates_drawn_across_an_ink_change(paths, elev.bbox))
    rows: dict[float, set] = {}
    for r in rects:
        if not _match(r, K323_SCALE, 100.0, 60.0):
            continue
        row = chain_at(chains, r.x0)
        if row is None:
            continue
        rows.setdefault(round(r.y0, 1), set()).add(round(row.to_mm(r.x0)[0]))
    upper, lower = sorted(rows)
    assert len(rows[upper]) == 15
    assert len(rows[lower]) == 14
    assert 5760 in rows[lower], "the cleat P1329 covers the corner of"
    assert 10060 not in rows[lower], "that position carries a P1497, not a cleat"


# -- the view that counts pieces -----------------------------------------

def test_an_outline_no_counting_view_drew_is_not_a_piece():
    """C11 draws P16's cap edge-on where it cannot be told from an F54."""
    from src.pipeline import run

    proj, _diag = run(sheet("Merk C11 - MERK.pdf"))
    parts = {p.part_mark: p for p in proj.sheets[0].assemblies[0].parts}
    f54 = parts["F54"]
    assert f54.placement_status == "VALIDATED_FROM_ORDINATE_CHAIN"
    assert sorted(round(p[0], 1) for p in f54.instance_placements) == \
        [1470.1, 1470.1, 3470.1, 3470.1]
    # And the strip that used to be counted as a fifth F54 is the cap's own,
    # read from its outline rather than from the plane that cuts it.
    assert round(parts["P16"].instance_placements[0][0], 1) == 3337.0
