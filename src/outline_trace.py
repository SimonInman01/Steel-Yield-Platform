"""Turn a scatter of drawn strokes into the closed outline they describe.

A CAD export does not hand over a part's outline as one object. SP6's plate is
ten separate single-stroke paths - four lines, two curves and four short slants
- each a path of its own, in no particular order, that happen to meet end to
end. Read as paths there is no outline on the sheet at all; chained by their
endpoints there is exactly one.

Two things have to be right for that chaining to describe the part rather than
a shape near it:

**Curves are sampled, not cornered.** A bezier's control points are not on the
curve - for a quarter circle they sit well outside it - so collecting every
point of every item, which is what reading corners alone does, produces a
polygon that bulges past the steel. Here each curve is evaluated along its
length instead, so the points returned are points the part actually passes
through and a circle fitted to them is the circle that was drawn.

**Only closed loops count.** A dimension line also meets a leader end to end.
A chain that does not return to where it started is not an outline, and is
dropped rather than closed with a straight line that nothing drew.
"""

from __future__ import annotations

import math

#: How close two endpoints must be, in drawing units, to be the same point.
#: Generous enough for a CAD export's rounding, tight enough that two strokes
#: merely crossing are not joined.
JOIN_TOL = 0.35

#: Points taken along each curve. Eight puts a quarter circle's sampled points
#: within about a thousandth of a radius of the true arc, which is finer than
#: anything measured off it.
CURVE_SAMPLES = 8


def _cubic(p0, p1, p2, p3, n: int = CURVE_SAMPLES):
    """Points along a cubic bezier, excluding the start, including the end."""
    out = []
    for i in range(1, n + 1):
        t = i / n
        u = 1.0 - t
        out.append((u * u * u * p0[0] + 3 * u * u * t * p1[0]
                    + 3 * u * t * t * p2[0] + t * t * t * p3[0],
                    u * u * u * p0[1] + 3 * u * u * t * p1[1]
                    + 3 * u * t * t * p2[1] + t * t * t * p3[1]))
    return out


def segments(paths) -> list[list[tuple[float, float]]]:
    """Every drawn stroke as a polyline, with curves sampled along their length."""
    out = []
    for path in paths:
        for it in path["items"]:
            kind = it[0]
            if kind == "l":
                a, b = it[1], it[2]
                out.append([(a.x, a.y), (b.x, b.y)])
            elif kind == "c":
                p0, p1, p2, p3 = ((p.x, p.y) for p in (it[1], it[2], it[3], it[4]))
                out.append([p0] + _cubic(p0, p1, p2, p3))
            elif kind == "re":
                r = it[1]
                out.append([(r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1),
                            (r.x0, r.y1), (r.x0, r.y0)])
            elif kind == "qu":
                q = it[1]
                out.append([(c.x, c.y) for c in (q.ul, q.ur, q.lr, q.ll)]
                           + [(q.ul.x, q.ul.y)])
    return [s for s in out if len(s) >= 2]


def _near(a, b, tol: float) -> bool:
    return abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol


def closed_loops(polylines, tol: float = JOIN_TOL) -> list[list[tuple[float, float]]]:
    """Chain polylines end to end and keep the ones that come back round.

    Greedy from each unused stroke, which is enough here because a contour's
    strokes meet two at a time: the ambiguity that would need a real planar
    graph does not arise on a part outline, and where it did the loop simply
    would not close and would be dropped.
    """
    used = [False] * len(polylines)
    loops = []
    for i, start in enumerate(polylines):
        if used[i]:
            continue
        chain = list(start)
        used[i] = True
        grew = True
        while grew:
            grew = False
            for j, other in enumerate(polylines):
                if used[j]:
                    continue
                for cand in (other, other[::-1]):
                    if _near(chain[-1], cand[0], tol):
                        chain.extend(cand[1:])
                        used[j] = True
                        grew = True
                        break
                else:
                    continue
                break
        if len(chain) >= 4 and _near(chain[0], chain[-1], tol):
            loops.append(chain[:-1])
    return loops


