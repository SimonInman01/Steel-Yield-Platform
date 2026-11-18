"""Dimension chains, bounded by their own tick marks.

A chain is not "the numerals near this line". Grouping that way picks up
whatever else sits at the same height - on drawing 00007662 it swallowed a Poz
balloon and offered ``554`` as a dimension.

The sheet states the structure exactly. A dimension line carries a tick at every
measured point, and **each gap between consecutive ticks holds exactly one
value**. Normally that value is printed on the line inside its gap; where the
gap is too tight for the figures the detailer lifts them above the line or drops
them below, but they still belong to that gap. So the ticks are the chain, the
numerals are only its labels, and a value is assigned to the gap whose centre it
sits nearest rather than to whatever it happens to overlap.

That structure also pays for itself twice over:

* **It says when the reading is incomplete.** Gaps and values are counted
  against each other, so a value that went unread is a named empty gap rather
  than a chain that silently came up short.
* **It checks every value that was read.** The tick spacing is the same
  dimension measured in points. Divide one by the other and every segment of a
  chain must give the same scale - on 551 all thirty-two agreed within 2% and
  produced 1:15.00, which is what the title block says. A misread digit cannot
  survive that; it puts one segment wildly out of line with its neighbours.

Nothing here measures a length to *use* it. The printed value is the dimension.
The geometry is only ever asked whether it agrees.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field

#: A tick is a small square cross centred on the dimension line. On these sheets
#: it is drawn at a constant 3 pt whatever the view scale.
TICK_MIN, TICK_MAX = 2.5, 3.6

#: How far off the line a tick may sit and still belong to it.
TICK_BAND = 4.0

#: How far above or below the line a value may be lifted and still belong to a
#: gap. The detailer only moves it when the figures will not fit between the
#: ticks, and never moves it far.
VALUE_BAND = 12.0

#: Two ticks closer than this are the same point drawn twice.
SAME_TICK = 0.25

#: A segment whose measured scale differs from the chain's own median by more
#: than this is not consistent with the rest of the chain.
SCALE_TOL = 0.02

#: Beyond this a segment is not a misread but a dimension drawn across a
#: section break: the view is shortened there, so the value is far larger than
#: the span it is drawn over. Measured on 00007662 these run 380-540% over,
#: while everything true to scale sat inside 2%. Nothing lands between.
BREAK_RATIO = 1.5


@dataclass
class Segment:
    """One gap between consecutive ticks, and the value printed for it."""

    x0: float
    x1: float
    value: int | None = None

    @property
    def span_pt(self) -> float:
        return self.x1 - self.x0

    @property
    def centre(self) -> float:
        return (self.x0 + self.x1) / 2.0


@dataclass
class Chain:
    """A dimension line read end to end."""

    y: float
    segments: list[Segment] = field(default_factory=list)
    mm_per_pt: float | None = None
    disagreeing: list[int] = field(default_factory=list)
    crosses_break: list[int] = field(default_factory=list)

    @property
    def values(self) -> list[int | None]:
        return [s.value for s in self.segments]

    @property
    def unread(self) -> list[int]:
        return [i for i, s in enumerate(self.segments) if s.value is None]

    @property
    def total(self) -> int | None:
        """The chain's own length, or None while any segment is unread."""
        if self.unread:
            return None
        return sum(s.value for s in self.segments)

    def closes_on(self, length_mm: float, tol: float = 1.0) -> bool:
        t = self.total
        return t is not None and abs(t - length_mm) <= tol


def find_ticks(paths, line_y: float, x0: float, x1: float) -> list[float]:
    """The measured points on one dimension line, left to right.

    Duplicates are folded together: a point drawn twice is one point, and left
    as two it invents a gap of half a point that no value was ever printed for.
    """
    xs = []
    for p in paths:
        r = p["rect"]
        if not (TICK_MIN < r.width < TICK_MAX and TICK_MIN < r.height < TICK_MAX):
            continue
        if abs((r.y0 + r.y1) / 2.0 - line_y) > TICK_BAND:
            continue
        cx = (r.x0 + r.x1) / 2.0
        if x0 - 2 <= cx <= x1 + 2:
            xs.append(cx)
    xs.sort()
    out: list[float] = []
    for x in xs:
        if out and x - out[-1] <= SAME_TICK:
            continue
        out.append(x)
    return out


