"""Every hole the sheet draws, counted back out of the model.

The other ledger runs from the model to the IFC, on the principle that features
are lost in the write rather than in the read. This one runs from the sheet to
the model, and without it a shortfall and a correct reading are indistinguishable
from the outside.

That is not hypothetical. Five sheets were chased as four holes short each -
eight circles drawn, four holes modelled - and every one of them was already
complete, because the plate carrying those holes is scheduled twice and drawn at
both ends. On exactly the same evidence B46 really had lost twenty. Only counting
instances tells the two apart.
"""

from __future__ import annotations

from src.validation import reconcile_drawn_holes


class _Circle:
    def __init__(self, cx, cy, r=14.44):
        self.cx, self.cy, self.r = cx, cy, r


class _Idx:
    def __init__(self, circles=()):
        self.circles, self.texts = list(circles), []


class _Layout:
    title_block = (40.0, 2047.0, 3330.0, 2344.0)


class _Features:
    def __init__(self, holes):
        self.holes = holes


class _Part:
    def __init__(self, holes, instances=1):
        self.features = _Features([object()] * holes)
        self.instance_placements = [(0.0, 0.0, 0.0)] * instances


class _Project:
    def __init__(self, *parts):
        self._parts = parts

    def all_parts(self):
        return [(None, p) for p in self._parts]


def _row(n, cy, x0=100.0):
    return [_Circle(x0 + i * 60.0, cy) for i in range(n)]


def test_a_plate_drawn_at_both_ends_reconciles_against_one_part():
    """B13, B14, B36, B37 and B16. Eight circles, four holes, two instances."""
    idx = _Idx(_row(4, 1171) + _row(4, 1324))
    led = reconcile_drawn_holes(_Project(_Part(4, instances=2)), idx, _Layout())
    assert (led["drawn_on_the_sheet"], led["modelled_times_instances"]) == (8, 8)
    assert led["short"] == 0
    assert led["errors"] == []


def test_holes_drawn_and_never_placed_are_reported():
    """B46 before the gauge chain was read: twenty drawn on the web, none of
    them modelled."""
    idx = _Idx(_row(10, 1162) + _row(10, 1205))
    led = reconcile_drawn_holes(_Project(_Part(4, instances=2)), idx, _Layout())
    assert led["short"] == 12
    assert "HOLES_DRAWN_BUT_NOT_MODELLED" in led["errors"][0]
    assert "20" in led["errors"][0] and "8" in led["errors"][0]


def test_modelling_more_than_the_sheet_draws_is_not_an_error():
    """The ordinary case. A bolt group is drawn once and cut into every instance
    of the part, so the model holds more than the sheet shows."""
    idx = _Idx(_row(4, 1171))
    led = reconcile_drawn_holes(_Project(_Part(4, instances=6)), idx, _Layout())
    assert led["modelled_times_instances"] == 24
    assert led["short"] == 0
    assert led["errors"] == []


def test_a_part_with_no_instances_recorded_still_counts_once():
    idx = _Idx(_row(4, 1171))
    part = _Part(4)
    part.instance_placements = []
    led = reconcile_drawn_holes(_Project(part), idx, _Layout())
    assert led["modelled_times_instances"] == 4


def test_the_projection_symbol_is_not_owed_a_hole():
    """B10, B43, P1, SP6 and SP8 draw nothing round except the title block."""
    idx = _Idx([_Circle(3283, 2196, 8.83), _Circle(3283, 2196, 6.62)])
    led = reconcile_drawn_holes(_Project(_Part(0)), idx, _Layout())
    assert led["drawn_on_the_sheet"] == 0
    assert led["errors"] == []


def test_a_sheet_with_no_holes_at_all_reconciles():
    led = reconcile_drawn_holes(_Project(_Part(0)), _Idx(), _Layout())
    assert (led["drawn_on_the_sheet"], led["short"]) == (0, 0)


def test_one_missing_hole_is_reported_in_the_singular():
    idx = _Idx(_row(2, 1171))
    led = reconcile_drawn_holes(_Project(_Part(1)), idx, _Layout())
    assert led["short"] == 1
    assert "1 were read off the sheet and never placed" in led["errors"][0]