def largest_loop(paths, tol: float = JOIN_TOL):
    """The biggest closed outline among some drawn paths, or None."""
    loops = closed_loops(segments(paths), tol)
    if not loops:
        return None
    return max(loops, key=lambda p: abs(area(p)))


def area(points) -> float:
    """Signed area by the shoelace formula."""
    n = len(points)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x0, y0 = points[i]
        x1, y1 = points[(i + 1) % n]
        s += x0 * y1 - x1 * y0
    return s / 2.0


def fit_circle(points):
    """Centre and radius of the circle through some points, by least squares.

    Returns ``(cx, cy, r, worst)`` where ``worst`` is the largest distance any
    point sits off that circle - the number that decides whether these points
    are really an arc or just a corner with extra vertices in it.
    """
    n = len(points)
    if n < 3:
        return None
    # Solve the linear system for x^2 + y^2 + Dx + Ey + F = 0.
    sx = sy = sxx = syy = sxy = sz = szx = szy = 0.0
    for x, y in points:
        z = x * x + y * y
        sx += x; sy += y; sxx += x * x; syy += y * y; sxy += x * y
        sz += z; szx += z * x; szy += z * y
    a = [[sxx, sxy, sx], [sxy, syy, sy], [sx, sy, float(n)]]
    b = [-szx, -szy, -sz]
    det = (a[0][0] * (a[1][1] * a[2][2] - a[1][2] * a[2][1])
           - a[0][1] * (a[1][0] * a[2][2] - a[1][2] * a[2][0])
           + a[0][2] * (a[1][0] * a[2][1] - a[1][1] * a[2][0]))
    if abs(det) < 1e-9:
        return None

    def solve(col):
        m = [row[:] for row in a]
        for r in range(3):
            m[r][col] = b[r]
        return (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
                - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
                + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])) / det

    D, E, F = solve(0), solve(1), solve(2)
    cx, cy = -D / 2.0, -E / 2.0
    r2 = cx * cx + cy * cy - F
    if r2 <= 0:
        return None
    r = math.sqrt(r2)
    worst = max(abs(math.hypot(x - cx, y - cy) - r) for x, y in points)
    return cx, cy, r, worst


def plate_outline(paths, length_mm: float, width_mm: float,
                  tol_pct: float = 1.5):
    """The drawn outline of a plate, matched to the size the schedule states.

    A standalone plate drawing gives the part's true shape and nothing else
    identifies it, so the outline is found by *being the right size*: every
    closed loop on the sheet is measured, and the one whose two sides imply
    the same scale against the scheduled length and width is the plate.

    That self-checks in a way a located view does not. Two independent
    dimensions have to agree on one scale, so a loop that merely happens to
    sit where the part is drawn - a dimension box, a balloon, the frame - is
    rejected rather than measured. It also *solves* the scale, which matters:
    SP6 carries no holes and no rectangular outline, so the sheet's own scale
    anchors find nothing and every other reader on it is blocked.

    Returns ``(points_in_mm, scale_units_per_mm)`` with x along the length and
    y up from the base, or None.
    """
    if not (length_mm and width_mm):
        return None
    # Visible strokes only. A hidden edge is drawn dashed and runs alongside
    # the outline - on SP6 the two corner reliefs are each drawn twice, once
    # solid and once dashed - so chaining both together wanders off the part
    # and no loop closes.
    solid = [pa for pa in paths if pa.get("dashes") in (None, "", "[] 0")]
    best = None
    for loop in closed_loops(segments(solid)):
        xs = [p[0] for p in loop]
        ys = [p[1] for p in loop]
        w, h = max(xs) - min(xs), max(ys) - min(ys)
        if w <= 0 or h <= 0:
            continue
        for along, across in ((w, h), (h, w)):
            s_long, s_short = along / length_mm, across / width_mm
            if s_long <= 0 or s_short <= 0:
                continue
            disagree = abs(s_long - s_short) / s_long * 100.0
            if disagree > tol_pct:
                continue
            if along is not w:
                continue      # a plate drawn on its side is not handled here
            score = (abs(area(loop)), -disagree)
            if best is None or score > best[0]:
                best = (score, loop, (s_long + s_short) / 2.0, disagree)
    if best is None:
        return None
    _score, loop, scale, _d = best
    x0 = min(p[0] for p in loop)
    y1 = max(p[1] for p in loop)
    # y upward from the base, the same frame a plate detail is read in.
    return [((x - x0) / scale, (y1 - y) / scale) for x, y in loop], scale


