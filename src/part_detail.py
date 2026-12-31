"""Read a sheet that details one part and carries no cutting list.

Both existing readers start from a schedule: find the parts list, read a row,
then go looking for the geometry it describes. A single-part detail has no
list. F1001 carries a hundred and fifteen characters of text - a mark, a slot
note and a dozen bare numbers - and the part *is* the drawing.

So the profile is not read, it is derived, and the derivation checks itself.

A flat bar is drawn twice: face on, and on edge. Both views are the same
length, so they are two views of one thing. The face view's depth against the
printed width, and the edge view's depth against the printed thickness, each
imply a scale - and if the part has been understood correctly those two
scales are the same number. On F1001 they are 0.2835 and 0.2840 pt/mm, which
is the agreement that licenses calling it a 100 x 10 flat bar.

The length is not measured. 306.71 pt at that scale is 1082 mm on a part the
drawing says is 5213 long: the view is broken, and nothing measurable crosses
a break. The printed overall dimension is the length, as it is everywhere
else in this work.

What this will not do is guess. Where the two views disagree on scale, or
where no printed value matches a view's depth, nothing is returned and the
sheet is reported as unread - because a profile invented from one view is a
section nobody specified.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

#: Two views belong to one part when they share a length this closely, as a
#: fraction of that length. They are drawn from the same geometry, so the
#: agreement is exact up to rounding.
SAME_LENGTH = 0.005

#: How closely the two implied scales must agree before the reading is
#: accepted. Half a percent: the drawn depths are a few points, so a
#: millimetre of rounding on the printed value is already most of this.
SCALE_AGREE = 0.02

#: A view has to be this long, in points, to be a part rather than a box in
#: the title block.
MIN_VIEW_PT = 80.0

#: "( 10*167.3 )" beside the mark - the issuer stating the flat outright, as
#: thickness by length. Worth more than any inference from the views: F4035
#: is 167.28 long and 200 wide, so the ordering rule's "largest is the
#: length" puts the part across its own axis and transposes every hole with
#: it. Where the sheet says, the sheet decides.
STATED_FLAT = re.compile(r"\(\s*(\d+(?:\.\d+)?)\s*\*\s*(\d+(?:\.\d+)?)\s*\)")

#: "1 * (52x22) SLOTS" - the count, then the slot's length and width.
SLOT_NOTE = re.compile(
    r"(\d+)\s*\*?\s*\(\s*(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)\s*\)\s*SLOT",
    re.IGNORECASE)


@dataclass
class Detail:
    """One part, as a single-part detail sheet states it."""

    mark: str | None = None
    length_mm: float | None = None
    width_mm: float | None = None
    thickness_mm: float | None = None
    scale_pt_per_mm: float | None = None
    face_view: tuple[float, float, float, float] | None = None
    edge_view: tuple[float, float, float, float] | None = None
    #: Whether the length runs along the view's x axis. A wrap-around plate
    #: is drawn across its own length, and reading it the other way round
    #: transposes every hole on it.
    length_along_x: bool = True
    #: Whether the plate is folded. A flat may be turned so that its larger
    #: dimension becomes its length; a bent plate may not, because the fold
    #: fixes which way the developed length runs.
    bent: bool = False
    fold_lines_pt: list[float] = field(default_factory=list)
    slots: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def designation(self) -> str | None:
        """What the section is, in the words this issuer writes it in.

        A flat is named for its thickness alone - FLT10 - and the width is
        the profile's depth, carried in its own field. Writing FLT10*100 put
        the width in two places and matched nothing the fabricator issues.
        """
        if not (self.thickness_mm and self.width_mm):
            return None
        return f"FLT{self.thickness_mm:g}"


def _numbers(texts) -> list[tuple[float, float, float]]:
    """Every bare number on the sheet, with where it sits."""
    out = []
    for t in texts:
        s = (getattr(t, "text", None) or "").strip().replace(",", ".")
        if re.fullmatch(r"\d+(?:\.\d+)?", s):
            out.append((float(s), getattr(t, "cx", 0.0), getattr(t, "cy", 0.0)))
    return out


def _views(paths, min_pt: float = MIN_VIEW_PT):
    """Closed outlines long enough to be a view of the part."""
    from .outline_trace import area, closed_loops, segments

    solid = [p for p in paths if p.get("dashes") in (None, "", "[] 0")]
    out = []
    for loop in closed_loops(segments(solid)):
        xs = [p[0] for p in loop]
        ys = [p[1] for p in loop]
        w, h = max(xs) - min(xs), max(ys) - min(ys)
        if w < min_pt or h <= 0:
            continue
        out.append({"x0": min(xs), "y0": min(ys), "w": w, "h": h,
                    "pts": loop, "area": abs(area(loop))})
    return sorted(out, key=lambda v: -v["w"])


def _fold_lines(paths, thick_view) -> list[float]:
    """Fold lines: dashed strokes crossing the whole depth of the edge view.

    A bend is not written on these sheets. Nothing in the corpus says BEND,
    BENT, WRAP or DEVELOPED in any text the sheet carries - the only thing
    that says a plate is folded is the drafting convention, a dashed line
    laid across the edge view at the fold, with the folded leg shown as a
    dashed outline behind the face view.

    Crossing the *whole* depth is what separates a fold from an ordinary
    hidden edge. A hidden hole or a part behind spans a little of the edge
    view; a fold goes through the material from face to face.
    """
    if not thick_view:
        return []
    x0, y0 = thick_view["x0"], thick_view["y0"]
    x1, y1 = x0 + thick_view["w"], y0 + thick_view["h"]
    depth = y1 - y0
    if depth <= 0:
        return []
    out = []
    for d in paths:
        if (d.get("dashes") or "[] 0").strip() in ("[] 0", ""):
            continue
        r = d["rect"]
        if r.width > 2.0:                       # a line, not a hidden region
            continue
        if r.y0 > y0 + depth * 0.1 or r.y1 < y1 - depth * 0.1:
            continue                            # stops short of a face
        if r.x0 < x0 - 1 or r.x1 > x1 + 1:
            continue
        out.append(round((r.x0 + r.x1) / 2.0, 2))
    return sorted(set(out))


def catalogue() -> dict:
    """The flat catalogue: the thicknesses a flat is actually supplied in."""
    import json
    from pathlib import Path

    here = Path(__file__).resolve().parent.parent
    try:
        return json.loads((here / "catalogues" / "profiles" / "flats.json")
                          .read_text(encoding="utf-8")).get("FLT", {})
    except (OSError, ValueError):
        return {}


def catalogued_thickness(measured: float) -> tuple[float | None, str]:
    """The catalogued thickness this measurement is, and how it was decided.

    A flat is not a named section. It is a thickness off a standard list by
    whatever width is cut, so the thickness is the only catalogued quantity
    and it is the one worth checking: the drawn edge view of a 10 mm flat is
    under three points deep, and a tenth of a point of line weight is already
    one per cent of it.

    A measurement that matches nothing on the list is returned as itself and
    said to be uncatalogued. A 9 mm flat is either a misread or a special,
    and both are things to tell somebody about rather than round away.
    """
    spec = catalogue()
    sizes = spec.get("thicknesses") or []
    tol = float(spec.get("tolerance_pct") or 6.0)
    if not sizes:
        return None, "no flat catalogue available"
    near = min(sizes, key=lambda t: abs(t - measured))
    off = abs(near - measured) / near * 100.0
    if off <= tol:
        return float(near), (f"{measured:.2f} mm measured, {near:g} mm "
                             f"catalogued ({off:.1f}% off)")
    return None, (f"{measured:.2f} mm is not a catalogued flat thickness - "
                  f"nearest is {near:g} mm, {off:.1f}% away")


#: How far under a catalogued size a mark may plot. A mark is drawn at the
#: hole's size or over it, so under is only the rounding.
UNDER_PCT = 1.5


def catalogued_diameter(measured: float) -> tuple[float | None, str]:
    """The standard clearance hole this measurement is, and how it was decided.

    Only for a sheet that states no diameter. Where a drawing says "22.0 Dia.
    UNO" it is believed; F1001 says nothing, so the drawn circle is the only
    evidence - and these circles plot about four per cent oversize. Their
    positions agree with the NC1 to a tenth of a millimetre while their
    diameters do not, which is what says the error is in the drawing of them
    and not in the scale.
    """
    import json
    from pathlib import Path

    here = Path(__file__).resolve().parent.parent
    try:
        spec = json.loads((here / "catalogues" / "holes.json")
                          .read_text(encoding="utf-8"))["clearance"]
    except (OSError, ValueError, KeyError):
        return None, "no hole catalogue available"
    sizes = spec.get("diameters") or []
    tol = float(spec.get("tolerance_pct") or 6.0)
    if not sizes:
        return None, "no hole catalogue available"
    # **The largest catalogued size the mark is not smaller than.**
    #
    # Not a tolerance window, because no single window fits: F4110 draws two
    # 18 mm holes on one sheet, one plotting 19.11 and the other 20.27 -
    # the same hole, the same pen, +6.2% and +12.6%. Any percentage wide
    # enough for the second is wide enough to reach the next size up at the
    # top of the list, where 36 and 39 are only 8.3% apart.
    #
    # What *is* reliable is the direction: a mark is drawn at the hole's
    # size or over it, never under. So the hole is the biggest size the mark
    # could be covering, and the next size up bounds it on its own - 20.27
    # is 18 because it is under 22, and 23.34 is 22 because it is under 26.
    # No tolerance is needed above; only a little below, for the rounding.
    under = float(spec.get("under_tolerance_pct") or UNDER_PCT) / 100.0
    room = measured * (1.0 + under)
    fits = [d for d in sizes if d <= room]
    if fits:
        near = max(fits)
        off = (measured - near) / near * 100.0
        return float(near), (f"{measured:.2f} mm measured, {near:g} mm "
                             f"clearance hole - the largest it is not under "
                             f"({off:+.1f}%)")
    return None, (f"{measured:.2f} mm is under every catalogued clearance "
                  f"hole, the smallest being {min(sizes):g} mm")


def _pair(views):
    """The two views of one part: the same length, drawn one above the other.

    Which is which is read from the sheet rather than from their sizes. The
    fabricator's rule: the top view shows the thickness and the bottom view
    the width. Taking the deeper one as the width happens to agree on a flat
    bar, and would not on anything where the two are close.
    """
    for i, a in enumerate(views):
        for b in views[i + 1:]:
            if abs(a["w"] - b["w"]) > SAME_LENGTH * max(a["w"], b["w"]):
                continue
            if abs(a["h"] - b["h"]) < 1e-6:
                continue
            # Smaller y is higher up the page.
            top, bottom = (a, b) if a["y0"] < b["y0"] else (b, a)
            return bottom, top          # (width view, thickness view)
    return None, None


def read(page) -> Detail | None:
    """Derive the part from its own views, or return None rather than guess."""
    from .pdf_vector import extract

    idx = extract(page)
    paths = page.get_drawings()
    views = _views(paths)
    width_view, thick_view = _pair(views)
    if width_view is None:
        return None

    values = [v for v, _x, _y in _numbers(idx.texts)]
    if not values:
        return None

    # What the sheet says about itself, if anything: "( 10*167.3 )" is a
    # 10 mm flat 167.3 long, stated outright beside the mark.
    stated_t = stated_l = None
    for t in idx.texts:
        m = STATED_FLAT.search((getattr(t, "text", None) or ""))
        if m:
            stated_t, stated_l = float(m.group(1)), float(m.group(2))
            break

    # The thin view gives the thickness and therefore the scale. Both views
    # share one axis - whichever way round the part is drawn - and the big
    # view's other axis is the remaining dimension.
    folds = _fold_lines(paths, thick_view)
    bent = bool(folds)

    shared = (width_view["w"] + thick_view["w"]) / 2.0
    other = width_view["h"]

    scale = None
    if stated_t:
        scale = thick_view["h"] / stated_t
    else:
        for t in values:
            if t <= 0:
                continue
            cand = thick_view["h"] / t
            if any(abs(cand - width_view["h"] / v) / cand <= SCALE_AGREE
                   for v in values if v > t):
                scale = cand
                stated_t = t
                break
    if not scale:
        return None
    thickness = stated_t

    # A thickness no flat is supplied in means this is not a single-part
    # flat detail at all, and the views that were paired are not the part's.
    # The beam and column sheets land here when the pipeline reads nothing
    # from them, and came out as plates 5,739 mm thick and 80 m long - a
    # reading that is not slightly wrong but about a different object.
    #
    # An uncatalogued thickness near the list is still reported and kept: a
    # 9 mm flat is a misread or a special and a person should see it. One
    # above the top of the list is neither.
    ceiling = max(catalogue().get("thicknesses") or [50])
    if thickness > ceiling * (1 + catalogue().get("tolerance_pct", 6.0) / 100):
        return None
    a_mm, b_mm = shared / scale, other / scale

    # Which of the two is the length. The sheet's own statement settles it
    # where there is one; otherwise the ordering rule - of a flat's three
    # dimensions the largest is the length.
    if stated_l:
        length, width = ((a_mm, b_mm) if abs(a_mm - stated_l) < abs(b_mm - stated_l)
                         else (b_mm, a_mm))
        length = stated_l
        along_shared = abs(a_mm - stated_l) < abs(b_mm - stated_l)
    elif not bent:
        printed = [v for v in values if v > max(a_mm, b_mm) * 0.9]
        length = max(printed) if printed else max(a_mm, b_mm)
        along_shared = a_mm >= b_mm
        width = min(a_mm, b_mm)
    else:
        # Bent, and the sheet does not state the size. The ordering rule is
        # a permission to rotate the part, not a measurement: an ordinary
        # flat may be turned so its larger dimension becomes the length, and
        # a bent plate may not - the fold fixes which way the material is
        # developed. F4035 is the proof, 167.28 long and 200 wide, length
        # shorter than width, because it is folded.
        #
        # So with no stated size there is nothing left to settle it, and
        # calling the larger one the length would transpose the part and
        # every hole on it. The drawn orientation is kept and the size is
        # marked unresolved for a person, rather than rotated on a rule that
        # does not apply here.
        length, width, along_shared = a_mm, b_mm, True
    width = round(width, 1)

    # The catalogue has the last word on the thickness. A flat is a
    # catalogued thickness by a free width, so that is the quantity worth
    # confirming, and an uncatalogued one is reported rather than rounded on.
    catalogued, how = catalogued_thickness(thickness)
    notes = [f"THICKNESS_{'CATALOGUED' if catalogued else 'UNCATALOGUED'}: {how}"]
    if catalogued:
        scale = scale * (thickness / catalogued)
        thickness = catalogued
    if stated_l:
        how_size, why = "STATED", ""
    elif bent:
        how_size, why = "UNRESOLVED_BENT", (
            ", as drawn. The plate is folded, so the ordering rule may not "
            "rotate it and the sheet states no size: which dimension is the "
            "length needs confirming before this is cut")
    else:
        how_size, why = "DERIVED", ", by the ordering rule"
    notes.append(f"SIZE_{how_size}: {length:g} long by {width:g} wide by "
                 f"{thickness:g} thick" + why)
    if bent:
        notes.append(f"BENT: {len(folds)} fold line(s) read off the edge view")

    out = Detail(length_mm=length, width_mm=width, thickness_mm=thickness,
                 scale_pt_per_mm=scale,
                 face_view=(width_view["x0"], width_view["y0"],
                            width_view["x0"] + width_view["w"],
                            width_view["y0"] + width_view["h"]),
                 edge_view=(thick_view["x0"], thick_view["y0"],
                            thick_view["x0"] + thick_view["w"],
                            thick_view["y0"] + thick_view["h"]),
                 length_along_x=along_shared, bent=bent,
                 fold_lines_pt=folds, notes=notes)

    # The mark: the text that is not a number and sits on the part.
    for t in idx.texts:
        s = (getattr(t, "text", None) or "").strip()
        if not s or re.fullmatch(r"[\d.,]+", s) or "Tekla" in s:
            continue
        m = SLOT_NOTE.search(s)
        if m:
            out.slots.append({"count": int(m.group(1)),
                              "length_mm": float(m.group(2)),
                              "width_mm": float(m.group(3)),
                              "raw": s})
            continue
        if out.mark is None and len(s) <= 12 and any(c.isdigit() for c in s):
            out.mark = s
    return out


def holes_from(page, detail: Detail, uno_diameter: float | None = None):
    """Round holes drawn on the face view, placed from the nearer end.

    Nothing is measured across a break. A hole near the left end is placed
    from the left, one near the right from the right, and anything in the
    middle of a shortened view is left out rather than given a station the
    drawing cannot support.
    """
    if not (detail.face_view and detail.scale_pt_per_mm and detail.length_mm):
        return [], ["NO_SCALE: the part was not derived"]

    x0, y0, x1, y1 = detail.face_view
    # Swapped once, here. Doing it per hole inside the loop rebound these
    # names each time, so the box was swapped back and forth and only the
    # first hole on the part came out in the right place.
    swap = not detail.length_along_x
    if swap:
        x0, y0, x1, y1 = y0, x0, y1, x1
    s = detail.scale_pt_per_mm
    out, notes = [], []
    for path in page.get_drawings():
        r = path["rect"]
        if not any(it[0] == "c" for it in path["items"]):
            continue
        if abs(r.width - r.height) > 1.5 or r.width < 1.0:
            continue
        cx, cy = (r.x0 + r.x1) / 2.0, (r.y0 + r.y1) / 2.0
        if swap:
            inside = (y0 - 1 <= cx <= y1 + 1 and x0 - 1 <= cy <= x1 + 1)
        else:
            inside = (x0 - 1 <= cx <= x1 + 1 and y0 - 1 <= cy <= y1 + 1)
        if not inside:
            continue
        if swap:
            # The part is drawn across its own length, so the view's axes and
            # the part's are swapped. Reading them the way they are painted
            # transposes every hole on it.
            cx, cy = cy, cx
        # The stroke is drawn on the circle, so the painted box is a line
        # width wider than the hole. Taken off before the diameter is read.
        dia = (r.width - float(path.get("width") or 0.0)) / s
        from_left = (cx - x0) / s
        from_right = (x1 - cx) / s
        near, along = ((from_left, from_left) if from_left <= from_right
                       else (from_right, detail.length_mm - from_right))
        if near > (x1 - x0) / s / 2.0:
            notes.append("HOLE_MID_VIEW: a hole away from either end of a "
                         "shortened view has no measurable station")
            continue
        if uno_diameter:
            size, how = float(uno_diameter), "stated by the sheet's general note"
        else:
            size, how = catalogued_diameter(dia)
            if size is None:
                size = round(dia, 1)
        out.append({"x_mm": round(along, 1),
                    "y_mm": round((cy - y0) / s, 1),
                    "diameter_mm": size,
                    "measured_mm": round(dia, 2),
                    "how": how,
                    "ink": (r.x0, r.y0, r.x1, r.y1)})
    out.sort(key=lambda h: h["x_mm"])
    return out, notes


def _path_points(path) -> list[tuple[float, float]]:
    """Every corner a drawn path passes through, in order, without repeats."""
    import math

    pts = []
    for it in path["items"]:
        if it[0] == "l":
            pts += [(it[1].x, it[1].y), (it[2].x, it[2].y)]
        elif it[0] == "c":
            pts += [(it[1].x, it[1].y), (it[4].x, it[4].y)]
        elif it[0] == "re":
            r = it[1]
            pts += [(r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1)]
    out = []
    for q in pts:
        if not out or math.dist(q, out[-1]) > 1e-6:
            out.append(q)
    return out


def obround(path, scale: float, tol_mm: float = 0.3):
    """A slot, by its shape alone: one radius from a line *segment*.

    The fabricator's own description, and it is the whole test. A round hole
    is a complete circle. A slot is that circle cut at 0 and 180 degrees and
    the two halves pulled apart, with a straight run joining the break
    points on each side - so every point on its outline stands the same
    distance from an axis that has length, where a circle's axis is a point.

    Returns the centre, the width across it, and the travel - how far the
    machine moves the hole - or None if the path is not one. A travel of
    zero is a circle and is left to the hole finder.

    The shape has to be tested, not assumed from a note, and not from the
    bounding box: a 52 x 22 rectangle has the same box as a 52 x 22 slot
    and is a different part. On these sheets the two half circles are
    polygonised into eight straight segments each - there is not one arc in
    the path - and the test holds anyway, because the vertices still stand
    on the capsule. Measured on F1001: nineteen points, worst error 0.000 mm.
    """
    import math

    pts = _path_points(path)
    if len(pts) < 6:
        return None
    xs = [q[0] for q in pts]
    ys = [q[1] for q in pts]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    if w <= 0 or h <= 0:
        return None
    radius = min(w, h) / 2.0
    if radius < 1.0:
        return None
    if w >= h:                                   # lying along the page's x
        axis_a = (min(xs) + radius, (min(ys) + max(ys)) / 2.0)
        axis_b = (max(xs) - radius, (min(ys) + max(ys)) / 2.0)
    else:
        axis_a = ((min(xs) + max(xs)) / 2.0, min(ys) + radius)
        axis_b = ((min(xs) + max(xs)) / 2.0, max(ys) - radius)

    tol = tol_mm * scale
    for q in pts:
        vx, vy = axis_b[0] - axis_a[0], axis_b[1] - axis_a[1]
        span = vx * vx + vy * vy
        t = 0.0 if span == 0 else max(0.0, min(
            1.0, ((q[0] - axis_a[0]) * vx + (q[1] - axis_a[1]) * vy) / span))
        near = (axis_a[0] + t * vx, axis_a[1] + t * vy)
        if abs(math.dist(q, near) - radius) > tol:
            return None

    travel = math.dist(axis_a, axis_b) / scale
    if travel < 0.5:
        return None                              # a circle, not a slot
    return {
        "cx": (axis_a[0] + axis_b[0]) / 2.0,
        "cy": (axis_a[1] + axis_b[1]) / 2.0,
        "width_mm": round(2.0 * radius / scale, 1),
        "travel_mm": round(travel, 1),
        "along_x": w >= h,
        "points": len(pts),
    }


def _chain_along_the_length(page, detail: Detail):
    """The printed dimension chain that runs the whole part, if there is one.

    One row of figures, left to right, adding up to the overall length. That
    sum is what identifies it: a chain that accounts for the whole part is
    the part's own station chain and not some local detail, and no other row
    of numbers on these sheets adds to the length by accident.

    This is how a feature in the middle of a shortened view gets a station
    at all. Nothing can be measured across a break - but the chain is not a
    measurement, it is the issuer stating the distances outright, and it
    crosses the break quite happily.
    """
    import collections

    from .pdf_vector import extract

    if not detail.length_mm:
        return None
    rows = collections.defaultdict(list)
    for t in extract(page).texts:
        text = (getattr(t, "text", None) or "").strip().replace(",", ".")
        if re.fullmatch(r"\d+(?:\.\d+)?", text):
            rows[round(getattr(t, "cy", 0.0), 0)].append(
                (getattr(t, "cx", 0.0), float(text)))
    best = None
    for _y, items in rows.items():
        if len(items) < 3:
            continue
        values = [v for _x, v in sorted(items)]
        gap = abs(sum(values) - detail.length_mm)
        # A millimetre per printed figure: every value on these sheets is
        # rounded to the millimetre, so a six-link chain can miss its own
        # total by several tenths without anything being wrong.
        if gap <= len(values) and (best is None or gap < best[0]):
            best = (gap, values)
    return None if best is None else best[1]


def _stations(chain) -> list[float]:
    """Where the chain's ticks fall, measured from the left end."""
    out, acc = [], 0.0
    for value in chain[:-1]:
        acc += value
        out.append(round(acc, 1))
    return out


