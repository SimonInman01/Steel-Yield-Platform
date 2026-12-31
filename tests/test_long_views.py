"""The sheet draws more than two long views, and the third one carries steel.

Five of the six column sheets in the corpus print a ``Vooraanzicht``, a
``Bovenaanzicht`` and an ``Onderaanzicht``, and only the first two were ever
read. K352 draws 28 of its 30 P1468 lugs in the underside view, labelled, and
placed twelve of them off the thin edge-on strips the elevation shows.

Reading the third view is most of the work here; the rest is what reading it
exposes. A top view and a bottom view are one drawing seen twice, so an
outline in each is one plate and not two. Their boxes overlap, so an outline
has to belong to one view and a member band to one view. And a band found
from an ordinate chain row is not the member at all.
"""

from __future__ import annotations

import pytest

from src.fabrication_schema import Assembly, Part, ProfileDef
from src.geometry_reconstruct import RectCandidate
from src.ordinate_placement import (OrdinateChain, _across, _assign_rects,
                                    _draws, _long_views, _mm, _opposed,
                                    member_band, place_plates)

SCALE = 1.0                                   # 1 pt per mm keeps the sums plain
SIZE = 250.0                                  # a KK250/8 column, drawn flat

#: Three views stacked down the page, each 250 mm of member with room around
#: it for what projects: the plan on top, the elevation under it, the
#: underside below that.
PLAN = (0.0, 0.0, 6000.0, 600.0)
ELEV = (0.0, 600.0, 6000.0, 1200.0)
BOTTOM = (0.0, 1200.0, 6000.0, 1800.0)
PLAN_MID, ELEV_MID, BOTTOM_MID = 300.0, 900.0, 1500.0


class _Line:
    def __init__(self, x0, y0, x1, y1, is_contour=True):
        self.x0, self.y0, self.x1, self.y1 = x0, y0, x1, y1
        #: Black is the part; every annotation has its own colour.
        self.is_contour = is_contour


def _member_lines(*mids):
    """The two long parallels a section size apart, in each view named."""
    out = []
    for mid in mids:
        out.append(_Line(0.0, mid - SIZE / 2, 6000.0, mid - SIZE / 2))
        out.append(_Line(0.0, mid + SIZE / 2, 6000.0, mid + SIZE / 2))
    return out


def _chain():
    return OrdinateChain(ticks=[(0.0, 0.0), (6000.0, 6000.0)], scale=SCALE,
                         row_y=1500.0)


def _column():
    p = Part(part_mark="Pr2032", assembly_mark="K352", part_type="MAIN_MEMBER",
             profile=ProfileDef(designation="KK250/8", resolved=True,
                                depth_mm=SIZE, width_mm=SIZE))
    p.manufacturing_length_mm = 6000.0
    return p


def _lug(mark="P1468", qty=2):
    """K352's P1468: a 15 mm plate, 60 wide, 105 long, under the column."""
    p = Part(part_mark=mark, assembly_mark="K352", part_type="PLATE")
    p.thickness_mm, p.width_mm, p.manufacturing_length_mm = 15.0, 60.0, 105.0
    p.quantity_per_assembly = qty
    return p


def _assembly(*parts):
    return Assembly(assembly_mark="K352", parts=[_column(), *parts])


def _views(*names):
    boxes = {"PLAN": PLAN, "ELEVATION": ELEV, "BOTTOM": BOTTOM}
    return [(n, boxes[n]) for n in names]


# -- the view table ---------------------------------------------------------

def test_the_underside_reads_its_offsets_backwards():
    """An Onderaanzicht is a plan seen from below, so its page-down is +z's.

    Read forwards it puts every cleat under the column on top of it: the
    count still comes out right and the steel is on the wrong face.
    """

    class _R:
        def __init__(self, y0, y1):
            self.y0, self.y1 = y0, y1

    below = _R(110.0, 130.0)               # 20 pt below the centreline at 100
    assert _across(below, 100.0, 1.0, "TOP") == 20.0
    assert _across(below, 100.0, 1.0, "BOTTOM") == -20.0
    assert _across(below, 100.0, 1.0, "FRONT") == -20.0
    assert _across(below, 100.0, 1.0, "REAR") == 20.0


