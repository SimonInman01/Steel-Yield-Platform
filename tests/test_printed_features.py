"""Holes read from what the sheet prints, with nothing measured.

A scale exists so that something can be measured, and a fabrication drawing is
written to make measuring unnecessary. These six sheets are where the two meet:
their views are broken, so nothing along them *may* be measured, and the band
search that needs a scale refuses them. AN1 prints all four of its stations as
running ordinates, its diameter as a callout and its edge distance as a number,
and delivered bare stock anyway.

What the route may not do is fill a gap with a measurement. Where the sheet does
not say, it says nothing - a hole in the wrong place is worse than a hole nobody
placed, because the missing one is visible.
"""

from __future__ import annotations

import pytest

from src.fabrication_schema import ProfileDef
from src.printed_features import (across_from_printed, hole_rows,
                                  printed_diameter, view_of_row)


class _Circle:
    def __init__(self, cx, cy, r, ident="c"):
        self.cx, self.cy, self.r, self.id = cx, cy, r, ident


class _Text:
    def __init__(self, text, cx=0.0, cy=0.0, vertical=False):
        self.text, self.cx, self.cy, self.vertical = text, cx, cy, vertical


class _Idx:
    def __init__(self, circles=(), texts=()):
        self.circles, self.texts = list(circles), list(texts)


# -- finding the holes on the sheet ---------------------------------------

def test_a_hole_drawn_twice_is_one_hole():
    """A sheet commonly strokes each hole twice. Counted twice, the row never
    matches the chain and the whole reading is refused."""
    idx = _Idx([_Circle(100, 500, 14.44), _Circle(100, 500, 14.44),
                _Circle(200, 500, 14.44), _Circle(200, 500, 14.44)])
    assert [len(r) for r in hole_rows(idx)] == [2]


def test_the_projection_symbol_is_not_a_hole():
    """AN1's title block holds two circles of its own. They are not Ø18."""
    idx = _Idx([_Circle(100, 500, 14.44), _Circle(200, 500, 14.44),
                _Circle(300, 500, 14.44), _Circle(400, 500, 14.44),
                _Circle(3283, 2196, 8.83), _Circle(3283, 2196, 6.62)])
    rows = hole_rows(idx)
    assert [len(r) for r in rows] == [4]


def test_the_projection_symbol_is_refused_even_at_the_sheets_hole_radius():
    """Its outer circle is drawn at 8.83 pt, which is exactly the hole radius on
    these sheets. B16 read it as a row of one, and five sheets with no holes at
    all had it as their *dominant* radius - the symbol became the hole pattern.
    The title block is where it lives, and no part is drawn there."""
    title_block = (40.0, 2047.0, 3330.0, 2344.0)
    idx = _Idx([_Circle(100, 500, 8.83), _Circle(200, 500, 8.83),
                _Circle(3283, 2196, 8.83), _Circle(3283, 2196, 6.62)])
    assert [len(r) for r in hole_rows(idx, title_block)] == [2]


def test_a_sheet_whose_only_circles_are_the_symbol_has_no_holes():
    """B10, B43, P1, SP6 and SP8. Nothing else on the sheet is round, so the
    symbol won the dominant-radius vote unopposed."""
    title_block = (40.0, 2047.0, 3330.0, 2344.0)
    idx = _Idx([_Circle(3283, 2196, 8.83), _Circle(3283, 2196, 6.62)])
    assert hole_rows(idx, title_block) == []


def test_a_hole_outside_the_excluded_region_is_untouched():
    title_block = (40.0, 2047.0, 3330.0, 2344.0)
    idx = _Idx([_Circle(100, 500, 10.0), _Circle(200, 500, 10.0)])
    assert [len(r) for r in hole_rows(idx, title_block)] == [2]


def test_holes_at_different_heights_are_different_rows():
    idx = _Idx([_Circle(100, 500, 10.0), _Circle(200, 500, 10.0),
                _Circle(100, 900, 10.0), _Circle(200, 900, 10.0)])
    assert [len(r) for r in hole_rows(idx)] == [2, 2]


