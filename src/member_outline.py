"""The cut shape of a member's faces: the outline each view draws.

A bevel, a cope and a notch are not three features. They are one thing seen
three times - the drawn outline of a face - and reading them as three
detectors is how you end up with a member that has an end angle, no cope and
no contour, which is what this project had.

So this reads the outline, and the names come out of the shape:

* an end closed by one leaning line is a **bevel**;
* an end closed by a staircase that steps in from the member's extreme end is
  a **cope**, the step's depth being how far the flange is cut back;
* a square end is a vertical, and is worth saying as plainly as the others.

**Where the shape is, and why that is the whole design.** Every cut shape in
this corpus stands within 500 mm of an end of its member, and 130 of the 135
within 200 mm. Nothing is notched along its length. That matters because
these elevations are shortened: a station measured along one is short by
however much was taken out, so a contour cannot be traced end to end at any
scale. It can be assembled - the printed length gives the two ends, and the
shape at each end is measured locally, inside one unbroken piece of the view,
where page distance and station still march together.

**The walk.** From the far edge of the view at one end, follow the ink to the
near edge, preferring to move across the member rather than along it. Each
corner it turns is a vertex. M4037's web reads

    (125, 303.4) (125, 228.4) (0, 228.4) (0, 30) (125, 30) (125, 0)

and its export says the same six corners, to a tenth of a millimetre - a
125 mm cope at each end, 75 deep into the top flange and 30 into the bottom.

**Collinear strokes are joined first.** The drawing splits the cut face into
one stroke per flange thickness, so a web cut straight from the flange face
to the cope arrives as two strokes meeting end to end. Walked as drawn, that
meeting point becomes a vertex on the contour at the flange's inner face,
which is not a corner of anything - the part has no feature there.
"""

from __future__ import annotations

import math

#: How far from a member's end a cut shape may reach. Every one in this
#: corpus is inside 500 mm; the rest of the view is the length, and the
#: length is shortened, so nothing out there may be measured anyway.
ZONE_MM = 600.0

#: Two stroke ends this close are the same point.
SNAP_PT = 0.45

#: A stroke within this of horizontal or vertical is taken to be it.
SQUARE_PT = 0.3

#: Below this a step is plotting noise rather than a cut.
MIN_STEP_MM = 1.5

#: How far a corner has to stand off the line between its neighbours to be a
#: corner. A bevelled end is drawn as one stroke per flange thickness and
#: they do not lie quite on one line - M4028's part by a sixth of a
#: millimetre - so walked as drawn it gains two vertices the part has not
#: got. Half a millimetre, because that is the rounding these sheets print
#: at and no reading here is better than that.
CORNER_MM = 0.5

#: A cope cuts into a flange. One claiming to take most of the section is a
#: misread - that is a bevel, or a shape this does not understand.
MAX_COPE_FRACTION = 0.8

#: Shorter than this along the member and it is not a cope. The contour
#: still carries the corner - it is drawn and it is real - but calling a
#: four millimetre step a cope puts a saw-and-cope operation on a part that
#: wants a corner taken off.
MIN_COPE_MM = 8.0

#: How many steps the walk may take before it is lost. A staircase at one end
#: of a member is a handful of corners; anything longer is the walk wandering
#: into the view rather than following the cut.
MAX_STEPS = 24


def strokes(page) -> list[tuple[float, float, float, float]]:
    """Every black line the part is drawn with, rectangles included.

    Black only, for the reason the bevel reader takes black only: the
    dimension lines and the leaders are drawn in grey, and on these sheets
    several of them run at exactly the angle of the cut they point at.
    """
    out = []
    for item in page.get_drawings():
        if item.get("color") != (0.0, 0.0, 0.0):
            continue
        for shape in item["items"]:
            if shape[0] == "l":
                a, b = shape[1], shape[2]
                out.append((a.x, a.y, b.x, b.y))
            elif shape[0] == "re":
                r = shape[1]
                out += [(r.x0, r.y0, r.x1, r.y0), (r.x1, r.y0, r.x1, r.y1),
                        (r.x1, r.y1, r.x0, r.y1), (r.x0, r.y1, r.x0, r.y0)]
    return out


