"""A bent plate, found by its faces not staying in one plane.

A folded plate is not a different kind of drawing, it is the same drawing
with one thing changed: **the face no longer lies in a single plane.** Seen
on edge, a flat plate is one straight strip; a bent one kinks, and the kink
is the fold.

That is the test used here, and it is deliberately not "look for a bend
line". A bend line is a convention - this issuer draws a long-short-short-
short chain line, another will draw something else, and a sheet that omits it
is still a bent plate. The geometry is not a convention: if the edge view
runs in two directions, the plate is folded, whatever is or is not drawn
across its face.

What the edge view states, all of it measured and none of it assumed:

    the thickness       the gap between the strip's two faces
    each leg            its length and the direction it runs
    each bend           where along the plate, and through what angle
    the developed size  the legs added up - which the schedule can check

Part 150 of SC34 Wieżyczka is the worked example. Its edge view is a strip
7.97 mm across - the plate is scheduled ``BL8`` - running 200.63 mm straight
and then 199.43 mm at 4.65 degrees. The sheet prints ``4.6°`` beside it. The
two legs add to 400.06 against a scheduled 401, which is the check: nothing
here was taken from the schedule, so the schedule is free to disagree.

**The original shape is drawn too.** The unbent position is a second strip in
the same column, dashed, sharing an edge with the folded one. It is reported
separately rather than mixed in, because a dashed outline is what the plate
was before forming and the solid one is what it must end up as.
"""

from __future__ import annotations

import math

#: Two strokes whose directions differ by less than this are one leg. The
#: shallowest fold in this corpus is 4.65 degrees, so the window has to be
#: well inside that and still absorb the wobble of a drawn line.
SAME_DIRECTION_DEG = 1.2

#: A leg shorter than this is a chamfer on the end of the strip, not a leg.
MIN_LEG_MM = 15.0

#: How far the measured thickness may sit from the scheduled one and still be
#: the same plate. These are drawn to the millimetre.
THICKNESS_TOL_MM = 1.2

#: How near the strip's two faces have to run to be a pair.
PARALLEL_DEG = 1.2

#: A bend of less than this is a line drawn slightly off, not a fold.
MIN_BEND_DEG = 1.0

#: A leg this much shorter than the longest one is not a leg - it is the cap
#: across the end of the strip, or a dimension that happened to pair up.
MIN_LEG_SHARE = 0.2


def _angle(a, b) -> float:
    """Direction of a stroke, 0 to 180, measured from straight up."""
    return math.degrees(math.atan2(b.x - a.x, -(b.y - a.y))) % 180.0


def _gap(deg_a: float, deg_b: float) -> float:
    """The acute angle between two directions."""
    d = abs(deg_a - deg_b) % 180.0
    return min(d, 180.0 - d)


def strokes_in(page, x0: float, x1: float, y0: float, y1: float,
               scale_mm_per_pt: float, min_mm: float = MIN_LEG_MM):
    """Every long straight stroke wholly inside a column of the sheet.

    Returned with its direction and length in millimetres, and whether it was
    drawn solid or broken - which is what separates the formed plate from the
    flat one it started as.
    """
    out = []
    for item in page.get_drawings():
        dash = (item.get("dashes") or "[] 0").strip()
        style = "solid" if dash in ("[] 0", "") else "dashed"
        for shape in item["items"]:
            if shape[0] != "l":
                continue
            a, b = shape[1], shape[2]
            if not (x0 <= a.x <= x1 and x0 <= b.x <= x1):
                continue
            if not (y0 <= a.y <= y1 and y0 <= b.y <= y1):
                continue
            length = math.hypot(b.x - a.x, b.y - a.y) * scale_mm_per_pt
            if length < min_mm:
                continue
            out.append({"a": (a.x, a.y), "b": (b.x, b.y), "style": style,
                        "angle": _angle(a, b), "length_mm": length})
    return out


def _offset(p, q, scale_mm_per_pt: float) -> float:
    """Perpendicular distance between two parallel strokes, in millimetres."""
    ang = math.radians(p["angle"])
    nx, ny = math.cos(ang), math.sin(ang)
    dx = q["a"][0] - p["a"][0]
    dy = q["a"][1] - p["a"][1]
    return abs(dx * nx + dy * ny) * scale_mm_per_pt