#: A hidden edge is drawn grey, or black, and dashed. The dash alone is not
#: enough: a leader on these sheets is teal and dashed, and a dimension line
#: navy and dashed, and neither is steel.
HIDDEN_GREY_SPREAD = 0.1
HIDDEN_GREY_MAX = 0.8


def _is_grey(colour) -> bool:
    if colour is None:
        return True
    return (max(colour) - min(colour) <= HIDDEN_GREY_SPREAD
            and max(colour) <= HIDDEN_GREY_MAX)


def _is_dashed(path) -> bool:
    d = (path.get("dashes") or "").strip()
    return bool(d) and d not in ("[] 0", "[]0", "[ ] 0")


def hidden_loops(paths, bbox=None, tol: float = JOIN_TOL):
    """Closed outlines drawn in the hidden-line style.

    A fitting behind the steel being looked at is drawn dashed, and that
    outline is as complete as a solid one - more complete, where the part is
    partly obscured. K323's P1324 is a 185 x 219 plate packed under a UNP240
    bracket, one on each long face of the column, six in all; the solid copy of
    its far edge stops either side of where the bracket crosses it and only the
    dashed copy runs the whole way round. A reader that walks solid strokes
    alone cannot see such a part at all, and read six pieces of steel as none.

    The two pools are walked **separately and never mixed**. Where a part is
    drawn twice, once solid and once dashed, the two copies run alongside each
    other and a chain started in one wanders into the other, so pooling them
    closes neither - the same reason ``plate_outline`` takes the solid strokes
    on their own.
    """
    sel = [p for p in paths if _is_dashed(p) and _is_grey(p.get("color"))]
    segs = segments(sel)
    if bbox is not None:
        x0, y0, x1, y1 = bbox
        segs = [s for s in segs
                if all(x0 <= x <= x1 and y0 <= y <= y1 for x, y in s)]
    return closed_loops(segs, tol)


def _is_solid_contour(path) -> bool:
    c = path.get("color")
    return (c is None or max(c) <= 0.12) and not _is_dashed(path)


def _inked_segments(paths, bbox=None):
    """Every solid-contour and hidden-line segment, each tagged with its ink."""
    out = []
    for p in paths:
        if _is_dashed(p) and _is_grey(p.get("color")):
            ink = "hidden"
        elif _is_solid_contour(p):
            ink = "solid"
        else:
            continue
        for poly in segments([p]):
            if bbox is not None:
                x0, y0, x1, y1 = bbox
                if not all(x0 <= x <= x1 and y0 <= y <= y1 for x, y in poly):
                    continue
            for a, b in zip(poly, poly[1:]):
                out.append((a, b, ink))
    return out


