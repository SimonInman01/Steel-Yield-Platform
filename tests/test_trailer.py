"""Weighing the steel, and putting it on trailers.

A trailer is filled by weight long before it is filled by space - except on
this job, where it is not. Lattice tower steel is long and light: every load
here runs out of room across the bed at under a fifth of its payload. That is
the finding the view exists to make visible, and a plan that reported only
kilogrammes would have hidden it.

The other thing these hold is that the picture and the percentage come from the
same placement. They did not at first: the packer filled by footprint *area*
while the drawing laid bundles in lanes, so a load could report a full deck
while the drawing of it showed bundles hanging off the side. The drawing was
right. Area flatters a plan because bundles of different lengths sharing a lane
leave the space past the shortest one unusable.
"""

from __future__ import annotations

import pytest

from src.trailer import (BED_LENGTH_MM, BED_WIDTH_MM, Bundle, Load,
                         bundles_for, plan)
from src.weights import angle_mass_per_m, of_part


class _P:
    """A part, as the loader sees one."""

    def __init__(self, mark, designation, length, qty=1, thickness=None,
                 contours=None, parent=None):
        self.part_mark = self.identity = mark
        self.designation = designation
        self.length_mm = length
        self.quantity = qty
        self.thickness_mm = thickness
        self.contours = contours or []
        self.parent_mark = parent
        self.profile_width_mm = None
        self.width_mm = None


# -- what a piece weighs --------------------------------------------------

def test_a_rolled_angle_is_weighed_from_the_catalogue():
    m = of_part(_P("552", "L200*20..9020", 9020.0))
    assert m.source == "catalogue"
    assert m.kg == pytest.approx(59.9 * 9.020, rel=1e-6)


def test_a_section_that_is_not_in_the_catalogue_gets_no_mass():
    """Not a guess and not a zero. A load carrying it says it is unweighed,
    because a piece silently weighing nothing makes a trailer look legal."""
    m = of_part(_P("X", "L999*99..1000", 1000.0))
    assert not m.known and m.source == "unknown"


def test_a_section_needing_confirmation_carries_the_doubt_with_it():
    """L250x250x18 is not an EN 10056-1 size. The figure is GOST, recalled and
    corroborated against the section formula - not read from a supplier's
    table."""
    m = of_part(_P("601", "L250*18..9020", 9020.0))
    assert m.known and m.provisional


def test_an_en_section_is_not_marked_provisional():
    assert not of_part(_P("552", "L200*20..9020", 9020.0)).provisional


def test_a_plate_is_weighed_as_cut_not_as_its_blank():
    """1558 loses 39% of its blank to the mitre. Weighed as the blank, every
    load carrying it is over by that much."""
    cut = of_part(_P("1558", "BL6*62-130", 130.0, thickness=6.0,
                     contours=[{"area_mm2": 4885.0}]))
    blank = of_part(_P("1558", "BL6*62-130", 130.0, thickness=6.0))
    assert cut.kg < blank.kg
    assert cut.kg == pytest.approx(4885.0 * 6.0 * 1e-9 * 7850.0)


def test_a_plate_with_no_outline_says_it_is_the_blank():
    m = of_part(_P("578", "BL22*200-605", 605.0, thickness=22.0))
    assert "blank" in m.detail


def test_the_catalogue_knows_the_sections_this_tower_uses():
    for leg, t in ((200, 20), (250, 18), (100, 8), (90, 8), (75, 5), (50, 4)):
        assert angle_mass_per_m(leg, t)[0], f"L{leg}/{t} missing"


# -- bundles --------------------------------------------------------------

def test_every_piece_of_a_quantity_is_a_piece_on_the_trailer():
    made, _ = bundles_for([_P("552", "L200*20..9020", 9020.0, qty=4)])
    assert made[0].pieces == 4


def test_pieces_of_a_length_are_bundled_together():
    made, _ = bundles_for([_P("a", "L60*5..1716", 1716.0, qty=8),
                           _P("b", "L60*5..1718", 1718.0, qty=8)])
    assert len(made) == 1 and made[0].pieces == 16