def test_a_sheet_with_no_circles_has_no_rows():
    assert hole_rows(_Idx()) == []


# -- which view, and so which face ----------------------------------------

def test_a_row_belongs_to_the_first_label_below_it():
    """A view sits above its own label. AN1's holes at 1309 fall between the
    plan's label at 1153 and the elevation's at 1643, so they are the
    elevation's."""
    idx = _Idx(texts=[_Text("Bovenaanzicht", cy=1153.0),
                      _Text("Vooraanzicht", cy=1643.0)])
    row = [_Circle(415, 1309, 14.44), _Circle(544, 1309, 14.44)]
    assert view_of_row(row, idx) == "FRONT"


def test_a_row_under_the_plan_belongs_to_the_plan():
    idx = _Idx(texts=[_Text("Bovenaanzicht", cy=1153.0),
                      _Text("Vooraanzicht", cy=1643.0)])
    row = [_Circle(415, 1040, 14.44)]
    assert view_of_row(row, idx) == "TOP"


def test_labels_are_read_from_the_sheet_not_from_the_built_views():
    """On these sheets the view carrying the holes is the one the geometry
    search failed to build - AN1's elevation is broken, so its label falls
    outside the frame that search settled on. The text is there regardless."""
    idx = _Idx(texts=[_Text("Vooraanzicht", cy=1643.0)])
    assert view_of_row([_Circle(400, 1300, 10.0)], idx) == "FRONT"


def test_a_row_with_no_label_below_it_says_nothing():
    idx = _Idx(texts=[_Text("Bovenaanzicht", cy=100.0)])
    assert view_of_row([_Circle(400, 1300, 10.0)], idx) is None


# -- across the face ------------------------------------------------------

def test_half_the_face_span_is_the_centreline():
    """AN1's 35 means nothing until it is known to be half of a 70 mm leg."""
    across, basis = across_from_printed([35.0, 80.0, 160.0], span_mm=70.0)
    assert across == pytest.approx(35.0)
    assert basis == "CENTRELINE_OF_THE_FACE"


def test_b17_reads_the_same_way_on_a_ninety_leg():
    across, _basis = across_from_printed([45.0, 40.0, 100.0], span_mm=90.0)
    assert across == pytest.approx(45.0)


def test_one_printed_distance_inside_the_face_is_an_edge_distance():
    across, basis = across_from_printed([25.0], span_mm=150.0)
    assert across == pytest.approx(25.0)
    assert basis == "PRINTED_EDGE_DISTANCE"


def test_two_candidate_edge_distances_are_refused():
    """Ambiguity is not resolved by picking one. It is reported."""
    across, basis = across_from_printed([25.0, 40.0], span_mm=150.0)
    assert across is None
    assert basis == "NO_UNAMBIGUOUS_PRINTED_EDGE_DISTANCE"


def test_an_unknown_face_span_places_nothing():
    across, basis = across_from_printed([35.0], span_mm=None)
    assert across is None
    assert basis == "FACE_SPAN_UNKNOWN"


# -- across, when there is more than one row ------------------------------
#
# The centreline answers for one row of holes and silently ruins two. B46 has
# two rows of ten down a 300 mm web; placed on the centreline they came out as
# one row of ten with every hole drawn twice, which reads as a complete part.


def _col(cx, *pairs):
    return [_Text(str(v), cx=cx, cy=cy, vertical=True) for cy, v in pairs]


def test_a_gauge_chain_closing_on_the_span_gives_a_station_per_row():
    """150 | 80 | 70 down a 300 mm web: rows at 150 and 70 from the bottom,
    ordered top-down to match the rows as they are drawn."""
    from src.printed_features import across_chains

    texts = _col(717.6, (1122.5, 150), (1184.0, 80), (1265.3, 70))
    assert across_chains(texts, 300.0) == [[150.0, 70.0]]


