"""Dimension chains, bounded by their own tick marks.

Grouping a chain by "the numerals near this line" picks up whatever else sits at
the same height. On drawing 00007662 it swallowed a Poz balloon and offered 554
as a dimension, which is why nothing here works from proximity to a line.

The sheet states the structure: a tick at every measured point, and exactly one
value per gap. Confirmed by the fabricator - the value normally sits on the line
inside its gap, and is lifted clear only where the figures will not fit.

The payoff is a reading that checks itself. The tick spacing is the same
dimension in points, so every segment of one chain must give the same scale. On
551 all thirty-two agreed within 2% at 1:15.00 - the title block's figure - and
the chain then closed on 9020 mm, the length printed in its own part label.
"""

from __future__ import annotations

import pytest

from src.vector_chains import (Chain, Segment, build_chain, find_ticks,
                               implied, verify)


def _tick(x, y=100.0, size=3.0):
    return {"rect": type("R", (), {"x0": x - size/2, "y0": y - size/2,
                                   "x1": x + size/2, "y1": y + size/2,
                                   "width": size, "height": size})()}


# -- the ticks ------------------------------------------------------------

def test_the_measured_points_come_back_in_order():
    ticks = find_ticks([_tick(300), _tick(100), _tick(200)], 100.0, 0.0, 400.0)
    assert ticks == [100.0, 200.0, 300.0]


def test_a_point_drawn_twice_is_one_point():
    """Left as two it invents a gap of a fraction of a point that no value was
    ever printed for, and the chain then reports a hole in itself that is not
    there. 551 had exactly one such duplicate."""
    assert find_ticks([_tick(100), _tick(100.1)], 100.0, 0.0, 400.0) == [100.0]


def test_marks_off_the_line_are_not_its_ticks():
    assert find_ticks([_tick(100, y=140.0)], 100.0, 0.0, 400.0) == []


def test_something_the_wrong_size_is_not_a_tick():
    assert find_ticks([_tick(100, size=9.0)], 100.0, 0.0, 400.0) == []


# -- one value per gap ----------------------------------------------------

def test_each_gap_takes_the_value_printed_in_it():
    chain = build_chain([100.0, 200.0, 300.0],
                        [(150.0, 100.0, "530"), (250.0, 100.0, "470")], 100.0)
    assert chain.values == [530, 470]


def test_a_value_lifted_clear_of_a_tight_gap_still_belongs_to_it():
    """Confirmed by the fabricator: where the figures will not fit between the
    ticks the detailer moves them off the line. They are still that gap's."""
    chain = build_chain([100.0, 106.0, 300.0],
                        [(103.0, 92.0, "30"), (203.0, 100.0, "1030")], 100.0)
    assert chain.values == [30, 1030]


def test_a_value_far_from_the_line_is_not_part_of_the_chain():
    """The Poz balloon that got read as a dimension sat well clear of it."""
    chain = build_chain([100.0, 200.0],
                        [(150.0, 100.0, "530"), (150.0, 160.0, "554")], 100.0)
    assert chain.values == [530]


def test_two_values_claiming_one_gap_settle_on_neither():
    """Something is wrong with the reading, and a chain is not improved by a
    coin toss between them."""
    chain = build_chain([100.0, 200.0],
                        [(140.0, 100.0, "530"), (160.0, 100.0, "470")], 100.0)
    assert chain.values == [None]


def test_a_gap_nobody_printed_a_value_for_is_named():
    chain = build_chain([100.0, 200.0, 300.0], [(150.0, 100.0, "530")], 100.0)
    assert chain.unread == [1]


def test_a_chain_with_a_gap_in_it_has_no_total():
    """Half a chain does not close on anything. Reporting the partial sum would
    make a short reading look like a short member."""
    chain = build_chain([100.0, 200.0, 300.0], [(150.0, 100.0, "530")], 100.0)
    assert chain.total is None
    assert chain.closes_on(530) is False