def test_a_view_knows_which_side_of_the_member_it_looks_from():
    """The top view sees what is above the centreline; the underside below."""
    views = _long_views(_views("PLAN", "ELEVATION", "BOTTOM"),
                        _member_lines(PLAN_MID, ELEV_MID, BOTTOM_MID),
                        SCALE, SIZE, SIZE)
    assert [v.kind for v in views] == ["PLAN", "ELEVATION", "BOTTOM"]
    assert [v.centre for v in views] == [PLAN_MID, ELEV_MID, BOTTOM_MID]
    top, _elev, bottom = views
    assert _opposed(views) == {1}
    # K323's cleats reach from 125 to 155 mm above the column.
    assert _draws([(top, None)], 125.0, 155.0, {1})
    assert not _draws([(bottom, None)], 125.0, 155.0, {1})
    # K352's P1468 reaches 125 to 140 mm below it.
    assert not _draws([(top, None)], -140.0, -125.0, {1})
    assert _draws([(bottom, None)], -140.0, -125.0, {1})
    # A stiffener filling the depth is drawn by both.
    assert _draws([(top, None)], -103.0, 103.0, {1})
    assert _draws([(bottom, None)], -103.0, 103.0, {1})


def test_with_only_one_of_the_two_that_view_draws_everything():
    """C11's F53 is four plates and became eight the moment the side test
    was applied to a sheet that has no underside view to divide them with."""
    views = _long_views(_views("PLAN", "ELEVATION"),
                        _member_lines(PLAN_MID, ELEV_MID), SCALE, SIZE, SIZE)
    assert _opposed(views) == set()
    top = views[0]
    assert _draws([(top, None)], -140.0, -125.0, set())


# -- one outline, one view --------------------------------------------------

def test_an_outline_in_two_view_boxes_belongs_to_the_nearer_member():
    """K352's Onderaanzicht box reaches 200 pt up into the Vooraanzicht.

    An outline counted in two views is a piece of steel counted twice.
    """
    wide = [("PLAN", PLAN), ("ELEVATION", ELEV),
            ("BOTTOM", (0.0, 800.0, 6000.0, 1800.0))]   # overlaps the elevation
    views = _long_views(wide, _member_lines(PLAN_MID, ELEV_MID, BOTTOM_MID),
                        SCALE, SIZE, SIZE)
    r = RectCandidate(2000.0, ELEV_MID + 130.0, 2060.0, ELEV_MID + 145.0, [])
    _assign_rects([r], views)
    assert [len(v.rects) for v in views] == [0, 1, 0]


def test_two_views_cannot_be_the_same_member():
    """K354's underside box holds the elevation's own band, and the strongest
    pair in it is that band. Both views then came back with one centreline
    between them, every rectangle went to whichever was nearer, and the sheet
    placed 9 of its 43 fittings instead of 39."""
    lines = _member_lines(PLAN_MID, ELEV_MID, BOTTOM_MID)
    wide = [("PLAN", PLAN), ("ELEVATION", ELEV),
            ("BOTTOM", (0.0, 700.0, 6000.0, 1800.0))]
    views = _long_views(wide, lines, SCALE, SIZE, SIZE)
    assert len({v.centre for v in views}) == len(views)
    assert views[-1].centre == BOTTOM_MID


def test_an_ordinate_row_is_not_a_member_edge():
    """K352's underside band came back a section-width high, built from the
    chain's own row line and the member's far edge. A dimension row is
    annotation; it runs the whole length and outweighs the steel."""
    near, far = BOTTOM_MID - SIZE / 2, BOTTOM_MID + SIZE / 2
    lines = [
        # The chain row, a section-width clear of the member and running the
        # whole way, and the member's near edge doing the same.
        _Line(0.0, near - SIZE, 6000.0, near - SIZE, is_contour=False),
        _Line(0.0, near, 6000.0, near),
        # The far edge is broken for a detail and only half drawn, so the
        # pair that is really the member weighs less than the pair that is
        # not.
        _Line(0.0, far, 3000.0, far),
    ]
    # The box is the one the layout built, which on K352 reached 200 pt up
    # past the member and took the chain row in with it.
    box = (0.0, 1000.0, 6000.0, 1800.0)
    wrong = member_band(lines, SCALE, SIZE, box)
    assert wrong == (near - SIZE, near)
    right = member_band(lines, SCALE, SIZE, box, avoid_y=[near - SIZE])
    assert right == (near, far)


def test_a_chain_row_printed_on_the_member_face_does_not_delete_it():
    """K345 prints the last ordinate of its Onderaanzicht along the member's
    own near face: a navy line 104 pt long lying on a black contour 2433 pt
    long, at the same y. Vetoing the whole row deleted the face, the band came
    back 339 mm up the page, and the two UNP220 brackets at each station -
    read correctly in the Bovenaanzicht - no longer agreed with it about
    which face they were on. The veto falls on the annotation, not the steel."""
    near, far = BOTTOM_MID - SIZE / 2, BOTTOM_MID + SIZE / 2
    lines = [
        _Line(0.0, near, 6000.0, near),
        # the ordinate row, printed on top of that same face
        _Line(100.0, near, 500.0, near, is_contour=False),
        _Line(0.0, far, 6000.0, far),
        # and the pair the veto used to fall back on
        _Line(0.0, near - SIZE, 2000.0, near - SIZE),
        _Line(0.0, near - 2 * SIZE, 2000.0, near - 2 * SIZE),
    ]
    box = (0.0, 1000.0, 6000.0, 1800.0)
    band = member_band(lines, SCALE, SIZE, box, avoid_y=[near])
    assert band == (near, far)


