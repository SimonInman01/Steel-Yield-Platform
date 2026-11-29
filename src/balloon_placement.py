"""Where a part goes, read from the mark that names it.

A Tekla sheet labels every piece it draws: the part mark sits in a box and a
leader runs from the box to the piece itself. That is two facts in one mark -
*which* part, and *where* - and on a column sheet it is the only route to the
second, because the fittings are drawn edge-on and have no outline to match.

K324 is the case. Its 57 unplaced parts are 54 plates, and a 10 mm plate at
that sheet's scale is 1.6 pt wide in plan: a line, not a rectangle. The
two-view outline rule never matches one. The balloons were on the sheet the
whole time, one per piece - thirty of ``P1468``, three of ``P1317``.

**The rules this obeys**, from ``rules/``:

``machine_capabilities.yaml:longitudinal_dimensions``
    ``INCREMENTAL_CHAIN`` from ``LEFT_FACE_OF_MEMBER``, accumulated. Positions
    "cannot be measured off the elevation, which is length-compressed". So a
    leader foot is never scaled into a station directly; its page x is handed
    to the printed chain, which carries the accumulated values.

``drawing_notation.yaml:view_breaks``
    Within an unbroken stretch, page position and station march together;
    across a break, nothing is measurable. ``OrdinateChain.to_mm`` already
    applies this and says which basis it used, and a reading it had to
    extrapolate is refused here rather than believed.

``drawing_notation.yaml:stroke_colour``
    ``centre_and_leader: [0.0, 0.502, 0.502]``. The box and the leader are
    drawn in that colour and nothing else is, which is what separates a
    leader from the member's own contour and from a dimension line.

``machine_capabilities.yaml:plate_transverse_placement``
    ``CENTRED_ON_MEMBER_CENTRELINE`` unless a dimension says otherwise. The
    balloon gives the station and nothing else, so across and through the
    member stay at the convention, and the instance note says so.

**What it refuses, and why each one matters**

*A mark in a section.* A section's page x is a position across the member,
not along it, so the chain means nothing there. Unguarded, K324's ``P1323``
read 12194 mm on an 11650 mm column and ``P1463`` 12401.

*A station the chain had to extrapolate.* Outside the printed ticks there is
no statement to accumulate, only a measurement off a compressed view.

*More balloons than the schedule counts.* That is a misread of the ink, not a
part that exists more often than its own quantity says.

*A part that something else already placed.* An outline drawn in two views is
a stronger statement than a leader, so this never overrides one.
"""

from __future__ import annotations

from dataclasses import dataclass

#: The colour a box and its leader are drawn in, from
#: ``rules/drawing_notation.yaml:stroke_colour.annotation.centre_and_leader``.
LEADER_COLOUR = (0.0, 0.502, 0.502)
#: How far a channel may be from that, so a rounding in the PDF still matches.
COLOUR_TOL = 0.01

#: How far the box may stand off the text it encloses.
BOX_PAD_PT = 5.0
#: How near a leader must begin to a corner of the box to be its leader.
CORNER_PT = 3.0
#: How near two segments must meet to be one leader.
JOIN_PT = 0.8
#: A leader is a shelf and a slope, sometimes with a jog. More than this and
#: the walk is wandering through unrelated ink rather than following a line.
MAX_LEADER_SEGMENTS = 4

#: Bases ``OrdinateChain.to_mm`` reports that are a reading of the printed
#: chain. Anything else is a measurement the rules forbid on a broken view.
TRUSTED_BASES = ("ORDINATE_CHAIN_TRUE_SCALE", "ORDINATE_TICK_LOCAL")

#: Views whose page x runs along the member. A section's does not.
ALONG_THE_MEMBER = ("FRONT", "TOP", "BOTTOM")


@dataclass(frozen=True)
class Balloon:
    """One drawn mark: the text, its box, and where its leader lands."""

    mark: str
    view_kind: str
    box: tuple[float, float, float, float]
    foot: tuple[float, float]


def _is_leader_ink(line) -> bool:
    c = getattr(line, "colour", None)
    if not c or len(c) < 3:
        return False
    return all(abs(a - b) <= COLOUR_TOL for a, b in zip(c, LEADER_COLOUR))


def leader_ink(lines) -> list:
    """Every segment drawn in the leader colour."""
    return [l for l in lines if _is_leader_ink(l)]


def _horizontal(line) -> bool:
    return abs(line.y1 - line.y0) < 0.2


def enclosing_box(text, ink) -> tuple[float, float, float, float] | None:
    """The box around a mark: two horizontals bracketing its text.

    Matched on the horizontals alone. The ends are drawn as short arcs - a
    dozen 0.42 pt segments apiece - and requiring them found the box on some
    marks and not others for no reason the drawing intends.
    """
    wide = text.x0 - BOX_PAD_PT, text.x1 + BOX_PAD_PT
    above = [l for l in ink
             if _horizontal(l)
             and text.y0 - BOX_PAD_PT <= l.y0 <= text.y0 + 1.5
             and l.x0 <= wide[0] + BOX_PAD_PT and l.x1 >= wide[1] - BOX_PAD_PT]
    below = [l for l in ink
             if _horizontal(l)
             and text.y1 - 1.5 <= l.y0 <= text.y1 + BOX_PAD_PT
             and l.x0 <= wide[0] + BOX_PAD_PT and l.x1 >= wide[1] - BOX_PAD_PT]
    if not above or not below:
        return None
    a = min(above, key=lambda l: abs(l.y0 - text.y0))
    b = min(below, key=lambda l: abs(l.y0 - text.y1))
    return (min(a.x0, b.x0), min(a.y0, b.y0), max(a.x1, b.x1), max(a.y0, b.y0))


