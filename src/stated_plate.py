"""The plate on a single-part detail sheet, read off its one view.

A Tekla shaft drawing for a plate looks like one for a beam and is read by
nothing. The cutting list names it - ``FLT10*250``, 550 long - the reader
builds a part from those three numbers and stops, so F1101 came out as a
550 x 250 rectangle with no shape and no holes, while seven holes and a
seven-sided outline sat on the sheet. Worse, it said nothing: no refusal, no
validation message, just a part that looked finished.

Why the existing readers do not cover it:

``part_detail``   wants two views and takes the scale from the plate seen on
                  edge. These sheets draw one view and no edge.
``eltel_sheet``   reads a plate from a detail at a fixed mm-per-point, which
                  is that issuer's convention and not this one's.
``member_*``      wants a section standing in the views to fix the scale, and
                  a plate has none.

So the scale comes from the only thing left, and it is a good one: **the
cutting list states the plate's two sides, and the outline is drawn to them.**
The ring's own bounding box against those two figures gives a scale each way,
and the two have to agree - which is the check that the ring found really is
the plate and not a dimension frame or the title block.

Nothing here reads a size out of the drawing and then uses it as if measured:
the sides come from the schedule, the shape and the holes from the ink.
"""

from __future__ import annotations

import math

#: The two scales - one from each side of the plate - have to agree this
#: closely. They are the same drawing at the same scale, so a real outline
#: agrees to well inside this; a dimension frame does not agree at all.
SCALE_AGREE = 0.04

#: A ring has to enclose at least this share of the stated area to be the
#: plate rather than something drawn inside it.
MIN_AREA_SHARE = 0.55

#: Corners closer than this are one corner drawn twice.
SAME_POINT_PT = 0.6

#: A hole mark smaller than this is a dimension tick.
DOT_MIN_PT = 2.0

GREEN = (0.329, 0.925, 0.329)
COLOUR_TOL = 0.02


def _is_green(colour) -> bool:
    return (colour is not None
            and all(abs(a - b) < COLOUR_TOL for a, b in zip(colour, GREEN)))


def rings(segs) -> list[list[tuple[float, float]]]:
    """Closed rings walked out of a bag of line segments.

    The outline arrives as separate strokes - F1101's two chamfers are their
    own paths - so the ring has to be walked rather than read off one path.
    At each vertex the walk takes the turn that keeps the ring tight, which
    is what stops it wandering off down a dimension line that happens to
    touch a corner.
    """
    ends: dict[tuple[float, float], list[int]] = {}

    def key(x, y):
        for k in ends:
            if abs(k[0] - x) <= SAME_POINT_PT and abs(k[1] - y) <= SAME_POINT_PT:
                return k
        return (x, y)

    nodes: list[tuple] = []
    for x0, y0, x1, y1 in segs:
        if math.hypot(x1 - x0, y1 - y0) < 0.5:
            continue
        a, b = key(x0, y0), key(x1, y1)
        if a == b:
            continue
        i = len(nodes)
        nodes.append((a, b))
        ends.setdefault(a, []).append(i)
        ends.setdefault(b, []).append(i)

    out: list[list[tuple[float, float]]] = []
    used: set[int] = set()
    for start_i in range(len(nodes)):
        if start_i in used:
            continue
        a, b = nodes[start_i]
        ring = [a, b]
        chain = {start_i}
        here, came_from = b, a
        while True:
            options = [j for j in ends.get(here, [])
                       if j not in chain and j not in used]
            if not options:
                break
            # The tightest turn, measured against the way we arrived.
            inbound = math.atan2(here[1] - came_from[1], here[0] - came_from[0])

            def turn(j):
                p, q = nodes[j]
                nxt = q if p == here else p
                out_ang = math.atan2(nxt[1] - here[1], nxt[0] - here[0])
                return (out_ang - inbound) % (2 * math.pi)

            j = min(options, key=turn)
            p, q = nodes[j]
            nxt = q if p == here else p
            chain.add(j)
            came_from, here = here, nxt
            if here == ring[0]:
                ring.append(here)
                out.append(ring)
                used |= chain
                break
            ring.append(here)
            if len(ring) > 64:
                break
    return out


def inside(ring, x: float, y: float) -> bool:
    """Is this point in the steel?

    A crossing count, not a bounding box. The box of a chamfered plate takes
    in the corners that were cut off it, and anything green drawn there -
    another part's hole, a leader's dot - was being claimed as this plate's.
    F1101 is chamfered on both top corners, which is exactly the shape that
    hides the difference.
    """
    hit = False
    n = len(ring)
    for i in range(n):
        x0, y0 = ring[i]
        x1, y1 = ring[(i + 1) % n]
        if (y0 > y) != (y1 > y):
            if y1 != y0 and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
                hit = not hit
    return hit


def _area(points) -> float:
    a = 0.0
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        a += x0 * y1 - x1 * y0
    return abs(a) / 2.0