def test_a_complete_chain_totals_and_closes():
    chain = build_chain([100.0, 200.0, 300.0],
                        [(150.0, 100.0, "530"), (250.0, 100.0, "470")], 100.0)
    assert chain.total == 1000
    assert chain.closes_on(1000)
    assert chain.closes_on(1001)            # the values are printed rounded
    assert not chain.closes_on(1010)


def test_no_ticks_is_no_chain():
    assert build_chain([], [(150.0, 100.0, "530")], 100.0).segments == []


# -- the chain checking itself --------------------------------------------

def test_every_segment_of_a_chain_must_give_the_same_scale():
    """The value came from the lettering and the span from the geometry, so
    agreement between them is a real check and not a circular one."""
    chain = Chain(y=0.0, segments=[Segment(0, 10, 100), Segment(10, 30, 200),
                                   Segment(30, 60, 300), Segment(60, 100, 400)])
    verify(chain)
    assert chain.mm_per_pt == pytest.approx(10.0)
    assert chain.disagreeing == []


def test_a_misread_digit_shows_up_as_a_segment_out_of_line():
    """This is what catches a 785 read as 185: the ticks say the segment is
    785 long and 185 does not fill it. A value that falls short of its span can
    only be a misreading - a shortened view makes a value larger than its span,
    never smaller."""
    chain = Chain(y=0.0, segments=[Segment(0, 10, 100), Segment(10, 30, 200),
                                   Segment(30, 60, 300), Segment(60, 138.5, 185)])
    verify(chain)
    assert chain.disagreeing == [3]
    assert chain.crosses_break == []


def test_a_value_moderately_over_its_span_is_doubted_not_excused():
    """Between 2% and the break threshold there is no innocent explanation. A
    shortened view is not slightly short, it is four or five times short."""
    chain = Chain(y=0.0, segments=[Segment(0, 10, 100), Segment(10, 20, 100),
                                   Segment(20, 30, 100), Segment(30, 40, 130)])
    verify(chain)
    assert chain.disagreeing == [3]
    assert chain.crosses_break == []


def test_too_few_segments_to_judge_a_scale_judges_none():
    chain = Chain(y=0.0, segments=[Segment(0, 10, 100), Segment(10, 30, 200)])
    verify(chain)
    assert chain.mm_per_pt is None


def test_a_segment_too_short_to_print_in_is_not_used_for_the_scale():
    """A two-point gap carries no useful ratio and would drag the median."""
    chain = Chain(y=0.0, segments=[Segment(0, 10, 100), Segment(10, 30, 200),
                                   Segment(30, 60, 300), Segment(60, 62, 3)])
    verify(chain)
    assert chain.mm_per_pt == pytest.approx(10.0)


# -- what an unprinted gap must be ----------------------------------------

def test_a_gap_too_small_to_print_in_can_be_implied_from_its_span():
    """551 has one: half a point wide, three millimetres at 1:15. Offered as a
    reading the chain implies, never mixed into the values that were read."""
    chain = Chain(y=0.0, segments=[Segment(0, 10, 100), Segment(10, 30, 200),
                                   Segment(30, 60, 300), Segment(60, 60.5, None)])
    verify(chain)
    assert implied(chain, 3) == 5


def test_nothing_is_implied_for_a_segment_that_was_read():
    chain = Chain(y=0.0, segments=[Segment(0, 10, 100), Segment(10, 30, 200),
                                   Segment(30, 60, 300)])
    verify(chain)
    assert implied(chain, 0) is None


def test_nothing_is_implied_without_a_scale_to_imply_it_from():
    chain = Chain(y=0.0, segments=[Segment(0, 10, None)])
    assert implied(chain, 0) is None


def test_nothing_is_implied_for_a_segment_that_does_not_exist():
    chain = Chain(y=0.0, segments=[Segment(0, 10, 100), Segment(10, 30, 200),
                                   Segment(30, 60, 300)])
    verify(chain)
    assert implied(chain, 9) is None


