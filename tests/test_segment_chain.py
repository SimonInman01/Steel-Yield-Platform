"""Hole stations read off a chain of segment dimensions.

Tekla prints running ordinates under one bolt group and bare segments over the
other. B48 carries both, and only the ordinates were read: twenty-four of its
forty-four web holes had no along-member position and never reached the model.

The danger here is being off by one. B48's upper group stands at twelve stations
against the chain's ten, because the leading pair is dimensioned separately -
line them up from the wrong end and every hole in the beam is wrong by 900 mm.
"""

from __future__ import annotations

import pytest

from src.geometry_reconstruct import (assign_chain_x, chain_rows,
                                      stations_from_chain)

SCALE = 0.534982                      # B48's sheet, 1:15/1:20

#: B48's upper chain exactly as the sheet sets it: the run that closes on the
#: member length, with a stray 80 and 26 before it and the end plate's 10 after.
B48_TOP_ROW = [80.0, 26.0, 884.0, 80.0, 920.0, 80.0, 920.0, 80.0, 920.0, 80.0,
               920.0, 80.0, 334.0, 10.0]
B48_SPINE = [884.0, 964.0, 1884.0, 1964.0, 2884.0, 2964.0,
             3884.0, 3964.0, 4884.0, 4964.0]
#: The lower group, already placed from its running ordinates.
B48_KNOWN = list(zip([384.0, 464.0, 1384.0, 1464.0, 2384.0,
                      2464.0, 3384.0, 3464.0, 4384.0, 4464.0],
                     [1404.0, 1447.0, 1757.0, 1800.0, 2110.0,
                      2152.0, 2462.0, 2505.0, 2815.0, 2858.0]))
#: Where the upper group's twelve columns actually sit on the page.
B48_UPPER_X = [1211.0, 1254.0, 1581.0, 1623.0, 1933.0, 1976.0,
               2286.0, 2329.0, 2639.0, 2682.0, 2991.0, 3034.0]


class _Hole:
    """Just enough of a Hole for the matcher."""

    def __init__(self, cx):
        self.evidence_cx = cx
        self.x_mm = None
        self.coordinate_status = None
        self.block_reason = None


def _rows(cx_values, rows=2):
    """A bolt group: several rows one above another at each station."""
    return [_Hole(cx) for cx in cx_values for _ in range(rows)]


# -- reading the chain ----------------------------------------------------

def test_the_run_that_closes_on_the_member_is_the_chain():
    assert stations_from_chain(B48_TOP_ROW, 5298.0) == B48_SPINE


def test_numerals_that_share_the_row_are_not_part_of_it():
    """The 80, the 26 and the end plate's 10 all sit on B48's chain row and none
    of them belong to the run."""
    assert 26.0 not in stations_from_chain(B48_TOP_ROW, 5298.0)
    assert 10.0 not in stations_from_chain(B48_TOP_ROW, 5298.0)


def test_a_row_that_does_not_close_is_not_a_chain():
    """Loose numerals must never be accumulated into stations."""
    assert stations_from_chain([35.0, 80.0, 35.0, 3.0, 5318.0], 5298.0) == []


def test_the_last_segment_ends_at_the_member_not_at_a_hole():
    stations = stations_from_chain([100.0, 200.0, 700.0], 1000.0)
    assert stations == [100.0, 300.0]          # not 1000


def test_the_longest_closing_run_wins():
    """A short run summing to the length by coincidence must not beat the real
    chain lying next to it."""
    row = [1000.0, 100.0, 200.0, 300.0, 400.0]
    assert stations_from_chain(row, 1000.0) == [100.0, 300.0, 600.0]


# -- matching holes to it -------------------------------------------------

def test_b48_upper_group_lands_on_the_chain():
    holes = _rows(B48_UPPER_X)
    got = assign_chain_x(holes, B48_SPINE, SCALE, known=B48_KNOWN)
    assert got["reason"] == "OK"
    assert got["assigned"] == 20                # ten stations, two rows each
    assert got["left_unplaced"] == 4            # the separately dimensioned pair
    placed = sorted({h.x_mm for h in holes if h.x_mm is not None})
    assert placed == B48_SPINE


