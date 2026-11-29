"""Reading the part marks: what they say, and what they do not.

A Tekla sheet draws one mark per piece, in a box, with a leader to the piece.
That is genuinely two facts - which part, and roughly where - and the second
one looked like the answer to the placement gap: K324's 54 unplaced parts are
plates, drawn edge-on at 1.6 pt wide, with no outline for the two-view rule
to match, and every one of them is ballooned.

It was built, and then measured against the detailer's own model on all five
columns. **Stationing a part at its leader's foot put 133 pieces somewhere
other than where they are, against 2 before.** The foot is not a datum. It is
wherever the arrow was drawn, so the error scales with the part's own size:

    P1496   L60/10     100 long    exact
    Pr1909  UNP240     700 long    103.6, 103.7, 103.7 mm out
    P1328   PL10*428   465 long    404 mm out
    P1330   PL10*352   464 long    911 mm out
    P1324   PL15*185   x6          114 to 786 mm out, around 3 modelled
                                   positions, with no offset to solve for

A part left at the origin is the reader declining to say. A part 911 mm from
where it goes is the reader saying something false, and in a fabrication
model that is far the worse of the two.

So the marks are read for the **count**, which the sheet states plainly and
which the schedule then corroborates - three Pr1909 marks for a schedule that
says three. That took multiplicity across the five columns from 217/243 to
229/243 and left the placement figures exactly where they were.

These tests pin both halves: that the reading works, and that it is not used
to place anything.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from src.balloon_placement import (LEADER_COLOUR, Balloon, balloons_for,
                                   enclosing_box, leader_foot, leader_ink,
                                   stations_by_mark)
from src.pdf_vector import TextObj


@dataclass
class _Line:
    x0: float
    y0: float
    x1: float
    y1: float
    colour: tuple | None = LEADER_COLOUR
    id: str = "l"


@dataclass
class _View:
    kind: str
    label: str
    bbox: tuple | None


@dataclass
class _Chain:
    """Just enough of an OrdinateChain to answer to_mm."""

    ticks: list = field(default_factory=list)
    answer: tuple = (1000.0, "ORDINATE_CHAIN_TRUE_SCALE")

    def to_mm(self, page_x):
        return self.answer


def _text(s, x0, y0, w=38.0, h=15.0):
    return TextObj(id="t", text=s, x0=x0, y0=y0, x1=x0 + w, y1=y0 + h,
                   size=13.4, font="f", dir=(1.0, 0.0))


def _boxed(text, lead_to=(2460.0, 1480.0)):
    """A mark in its box, with a leader running off to ``lead_to``."""
    top = _Line(text.x0 - 3, text.y0 - 0.5, text.x1 + 5, text.y0 - 0.5)
    bot = _Line(text.x0 - 3, text.y1 + 0.5, text.x1 + 5, text.y1 + 0.5)
    corner = (text.x1 + 5, text.y0 - 0.5)
    lead = _Line(corner[0], corner[1], lead_to[0], lead_to[1])
    return [top, bot, lead]


# -- the ink ---------------------------------------------------------------

def test_only_the_leader_colour_is_read():
    """Black is the steel, blue the dimensions, magenta the welds. Reading
    the box off any of those would find a box round half the sheet."""
    teal = _Line(0, 0, 10, 0)
    black = _Line(0, 0, 10, 0, colour=(0.0, 0.0, 0.0))
    blue = _Line(0, 0, 10, 0, colour=(0.2, 0.2, 0.6))
    none = _Line(0, 0, 10, 0, colour=None)
    assert leader_ink([teal, black, blue, none]) == [teal]


def test_a_rounding_in_the_colour_still_matches():
    near = _Line(0, 0, 10, 0, colour=(0.0, 0.502, 0.502))
    assert leader_ink([near]) == [near]


# -- the box ---------------------------------------------------------------

def test_the_box_is_the_pair_of_rules_bracketing_the_text():
    t = _text("P1468", 2375.2, 1521.2)
    ink = _boxed(t)
    box = enclosing_box(t, ink)
    assert box is not None
    assert box[1] < t.y0 and box[3] > t.y1


def test_a_mark_with_no_box_is_not_invented():
    t = _text("P1468", 2375.2, 1521.2)
    assert enclosing_box(t, []) is None


def test_a_rule_that_does_not_span_the_text_is_not_its_box():
    """A dimension line passing under a mark is not a box round it."""
    t = _text("P1468", 2375.2, 1521.2)
    short = [_Line(t.x0 - 3, t.y0 - 0.5, t.x0 + 4, t.y0 - 0.5),
             _Line(t.x0 - 3, t.y1 + 0.5, t.x0 + 4, t.y1 + 0.5)]
    assert enclosing_box(t, short) is None


# -- the leader ------------------------------------------------------------

def test_the_leader_is_followed_away_from_its_own_box():
    t = _text("P1468", 2375.2, 1521.2)
    ink = _boxed(t, lead_to=(2460.0, 1480.0))
    foot = leader_foot(enclosing_box(t, ink), ink)
    assert foot == pytest.approx((2460.0, 1480.0))


def test_a_box_with_nothing_hanging_off_it_has_no_foot():
    t = _text("P1468", 2375.2, 1521.2)
    ink = _boxed(t)[:2]                      # the box, no leader
    assert leader_foot(enclosing_box(t, ink), ink) is None


def test_a_leader_drawn_as_a_shelf_and_a_slope_is_followed_to_the_end():
    """Tekla draws most of them as two segments, and the far one is the one
    that reaches the steel."""
    t = _text("P1317", 1664.1, 880.9)
    box = (t.x0 - 3, t.y0 - 0.5, t.x1 + 5, t.y1 + 0.5)
    ink = [_Line(box[0], box[1], box[2], box[1]),
           _Line(box[0], box[3], box[2], box[3]),
           _Line(box[2], box[1], 1740.0, 840.0),      # the slope
           _Line(1740.0, 840.0, 1900.0, 840.0)]       # the shelf
    assert leader_foot(box, ink) == pytest.approx((1900.0, 840.0))


# -- which views may be read ----------------------------------------------

def _views():
    return [_View("FRONT", "Vooraanzicht", (452, 812, 2874, 1230)),
            _View("BOTTOM", "Onderaanzicht", (521, 999, 2868, 1615)),
            _View("SECTION", "A - A", (2924, 881, 3328, 1057))]


def test_a_mark_in_a_section_is_not_read():
    """A section's page x is a position ACROSS the member. Read against the
    chain it gave K324's P1323 a station of 12194 on an 11650 column."""
    t = _text("P1323", 3000.0, 950.0)
    ink = _boxed(t, lead_to=(3100.0, 930.0))
    assert balloons_for(["P1323"], [t], ink, _views()) == []


