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