def test_different_sections_are_not_bundled_together():
    made, _ = bundles_for([_P("a", "L60*5..1716", 1716.0),
                           _P("b", "L90*7..1716", 1716.0)])
    assert len(made) == 2


def test_a_part_inside_an_assembly_is_not_loaded_twice():
    """It travels bolted to its parent, and counting it again puts weight on
    the trailer that is not there."""
    made, _ = bundles_for([_P("576", "BL10*330-429", 429.0, thickness=10.0),
                           _P("1556", "BL8*100-429", 429.0, thickness=8.0,
                              parent="576")])
    assert [b.marks for b in made] == [["576"]]


# -- loads ----------------------------------------------------------------

def _angles(n, length=9020.0):
    return [_P(f"m{i}", "L200*20..9020", length) for i in range(n)]


def test_a_piece_longer_than_the_bed_is_reported_not_packed():
    """No rearranging helps, and a plan that quietly puts it somewhere is
    worse than one that says it cannot go."""
    p = plan([_P("x", "L200*20..14000", 14000.0)])
    assert p.loads == [] and len(p.over_length) == 1


def test_nothing_hangs_off_the_side_of_a_trailer():
    """The rule the area-based packer broke: it reported a full deck while the
    drawing showed bundles past the edge."""
    p = plan(_angles(40))
    for load in p.loads:
        assert load.width_used_mm(p.bed_length_mm) <= p.bed_width_mm


def test_no_trailer_is_over_its_payload():
    p = plan(_angles(200))
    assert all(l.kg <= p.payload_kg for l in p.loads)


def test_the_picture_and_the_percentage_use_one_placement():
    """Computed twice they disagreed, and the picture is the one a person
    believes."""
    p = plan(_angles(20))
    load = p.loads[0]
    placed_a, width_a = load.placement(p.bed_length_mm)
    placed_b, width_b = load.placement(p.bed_length_mm)
    assert width_a == width_b == load.width_used_mm(p.bed_length_mm)
    assert len(placed_a) == len(placed_b) == len(load.bundles)


def test_every_bundle_is_placed_somewhere():
    p = plan(_angles(30))
    for load in p.loads:
        placed, _ = load.placement(p.bed_length_mm)
        assert len(placed) == len(load.bundles)


def test_width_is_what_binds_on_long_light_steel():
    """The finding this whole view exists to surface: on lattice tower steel
    the trailer runs out of room across the bed at a fraction of its weight
    limit."""
    p = plan(_angles(40))
    load = p.loads[0]
    by_weight = load.kg / p.payload_kg
    by_width = load.width_used_mm(p.bed_length_mm) / p.bed_width_mm
    assert by_width > by_weight


def test_an_unweighed_piece_is_left_off_and_named():
    p = plan([_P("x", "L999*99..1000", 1000.0)])
    assert p.unweighed and p.loads == []


def test_a_narrower_trailer_never_needs_fewer_of_them():
    """Halving the width does not always add a trailer - thirty 9 m angles
    make four bundles that fit two-and-two either way - so the invariant is
    that it never helps, not that it always hurts."""
    wide = plan(_angles(30), BED_LENGTH_MM, BED_WIDTH_MM)
    narrow = plan(_angles(30), BED_LENGTH_MM, BED_WIDTH_MM / 2)
    assert len(narrow.loads) >= len(wide.loads)


def test_a_bed_too_narrow_for_two_lanes_takes_one_bundle_each():
    p = plan(_angles(30), BED_LENGTH_MM, 620.0)
    assert all(len(l.bundles) == 1 for l in p.loads)
    assert len(p.loads) > len(plan(_angles(30)).loads)


def test_a_bundle_is_never_heavier_than_one_crane_would_lift():
    """Thirty 9 m angles came to sixteen tonnes in a single bundle, which is
    not a thing anybody slings."""
    from src.trailer import MAX_BUNDLE_KG
    made, _ = bundles_for(_angles(60))
    assert made and all(b.kg <= MAX_BUNDLE_KG for b in made)


def test_splitting_a_bundle_keeps_every_piece():
    made, _ = bundles_for(_angles(60))
    assert sum(b.pieces for b in made) == 60


def test_nothing_to_load_plans_nothing():
    p = plan([])
    assert p.loads == [] and p.total_kg == 0