def test_a_mark_in_the_elevation_is_read():
    t = _text("P1317", 1664.1, 880.9)
    ink = _boxed(t, lead_to=(1740.0, 860.0))
    got = balloons_for(["P1317"], [t], ink, _views())
    assert len(got) == 1 and got[0].view_kind == "FRONT"


def test_a_mark_nobody_asked_about_is_ignored():
    t = _text("P9999", 1664.1, 880.9)
    ink = _boxed(t, lead_to=(1740.0, 860.0))
    assert balloons_for(["P1317"], [t], ink, _views()) == []


# -- what the chain will and will not stand behind -------------------------

def _balloon(mark="P1", foot=(1000.0, 900.0)):
    return Balloon(mark=mark, view_kind="FRONT",
                   box=(0.0, 0.0, 1.0, 1.0), foot=foot)


@pytest.mark.parametrize("basis", ["ORDINATE_CHAIN_TRUE_SCALE",
                                   "ORDINATE_TICK_LOCAL"])
def test_a_reading_the_printed_chain_supports_is_kept(basis):
    chain = _Chain(answer=(3120.0, basis))
    got = stations_by_mark([_balloon()], chain, 11650.0)
    assert "refused" not in got["P1"][0]
    assert got["P1"][0]["station_mm"] == 3120.0


def test_an_extrapolated_reading_is_refused():
    """Outside the printed ticks there is no statement to accumulate, only a
    measurement off a compressed view - which the rules forbid."""
    chain = _Chain(answer=(12194.0, "ORDINATE_TICK_EXTRAPOLATED"))
    got = stations_by_mark([_balloon()], chain, 11650.0)
    assert "refused" in got["P1"][0]


def test_a_station_off_the_end_of_the_member_is_refused():
    chain = _Chain(answer=(13000.0, "ORDINATE_CHAIN_TRUE_SCALE"))
    got = stations_by_mark([_balloon()], chain, 11650.0)
    assert "refused" in got["P1"][0]
    assert "11650" in got["P1"][0]["refused"]


def test_a_chain_that_cannot_answer_is_refused():
    chain = _Chain(answer=(None, "NO_CHAIN"))
    got = stations_by_mark([_balloon()], chain, 11650.0)
    assert "refused" in got["P1"][0]


# -- and the whole point: it counts, it does not place ---------------------

def test_the_module_offers_no_way_to_station_a_part():
    """The measurement that settled this is in the module docstring. This
    asserts the conclusion survives a later edit: nothing here returns a
    placement, and the pipeline takes the count alone.
    """
    import src.balloon_placement as bp

    assert "stations_by_mark" in dir(bp)
    # The reading exists - it is how a refusal is decided - but the pipeline
    # pass that consumes it must not write a station from it.
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "src" / "pipeline.py"
           ).read_text(encoding="utf-8")
    body = src.split("def _place_from_balloons", 1)[1].split("\ndef ", 1)[0]
    assert "COUNTED_FROM_PART_MARKS" in body
    assert "station_mm" not in body.split("# The marks COUNT", 1)[1]