def slots_from(page, detail: Detail, holes):
    """Slots, found by their shape and placed from the printed chain.

    The shape is what says this is a slot - see ``obround``. The note is
    corroboration where there is one, and there is not always one: F1009
    carries a slot the NC export confirms and writes no note about it at
    all. Driving this off the note missed that sheet entirely, which is the
    general case for reading a drawing - the ink is the drawing and the
    words are a convenience.

    Placing it is the other half. A slot in the middle of a shortened view
    cannot be measured, because nothing can be measured across a break - so
    the station comes from the printed chain, which is not a measurement
    but the issuer stating the distances outright. The chain's ticks that
    are not drawn circles are the slots.

    Worked on F1001: the chain is 40, 70, 2507, 2486, 70, 40 and sums to the
    5213 length, so its ticks are 40, 110, 2617, 5103 and 5173. Four are
    circles already found; the one left at 2617 is the slot, and the NC
    export agrees - it records 2602.36, the same slot half its travel back,
    because DSTV writes the centre of the hole the slot starts from.
    """
    if not (detail.face_view and detail.scale_pt_per_mm and detail.length_mm):
        return [], []

    x0, y0, x1, y1 = detail.face_view
    swap = not detail.length_along_x
    if swap:
        x0, y0, x1, y1 = y0, x0, y1, x1
    s = detail.scale_pt_per_mm
    notes = []

    # 1. The shapes. On the part, not merely on the sheet: every wrap-around
    #    drawing carries a 3.2 mm obround in its view labels, which is a
    #    perfectly good capsule and is not a slot in anything.
    shapes = []
    for path in page.get_drawings():
        shape = obround(path, s)
        if shape is None:
            continue
        cx, cy = shape["cx"], shape["cy"]
        if swap:
            cx, cy = cy, cx
        if not (x0 - 1 <= cx <= x1 + 1 and y0 - 1 <= cy <= y1 + 1):
            continue
        shape["cx"], shape["cy"] = cx, cy
        shapes.append(shape)
    if not shapes:
        if detail.slots:
            notes.append(
                f"SLOT_NOTED_NOT_DRAWN: {detail.slots[0]['raw']} - the sheet "
                f"states a slot and no obround is drawn on the view")
        return [], notes
    shapes.sort(key=lambda sh: sh["cx"])

    # 2. The note, as a cross-check only.
    if detail.slots:
        stated = sum(int(sl.get("count") or 1) for sl in detail.slots)
        if stated != len(shapes):
            notes.append(
                f"SLOT_COUNT_DISAGREES: the sheet notes {stated} and "
                f"{len(shapes)} obround(s) are drawn on the view")
        for sl in detail.slots:
            want = round(sl["length_mm"] - sl["width_mm"], 1)
            if not any(abs(sh["width_mm"] - sl["width_mm"]) <= 1.0
                       and abs(sh["travel_mm"] - want) <= 1.0 for sh in shapes):
                notes.append(
                    f"SLOT_SIZE_DISAGREES: the sheet notes {sl['raw']} and "
                    f"the drawn obrounds are "
                    + ", ".join(f"{sh['width_mm']:g} across travelling "
                                f"{sh['travel_mm']:g}" for sh in shapes))

    # 3. Where each one is. The chain's ticks that are not drawn circles.
    chain = _chain_along_the_length(page, detail)
    free = []
    if chain is not None:
        free = [st for st in _stations(chain)
                if not any(abs(st - h["x_mm"]) <= 2.0 for h in holes)]

    out = []
    if len(free) != len(shapes):
        notes.append(
            f"SLOT_NOT_PLACED: {len(shapes)} obround(s) are drawn and the "
            + (f"printed chain leaves {len(free)} tick(s) unaccounted for"
               if chain is not None else
               "sheet prints no chain that accounts for the length")
            + ", so which station belongs to which is not settled")
        return [], notes

    for shape, station in zip(shapes, sorted(free)):
        out.append({
            "x_mm": station,
            "y_mm": round((shape["cy"] - y0) / s, 1),
            # From the shape, which states both without arithmetic: a slot
            # 22 across travelling 30 is what the drawing has drawn, and
            # "52 x 22" is the same thing with the ends added back on.
            "width_mm": shape["width_mm"],
            "travel_mm": shape["travel_mm"],
            "length_mm": round(shape["width_mm"] + shape["travel_mm"], 1),
            "drawn": 1,
            "how": (f"an obround {shape['width_mm']:g} across travelling "
                    f"{shape['travel_mm']:g}, drawn on the face view in "
                    f"{shape['points']} points, at the chain tick "
                    f"{station:g} mm - the only one that is not a circle"),
        })
    return out, notes