# -- what the third view is worth -------------------------------------------

def _lug_rects(stations, *, bottom=True):
    """A pair of lugs at each station: the underside draws both, the
    elevation draws the one outline the pair makes edge-on."""
    out = []
    for x in stations:
        if bottom:
            for off in (-162.5, 162.5):
                y = BOTTOM_MID - off          # the underside reads backwards
                out.append(RectCandidate(x, y - 52.5, x + 60.0, y + 52.5, []))
        out.append(RectCandidate(x, ELEV_MID + 125.0, x + 60.0,
                                 ELEV_MID + 140.0, []))
    return out


def test_the_underside_places_what_the_elevation_only_hints_at():
    """Two lugs a station, drawn in full underneath and edge-on in between."""
    lug = _lug(qty=4)
    asm = _assembly(lug)
    report = place_plates(
        asm, _lug_rects([1000.0, 3000.0]), _chain(), SCALE, ELEV, PLAN,
        SIZE, SIZE, _member_lines(PLAN_MID, ELEV_MID, BOTTOM_MID), [],
        extra_views=[("BOTTOM", BOTTOM)])
    assert report["P1468"]["outlines"] == {"plan": 0, "elevation": 2,
                                           "bottom": 4, "stations": 4}
    assert lug.placement_status == "VALIDATED_FROM_ORDINATE_CHAIN"
    # Anchored at the middle of the 60 that lies along the member, 162.5 mm
    # either side of it, and 132.5 under it - a 15 mm plate on the underside
    # of a 250 column. Within a station they come out in the order the view
    # draws them down the page, which the underside reads backwards.
    assert lug.instance_placements == [
        (1030.0, 162.5, -132.5), (1030.0, -162.5, -132.5),
        (3030.0, 162.5, -132.5), (3030.0, -162.5, -132.5)]


def test_the_two_plan_views_draw_one_plate_and_not_two():
    """Both views carry the same lug at the same station and the same offset.

    Counted once in each it is two plates, and K352's thirty came to
    fifty-six: over the schedule, and the quantity cap then declined them
    all. Two pieces genuinely stacked there would be drawn on top of one
    another anyway, and neither view could tell them apart.
    """
    lug = _lug(qty=2)
    asm = _assembly(lug)
    rects = _lug_rects([1000.0])
    for off in (-162.5, 162.5):
        y = PLAN_MID + off                    # the plan reads them forwards
        rects.append(RectCandidate(1000.0, y - 52.5, 1060.0, y + 52.5, []))
    report = place_plates(
        asm, rects, _chain(), SCALE, ELEV, PLAN, SIZE, SIZE,
        _member_lines(PLAN_MID, ELEV_MID, BOTTOM_MID), [],
        extra_views=[("BOTTOM", BOTTOM)])
    assert report["P1468"]["outlines"]["stations"] == 2
    assert lug.instance_placements == [(1030.0, -162.5, -132.5),
                                       (1030.0, 162.5, -132.5)]


def test_a_sheet_without_an_underside_reads_exactly_as_before():
    """The two-view sheets are most of the corpus and must not move."""
    lug = _lug(qty=2)
    asm = _assembly(lug)
    report = place_plates(
        asm, _lug_rects([1000.0], bottom=False), _chain(), SCALE, ELEV, PLAN,
        SIZE, SIZE, _member_lines(PLAN_MID, ELEV_MID), [])
    assert report["P1468"]["outlines"] == {"plan": 0, "elevation": 1,
                                           "stations": 1}
    assert lug.placement_status == "PARTIAL_FROM_ORDINATE_CHAIN"
    assert lug.instance_placements[0] == (1030.0, 0.0, -132.5)


# -- the reading as it is written down --------------------------------------

@pytest.mark.parametrize("raw, want", [
    (-0.004, 0.0), (-0.0, 0.0), (0.0, 0.0), (-0.01, -0.01), (162.499, 162.5),
])
def test_a_measurement_is_never_a_negative_zero(raw, want):
    """-0.0 is the same number as 0.0 and six different characters in every
    recorded reading of every sheet. -0.01 is a different number and stays."""
    got = _mm(raw)
    assert got == want
    assert str(got) == str(want)