def _tidy(segs):
    """Square up the nearly-square strokes, and drop the repeats.

    The repeats matter more than they look. These drawings paint the same
    short stroke twice, once each way round - M1063's end face arrives as
    (406.2 to 409.0) and (409.0 to 406.2) - and joining those two end to end
    produces a stroke of no length at all, which then takes the real end face
    with it. The member's square end disappears and the walk has nothing to
    follow. Dedupe first, the same way a traced outline has to dedupe its
    vertices before it merges collinear ones.
    """
    seen, out = set(), []
    for ax, ay, bx, by in segs:
        if math.hypot(bx - ax, by - ay) < 0.05:
            continue
        if abs(ay - by) < SQUARE_PT:
            ay = by = (ay + by) / 2.0
        if abs(ax - bx) < SQUARE_PT:
            ax = bx = (ax + bx) / 2.0
        ends = tuple(sorted(((round(ax, 2), round(ay, 2)),
                             (round(bx, 2), round(by, 2)))))
        if ends in seen:
            continue
        seen.add(ends)
        out.append((ax, ay, bx, by))
    return out


def merge_collinear(segs):
    """Join strokes that lie along one line and meet end to end.

    The drawing cuts the web's end face into a piece per flange thickness,
    so a straight cut arrives as two or three strokes in a row. Each meeting
    point would otherwise be walked as a corner of the contour, at the
    flange's inner face, where the part has no corner at all.

    Only exact neighbours are joined, and only along the same line. Two
    strokes that merely cross are left alone: a crossing is where the walk
    has a choice to make, and taking it away is how a reading goes confidently
    through the middle of something.
    """
    segs = _tidy(segs)
    changed = True
    while changed:
        changed = False
        out, used = [], set()
        for i, a in enumerate(segs):
            if i in used:
                continue
            for j in range(i + 1, len(segs)):
                if j in used:
                    continue
                joined = _join(a, segs[j])
                if joined is not None:
                    a = joined
                    used.add(j)
                    changed = True
            out.append(a)
            used.add(i)
        segs = out
    return segs


def _join(a, b):
    """The one stroke these two make, if they make one."""
    if not _same_line(a, b):
        return None
    pts = [(a[0], a[1]), (a[2], a[3]), (b[0], b[1]), (b[2], b[3])]
    # Containment first. An exact repeat satisfies both tests, and joining it
    # end to end instead collapses it to a point.
    if all(_on(a, p) for p in pts[2:]):
        return a
    if all(_on(b, p) for p in pts[:2]):
        return b
    for p in ((a[0], a[1]), (a[2], a[3])):
        for q in ((b[0], b[1]), (b[2], b[3])):
            if math.dist(p, q) < SNAP_PT:
                far_a = (a[2], a[3]) if p == (a[0], a[1]) else (a[0], a[1])
                far_b = (b[2], b[3]) if q == (b[0], b[1]) else (b[0], b[1])
                if math.dist(far_a, far_b) < SNAP_PT:
                    return None       # the two double back: no stroke at all
                return (far_a[0], far_a[1], far_b[0], far_b[1])
    return None


def _same_line(a, b) -> bool:
    ux, uy = a[2] - a[0], a[3] - a[1]
    vx, vy = b[2] - b[0], b[3] - b[1]
    la, lb = math.hypot(ux, uy), math.hypot(vx, vy)
    if la < 1e-9 or lb < 1e-9:
        return False
    if abs(ux * vy - uy * vx) / (la * lb) > 0.01:
        return False
    wx, wy = b[0] - a[0], b[1] - a[1]
    return abs(ux * wy - uy * wx) / la < SNAP_PT


def _on(seg, p) -> bool:
    ax, ay, bx, by = seg
    ux, uy = bx - ax, by - ay
    span = ux * ux + uy * uy
    if span < 1e-12:
        return False
    t = ((p[0] - ax) * ux + (p[1] - ay) * uy) / span
    if not -0.001 <= t <= 1.001:
        return False
    near = (ax + t * ux, ay + t * uy)
    return math.dist(p, near) < SNAP_PT