def _agreement(detail: Detail) -> str:
    return (f"two views {detail.length_mm:g} long agree on "
            f"{detail.scale_pt_per_mm:.4f} pt/mm: {detail.width_mm:g} wide "
            f"face, {detail.thickness_mm:g} thick edge"
            if detail.scale_pt_per_mm else "no scale")


def build(page, mark: str | None = None):
    """A single-part detail sheet as an assembly, or None if it is not one."""
    from .fabrication_schema import (Assembly, Contour, Hole,
                                     ManufacturingFeatures, MaterialDef, Part,
                                     ProfileDef, SourceEvidence)

    detail = read(page)
    if detail is None or not detail.designation:
        return None, {"reason": "no pair of views agreed on a scale"}

    name = mark or detail.mark or "PART"
    ev = SourceEvidence(page=1, extraction_method="NATIVE_VECTOR",
                        confidence=1.0, raw_value=_agreement(detail))
    part = Part(
        part_mark=name, assembly_mark=name, part_type="PLATE",
        ifc_class="IfcPlate", mark_kind="PART",
        manufacturing_length_mm=detail.length_mm,
        width_mm=detail.width_mm, thickness_mm=detail.thickness_mm,
        quantity_per_assembly=1,
        profile=ProfileDef(designation=detail.designation, family="FLT",
                           dstv_code="B", resolved=True,
                           thickness_mm=detail.thickness_mm,
                           width_mm=detail.width_mm,
                           depth_mm=detail.width_mm, evidence=ev),
        material=MaterialDef(grade="", resolved=False,
                             block_reason="no grade stated on this sheet"),
        placement_xyz=(0.0, 0.0, 0.0),
        instance_placements=[(0.0, 0.0, 0.0)],
        placement_status="STANDALONE_PART_AT_ITS_OWN_ORIGIN",
        features=ManufacturingFeatures(), evidence=ev)

    holes, notes = holes_from(page, detail)
    for n, h in enumerate(holes, 1):
        part.features.holes.append(Hole(
            feature_id=f"H{n:03d}", diameter_mm=h["diameter_mm"],
            x_mm=h["x_mm"], y_mm=h["y_mm"], face="v",
            coordinate_status="VECTOR_DERIVED",
            datum="PLATE_LOCAL_DSTV_X_ALONG_LENGTH_Y_ACROSS_WIDTH",
            evidence=SourceEvidence(
                page=1, extraction_method="NATIVE_VECTOR", confidence=1.0,
                ink=h["ink"],
                raw_value=(f"circle on the face view, {h['x_mm']:g} from the "
                           f"nearer end"),
                note=h["how"])))
    # The outline. Without one the writer has nothing to extrude and the
    # part reached IFC with no solid at all - so the holes and the slot were
    # read, placed, and then cut out of nothing.
    #
    # A rectangle, because that is what the size says and no more. The view
    # is shortened, so its traced loop is 1082 mm long on a part that is
    # 5213 - tracing it would be measuring across a break. Called a gross
    # blank so the NC gate still refuses it: the size is read, the corners
    # are not, and a blank cut to size is a wrong part.
    if detail.length_mm and detail.width_mm:
        part.features.contours.append(Contour(
            contour_id=f"{name}-OUT", is_outer=True, closed=True, simple=True,
            status="GROSS_BLANK_FROM_THE_READ_SIZE",
            points=[(0.0, 0.0), (detail.length_mm, 0.0),
                    (detail.length_mm, detail.width_mm),
                    (0.0, detail.width_mm), (0.0, 0.0)]))

    slots, slot_notes = slots_from(page, detail, holes)
    for n, sl in enumerate(slots, 1):
        # Stored as the slot's own centre, which is where the drawing
        # dimensions it. DSTV writes the centre of the hole the slot starts
        # from, half the travel back from that - a conversion for the NC
        # writer to make, not something to bake into the model.
        part.features.holes.append(Hole(
            feature_id=f"S{n:03d}", kind="SLOT",
            diameter_mm=sl["width_mm"], slot_length_mm=sl["travel_mm"],
            x_mm=sl["x_mm"], y_mm=sl["y_mm"], face="v",
            coordinate_status="VECTOR_DERIVED",
            datum="PLATE_LOCAL_DSTV_X_ALONG_LENGTH_Y_ACROSS_WIDTH",
            evidence=SourceEvidence(
                page=1, extraction_method="NATIVE_VECTOR", confidence=1.0,
                raw_value=(f"{sl['length_mm']:g} x {sl['width_mm']:g} slot, "
                           f"noted on the sheet and placed from the printed "
                           f"chain"),
                note=sl["how"])))

    part.validation_messages.extend(dict.fromkeys(detail.notes))
    part.validation_messages.extend(dict.fromkeys(notes))
    part.validation_messages.extend(dict.fromkeys(slot_notes))
    part.validation_messages.append(f"PROFILE_DERIVED_FROM_THE_VIEWS: {_agreement(detail)}")
    for sl in slots:
        part.validation_messages.append(
            f"SLOT_PLACED: {sl['length_mm']:g} x {sl['width_mm']:g} at "
            f"{sl['x_mm']:g} mm - {sl['how']}")
    if not detail.length_mm:
        part.validation_messages.append(
            "NO_OVERALL_LENGTH: no printed value exceeds the part's width")

    return Assembly(assembly_mark=name, quantity=1, parts=[part]), {
        "detail": detail, "holes": len(holes), "slots": len(slots),
        "notes": notes + slot_notes}
