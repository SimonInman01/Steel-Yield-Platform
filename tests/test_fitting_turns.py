"""Which way a fitting is turned, and which view is entitled to place it.

Two rules used to be implicit and both were wrong. A fitting was offered two
of its six orientations, written out by hand against one frame; and it could
only be placed from the plan, although a column sheet draws almost every
fitting in the elevation - K324's elevation carries 36 outlines to the plan's
7, and 54 of its 55 fittings sat on the origin with their outlines on the
sheet the whole time.
"""

from __future__ import annotations

from src.fabrication_schema import Part, ProfileDef
from src.ordinate_placement import _across, _turns

T, W, L = 15.0, 150.0, 240.0


def _plate(t=T, w=W, length=L, mark="P1317"):
    p = Part(part_mark=mark, assembly_mark="K324", part_type="PLATE")
    p.thickness_mm, p.width_mm, p.manufacturing_length_mm = t, w, length
    return p


def _angle(mark="P1496"):
    p = Part(part_mark=mark, assembly_mark="K323", part_type="SECONDARY_MEMBER",
             profile=ProfileDef(designation="L60/10", resolved=True,
                                depth_mm=60.0, width_mm=60.0,
                                thickness_mm=10.0))
    p.width_mm, p.manufacturing_length_mm = 60.0, 100.0
    return p


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


# -- the six ---------------------------------------------------------------

def test_a_fitting_can_be_turned_six_ways():
    """Three dimensions against three axes, and all six are on the sheets."""
    turns = _turns(_plate(), T, W, L)
    assert len(turns) == 6
    assert len({t.name for t in turns}) == 6


def test_the_two_that_were_written_by_hand_are_unchanged():
    """A rewrite that quietly moved the old cases would move real steel."""
    turns = _turns(_plate(), T, W, L)
    first = turns[0]                       # thickness along the member
    assert (first.axis, first.ref) == ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
    assert (first.plan, first.elev, first.lead) == ((T, W), (T, L), 0.0)
    side = next(t for t in turns                      # thickness across it
                if (t.axis, t.ref) == ((0.0, 1.0, 0.0), (1.0, 0.0, 0.0)))
    assert (side.plan, side.elev, side.lead) == ((W, T), (W, L), W / 2.0)


def test_every_turn_carries_the_frame_that_would_build_it():
    """The outline a turn is recognised by has to be the one it is built from.

    The writer sweeps the plate's thickness along ``axis`` and lays its width
    along ``ref``, so its length lands on ``axis x ref``. If the three do not
    agree, a plate matched on one rectangle is built lying in a direction the
    drawing never put it - which is why the third orientation used to be
    offered to non-plates only, with a comment saying so.
    """
    for turn in _turns(_plate(), T, W, L):
        third = tuple(abs(v) for v in _cross(turn.axis, turn.ref))
        where = {0: turn.plan[0], 1: turn.plan[1], 2: turn.elev[1]}
        assert where[turn.axis.index(1.0)] == T
        assert where[turn.ref.index(1.0)] == W
        assert where[third.index(1.0)] == L
        # ...and the two views agree about the along-member extent.
        assert turn.plan[0] == turn.elev[0]


def test_the_anchor_follows_the_sweep():
    """The solid runs *from* the placement and the profile is centred *on* it.

    So a turn with the thickness along the member is anchored at the near
    face and owes nothing, and every other turn is anchored at the middle of
    whatever dimension lies along the member. Reading the near edge for both
    put B22's F42 half its own length out and dragged its bolts with it.
    """
    for turn in _turns(_plate(), T, W, L):
        along_member = turn.axis == (1.0, 0.0, 0.0)
        assert turn.lead == (0.0 if along_member else turn.plan[0] / 2.0)


# -- what a section is actually wide ----------------------------------------

def test_an_angle_is_sixty_whichever_way_you_look_at_it():
    """A non-plate's transverse extents are its section's, not its material's.

    An ``L60/10`` is 60 x 60 x 100 in the box it occupies. Reading the 10 as
    a projected extent asked the sheet for a rectangle it never draws, and
    that is why K323's 29 cleats could only ever match in one view at a time:
    whichever view was asked for the 10 found nothing.
    """
    turns = _turns(_angle(), 10.0, 60.0, 100.0)
    assert 10.0 not in {d for t in turns for d in (t.plan + t.elev)}
    face_on = next(t for t in turns if t.axis == (1.0, 0.0, 0.0))
    assert (face_on.plan, face_on.elev) == ((100.0, 60.0), (100.0, 60.0))


def test_a_fitting_with_no_section_offers_no_turns():
    """Admitting it is right; inventing a width for it would not be."""
    stub = Part(part_mark="Pr9999", assembly_mark="K323",
                part_type="SECONDARY_MEMBER")
    stub.manufacturing_length_mm = 700.0
    assert _turns(stub, 0.0, 0.0, 700.0) == []


# -- the sign that decides which face ---------------------------------------

class _R:
    def __init__(self, y0, y1):
        self.y0, self.y1 = y0, y1