def end_shape(segs, band, end: str, zone_pt: float,
              anchor: float) -> list[tuple[float, float]] | None:
    """The drawn outline at one end of one view, in page coordinates.

    Walked from the view's upper edge to its lower one. At each corner the
    step that carries it further across the member is preferred to the one
    that carries it along: along is the member's own edge running away into
    the view, and following that is how a walk leaves the cut and starts
    tracing the length.

    ``anchor`` is where the member's own edge ends on the page, taken from
    the long runs rather than from whatever ink happens to lie at that
    height. M1006 draws a section through the channel to the left of its
    elevation and at exactly the same levels, so the leftmost ink in the
    band belongs to a different view of the part - started from there, the
    walk traced the section's flange toes and called them the member's end.
    """
    top, bottom = band["top"], band["bottom"]
    inside = [s for s in segs
              if min(s[1], s[3]) > top - 1.0 and max(s[1], s[3]) < bottom + 1.0]
    if not inside:
        return None
    edge = anchor
    outward = -1.0 if end == "START" else 1.0
    # Clipped to the zone, not dropped for reaching past it. The view's own
    # edge runs from the cut away down the whole member, so dropping
    # anything that leaves the zone throws away the one stroke the walk has
    # to start from.
    near = split_at_junctions(
        merge_collinear([c for c in (_clip(s, edge - zone_pt, edge + zone_pt)
                                     for s in inside) if c]))
    start = _start_point(near, top, edge)
    if start is None:
        return None

    path = [start]
    here = start
    came = None
    for _step in range(MAX_STEPS):
        if abs(here[1] - bottom) < 1.0:
            return path
        options = []
        for i, s in enumerate(near):
            if i == came:
                continue
            for p, q in (((s[0], s[1]), (s[2], s[3])),
                         ((s[2], s[3]), (s[0], s[1]))):
                if math.dist(p, here) < SNAP_PT and math.dist(q, here) > SNAP_PT:
                    options.append((i, q))
        if not options:
            return None
        # Down the page first - that is across the member, towards the far
        # edge the walk is heading for. Among equals, the one reaching
        # furthest out past the end.
        options.sort(key=lambda o: (-(o[1][1] - here[1]), -outward * o[1][0]))
        came, here = options[0]
        if abs(here[0] - edge) > zone_pt + SNAP_PT:
            return None
        path.append(here)
    return None


def split_at_junctions(segs):
    """Cut every stroke where another one meets it part way along.

    Without this the walk follows whole strokes, and a stroke that something
    joins in the middle carries it straight past the turn. M4036's top
    flange runs 33 mm past the end of its web, so the walk has to leave the
    flange's inner face at the web, which is a T and not an end - followed
    whole, the flange face took the walk the length of the member and the
    sheet lost both of its copes.

    This is also why collinear strokes are joined and crossings are not: a
    crossing is a place the walk needs a choice, and the two operations
    together leave exactly the choices the drawing offers.
    """
    ends = [(s[0], s[1]) for s in segs] + [(s[2], s[3]) for s in segs]
    out = []
    for seg in segs:
        ax, ay, bx, by = seg
        ux, uy = bx - ax, by - ay
        span = ux * ux + uy * uy
        if span < 1e-12:
            continue
        cuts = {0.0, 1.0}
        for p in ends:
            t = ((p[0] - ax) * ux + (p[1] - ay) * uy) / span
            if not 0.0 < t < 1.0:
                continue
            near = (ax + t * ux, ay + t * uy)
            if math.dist(p, near) < SNAP_PT:
                cuts.add(t)
        order = sorted(cuts)
        for t0, t1 in zip(order, order[1:]):
            p0 = (ax + t0 * ux, ay + t0 * uy)
            p1 = (ax + t1 * ux, ay + t1 * uy)
            if math.dist(p0, p1) > SNAP_PT:
                out.append((p0[0], p0[1], p1[0], p1[1]))
    return out