def _overlap(p, q) -> float:
    """How much of their length the two strokes actually run side by side.

    Two parallel lines at opposite ends of the sheet are not a plate. The
    faces of one are drawn alongside each other for their whole length.
    """
    ang = math.radians(p["angle"])
    ux, uy = math.sin(ang), -math.cos(ang)
    def span(s):
        t0 = s["a"][0] * ux + s["a"][1] * uy
        t1 = s["b"][0] * ux + s["b"][1] * uy
        return (min(t0, t1), max(t0, t1))
    a0, a1 = span(p)
    b0, b1 = span(q)
    return max(0.0, min(a1, b1) - max(a0, b0))


def face_pairs(strokes, scale_mm_per_pt: float, max_mm: float = 60.0):
    """Strokes that are the two faces of one strip.

    This is what makes the reading physical rather than a guess at which
    lines matter. A plate seen on edge is **two parallel lines a material
    thickness apart, running alongside each other**. A dimension line has no
    such partner, and nor does the cap across the end of the strip - which
    is why 150's reading first came back with a 90 degree "bend" and a leg
    220 mm long that was an extension line.
    """
    out = []
    for i, p in enumerate(strokes):
        for q in strokes[i + 1:]:
            if _gap(p["angle"], q["angle"]) > PARALLEL_DEG:
                continue
            d = _offset(p, q, scale_mm_per_pt)
            if not (0.2 < d <= max_mm):
                continue
            share = _overlap(p, q) * scale_mm_per_pt
            if share < 0.6 * min(p["length_mm"], q["length_mm"]):
                continue
            out.append({"a": p, "b": q, "thickness_mm": d,
                        "length_mm": max(p["length_mm"], q["length_mm"]),
                        "angle": p["angle"]})
    return out


def thickness_of(pairs) -> float | None:
    """The material: the closest spacing any pair of faces runs at.

    The smallest, because a strip drawn beside its own unformed outline puts
    a second strip one thickness away and the gap between the outer two is
    then twice the plate.
    """
    return min((p["thickness_mm"] for p in pairs), default=None)


def legs_of(pairs, thickness_mm: float | None) -> list[dict]:
    """One leg per direction the strip runs in.

    Only pairs at the material thickness count. 150 draws its formed shape
    and its flat one side by side, so pairs exist at 8 mm and at 4 mm and 12,
    and taking all of them invents legs that are not there.
    """
    keep = pairs
    if thickness_mm:
        keep = [p for p in pairs
                if abs(p["thickness_mm"] - thickness_mm) <= 0.6]
    groups: list[dict] = []
    for pair in sorted(keep, key=lambda p: -p["length_mm"]):
        for g in groups:
            if _gap(g["angle"], pair["angle"]) <= SAME_DIRECTION_DEG:
                g["pairs"].append(pair)
                break
        else:
            groups.append({"angle": pair["angle"], "pairs": [pair]})
    out = []
    for g in groups:
        longest = max(g["pairs"], key=lambda p: p["length_mm"])
        if longest["length_mm"] < MIN_LEG_MM:
            continue
        out.append({"angle": g["angle"], "length_mm": longest["length_mm"],
                    "a": longest["a"]["a"], "b": longest["a"]["b"],
                    "strokes": len(g["pairs"]) * 2})
    if out:
        tallest = max(g["length_mm"] for g in out)
        out = [g for g in out
               if g["length_mm"] >= MIN_LEG_SHARE * tallest]
    out.sort(key=lambda g: -max(g["a"][1], g["b"][1]))
    return out


#: Two legs whose ends land this close are the same fold, not two strips.
JOIN_MM = 4.0


def centre_line(pair):
    """The middle of a strip's two faces, end to end."""
    (ax0, ay0), (ax1, ay1) = pair["a"]["a"], pair["a"]["b"]
    (bx0, by0), (bx1, by1) = pair["b"]["a"], pair["b"]["b"]
    if ((bx0 - ax0) ** 2 + (by0 - ay0) ** 2
            > (bx1 - ax0) ** 2 + (by1 - ay0) ** 2):
        (bx0, by0), (bx1, by1) = (bx1, by1), (bx0, by0)
    return ((ax0 + bx0) / 2.0, (ay0 + by0) / 2.0),            ((ax1 + bx1) / 2.0, (ay1 + by1) / 2.0)