# -- dimensions drawn across a section break ------------------------------
#
# The strips are shortened to save paper, and a dimension spanning a break
# carries its true value over a compressed span. The detailer marks these with
# an overscore. They are found here from the geometry alone, which corroborates
# the convention rather than relying on it: on 00007662 they ran 380-540% over
# scale while everything true to scale sat inside 2%, with nothing in between.

def test_a_dimension_drawn_across_a_break_is_told_from_a_misread():
    """Both disagree with the chain's scale. One is a shortened view and its
    value is correct; the other is a reading to doubt. Lumping them together
    would either throw away good dimensions or accept bad ones."""
    chain = Chain(y=0.0, segments=[
        Segment(0, 10, 100), Segment(10, 20, 100), Segment(20, 30, 100),
        Segment(30, 40, 1800),          # spans a break: 18x its drawn length
        Segment(40, 50, 104)])          # 4% out: a reading to doubt
    verify(chain)
    assert chain.crosses_break == [3]
    assert chain.disagreeing == [4]


def test_a_break_spanning_value_does_not_corrupt_the_scale():
    """It would drag the median and then every honest segment would look wrong."""
    chain = Chain(y=0.0, segments=[
        Segment(0, 10, 100), Segment(10, 20, 100), Segment(20, 30, 100),
        Segment(30, 40, 2000), Segment(40, 50, 100)])
    verify(chain)
    assert chain.mm_per_pt == pytest.approx(10.0)
    assert chain.disagreeing == []


def test_a_break_spanning_value_still_counts_in_full_toward_the_total():
    """The printed value is the dimension. Only the scale ignores it."""
    chain = Chain(y=0.0, segments=[
        Segment(0, 10, 100), Segment(10, 20, 100), Segment(20, 30, 100),
        Segment(30, 40, 1800)])
    verify(chain)
    assert chain.total == 2100
    assert chain.closes_on(2100)


def test_a_chain_true_to_scale_throughout_reports_no_breaks():
    chain = Chain(y=0.0, segments=[Segment(0, 10, 100), Segment(10, 30, 200),
                                   Segment(30, 60, 300)])
    verify(chain)
    assert chain.crosses_break == []
    assert chain.disagreeing == []


# -- a value belongs to the chain it sits over ----------------------------

def test_a_numeral_away_from_the_chain_does_not_claim_a_gap():
    """Without bounding a chain to its own extent, every numeral sharing the y
    band - from anywhere across the sheet - lands on whichever end segment is
    nearest. The two-values-claim-one-gap rule then throws away the value that
    really was printed there, and the short bracing angles lost their 20 mm end
    distances and with them their closure."""
    chain = build_chain([100.0, 110.0, 200.0, 210.0],
                        [(105.0, 100.0, "20"),      # over the first gap
                         (155.0, 100.0, "1000"),
                         (205.0, 100.0, "20"),      # over the last gap
                         (900.0, 100.0, "785")],    # far away, another chain
                        100.0)
    assert chain.values == [20, 1000, 20]
    assert chain.total == 1040


def test_the_bound_scales_with_the_chain_so_a_short_one_is_not_starved():
    """The end values sit just outside the ticks by design - the figures do not
    fit between them - so the bound has to reach a little past each end."""
    chain = build_chain([100.0, 106.0, 200.0],
                        [(97.0, 100.0, "30"), (153.0, 100.0, "500")], 100.0)
    assert chain.values == [30, 500]


def test_a_chain_matches_its_part_within_the_rounding_its_segments_earn():
    """L100*7..7528 sums to 7527 over seventeen segments, each printed to the
    nearest millimetre. Matched exactly, the part came out with no holes while
    the chain describing it sat there closing."""
    chain = Chain(y=0.0, segments=[Segment(i * 10.0, (i + 1) * 10.0, 100)
                                   for i in range(17)])
    verify(chain)
    assert chain.total == 1700
    assert chain.closes_on(1700)
    assert chain.closes_on(1699, tol=0.5 * 17 + 0.5)
    assert not chain.closes_on(1650, tol=0.5 * 17 + 0.5)