def _clip(seg, lo: float, hi: float):
    """The piece of a stroke that lies between two x, or nothing."""
    ax, ay, bx, by = seg
    if max(ax, bx) < lo or min(ax, bx) > hi:
        return None
    if lo <= ax <= hi and lo <= bx <= hi:
        return seg
    if abs(bx - ax) < 1e-9:
        return seg
    def at(x):
        t = (x - ax) / (bx - ax)
        return ay + t * (by - ay)
    nax, nbx = min(max(ax, lo), hi), min(max(bx, lo), hi)
    if abs(nbx - nax) < 1e-9:
        return None
    return (nax, at(nax), nbx, at(nbx))


def _start_point(near, top, edge):
    """Where the walk begins: the end of the member's own upper edge.

    At the anchor and nowhere else. The runs have been clipped to the zone,
    so their inboard ends are wherever the clip fell - places on the member
    with no feature at them - and a section view drawn alongside contributes
    ends of its own at the same height.
    """
    for s in near:
        for p in ((s[0], s[1]), (s[2], s[3])):
            if abs(p[1] - top) < 1.0 and abs(p[0] - edge) < SNAP_PT:
                return (edge, top)
    return None


def _simplify(points):
    """Drop repeats and points that are not corners."""
    out = []
    for p in points:
        if not out or math.dist(p, out[-1]) > 1e-6:
            out.append(p)
    kept = [out[0]]
    for a, b, c in zip(out, out[1:], out[2:]):
        ux, uy = b[0] - a[0], b[1] - a[1]
        vx, vy = c[0] - b[0], c[1] - b[1]
        la, lb = math.hypot(ux, uy), math.hypot(vx, vy)
        if la > 1e-9 and lb > 1e-9 and abs(ux * vy - uy * vx) / (la * lb) > 0.01:
            kept.append(b)
    kept.append(out[-1])
    return kept


def read(page, profile, code: str | None, length_mm: float | None,
         view: dict | None = None) -> tuple[dict, list[dict], list[str]]:
    """The outline of every face the sheet draws, and the copes in it.

    Returns the contours by face, the copes read out of the web's outline,
    and what could not be read. A face whose ends cannot both be walked gets
    no contour at all rather than a rectangle standing in for one: a blank
    cut to size is a wrong part, and a contour is exactly the thing that says
    it is not a blank.
    """
    from .member_holes import across_mm, view_model

    if view is None:
        view = view_model(page, profile, code)
    scale, bands = view["scale"], view["bands"]
    if not scale or not bands or not length_mm:
        return {}, [], ["NO_OUTLINE: the member's views were not identified, "
                        "so no face has an outline"]

    all_segs = merge_collinear(strokes(page))
    zone = ZONE_MM * scale

    # Every face walked in page coordinates first, because station zero is
    # not known until they all are. M4037's web stands 125 mm proud of its
    # flanges, so the flange view alone puts the datum at the wrong end of
    # the cope; taking the leftmost ink in the views instead puts it on
    # M1006's section view, two hundred millimetres off the part.
    paths, notes = {}, []
    for band in bands:
        face = band["face"]
        anchors = _anchors(view["rows"], band)
        if anchors is None:
            notes.append(f"NO_EDGE_RUNS: face {face} has no long edge to "
                         "start an outline from")
            continue
        walked = {}
        for end in ("START", "FINISH"):
            path = end_shape(all_segs, band, end, zone, anchors[end])
            if path is None:
                notes.append(f"END_SHAPE_UNREAD: the {end.lower()} of face "
                             f"{face} could not be followed from one edge of "
                             "the view to the other, so this face is given no "
                             "outline rather than a rectangle")
                break
            walked[end] = _simplify(path)
        if len(walked) == 2:
            paths[face] = (band, walked, anchors)
    if not paths:
        return {}, [], notes or ["NO_OUTLINE: no face could be walked"]

    # The ends of the part: the furthest it reaches, on any view, after the
    # walking has said where that is.
    datum = {}
    for end, pick in (("START", min), ("FINISH", max)):
        datum[end] = pick(
            [p[0] for _b, w, _a in paths.values() for p in w[end]]
            + [a[end] for _b, _w, a in paths.values()])

    contours, shapes = {}, {}
    for face, (band, walked, _anchor) in paths.items():
        out = {end: _corners([(_station(p[0], end, datum, scale, length_mm),
                               round(across_mm(band, p[1], scale), 2))
                              for p in walked[end]])
               for end in ("START", "FINISH")}
        shapes[face] = out
        loop = out["START"] + list(reversed(out["FINISH"]))
        loop.append(loop[0])
        contours[face] = loop

    copes = _copes_from(shapes.get("v"), profile, length_mm)
    return contours, copes, notes


