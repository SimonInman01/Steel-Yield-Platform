"""Where a view is broken, and what that means for reading it.

A long member is drawn shortened: a length is taken out of the middle and the
contour is cut with a zigzag - two parallel lightning strokes across the part,
with the outline stopping at one and resuming at the other. Stated by the
fabricator: a section is detected where each of the view's contour vectors is
broken, generally with a wavy or zigzag line.

That mark is the only honest way to know a view is shortened. Comparing the
drawn length against the scheduled one infers it, and infers it wrongly whenever
the scale is not yet known - which on a shortened sheet is exactly when it is not
known, because the anchors that would settle the scale are the ones the break
just moved.

Two things follow from finding it:

**Nothing may be measured along that view.** The page distance between two
features spanning a break is short by however much was removed, and no scale
fixes that. The printed dimensions are the only reading.

**The view is in sections.** Between one break and the next the drawing is
continuous, so within a section page position and station still march together -
which is what lets a hole be matched to a printed station without measuring the
whole member.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

#: A zigzag stroke, either side of it. Long enough to cross the outline, short
#: enough not to be part of the part.
STROKE_MIN_PT = 8.0
STROKE_MAX_PT = 140.0
#: The two strokes of one zigzag run parallel and close together.
PAIR_MAX_GAP_PT = 40.0
PARALLEL_TOL_DEG = 6.0
#: Two zigzags this close in x are one break through several views.
SAME_BREAK_PT = 60.0
#: Hatching is parallel strokes as well, only many more of them.
HATCH_LOOK_PT = 120.0
HATCH_MAX_STROKES = 4


@dataclass
class Break:
    """One zigzag through a view, and where it cuts."""

    x: float
    y0: float
    y1: float
    strokes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"page_x": round(self.x, 2),
                "y0": round(self.y0, 2), "y1": round(self.y1, 2),
                "strokes": len(self.strokes)}


def _angle(line) -> float:
    return math.degrees(math.atan2(line.y1 - line.y0, line.x1 - line.x0)) % 180.0


def find_breaks(lines) -> list[Break]:
    """Every zigzag break mark on the sheet, left to right.

    The zigzag is found by its two parallel strokes rather than by the jogs
    between them: the jogs are axis-aligned and look exactly like the part's own
    outline, while a matched pair of slanted contour strokes a few points apart
    is not something a rolled section draws.
    """
    diagonals = [
        l for l in lines
        if getattr(l, "is_contour", True) and not getattr(l, "hidden", False)
        and abs(l.x1 - l.x0) > 0.6 and abs(l.y1 - l.y0) > 0.6
        and STROKE_MIN_PT <= l.length <= STROKE_MAX_PT
    ]
    used: set[int] = set()
    found: list[Break] = []
    for i, a in enumerate(diagonals):
        if i in used:
            continue
        for j in range(i + 1, len(diagonals)):
            if j in used:
                continue
            b = diagonals[j]
            if abs(_angle(a) - _angle(b)) > PARALLEL_TOL_DEG:
                continue
            if abs(a.length - b.length) > max(4.0, 0.25 * a.length):
                continue
            gap = math.hypot((a.x0 + a.x1) / 2 - (b.x0 + b.x1) / 2,
                             (a.y0 + a.y1) / 2 - (b.y0 + b.y1) / 2)
            if gap > PAIR_MAX_GAP_PT:
                continue
            # Hatching is parallel strokes too, and a lot of them. A break is a
            # *pair*: if the neighbourhood is full of strokes at this angle it is
            # a hatched section, not a zigzag. C6 and C13 otherwise report
            # nineteen and fourteen breaks that are section hatching.
            crowd = sum(
                1 for c in diagonals
                if abs(_angle(c) - _angle(a)) <= PARALLEL_TOL_DEG
                and math.hypot((c.x0 + c.x1) / 2 - (a.x0 + a.x1) / 2,
                               (c.y0 + c.y1) / 2 - (a.y0 + a.y1) / 2)
                <= HATCH_LOOK_PT
            )
            if crowd > HATCH_MAX_STROKES:
                continue
            used.update((i, j))
            xs = [a.x0, a.x1, b.x0, b.x1]
            ys = [a.y0, a.y1, b.y0, b.y1]
            found.append(Break(x=sum(xs) / 4.0, y0=min(ys), y1=max(ys),
                               strokes=[a.id, b.id]))
            break
    return sorted(found, key=lambda b: b.x)


def breaks_in(lines, band: tuple[float, float] | None = None) -> list[Break]:
    """The breaks that cut one view, given that view's own top and bottom."""
    out = find_breaks(lines)
    if band is None:
        return out
    top, bottom = band
    return [b for b in out if b.y1 >= top - 5.0 and b.y0 <= bottom + 5.0]


def is_shortened(lines, band: tuple[float, float] | None = None) -> bool:
    """True when this view has been broken, so nothing along it may be measured."""
    return bool(breaks_in(lines, band))


def sections_between(breaks: list[Break], x_from: float, x_to: float
                     ) -> list[tuple[float, float]]:
    """The continuous stretches of a view, in page x.

    Within one of these the drawing was not cut, so page position and station
    still march together. Across a break they do not, and no scale repairs it.
    """
    cuts = sorted(b.x for b in breaks if x_from < b.x < x_to)
    edges = [x_from, *cuts, x_to]
    return [(a, b) for a, b in zip(edges, edges[1:]) if b - a > 1.0]