def _joined_across_the_ink_change(inked, tol: float = JOIN_TOL):
    """Collinear stretches joined where - and only where - the ink changes.

    The ink changes at a crossing: a part's edge is drawn solid in front of
    whatever it passes, dashed behind it, and solid again on the far side.
    Those stretches are one edge. Two abutting stretches of the *same* ink are
    two strokes and are left alone, which matters: K323 draws a 3 pt tail of
    its own off the left end of P1329's bottom edge, and swallowing that moved
    the corner 19 mm and the outline no longer closed.
    """
    rows: dict[tuple, list] = {}
    out = []
    for a, b, ink in inked:
        flat = abs(a[1] - b[1]) <= 1e-6
        upright = abs(a[0] - b[0]) <= 1e-6
        if flat and not upright:
            rows.setdefault(("flat", round(a[1] / tol)), []).append(
                (min(a[0], b[0]), max(a[0], b[0]), a[1], ink))
        elif upright and not flat:
            rows.setdefault(("upright", round(a[0] / tol)), []).append(
                (min(a[1], b[1]), max(a[1], b[1]), a[0], ink))
        else:
            out.append([a, b])            # a slope or a sampled curve

    for (kind, _key), stretches in rows.items():
        stretches.sort()
        runs = []
        lo, hi, ats, ink = (*stretches[0][:2], [stretches[0][2]],
                            stretches[0][3])
        for s_lo, s_hi, at, s_ink in stretches[1:]:
            if abs(s_lo - hi) <= tol and s_ink != ink:
                hi = max(hi, s_hi)
                ats.append(at)
                ink = s_ink
                continue
            runs.append((lo, hi, sum(ats) / len(ats)))
            lo, hi, ats, ink = s_lo, s_hi, [at], s_ink
        runs.append((lo, hi, sum(ats) / len(ats)))

        for lo, hi, at in runs:
            out.append([(lo, at), (hi, at)] if kind == "flat"
                       else [(at, lo), (at, hi)])
    return out


#: How many chainings one outline may try before the walk gives up on it.
#: An outline is a dozen strokes; a budget three orders of magnitude above
#: that guards a pathological corner rather than limiting any real work.
WALK_BUDGET = 3000

#: The longest chain worth following. Past this it is not a part outline.
WALK_MAX_STROKES = 48