def test_the_gauge_chain_is_read_from_the_bottom_like_the_measured_route():
    """An asymmetric chain read from the wrong edge puts both rows 80 mm out and
    nothing in the output says so."""
    from src.printed_features import across_chains

    texts = _col(100.0, (10.0, 40), (20.0, 80), (30.0, 180))
    assert across_chains(texts, 300.0) == [[260.0, 180.0]]


def test_the_chain_is_repeated_once_per_broken_segment_and_that_is_fine():
    """B46 prints its gauge beside every one of nine segments."""
    from src.printed_features import across_chains

    texts = (_col(717.6, (1122.5, 150), (1184.0, 80), (1265.3, 70))
             + _col(757.7, (1122.5, 150), (1184.0, 80), (1265.3, 70)))
    assert across_chains(texts, 300.0) == [[150.0, 70.0], [150.0, 70.0]]


def test_a_column_that_does_not_close_on_the_span_is_not_a_gauge_chain():
    """Numerals happening to share a column say nothing."""
    from src.printed_features import across_chains

    texts = _col(717.6, (1122.5, 495), (1184.0, 80), (1265.3, 920))
    assert across_chains(texts, 300.0) == []


def test_horizontal_text_is_not_a_gauge_chain():
    """The along-member chain shares the sheet and sums to the member length, not
    the face span - but on a short member the two can be close."""
    from src.printed_features import across_chains

    texts = [_Text(str(v), cx=100.0, cy=cy) for cy, v in
             ((1122.5, 150), (1184.0, 80), (1265.3, 70))]
    assert across_chains(texts, 300.0) == []


def test_an_unknown_span_reads_no_gauge():
    from src.printed_features import across_chains

    assert across_chains(_col(100.0, (10, 150), (20, 80), (30, 70)), None) == []


def test_one_row_needs_no_gauge_chain():
    """Two segments cannot describe an interior row, and a single row is
    dimensioned to the centreline anyway."""
    from src.printed_features import across_chains

    assert across_chains(_col(100.0, (10, 150), (20, 150)), 300.0) == []


# -- the diameter ---------------------------------------------------------

def test_the_diameter_comes_from_the_callout():
    assert printed_diameter([_Text("Ø18"), _Text("6125")]) == 18.0


def test_the_commonest_callout_wins():
    assert printed_diameter([_Text("Ø22"), _Text("Ø22"), _Text("Ø18")]) == 22.0


def test_no_callout_falls_back_to_the_sheet_default():
    assert printed_diameter([_Text("6125")], default=20.0) == 20.0
    assert printed_diameter([_Text("6125")]) is None


# -- the printed station over the measured one ----------------------------
#
# Two readings of the same hole. The measurement knows *which* holes there are -
# it finds every bolt group on the sheet, where a printed chain answers for the
# one it dimensions - and the printed number is what the detailer wrote, so it
# is what the hole is at. Neither reading is dropped for the other: the measured
# set stands and its stations are corrected in place.


class _Hole:
    def __init__(self, x, status="ORDINATE_CHAIN_TRUE_SCALE"):
        self.x_mm, self.coordinate_status = x, status


def test_a_station_that_agrees_is_corrected_to_the_printed_value():
    """79.998 and 80 are the same hole, and only one of them can drift."""
    from src.printed_features import adopt_printed_stations

    holes = [_Hole(79.998), _Hole(160.002)]
    report = adopt_printed_stations(holes, [[80.0, 160.0]])
    assert [h.x_mm for h in holes] == [80.0, 160.0]
    assert report["corrected"] == 2
    assert {h.coordinate_status for h in holes} == {"PRINTED_STATION_CORROBORATED"}


def test_a_station_already_exact_is_still_recorded_as_corroborated():
    """Nothing moved, but the reading is now backed by the sheet and not only by
    a measurement - which is the difference that matters at release."""
    from src.printed_features import adopt_printed_stations

    holes = [_Hole(80.0)]
    report = adopt_printed_stations(holes, [[80.0]])
    assert (report["corrected"], report["agreed"]) == (0, 1)
    assert holes[0].coordinate_status == "PRINTED_STATION_CORROBORATED"


