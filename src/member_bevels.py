"""The angle a member's ends are cut at, read off the drawn end lines.

A rolled member with a bevelled end is drawn with that end leaning. The line
closing the elevation runs from the top edge to the bottom edge, and where
the end is sawn square it is vertical; where it is bevelled it leans by the
bevel. So the feature is in the ink, at full precision, and does not have to
be inferred from anything.

**The ink, not the note.** M1077 prints "2.4" on its face and its end lines
lean 3.32 degrees, which is what the NC export says it is - the printed
figure on that sheet belongs to something else. M1057 is the opposite case:
it prints "2.4" and both of its end lines are exactly vertical, and its NC
export records no end angle at all. Reading the words would have got both of
those wrong in opposite directions.

Finding the end line is the whole difficulty, because these elevations are
shortened. The member's own top and bottom edges are broken into segments
with gaps between them, so the longest horizontal line on the sheet is only
a piece of the member and its ends are break marks rather than the part's
ends. What identifies an end line instead is that it reaches from one edge
to the other: both of its endpoints sit on a long horizontal black line.
M1068 is the case that forced this - its edges run from x=322 to x=855 and
its real ends are at x=133 and x=1044, outside them entirely.
"""

from __future__ import annotations

import collections
import math

#: How far from vertical a line may lean and still be an end cut rather than
#: a cope, a stiffener or a bracing member crossing the view. M4053 carries
#: 21.95 degree cuts part way along it and 0.91 degree bevels at its ends.
MAX_LEAN_DEG = 25.0

#: Below this it is a saw cut drawn vertical, within plotting noise.
MIN_LEAN_DEG = 0.15

#: A horizontal line this long, in points, is a member edge rather than part
#: of a dimension or a note.
EDGE_PT = 60.0

#: How close an endpoint has to sit to an edge line to be on it.
ON_EDGE_PT = 0.6


def _segments(page):
    """Every straight line the part itself is drawn with.

    Black only. The dimension lines, leaders and the little arrowheads are
    drawn in grey and in no colour at all, and several of them lean at
    exactly the bevel angle - the leader pointing at a bevelled end is drawn
    parallel to it. Taking any sloped line would read the annotation instead
    of the part.
    """
    out = []
    for item in page.get_drawings():
        if item.get("color") != (0.0, 0.0, 0.0):
            continue
        for shape in item["items"]:
            if shape[0] != "l":
                continue
            a, b = shape[1], shape[2]
            out.append((a.x, a.y, b.x, b.y,
                        math.hypot(b.x - a.x, b.y - a.y)))
    return out


def _edge_rows(segments) -> list[float]:
    """The y of every long horizontal line: the member's edges."""
    rows = collections.Counter()
    for ax, ay, bx, by, length in segments:
        if abs(ay - by) < 0.4 and length > EDGE_PT:
            rows[round(ay, 1)] += 1
    return sorted(rows)


def candidates(page) -> list[dict]:
    """Every drawn line that closes the elevation between two edges."""
    segments = _segments(page)
    rows = _edge_rows(segments)
    if not rows:
        return []
    out = []
    for ax, ay, bx, by, length in segments:
        if length < 10.0:
            continue
        lean = 90.0 - (math.degrees(math.atan2(by - ay, bx - ax)) % 180.0)
        if not (MIN_LEAN_DEG < abs(lean) < MAX_LEAN_DEG):
            continue
        lo, hi = min(ay, by), max(ay, by)
        if not (any(abs(lo - r) < ON_EDGE_PT for r in rows)
                and any(abs(hi - r) < ON_EDGE_PT for r in rows)):
            continue
        out.append({"x": (ax + bx) / 2.0, "lean_deg": round(abs(lean), 3),
                    "leans": 1 if lean > 0 else -1, "length_pt": length,
                    "rows": (lo, hi),
                    "ink": (min(ax, bx), lo, max(ax, bx), hi)})
    out.sort(key=lambda c: c["x"])
    return out


def member_extent(page, rows_used) -> tuple[float, float] | None:
    """How far the member reaches, along the rows its ends stand on.

    Not the longest single line. These elevations are shortened, so an edge
    arrives as several collinear pieces with breaks between them, and the
    member reaches from the first piece to the last.
    """
    xs = []
    for ax, ay, bx, by, length in _segments(page):
        if abs(ay - by) >= 0.4 or length <= EDGE_PT:
            continue
        if any(abs(ay - r) < ON_EDGE_PT for r in rows_used):
            xs += [ax, bx]
    return (min(xs), max(xs)) if xs else None


def end_bevels(page) -> dict:
    """The bevel at each end of the member, or an empty answer.

    The ends are the outermost of these lines. A cut part way along is a
    cope or a notch and belongs to whatever reads those, not here.
    """
    found = candidates(page)
    if not found:
        return {}

    rows = {r for cut in found for r in cut["rows"]}
    extent = member_extent(page, rows)
    if extent is None:
        return {"START": found[0]} if len(found) == 1 else {
            "START": found[0], "FINISH": found[-1]}
    left, right = extent

    if len(found) == 1:
        # Which end it is, by where it stands - not a default. Defaulting a
        # lone bevel to the start put F4101, M1139, M4020, M4021 and M4022
        # on the wrong end of the member: every one of them is cut at the
        # finish, and every one was reported as a start cut with the right
        # angle, which is a part sawn back to front.
        cut = found[0]
        end = "START" if abs(cut["x"] - left) <= abs(cut["x"] - right) \
            else "FINISH"
        return {end: cut}

    out = {}
    if abs(found[0]["x"] - left) <= abs(found[0]["x"] - right):
        out["START"] = found[0]
    if abs(found[-1]["x"] - right) < abs(found[-1]["x"] - left):
        out["FINISH"] = found[-1]
    return out or {"START": found[0], "FINISH": found[-1]}


def as_end_cuts(page, length_mm: float | None):
    """The bevels as features, ready to hang on a part.

    ``normal`` points out of the member and leans with the drawn line, in
    the length-and-depth plane - which is the plane the elevation shows, and
    the only one a single view can speak for. A bevel that also leans across
    the width would need the plan view and is not claimed here.
    """
    from .fabrication_schema import EndCut, SourceEvidence

    out, notes = [], []
    for end, cut in end_bevels(page).items():
        angle = cut["lean_deg"]
        # Out of the member: back along its length at the start, forward at
        # the finish, leaning by the bevel.
        sign = -1.0 if end == "START" else 1.0
        nx = sign * math.cos(math.radians(angle))
        nz = cut["leans"] * math.sin(math.radians(angle))
        x_at = 0.0 if end == "START" else float(length_mm or 0.0)
        out.append(EndCut(
            end=end, normal=(round(nx, 6), 0.0, round(nz, 6)),
            x_at_centre=round(x_at, 3), angle_deg=angle,
            source="DRAWING",
            evidence=SourceEvidence(
                page=1, extraction_method="NATIVE_VECTOR", confidence=1.0,
                ink=cut["ink"],
                raw_value=f"end line leaning {angle:g} deg off vertical",
                note=("the line closing the elevation between the member's "
                      "two edges, measured off its own ink rather than any "
                      "printed figure"))))
    if out and not length_mm:
        notes.append("END_CUT_X_UNKNOWN: the member's length was not read, "
                     "so the finish plane has no station on the axis")
    return out, notes