def _ends(line):
    return ((line.x0, line.y0), (line.x1, line.y1))


def leader_foot(box, ink) -> tuple[float, float] | None:
    """Walk the leader away from the box and return where it stops.

    The far end is the piece the mark is pointing at. Where several segments
    hang off the box - a sheet is dense with leader-coloured ink - the one
    that gets furthest from the box is taken, because a leader exists to
    reach away from its own label.
    """
    x0, y0, x1, y1 = box
    corners = ((x0, y0), (x1, y0), (x0, y1), (x1, y1))
    mid = ((x0 + x1) / 2.0, (y0 + y1) / 2.0)

    def in_box(p) -> bool:
        return (x0 - CORNER_PT <= p[0] <= x1 + CORNER_PT
                and y0 - CORNER_PT <= p[1] <= y1 + CORNER_PT)

    def reach(p) -> float:
        return ((p[0] - mid[0]) ** 2 + (p[1] - mid[1]) ** 2) ** 0.5

    best = None
    for line in ink:
        for near, far in (_ends(line), tuple(reversed(_ends(line)))):
            if not any(abs(near[0] - c[0]) < CORNER_PT
                       and abs(near[1] - c[1]) < CORNER_PT for c in corners):
                continue
            if in_box(far):
                continue
            here, used = far, {id(line)}
            for _ in range(MAX_LEADER_SEGMENTS):
                step = None
                for other in ink:
                    if id(other) in used:
                        continue
                    for a, b in (_ends(other), tuple(reversed(_ends(other)))):
                        if (abs(a[0] - here[0]) < JOIN_PT
                                and abs(a[1] - here[1]) < JOIN_PT
                                and not in_box(b)
                                and reach(b) > reach(here)):
                            step = (b, id(other))
                            break
                    if step:
                        break
                if not step:
                    break
                here, used = step[0], used | {step[1]}
            if best is None or reach(here) > reach(best):
                best = here
    return best


def balloons_for(marks, texts, ink, views) -> list[Balloon]:
    """Every drawn mark that names one of ``marks``, with its leader foot.

    Only views whose page x runs along the member are read. A section draws
    the member end-on, so a leader foot there is a position *across* it and
    the chain cannot speak about it at all.
    """
    out: list[Balloon] = []
    wanted = {m for m in marks if m}
    for t in texts:
        s = (t.text or "").strip()
        if s not in wanted:
            continue
        box = enclosing_box(t, ink)
        if box is None:
            continue
        foot = leader_foot(box, ink)
        if foot is None:
            continue
        # The **foot** says which view this mark speaks about, not the text.
        #
        # A box is placed where it is legible - pushed out of the drawing, past
        # the edge of its own view, into the white space beside it - while the
        # leader reaches back to the piece. K323 sets P1308's box 33 pt left of
        # where the elevation's own geometry begins, so the text is in no view
        # at all and the mark was dropped, though its leader lands on the
        # member 40 mm along. K324 does the same to a P1468 beside the
        # underside view.
        #
        # Reading the foot also tightens the refusal this already makes: a mark
        # whose box sits in a long view but whose leader lands in a section, or
        # off every view, used to be read against the chain anyway. K354 has
        # one. A section's page x is a position across the member, so that
        # reading was never a station.
        kind = None
        for v in views:
            if not v.bbox or v.kind not in ALONG_THE_MEMBER:
                continue
            bx0, by0, bx1, by1 = v.bbox
            if bx0 <= foot[0] <= bx1 and by0 <= foot[1] <= by1:
                kind = v.kind
                break
        if kind is None:
            continue
        out.append(Balloon(mark=s, view_kind=kind, box=box, foot=foot))
    return out


def stations_by_mark(balloons, chain, length_mm: float) -> dict:
    """Station for every balloon whose reading the printed chain supports."""
    found: dict[str, list[dict]] = {}
    for b in balloons:
        mm, basis = chain.to_mm(b.foot[0])
        rec = {"station_mm": None if mm is None else round(float(mm), 1),
               "basis": basis, "view": b.view_kind,
               "page_x": round(b.foot[0], 2)}
        if mm is None or basis not in TRUSTED_BASES:
            rec["refused"] = ("the chain could not place this page position "
                              f"from its printed ticks ({basis})")
        elif not (-1.0 <= float(mm) <= length_mm + 1.0):
            rec["refused"] = (f"{float(mm):.0f} mm is off a {length_mm:g} mm "
                              f"member, so the mark is not on it")
        found.setdefault(b.mark, []).append(rec)
    return found