def _corners(points, tol: float = CORNER_MM):
    """The points that are corners, in millimetres, and no others.

    Keeping the ends and dropping anything that stands less than half a
    millimetre off the line between its neighbours. The ends are kept
    whatever: they are where this shape meets the rest of the contour.
    """
    if len(points) < 3:
        return list(points)
    keep = [True] * len(points)
    stack = [(0, len(points) - 1)]
    inside = set()
    while stack:
        a, b = stack.pop()
        worst, at = tol, None
        for i in range(a + 1, b):
            d = _off_line(points[i], points[a], points[b])
            if d > worst:
                worst, at = d, i
        if at is not None:
            inside.add(at)
            stack += [(a, at), (at, b)]
    for i in range(1, len(points) - 1):
        keep[i] = i in inside
    return [p for p, k in zip(points, keep) if k]


def _off_line(p, a, b) -> float:
    ux, uy = b[0] - a[0], b[1] - a[1]
    span = math.hypot(ux, uy)
    if span < 1e-9:
        return math.dist(p, a)
    return abs(ux * (p[1] - a[1]) - uy * (p[0] - a[0])) / span


def _anchors(rows, band):
    """Where this view's own upper edge begins and ends on the page.

    Taken from the long runs that identified the member in the first place,
    so a section or a detail drawn at the same height contributes nothing.
    """
    here = [r for r in rows if abs(r[0] - band["top"]) < 1.0]
    if not here:
        return None
    return {"START": min(r[1] for r in here), "FINISH": max(r[2] for r in here)}


def _station(x: float, end: str, datum, scale: float, length_mm: float) -> float:
    """Where along the member a page position is, measured from its own end.

    Local to the end, and only ever local: the view between the ends is
    shortened and a position taken across that is short by however much was
    removed. Within one end's zone no break intervenes, so page distance and
    station march together there.
    """
    if end == "START":
        return round((x - datum["START"]) / scale, 2)
    return round(length_mm - (datum["FINISH"] - x) / scale, 2)


def _copes_from(web, profile, length_mm: float) -> list[dict]:
    """The copes in the web's outline, named by the flange they bite into.

    A cope is a step: the outline leaves the flange face at one station and
    returns to it further in, with a cut square across between. A bevel
    leaves the flange face too, and keeps going - it never returns - which
    is what tells the two apart, and why both of its corners never share a
    station the way a cope's two do.
    """
    depth = getattr(profile, "depth_mm", None)
    if not web or not depth:
        return []
    out = []
    for end, path in web.items():
        if len(path) < 3:
            continue
        for flange, pair in (("TOP", (path[0], path[1])),
                             ("BOTTOM", (path[-1], path[-2]))):
            corner, inner = pair
            along = corner[0] if end == "START" else length_mm - corner[0]
            if along <= MIN_COPE_MM:
                continue                      # the flange reaches the end
            if abs(corner[0] - inner[0]) > MIN_STEP_MM:
                continue                      # a leaning cut, not a step
            cut = depth - inner[1] if flange == "TOP" else inner[1]
            if not MIN_STEP_MM < cut < MAX_COPE_FRACTION * depth:
                continue
            out.append({"end": end, "flange": flange,
                        "length_mm": round(along, 2),
                        "depth_mm": round(cut, 2)})
    return out