def test_the_leading_pair_is_left_alone_and_says_why():
    holes = _rows(B48_UPPER_X)
    assign_chain_x(holes, B48_SPINE, SCALE, known=B48_KNOWN)
    loose = [h for h in holes if h.x_mm is None]
    assert len(loose) == 4
    assert all(h.block_reason == "ALONG_MEMBER_POSITION_NOT_IN_THE_PRINTED_CHAIN"
               for h in loose)
    assert all(h.evidence_cx in (1211.0, 1254.0) for h in loose)


def test_lining_up_from_the_wrong_end_is_rejected_not_averaged():
    """Starting at the first column would put B48's leading pair at 884 and walk
    every hole 900 mm along the beam. The shift test catches it because the
    implied page origin has to jump backwards to keep up."""
    holes = _rows(B48_UPPER_X[:10])             # only the first ten columns
    got = assign_chain_x(holes, B48_SPINE, SCALE, known=B48_KNOWN)
    assert got["assigned"] == 0
    assert got["reason"] == "NO_CONSISTENT_ALIGNMENT"
    assert all(h.x_mm is None for h in holes)


def test_fewer_columns_than_stations_places_nothing():
    holes = _rows(B48_UPPER_X[:6])
    got = assign_chain_x(holes, B48_SPINE, SCALE, known=B48_KNOWN)
    assert got["assigned"] == 0
    assert got["reason"] == "FEWER_COLUMNS_THAN_STATIONS"


def test_holes_already_placed_are_not_touched():
    holes = _rows(B48_UPPER_X)
    holes[0].x_mm = 999.0
    assign_chain_x(holes, B48_SPINE, SCALE, known=B48_KNOWN)
    assert holes[0].x_mm == 999.0


# -- finding the row in the first place -----------------------------------

class _Text:
    def __init__(self, text, cx, cy, vertical=False):
        self.text = text
        self.cx = cx
        self.cy = cy
        self.vertical = vertical


def test_a_chain_row_is_gathered_from_above_or_below_the_view():
    band = (400.0, 900.0, 3300.0, 1100.0)
    texts = [_Text(str(int(v)), 1200.0 + i * 100, 760.0)
             for i, v in enumerate(B48_TOP_ROW)]
    texts.append(_Text("ignore me", 1500.0, 760.0))
    texts.append(_Text("5318", 2000.0, 2000.0))          # far away, another view
    rows = chain_rows(texts, band)
    assert B48_TOP_ROW in rows


def test_vertical_labels_are_not_a_segment_chain():
    """Running ordinates are set vertically and read by a different rule; taken
    as segments they would be accumulated twice over."""
    band = (400.0, 900.0, 3300.0, 1100.0)
    texts = [_Text(str(int(v)), 1200.0 + i * 100, 1250.0, vertical=True)
             for i, v in enumerate([1384, 1464, 2384, 2464, 3384])]
    assert chain_rows(texts, band) == []


# -- closing on a length that was printed rounded -------------------------
#
# Every segment is shown to the nearest millimetre, so the sum of the segments
# is not the rounded sum. B46 prints eleven of them and lands a millimetre over
# its own length; judged against a flat half-millimetre the chain was refused
# and twenty Ø22 web holes went with it.

B46_CHAIN = [495.0, 80.0, 920.0, 80.0, 920.0, 80.0, 920.0, 80.0, 920.0, 80.0, 945.0]


def test_a_rounded_chain_that_lands_a_millimetre_over_still_closes():
    assert sum(B46_CHAIN) == 5520.0            # the member is 5519
    assert stations_from_chain(B46_CHAIN, 5519.0) == [
        495.0, 575.0, 1495.0, 1575.0, 2495.0, 2575.0, 3495.0, 3575.0,
        4495.0, 4575.0]


def test_the_allowance_is_bought_with_segments_not_granted_for_being_long():
    """Half a millimetre per segment is what rounding can cost. A chain that
    misses by more than its segments can explain is not this chain."""
    assert stations_from_chain([1000.0, 1000.0, 1000.0], 2990.0) == []
    assert stations_from_chain([1000.0, 1000.0, 1000.0], 2999.0) == [1000.0, 2000.0]


def test_a_short_chain_is_still_held_close():
    """Three segments buy 1.5 mm, not a free hand."""
    assert stations_from_chain([100.0, 100.0, 100.0], 305.0) == []