def test_the_two_views_count_their_offset_in_opposite_directions():
    """Page y runs down the sheet; the model's z runs up it.

    Taking the plan's sign in the elevation mirrors a fitting onto the far
    face of the member, which passes every count there is and is still the
    wrong steel.
    """
    below = _R(110.0, 130.0)               # 20 pt below the centreline at 100
    assert _across(below, 100.0, 1.0, "PLAN") == 20.0
    assert _across(below, 100.0, 1.0, "ELEVATION") == -20.0
    # On the centreline both agree, and agree on nothing.
    assert _across(_R(90.0, 110.0), 100.0, 1.0, "PLAN") == 0.0
    assert _across(_R(90.0, 110.0), 100.0, 1.0, "ELEVATION") == 0.0


# -- which view is entitled to place it -------------------------------------

from src.fabrication_schema import Assembly                 # noqa: E402
from src.geometry_reconstruct import RectCandidate          # noqa: E402
from src.ordinate_placement import OrdinateChain, place_plates  # noqa: E402

SCALE = 1.0                                   # 1 pt per mm keeps the sums plain
DEPTH = 250.0                                 # a KK250/8 column, drawn flat
ELEV = (0.0, 1000.0, 6000.0, 1400.0)
PLAN = (0.0, 400.0, 6000.0, 800.0)


class _Line:
    def __init__(self, x0, y0, x1, y1):
        self.x0, self.y0, self.x1, self.y1 = x0, y0, x1, y1


def _member_lines():
    """The two long parallels a section depth apart, in each view."""
    return [_Line(0.0, 1075.0, 6000.0, 1075.0), _Line(0.0, 1325.0, 6000.0, 1325.0),
            _Line(0.0, 475.0, 6000.0, 475.0), _Line(0.0, 725.0, 6000.0, 725.0)]


def _chain():
    return OrdinateChain(ticks=[(0.0, 0.0), (6000.0, 6000.0)], scale=SCALE,
                         row_y=1500.0)


def _column():
    p = Part(part_mark="Pr2032", assembly_mark="K324", part_type="MAIN_MEMBER",
             profile=ProfileDef(designation="KK250/8", resolved=True,
                                depth_mm=DEPTH, width_mm=DEPTH))
    p.manufacturing_length_mm = 6000.0
    return p


def _assembly(*parts):
    """The column and its fittings. ``main_part`` is derived, not assigned:
    the row typed MAIN_MEMBER is the first thing the schema asks for."""
    return Assembly(assembly_mark="K324", parts=[_column(), *parts])


def test_a_fitting_drawn_only_in_the_elevation_is_placed():
    """The view that draws the face is the view that places it.

    This plate stands on edge along the member: 240 long by 150 through the
    depth, so the elevation draws its face and the plan draws a 240 x 15
    strip the rectangle search never finds. Insisting on a plan rectangle
    left K324's three of these, and 51 more fittings, on the origin.
    """
    plate = _plate(mark="P1317")
    plate.quantity_per_assembly = 1
    asm = _assembly(plate)
    face = RectCandidate(2000.0, 1100.0, 2240.0, 1250.0, [])
    report = place_plates(asm, [face], _chain(), SCALE, ELEV, PLAN,
                          DEPTH, DEPTH, _member_lines(), [])
    assert report["P1317"]["outlines"] == {"plan": 0, "elevation": 1,
                                           "stations": 1}
    assert plate.placement_status == "VALIDATED_FROM_ORDINATE_CHAIN"
    # Anchored at the middle of the 240 that lies along the member, which is
    # 2000 + 120, and across the member it is centred by convention because
    # the plan does not draw it.
    assert plate.instance_placements == [(2120.0, 0.0, 25.0)]


def test_a_station_already_proven_is_not_overwritten_by_an_outline():
    """B35's F47 is placed at both ends by the member's own length chain.

    Its status is CENTRED_BY_CONVENTION_FACE_NOT_DRAWN, which does not begin
    "VALIDATED", so a prefix test let a matching rectangle drag it onto F13's
    stations. The station is the test the rest of this work uses: the writer
    withholds geometry at a zero x and the NC gate blocks on it.
    """
    plate = _plate(mark="F47")
    plate.quantity_per_assembly = 1
    plate.placement_status = "CENTRED_BY_CONVENTION_FACE_NOT_DRAWN"
    plate.instance_placements = [(5985.0, 0.0, 0.0)]
    asm = _assembly(plate)
    face = RectCandidate(2000.0, 1100.0, 2240.0, 1250.0, [])
    report = place_plates(asm, [face], _chain(), SCALE, ELEV, PLAN,
                          DEPTH, DEPTH, _member_lines(), [])
    assert "F47" not in report
    assert plate.instance_placements == [(5985.0, 0.0, 0.0)]


def test_more_outlines_than_the_schedule_counts_places_none_of_them():
    """C11's F50 is scheduled once and two rectangles matched it.

    Keeping one of them is a guess, and a guess here invents steel. The set
    is declined and the part stays where a reviewer can see it.
    """
    plate = _plate(mark="F50")
    plate.quantity_per_assembly = 1
    asm = _assembly(plate)
    rects = [RectCandidate(2000.0, 1100.0, 2240.0, 1250.0, []),
             RectCandidate(4000.0, 1100.0, 4240.0, 1250.0, [])]
    report = place_plates(asm, rects, _chain(), SCALE, ELEV, PLAN,
                          DEPTH, DEPTH, _member_lines(), [])
    assert report["F50"]["status"] == "NOT_PLACED"
    assert "2 outlines" in report["F50"]["why"]
    assert not plate.instance_placements