def test_a_hole_the_chain_does_not_answer_for_is_left_alone():
    """The second bolt group. Snapping it to the nearest printed station would
    move a hole 400 mm to a dimension that was never about it."""
    from src.printed_features import adopt_printed_stations

    holes = [_Hole(79.998), _Hole(480.0)]
    report = adopt_printed_stations(holes, [[80.0, 160.0]])
    assert [h.x_mm for h in holes] == [80.0, 480.0]
    assert holes[1].coordinate_status == "ORDINATE_CHAIN_TRUE_SCALE"
    assert report["left"] == 1


def test_no_printed_chain_changes_nothing():
    """A sheet whose stations were never found reads exactly as it did before."""
    from src.printed_features import adopt_printed_stations

    holes = [_Hole(79.998), _Hole(160.002)]
    report = adopt_printed_stations(holes, [])
    assert [h.x_mm for h in holes] == [79.998, 160.002]
    assert report["left"] == 2


def test_no_hole_is_added_or_dropped():
    """The constraint the whole merge stands on. Preferring the printed reading
    outright was tried and cost sixty-two holes across the set."""
    from src.printed_features import adopt_printed_stations

    holes = [_Hole(79.998), _Hole(480.0), _Hole(None)]
    report = adopt_printed_stations(holes, [[80.0, 160.0, 240.0, 320.0]])
    assert len(holes) == 3
    assert (report["corrected"] + report["agreed"]
            + report["left"] + report["unplaced"]) == len(holes)


def test_a_hole_with_no_station_is_not_given_one():
    """B48's stranded holes have no station at all. A printed chain nearby is not
    an answer for them - it would place a hole nobody placed."""
    from src.printed_features import adopt_printed_stations

    holes = [_Hole(None, "MEMBER_X_DATUM_UNRESOLVED")]
    report = adopt_printed_stations(holes, [[80.0]])
    assert holes[0].x_mm is None
    assert holes[0].coordinate_status == "MEMBER_X_DATUM_UNRESOLVED"
    assert report["unplaced"] == 1


def test_the_tolerance_is_the_width_of_a_measurement_error_not_a_pitch():
    """Two mm apart is not the same hole. At a 1.5 mm tolerance it stays where it
    was measured and is reported, rather than being quietly moved."""
    from src.printed_features import adopt_printed_stations

    holes = [_Hole(82.0)]
    report = adopt_printed_stations(holes, [[80.0]])
    assert holes[0].x_mm == 82.0
    assert report["left"] == 1


# -- drawing-backed -------------------------------------------------------

from .conftest import B50_PDF  # noqa: E402

_PLOTFILES = B50_PDF.parent
AN1 = _PLOTFILES / "Merk AN1 - MERK.pdf"


@pytest.mark.skipif(not AN1.is_file(), reason="AN1 reference PDF not available")
def test_an1_reads_every_hole_from_the_printed_dimensions():
    """L70/7 x 6125, four Ø18 on the leg centreline at 80, 160, 5965 and 6045 -
    every one of them a printed running ordinate, on a view that may not be
    measured."""
    from src.pipeline import run

    project, diag = run(AN1)
    main = project.sheets[0].assemblies[0].main_part
    holes = main.features.holes
    # Exactly the printed numbers, not a measurement that rounds to them.
    assert [h.x_mm for h in holes] == [80.0, 160.0, 5965.0, 6045.0]
    assert {h.diameter_mm for h in holes} == {18.0}
    assert {h.face for h in holes} == {"v"}
    assert all(h.y_mm == pytest.approx(35.0, abs=0.01)
               for h in holes)                      # half of the 70 mm leg
    assert diag["view_breaks"]["shortened"] is True
    # Found by measuring - fixing the frame let AN1's elevation be built at all,
    # so the measuring route ran - and then corrected to the printed station it
    # agreed with. Preferring the printed reading *instead* was tried and cost
    # four holes on B32 and B38, where the chain answers for one bolt group and
    # the measurement had found two; losing geometry is the worse error. So the
    # two are merged rather than one replacing the other: measurement says which
    # holes there are, the sheet says where they sit.
    assert {h.coordinate_status for h in holes} == {"PRINTED_STATION_CORROBORATED"}