def build_chain(ticks: list[float], values, line_y: float) -> Chain:
    """Put each printed value in the gap it belongs to.

    ``values`` is an iterable of ``(centre_x, centre_y, text)``. A value goes to
    the gap whose centre is nearest, which is what handles the ones lifted clear
    of a tight gap - they stay over their own gap even when they overflow it.
    """
    chain = Chain(y=line_y, segments=[Segment(a, b) for a, b in zip(ticks, ticks[1:])])
    if not chain.segments:
        return chain
    # A value belongs to this chain only if it sits over it. Without that
    # bound, every numeral sharing the y band - from anywhere across the sheet -
    # is assigned to whichever end segment is nearest, and the two-values-claim-
    # one-gap rule then throws away the value that really was printed there. It
    # cost the short bracing angles their 20 mm end distances, and with them
    # their closure.
    reach = max(6.0, (chain.segments[-1].x1 - chain.segments[0].x0) * 0.06)
    left, right = chain.segments[0].x0 - reach, chain.segments[-1].x1 + reach

    claimed: dict[int, list[tuple[float, int]]] = {}
    for cx, cy, text in values:
        if abs(cy - line_y) > VALUE_BAND or not str(text).isdigit():
            continue
        if not (left <= cx <= right):
            continue
        k = min(range(len(chain.segments)),
                key=lambda i: abs(chain.segments[i].centre - cx))
        claimed.setdefault(k, []).append((abs(chain.segments[k].centre - cx), int(text)))
    for k, found in claimed.items():
        if len(found) == 1:
            chain.segments[k].value = found[0][1]
        else:
            # Two values competing for one gap means the reading is wrong
            # somewhere. Take neither - a chain is not improved by a coin toss.
            chain.segments[k].value = None
    verify(chain)
    return chain


def verify(chain: Chain) -> Chain:
    """Check every read value against the length its own ticks span.

    The tick spacing is the same dimension in points, so each segment yields a
    scale and on one chain they must all agree. The value came from the
    lettering and the span from the geometry, which makes this a real check and
    not a circular one - a 785 misread as 185 leaves one segment wildly out of
    line with its neighbours.

    It also sorts out the shortened views for free. A segment drawn across a
    section break carries its true value over a compressed span, so it reads
    hugely over scale - 380 to 540% on this sheet, against 2% for everything
    true to scale, with nothing in between. Those are the dimensions the
    detailer overscores, and they are excluded from the scale they would
    otherwise ruin while their printed value still counts in full toward the
    chain's total. What is left over, off by a little rather than a lot, is the
    reading to doubt.
    """
    pairs = [(i, s.span_pt, s.value) for i, s in enumerate(chain.segments)
             if s.value is not None and s.span_pt > 3.0]
    if len(pairs) < 3:
        return chain
    # The median first pass is taken over everything; break-spanners are the
    # minority on a chain, so they shift it very little, and one pass is enough
    # to tell them apart from the rest.
    rough = statistics.median(mm / pt for _i, pt, mm in pairs)
    true_scale = [(i, pt, mm) for i, pt, mm in pairs
                  if (mm / pt) / rough <= BREAK_RATIO]
    if len(true_scale) >= 3:
        median = statistics.median(mm / pt for _i, pt, mm in true_scale)
    else:
        median = rough
    chain.mm_per_pt = median
    chain.crosses_break = [i for i, pt, mm in pairs
                           if (mm / pt) / median > BREAK_RATIO]
    chain.disagreeing = [i for i, pt, mm in pairs
                         if i not in chain.crosses_break
                         and abs(mm / pt - median) / median > SCALE_TOL]
    return chain


def implied(chain: Chain, index: int) -> int | None:
    """What an unread segment must be, from its span and the chain's scale.

    Only for a gap too small to have been printed in. This is measurement, and
    measurement is what the printed dimensions exist to avoid - so it is offered
    as a reading the chain implies, to be confirmed, and never mixed silently
    into values that were actually read.
    """
    if chain.mm_per_pt is None or not (0 <= index < len(chain.segments)):
        return None
    seg = chain.segments[index]
    if seg.value is not None:
        return None
    return int(round(seg.span_pt * chain.mm_per_pt))