def chains_of(pairs, scale_mm_per_pt: float) -> list[list[dict]]:
    """Strips joined end to end - one chain per piece of material.

    This is what makes the reading a *plate* rather than a window full of
    lines. A folded plate's edge view is one strip that changes direction, so
    its legs meet; the flat outline drawn beside it is a different strip and
    its legs meet each other, not these. Summing every parallel pair in a
    column instead gave 150 a developed length of 804 mm, which is the formed
    plate and its own flat blank added together.
    """
    items = []
    for pair in pairs:
        p0, p1 = centre_line(pair)
        items.append({**pair, "p0": p0, "p1": p1})
    used = [False] * len(items)
    out = []
    tol = JOIN_MM / scale_mm_per_pt
    for i, head in enumerate(items):
        if used[i]:
            continue
        used[i] = True
        chain = [head]
        grew = True
        while grew:
            grew = False
            ends = [chain[0]["p0"], chain[0]["p1"],
                    chain[-1]["p0"], chain[-1]["p1"]]
            for j, cand in enumerate(items):
                if used[j]:
                    continue
                for e in ends:
                    for q in (cand["p0"], cand["p1"]):
                        if (abs(e[0] - q[0]) <= tol
                                and abs(e[1] - q[1]) <= tol):
                            chain.append(cand)
                            used[j] = True
                            grew = True
                            break
                    if used[j]:
                        break
        out.append(chain)
    out.sort(key=lambda c: -sum(p["length_mm"] for p in c))
    return out


def read(page, x0: float, x1: float, y0: float, y1: float,
         scale_mm_per_pt: float, stated_thickness_mm: float | None = None,
         stated_developed_mm: float | None = None) -> dict:
    """Whether the plate drawn in this column is folded, and where.

    Read from the drawn strip alone. ``stated_*`` are carried only so the
    result can say whether the schedule agrees; neither is used to find the
    answer.
    """
    strokes = strokes_in(page, x0, x1, y0, y1, scale_mm_per_pt)
    # Not split by style. A formed plate is drawn with some of its edges
    # broken, because some of them are behind the material - 150's leaning
    # leg has one solid face and one dashed, and separating the two cut the
    # strip in half and lost the very leg that proves it is bent. The
    # geometry is the geometry; which strokes were drawn broken is reported,
    # not used to decide what the shape is.
    solid = strokes
    dashed = [s for s in strokes if s["style"] == "dashed"]
    if len(solid) < 2:
        return {"bent": None, "legs": [], "bends": [],
                "why": "NO_EDGE_VIEW: no strip is drawn beside this plate, so "
                       "whether it is folded cannot be told from the drawing"}

    pairs = face_pairs(solid, scale_mm_per_pt)
    thickness = thickness_of(pairs)
    if stated_thickness_mm:
        near = [p for p in pairs
                if abs(p["thickness_mm"] - stated_thickness_mm)
                <= THICKNESS_TOL_MM]
        # No strip of this plate's own material standing here means the edge
        # view was not found - which is **not** the same as finding one and
        # seeing it straight. Reporting FLAT on a failed search is how a
        # folded plate reaches a machine described as flat: cut to the right
        # size and folded nowhere.
        if not near:
            return {"bent": None, "legs": [], "bends": [],
                    "thickness_mm": round(thickness, 2) if thickness else None,
                    "why": (f"NO_EDGE_VIEW: nothing {stated_thickness_mm:g} mm "
                            f"thick is drawn on edge here, so whether this "
                            f"plate is folded is not known"
                            + (f" (the nearest strip measures {thickness:.2f} "
                               f"mm)" if thickness else ""))}
        thickness = min(p["thickness_mm"] for p in near)
    # One strip, not a column of lines: the legs of a fold meet each other.
    at_thickness = [p for p in pairs
                    if thickness and abs(p["thickness_mm"] - thickness) <= 0.6]
    chains = chains_of(at_thickness, scale_mm_per_pt)
    pairs = chains[0] if chains else at_thickness
    legs = legs_of(pairs, thickness)
    bends = []
    for first, second in zip(legs, legs[1:]):
        turn = _gap(first["angle"], second["angle"])
        if turn < MIN_BEND_DEG:
            continue
        bends.append({"after_mm": round(first["length_mm"], 2),
                      "angle_deg": round(turn, 2)})
    developed = sum(g["length_mm"] for g in legs)

    agrees_t = agrees_l = None
    if stated_thickness_mm and thickness:
        agrees_t = abs(thickness - stated_thickness_mm) <= THICKNESS_TOL_MM
    if stated_developed_mm and developed:
        agrees_l = abs(developed - stated_developed_mm) <= 2.0

    bent = bool(bends)
    why = (f"PLATE_IS_FOLDED: the edge view runs in {len(legs)} directions - "
           + ", ".join(f"{g['length_mm']:.2f} mm at {g['angle']:.2f} deg"
                       for g in legs)
           + f"; {len(bends)} bend(s), "
           + ", ".join(f"{b['angle_deg']:.2f} deg at {b['after_mm']:.2f} mm"
                       for b in bends)
           if bent else
           # Not "the plate is flat". A fold about the axis you are looking
           # along does not show: the strip reads straight whichever way that
           # plate is folded. Poz 151 is 150's handed pair and certainly
           # bent, and the strip found over its label - the plate seen along
           # its other side - runs perfectly straight. One edge view can
           # settle that a plate IS folded; it cannot settle that it is not.
           "NO_FOLD_IN_THIS_VIEW: the strip found runs in one direction, so "
           "nothing is folded about the axis across it - a fold about the "
           "axis along it would not show in this view")
    if thickness:
        why += f"; the strip measures {thickness:.2f} mm thick"
    if stated_developed_mm:
        why += (f"; the legs add to {developed:.2f} mm against a scheduled "
                f"{stated_developed_mm:g}")
    return {
        "bent": bent, "legs": legs, "bends": bends,
        "thickness_mm": round(thickness, 2) if thickness else None,
        "developed_mm": round(developed, 2),
        "original": _original(dashed, scale_mm_per_pt),
        "agrees_on_thickness": agrees_t, "agrees_on_length": agrees_l,
        "why": why,
    }