B46 = _PLOTFILES / "Merk B46 - MERK.pdf"
B13 = _PLOTFILES / "Merk B13 - MERK.pdf"


@pytest.mark.skipif(not B46.is_file(), reason="B46 reference PDF not available")
def test_b46_reads_twenty_web_holes_off_a_broken_elevation():
    """Five bolt groups down an IPE300, each in its own broken segment, so not
    one of them may be measured. The sheet prints both chains: 495 | 80 | 920 |
    ... | 945 along the member and 150 | 80 | 70 down the web.

    Two things had to give before this read. The along chain sums to 5520
    against a printed 5519 - eleven segments each rounded to the millimetre -
    and a flat half-millimetre closure refused it outright. Then both rows were
    placed on the web centreline, which is the right answer for one row and puts
    twenty holes into ten positions when there are two.
    """
    from src.pipeline import run

    project, _diag = run(B46)
    main = project.sheets[0].assemblies[0].main_part
    holes = main.features.holes
    assert len(holes) == 20
    assert sorted({h.x_mm for h in holes}) == [495.0, 575.0, 1495.0, 1575.0,
                                               2495.0, 2575.0, 3495.0, 3575.0,
                                               4495.0, 4575.0]
    assert sorted({h.y_mm for h in holes}) == [70.0, 150.0]   # 150 | 80 | 70
    assert {h.diameter_mm for h in holes} == {22.0}
    assert {h.face for h in holes} == {"v"}


@pytest.mark.skipif(not B13.is_file(), reason="B13 reference PDF not available")
def test_b13_draws_eight_holes_and_owes_four():
    """Both end sections show the same plate. F34 is scheduled twice and placed
    at both ends, so its four holes are drawn twice and modelled once - eight on
    the sheet, four on the part. Counting the drawn circles against the part
    made five sheets look four holes short when every one of them was complete.
    """
    import pymupdf

    from src.pdf_layout import build_layout
    from src.pdf_vector import extract
    from src.pipeline import run

    idx = extract(pymupdf.open(B13)[0])
    drawn = sum(len(r) for r in hole_rows(idx, build_layout(idx).title_block))
    assert drawn == 8

    project, _diag = run(B13)
    plate = next(p for _a, p in project.all_parts() if p.part_mark == "F34")
    assert len(plate.features.holes) == 4
    assert len(plate.instance_placements) == 2
    assert drawn == len(plate.features.holes) * len(plate.instance_placements)


# -- a scale nobody needed ------------------------------------------------

@pytest.mark.skipif(not AN1.is_file(), reason="AN1 reference PDF not available")
def test_an1_reports_nothing_about_a_scale_it_never_needed():
    """It came out fully read - four holes, every station printed - and still
    carried a blocker saying the sheet had failed. A missing scale only costs
    something if something needed measuring, and on a broken view nothing may be
    measured in any case."""
    from src.pipeline import run

    project, _diag = run(AN1)
    assert not [b for b in project.blockers if b.startswith("SCALE_UNRESOLVED")]
    # Its scale resolves now that the frame no longer cuts the elevation off, so
    # there is no blocker left to downgrade. The point stands either way: the
    # sheet reads completely and says nothing about having failed.
    assert [b.split(":")[0].split("(")[0].strip() for b in project.blockers] == [
        "DRAWING_REVISION_UNKNOWN", "DRAWING_STATUS_UNKNOWN",
        "EXECUTION_CLASS_UNRESOLVED"]


@pytest.mark.skipif(not B50_PDF.is_file(), reason="B50 reference PDF not available")
def test_a_sheet_that_did_resolve_its_scale_says_nothing_about_needing_one():
    from src.pipeline import run

    project, _diag = run(B50_PDF)
    assert not any(w.startswith("SCALE_NOT_NEEDED") for w in project.warnings)