def outline_of(page, length_mm: float, width_mm: float):
    """The plate's ring and the scale it is drawn at, or ``None``.

    The ring is accepted only when both of the plate's sides scale the same
    way. A frame round a dimension block has the wrong proportions and is
    refused rather than scaled into something plausible.
    """
    from .member_outline import merge_collinear, split_at_junctions, strokes

    if not (length_mm and width_mm):
        return None
    segs = split_at_junctions(merge_collinear(strokes(page)))
    best = None
    for ring in rings(segs):
        xs = [p[0] for p in ring]
        ys = [p[1] for p in ring]
        w_pt, h_pt = max(xs) - min(xs), max(ys) - min(ys)
        if w_pt < 20 or h_pt < 10:
            continue
        for along, across in ((length_mm, width_mm), (width_mm, length_mm)):
            sx, sy = w_pt / along, h_pt / across
            if not sx or not sy:
                continue
            if abs(sx - sy) / max(sx, sy) > SCALE_AGREE:
                continue
            scale = (sx + sy) / 2.0
            if _area(ring) < MIN_AREA_SHARE * along * across * scale * scale:
                continue
            score = _area(ring)
            if best is None or score > best["score"]:
                best = {"ring": ring, "scale": scale, "score": score,
                        "along_mm": along, "across_mm": across,
                        "x0": min(xs), "y1": max(ys),
                        "swapped": along != length_mm}
    return best


def holes_on(page, found, uno_diameter: float | None = None):
    """Every green disc inside the plate's ring, in the plate's own datum.

    Measured from the ring's bottom-left corner with the gauge running up,
    which is how the sheet dimensions them and how DSTV states them.
    """
    from .member_holes import diameter_of

    ring = found["ring"]
    scale, x0, y1 = found["scale"], found["x0"], found["y1"]
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    out = []
    for item in page.get_drawings():
        if not _is_green(item.get("fill")):
            continue
        if not any(shape[0] == "c" for shape in item["items"]):
            continue
        r = item["rect"]
        if r.width < DOT_MIN_PT or abs(r.width - r.height) > 1.5:
            continue
        cx, cy = (r.x0 + r.x1) / 2.0, (r.y0 + r.y1) / 2.0
        if not (min(xs) - 1 <= cx <= max(xs) + 1
                and min(ys) - 1 <= cy <= max(ys) + 1):
            continue
        # ...and actually in the steel, not merely in its box.
        if not inside(ring, cx, cy):
            continue
        # The note says "ALL HOLES: 22.0 Dia. UNO" and *unless noted
        # otherwise* is part of what it says. F1101 draws six 22s and a 14,
        # and the 14 plots at 14.71 - well under the note, never over it.
        # Falling back to the note whenever the mark could not be matched
        # exactly put a 22 where the drawing's own balloon says 14, which on
        # a machine is a hole that will not hold the bolt it was sized for.
        size, how = diameter_of(r.width, scale, uno_diameter)
        out.append({"x_mm": round((cx - x0) / scale, 1),
                    "y_mm": round((y1 - cy) / scale, 1),
                    "diameter_mm": size, "how": how,
                    "ink": (r.x0, r.y0, r.x1, r.y1)})
    out.sort(key=lambda h: (h["x_mm"], h["y_mm"]))
    return out


def _turn(x: float, y: float, length_mm: float) -> tuple[float, float]:
    """A quarter turn, from the drawn frame into the plate's own.

    The drawn frame has the plate's width across the page and its length up
    it; DSTV wants x along the length and y across the width. Turned, not
    transposed: a transpose mirrors the plate, and a mirrored plate is a
    different part - left hand against right hand - which is the one error
    a hole pattern will not show up until the piece is held against its mate.
    """
    return round(length_mm - y, 1), round(x, 1)


def read(page, length_mm: float, width_mm: float,
         uno_diameter: float | None = None) -> dict:
    """The plate's shape and holes, or an honest account of why not."""
    found = outline_of(page, length_mm, width_mm)
    if found is None:
        return {"points": [], "holes": [], "scale": None,
                "why": ("PLATE_OUTLINE_NOT_TRACED: no closed outline on this "
                        f"sheet scales to {length_mm:g} x {width_mm:g} on "
                        "both sides at once")}
    ring, scale = found["ring"], found["scale"]
    pts = [(round((x - found["x0"]) / scale, 1),
            round((found["y1"] - y) / scale, 1)) for x, y in ring]
    holes = holes_on(page, found, uno_diameter)

    # A detail is drawn whichever way round it fits, so the plate's width
    # may be the one running across the page. ``outline_of`` works that out
    # and says so; turning the reading back is what was missing, and without
    # it eleven plates came out with the right number of holes in the wrong
    # places - F4082's pair at (24, 30) and (110, 30) against a real
    # (183.2, 24) and (183.2, 110). The right count at the wrong coordinates
    # is the worst shape a defect can take: nothing downstream counts short.
    if found["swapped"]:
        pts = [_turn(x, y, length_mm) for x, y in pts]
        for h in holes:
            h["x_mm"], h["y_mm"] = _turn(h["x_mm"], h["y_mm"], length_mm)
        holes.sort(key=lambda h: (h["x_mm"], h["y_mm"]))

    return {
        "points": pts, "holes": holes, "scale": scale,
        "swapped": found["swapped"],
        "why": (f"PLATE_TRACED_FROM_ITS_VIEW: {len(pts) - 1} corners at "
                f"{scale:.5f} pt/mm, both sides agreeing; {len(holes)} hole(s) "
                f"inside it"),
    }