def _endpoint_index(polylines, tol: float):
    """Which strokes start or end near each point, on a tol-sized grid."""
    cell = max(tol, 1e-6) * 2.0
    index: dict[tuple[int, int], list[int]] = {}
    for i, poly in enumerate(polylines):
        for end in (poly[0], poly[-1]):
            gx, gy = int(end[0] // cell), int(end[1] // cell)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    index.setdefault((gx + dx, gy + dy), []).append(i)
    return index, cell


def closed_loops_backtracking(polylines, tol: float = JOIN_TOL,
                              budget: int = WALK_BUDGET):
    """Chain strokes end to end, trying the alternatives at a junction.

    ``closed_loops`` is greedy, and its docstring says why that is usually
    enough: a part outline's strokes meet two at a time. On a crowded sheet
    they do not. Three and four ends meet at one point wherever a fitting
    sits against another, and which one a greedy chain takes decides whether
    anything closes at all - K323's cleat at 5760 and K352's P1322 are the
    same shape, a short run lying along a longer one from the same corner,
    and they need opposite choices.

    So the choice is not made. Every alternative is tried and the first
    chain that returns to where it started is the outline; a start that
    closes nothing consumes nothing, which greedy chaining cannot say. A
    stroke still belongs to at most one loop, and the budget bounds a corner
    pathological enough to be worth abandoning.
    """
    index, cell = _endpoint_index(polylines, tol)
    used = [False] * len(polylines)

    def near(a, b):
        return abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol

    def candidates(point):
        gx, gy = int(point[0] // cell), int(point[1] // cell)
        return index.get((gx, gy), ())

    # Longest stroke first. A part is bounded by its own long edges and the
    # scraps are what is left over, so reading the big pieces of steel first
    # keeps them whole - and it stops a chain wandering off an edge into
    # something small attached to it. C1 draws a weld symbol as a closed
    # triangle on the end of a plate's edge; started from the triangle, the
    # walk goes round it, down the edge and round the one at the other end,
    # and closes a sliver 15.7 x 206 that is a very good match for a 15 x 206
    # plate. Started from the edge, the plate closes first and takes its own
    # edge with it. It also makes the reading independent of the order the
    # CAD happened to write the strokes in.
    def _span(poly):
        xs = [q[0] for q in poly]
        ys = [q[1] for q in poly]
        return (max(xs) - min(xs)) ** 2 + (max(ys) - min(ys)) ** 2

    # An outline does not pass through the same corner twice. A part's
    # boundary is a simple closed curve, and a chain that arrives back at a
    # junction it has already left is doubling back on itself, not going
    # round anything.
    #
    # Without that, a stroke lying along another one is taken as a detour and
    # the strokes it leads to are swallowed into the wrong loop. K352 draws
    # P1321 against the side of an IPE300 bracket, sharing an edge with it: a
    # walk down the bracket's own 310 mm edge turns back up the plate's, goes
    # round three sides of the plate, returns to the corner it started from
    # and carries on round the bracket. The bracket closes - 513 x 310, an
    # honest outline with the plate's three edges spliced into it - and the
    # plate, its strokes now spent, closes nothing and sat on the origin.
    loops = []
    for start in sorted(range(len(polylines)),
                        key=lambda i: -_span(polylines[i])):
        if used[start]:
            continue
        origin = polylines[start][0]
        # (points so far, strokes taken, the junctions already passed)
        stack = [(list(polylines[start]), [start], [polylines[start][-1]])]
        spent = 0
        found = None
        while stack and found is None and spent < budget:
            points, taken, corners = stack.pop()
            if len(taken) >= WALK_MAX_STROKES:
                continue
            here = points[-1]
            for j in candidates(here):
                if used[j] or j in taken:
                    continue
                spent += 1
                if spent >= budget:
                    break
                other = polylines[j]
                for cand in (other, other[::-1]):
                    if not near(here, cand[0]):
                        continue
                    grown = points + list(cand[1:])
                    if len(taken) >= 2 and near(grown[-1], origin):
                        found = (grown, taken + [j])
                        break
                    if any(near(grown[-1], c) for c in corners):
                        continue
                    stack.append((grown, taken + [j], corners + [grown[-1]]))
                if found is not None:
                    break
        if found is not None:
            points, taken = found
            for j in taken:
                used[j] = True
            loops.append(points[:-1] if near(points[0], points[-1])
                         else points)
    return loops


def loops_across_an_ink_change(paths, bbox=None, tol: float = JOIN_TOL):
    """Closed outlines whose edges run from solid to dashed and back.

    A part that passes behind other steel is not drawn in one ink or the
    other. It is drawn in both, the line changing exactly where it goes
    behind: K323's three stub plates each have all four edges drawn
    solid-dashed-solid, switching at the column's two faces and at the
    bracket's two flanges. Neither pool closes such an outline on its own -
    the solid one stops at the member face and the dashed one starts there -
    and the 429 x 465, 441 x 465 and 352 x 465 plates read as nothing.

    Joining the stretches first also settles what a greedy walk otherwise
    guesses: at the plate's bottom-left corner four stroke ends meet, and
    which one the chain takes decides whether anything closes at all. Joined,
    the edge arrives as one stroke and there is nothing to choose.

    **Where a run is the near end of a longer one, the sheet is read both
    ways.** That shape means two different things and the strokes alone
    cannot tell them apart. On K323's cleat at 5760 the short run is the same
    edge drawn twice - solid for its length and dashed again over the 10 mm
    P1329 covers - and keeping it sends the walk off the part. On K352's
    P1322 the short run *is* the plate's side, 262 mm of it lying along the
    310 mm edge of the IPE300 bracket beside it, and dropping it deletes the
    side. So both readings are walked and whatever closes is kept: a loop is
    a closed chain of strokes the sheet drew either way, and a reading that
    does not close says nothing at all.
    """
    runs = _joined_across_the_ink_change(_inked_segments(paths, bbox), tol)
    return closed_loops_backtracking(runs, tol)


#: How far outside a covering outline a trimmed stretch may stop and still be
#: taken as trimmed by it. The lines are 0.4 pt wide and the export leaves
#: about a quarter of a point of clearance where it cuts one, so a point is
#: the clearance plus both line widths and nothing like a real gap.
COVER_PAD = 1.0


def _covers_the_gap(kind: str, lo: float, hi: float, at: float,
                    covers, pad: float = COVER_PAD) -> bool:
    """Is the gap from ``lo`` to ``hi`` the width of something drawn in front?

    ``lo``/``hi`` run along the stretch, ``at`` across it, and ``covers`` are
    the outlines already found in this view as ``(x0, y0, x1, y1)``.

    The edge has to pass *through* the covering outline, not along it: a
    stretch that stops on a cover's own edge is two strokes meeting, and
    joining those would run an outline along whatever it is standing on.
    """
    if hi <= lo:
        return False
    for x0, y0, x1, y1 in covers:
        if kind == "flat":
            along_lo, along_hi, across_lo, across_hi = x0, x1, y0, y1
        else:
            along_lo, along_hi, across_lo, across_hi = y0, y1, x0, x1
        if (along_lo - pad <= lo and hi <= along_hi + pad
                and across_lo + pad <= at <= across_hi - pad):
            return True
    return False


def _joined_behind_a_nearer_part(inked, covers, tol: float = JOIN_TOL,
                                 pad: float = COVER_PAD):
    """Collinear stretches joined across the part that is drawn over them.

    Where a nearer part crosses an edge, the exporter does not draw the edge
    dashed - it stops drawing it. The edge arrives as two stubs sticking out
    either side of the thing in front, with nothing at all between them, and
    no walk of the strokes can get from one stub to the other.

    What closes the gap is the covering part's own outline, which the sheet
    *does* draw. So two collinear stretches are one edge when the space
    between them is spanned by an outline already found in the same view and
    the edge runs through that outline rather than along its border.

    The ink-change join is kept alongside it - an edge may well be cut by one
    part and drawn dashed behind another on its way across the sheet.
    """
    rows: dict[tuple, list] = {}
    out = []
    for a, b, ink in inked:
        flat = abs(a[1] - b[1]) <= 1e-6
        upright = abs(a[0] - b[0]) <= 1e-6
        if flat and not upright:
            rows.setdefault(("flat", round(a[1] / tol)), []).append(
                (min(a[0], b[0]), max(a[0], b[0]), a[1], ink))
        elif upright and not flat:
            rows.setdefault(("upright", round(a[0] / tol)), []).append(
                (min(a[1], b[1]), max(a[1], b[1]), a[0], ink))
        else:
            out.append([a, b])            # a slope or a sampled curve

    for (kind, _key), stretches in rows.items():
        stretches.sort()
        runs = []
        lo, hi, ats, ink = (*stretches[0][:2], [stretches[0][2]],
                            stretches[0][3])
        for s_lo, s_hi, at, s_ink in stretches[1:]:
            if ((abs(s_lo - hi) <= tol and s_ink != ink)
                    or _covers_the_gap(kind, hi, s_lo, at, covers, pad)):
                hi = max(hi, s_hi)
                ats.append(at)
                ink = s_ink
                continue
            runs.append((lo, hi, sum(ats) / len(ats)))
            lo, hi, ats, ink = s_lo, s_hi, [at], s_ink
        runs.append((lo, hi, sum(ats) / len(ats)))

        for lo, hi, at in runs:
            out.append([(lo, at), (hi, at)] if kind == "flat"
                       else [(at, lo), (at, hi)])
    return out


def loops_behind_a_nearer_part(paths, bbox=None, covers=(),
                               tol: float = JOIN_TOL):
    """Closed outlines whose edge is cut away where a part crosses in front.

    K345 fixes a pair of UNP220 brackets to the column at each of three
    stations, one on each long face, and the plan draws both of them: 220 mm
    along the member by the channel's 80 mm flange, the full outline, except
    that a 199 x 175.5 stiffener stands across the inner edge of each one.
    That edge is drawn as two stubs 9 mm long, one either side of the
    stiffener, and the 53 pt between them is not drawn at all. Three sides
    and two stubs close nothing, so six brackets read as three - the
    elevation draws the pair on top of one another and can only count one.

    The stiffener's own outline is on the sheet and already found, dashed, so
    the gap is not a guess: it is exactly as wide as the part standing in it.
    """
    runs = _joined_behind_a_nearer_part(
        _inked_segments(paths, bbox), covers, tol)
    return closed_loops_backtracking(runs, tol)