def _original(dashed, scale_mm_per_pt: float) -> dict | None:
    """The shape before forming, where the sheet draws it.

    Drawn broken and alongside, so it is reported as its own thing. A flat
    blank and a folded plate have the same material and different geometry,
    and a reader that merges them describes neither.
    """
    if len(dashed) < 2:
        return None
    pairs = face_pairs(dashed, scale_mm_per_pt)
    legs = legs_of(pairs, thickness_of(pairs))
    if not legs:
        return None
    return {"legs": legs,
            "developed_mm": round(sum(g["length_mm"] for g in legs), 2),
            "directions": len(legs)}


#: How far either side of a part's label its own views may stand.
LABEL_HALF_WIDTH_PT = 70.0

#: How far above the label to look for them. The views sit over the label
#: that names them on these sheets.
LABEL_RISE_PT = 420.0

#: The strip's legs have to add up to the length the schedule states, or the
#: strip belongs to a different piece. This is the slack allowed.
LENGTH_TOL_MM = 6.0


def beside(page, label, scale_mm_per_pt: float,
           thickness_mm: float | None = None,
           dimensions_mm=()) -> dict:
    """The bend reading for the plate this label names.

    The column is taken from the label rather than from the face view,
    because a folded plate's face view is drawn in pieces - one per leg - and
    the piece that gets found is not reliably the one the edge view stands
    beside. The label is one thing in one place and it names exactly one
    piece.

    The reading is refused unless the strip's own legs add up to the length
    the schedule states. A sheet is crowded and a column of it holds other
    parts' ink; a strip that is not this plate's length is not this plate.
    """
    x = float(label.get("x0") or 0.0)
    y = float(label.get("y") or 0.0)
    dims = [float(d) for d in dimensions_mm if d]
    got = read(page, x - LABEL_HALF_WIDTH_PT, x + LABEL_HALF_WIDTH_PT,
               y - LABEL_RISE_PT, y + 8.0, scale_mm_per_pt,
               stated_thickness_mm=thickness_mm,
               stated_developed_mm=max(dims) if dims else None)
    if got.get("bent") is None or not dims:
        return got
    # The strip has to be as long as the plate is, on one of its two sides.
    # The schedule names them width and length and a fold runs along
    # whichever is the longer here, so either may be the developed figure -
    # but it has to be one of them, or the strip is another piece's.
    got["matches_dimension"] = next(
        (d for d in dims if abs(got["developed_mm"] - d) <= LENGTH_TOL_MM),
        None)
    if got["matches_dimension"] is None:
        return {"bent": None, "legs": [], "bends": [],
                "thickness_mm": got.get("thickness_mm"),
                "why": (f"EDGE_VIEW_IS_NOT_THIS_PLATE: a strip of the right "
                        f"material stands over this label but its legs add "
                        f"to {got['developed_mm']:.1f} mm, which is neither "
                        f"of this plate's sides ({' nor '.join(f'{d:g}' for d in dims)})")}
    got["agrees_on_length"] = True
    return got
