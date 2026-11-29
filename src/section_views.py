"""Section marks, projection convention, and what they fix on a sheet.

Two things a detailer takes for granted, and neither can be guessed:

  * **Which way round the views are.** A view labelled "from above" placed above
    the elevation is third angle; placed below it, first angle. Get it wrong and
    everything read off that view lands on the opposite side of the member -
    holes in the wrong flange, plates on the wrong face.
  * **Where a section is taken.** A section view is drawn at true scale and says
    nothing about position on its own; the cutting mark on the parent view is
    what fixes it. Anything detailed in that section - a plate, a hole - is at
    that station.

The mark is drawn as a pair of stubs straddling the member, one above and one
below, at the same page x and to the same pattern, with the section's letter set
a few points to one side. That signature is what is matched here: a stub pair
alone could be any short line, and the letter alone sits beside the line rather
than on it - on C11 the letter reads 3417 mm against a line at 3399.5.

The station is then taken through the ordinate chain, never measured, because
the elevation it sits on is routinely shortened.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# A cutting mark's stubs sit just clear of the member, not halfway up it.
STUB_MIN_PT = 3.0
STUB_MAX_PT = 45.0
STUB_REACH_PT = 60.0
# How close the section's letter sits to its own line.
LETTER_REACH_PT = 30.0
# The mark says which section; the printed dimension says where. A cutting plane
# is drawn wherever it cuts cleanly - through the middle of the plate it details -
# while the dimension goes to the plate's own face, so the two are routinely tens
# of millimetres apart: on C11 the C-C plane falls at 3533 against a printed 3470,
# and B-B at 3399 against a printed 3389. So the nearest printed value within
# this reach is taken as the station, and the mark only chooses the region.
SNAP_TOL_MM = 100.0

# Hatching: how far from a leader's foot to look, how long a hatch stroke runs,
# how far off one angle two strokes may be and still be the same hatch, and how
# many parallel strokes it takes before a region is hatched rather than just
# busy. Three, because two strokes at one angle is what a single bolt cross or
# a weld symbol gives.
HATCH_REACH_PT = 28.0
HATCH_MAX_PT = 30.0
HATCH_ANGLE_TOL = 5.0
HATCH_MIN_STROKES = 3
# Two strokes starting from the same point at different angles are a cross -
# a hole seen end-on, or a hidden face - not hatching.
CROSS_PT = 1.0

_SECTION_LABEL = re.compile(r"^\s*([A-Z])\s*[-–—]\s*([A-Z])\s*$")
_PART_MARK = re.compile(r"[A-Z]{1,2}\d{1,4}")


@dataclass
class SectionMark:
    """Where a section is cut, and how well that is known."""

    letter: str
    page_x: float
    station_mm: float | None
    basis: str
    printed_mm: float | None = None

    @property
    def label(self) -> str:
        return f"{self.letter} - {self.letter}"


def projection_convention(layout) -> str:
    """FIRST_ANGLE, THIRD_ANGLE or UNKNOWN, from where the views actually sit.

    The names say what each view looks at; the page says where it was put. Those
    two together give the convention, which is firmer evidence than the title
    block's symbol and is there on any sheet with more than one view.
    """
    def band(kind):
        hits = [v for v in layout.views if v.kind == kind and v.bbox]
        return min((v.bbox[1] + v.bbox[3]) / 2.0 for v in hits) if hits else None

    front, top, bottom = band("FRONT"), band("TOP"), band("BOTTOM")
    if front is None:
        return "UNKNOWN"
    votes = []
    if top is not None:
        votes.append("THIRD_ANGLE" if top < front else "FIRST_ANGLE")
    if bottom is not None:
        votes.append("THIRD_ANGLE" if bottom > front else "FIRST_ANGLE")
    if not votes:
        return "UNKNOWN"
    return votes[0] if len(set(votes)) == 1 else "UNKNOWN"


def member_band(lines, view_bbox, scale: float, depth_mm: float, tol_pt: float = 6.0):
    """Top and bottom of the member within a view, from its own long edges."""
    if not (scale and depth_mm):
        return None
    x0v, y0v, x1v, y1v = view_bbox
    want = depth_mm * scale
    rows: dict[float, float] = {}
    for line in lines:
        if abs(line.y0 - line.y1) > 0.4:
            continue
        y = round((line.y0 + line.y1) / 2.0, 1)
        if not (y0v <= y <= y1v):
            continue
        rows[y] = rows.get(y, 0.0) + abs(line.x1 - line.x0)
    ys = sorted(rows)
    best = None
    for i, top in enumerate(ys):
        for bot in ys[i + 1:]:
            if abs((bot - top) - want) > tol_pt:
                continue
            weight = min(rows[top], rows[bot])
            if best is None or weight > best[0]:
                best = (weight, top, bot)
    return (best[1], best[2]) if best else None


def _chain_for(chains, page_x):
    """The chain with a tick nearest this page x - the only one that can speak.

    A sheet carries a chain row per view and per feature group, and a cutting
    mark falls where it falls. C11's first row runs 3470 straight to 5785 over
    a shortened span, so a cut at 4800 is read by measuring 918 mm back from
    the far tick - across the break, which is the one thing a broken view
    forbids. Another row on the same sheet prints 4615 and 4765 and has a tick
    13 pt from that cut.

    So the row is chosen by the cut, not fixed in advance: nearest tick wins,
    and the reading is then local to it.
    """
    usable = [c for c in chains if c is not None and getattr(c, "ticks", None)]
    if not usable:
        return None
    return min(usable,
               key=lambda c: min(abs(xt - page_x) for _v, xt in c.ticks))


def find_section_marks(idx, view_bbox, band, chain=None, printed=(),
                       chains=()) -> list[SectionMark]:
    """Every cutting mark on a view, with the station it cuts at.

    ``band`` is the member's own top and bottom in that view - the stubs sit just
    outside it. ``printed`` is (page_x, mm) for numerals on the sheet, so a
    station taken off the mark can be confirmed against a printed one.

    ``chains`` is every ordinate row on the sheet; each mark is read from
    whichever of them has a tick nearest it. ``chain`` alone still works and
    means that one row.
    """
    rows = list(chains) or ([chain] if chain is not None else [])
    if not band:
        return []
    top, bot = band
    # (x -> [(y_lo, y_hi, length)]), for stubs above the member and below it.
    above: dict[float, list[tuple[float, float, float]]] = {}
    below: dict[float, list[tuple[float, float, float]]] = {}
    x0v, _y0v, x1v, _y1v = view_bbox
    for line in idx.lines:
        if abs(line.x0 - line.x1) > 0.8:
            continue
        # The cutting line is an annotation, not steel: the detailer draws it
        # in the same ink as the section letter and the arrow. Reading colour
        # keeps a member's own short edges and a bit of hatching out of the
        # search entirely, which is what the length symmetry below used to be
        # standing in for.
        if line.is_contour:
            continue
        x = round((line.x0 + line.x1) / 2.0, 1)
        if not (x0v - 40 <= x <= x1v + 40):
            continue
        lo, hi = min(line.y0, line.y1), max(line.y0, line.y1)
        length = hi - lo
        if not (STUB_MIN_PT < length < STUB_MAX_PT):
            continue
        if top - STUB_REACH_PT < hi <= top:
            above.setdefault(x, []).append((lo, hi, round(length, 1)))
        if bot <= lo < bot + STUB_REACH_PT:
            below.setdefault(x, []).append((lo, hi, round(length, 1)))

    letters: list[tuple[str, float, float]] = []
    for t in idx.texts:
        s = t.text.strip()
        if len(s) == 1 and s.isalpha() and s.isupper():
            letters.append((s, t.cx, t.cy))

    # One mark per letter, and the letter has to be set *beside its own stub*.
    #
    # Taking the nearest stub reads the arrowhead rather than the cutting line.
    # Both are drawn in the same ink and both answer the stub test, and the
    # arrowhead is the *closer* of the two to the letter - about 6 pt against
    # 13 - so nearest-x picked the wrong one on every sheet that has arrows.
    # On C11 that put D - D 20 pt out, which is 52 mm, and it only survived
    # because a printed dimension happened to sit inside the snap tolerance.
    #
    # What tells them apart is height: the letter is set level with the cutting
    # line it names, and clear of the arrowhead. So the letter's own y has to
    # fall within the stub it is paired with. That also keeps two views' marks
    # apart where their boxes overlap - K352 draws two rows of cutting marks
    # about the same member, and the letters sit at the two matching heights.
    best: dict[str, tuple[float, float]] = {}
    for x in sorted(set(above) & set(below)):
        for k, lx, ly in letters:
            if abs(lx - x) > LETTER_REACH_PT:
                continue
            beside = [(lo, hi) for lo, hi, _L in above[x] + below[x]
                      if lo - LETTER_REACH_PT <= ly <= hi + LETTER_REACH_PT]
            if not beside:
                continue
            # Level with the middle of the stub, not merely within reach of it.
            gap = min(abs(ly - (lo + hi) / 2.0) for lo, hi in beside)
            if k not in best or gap < best[k][1]:
                best[k] = (x, gap)

    out: list[SectionMark] = []
    for letter, (x, _gap) in sorted(best.items()):
        station, basis = (None, "NO_CHAIN")
        row = _chain_for(rows, x)
        if row is not None:
            station, basis = row.to_mm(x)
        printed_mm = None
        if station is not None and printed:
            d, v = min((abs(v - station), v) for _px, v in printed)
            if d <= SNAP_TOL_MM:
                # A printed dimension outranks anything taken off the page, and
                # it is the plate's own face - the underside - that it goes to.
                printed_mm = v
                station, basis = v, "SECTION_STATION_FROM_PRINTED_DIMENSION"
        out.append(SectionMark(letter=letter, page_x=x, station_mm=station,
                               basis=basis, printed_mm=printed_mm))
    return out


def hatched_at(lines, point, reach_pt: float = HATCH_REACH_PT) -> bool:
    """True when the section hatches the material at ``point``.

    A section draws what the cutting plane passes **through** with hatching, and
    what is merely visible beyond it as a plain outline. That is the drawing
    saying whether a part is at the cut or only near it - which is exactly the
    question a station off a cutting mark cannot otherwise answer.

    C11 hatches F50 in D - D, so the plane goes through that plate and D - D's
    station is F50's station. K352 draws P1321 in B - B as a bare outline with
    its holes, so B - B says only which region it is in: taking the station
    there puts the plate 330 mm wrong, which is what the extremity test was
    standing in for before the hatching could be read.

    Hatching is *parallel* - several strokes at one angle. Two strokes that
    start from the same point at different angles are a cross, marking a hole
    end-on or a face behind, and four of those around a bolt group look like
    hatching to anything that only counts oblique lines. That is what this
    refuses: P1321's leader foot has four oblique strokes beside it and none of
    them is hatch.
    """
    import math

    px, py = point
    strokes = []
    for ln in lines:
        dx, dy = ln.x1 - ln.x0, ln.y1 - ln.y0
        length = math.hypot(dx, dy)
        if not (1.0 < length < HATCH_MAX_PT):
            continue
        angle = math.degrees(math.atan2(dy, dx)) % 180.0
        # Square to the page is an edge, a dimension line or an extension line.
        if angle < 10.0 or angle > 170.0 or 80.0 < angle < 100.0:
            continue
        mx, my = (ln.x0 + ln.x1) / 2.0, (ln.y0 + ln.y1) / 2.0
        if math.hypot(mx - px, my - py) > reach_pt:
            continue
        strokes.append((mx, my, angle))

    # Drop the crossed pairs before counting anything.
    hatch = []
    for i, (mx, my, angle) in enumerate(strokes):
        crossed = any(
            j != i
            and math.hypot(mx - ox, my - oy) <= CROSS_PT
            and min(abs(angle - oa), 180.0 - abs(angle - oa)) > HATCH_ANGLE_TOL
            for j, (ox, oy, oa) in enumerate(strokes))
        if not crossed:
            hatch.append((mx, my, angle))

    for mx, my, angle in hatch:
        parallel = [o for o in hatch
                    if min(abs(angle - o[2]), 180.0 - abs(angle - o[2]))
                    <= HATCH_ANGLE_TOL]
        # Distinct positions: one stroke drawn twice is one stroke.
        spots = {(round(o[0], 1), round(o[1], 1)) for o in parallel}
        if len(spots) >= HATCH_MIN_STROKES:
            return True
    return False


def label_owner(text: str) -> str | None:
    """The part mark a label names, if it is one."""
    s = text.strip()
    return s if _PART_MARK.fullmatch(s) else None


def parts_detailed_in(idx, view) -> list[str]:
    """Part marks labelled inside a view.

    A part is labelled in the view where it is detailed, so a mark inside a
    section view says that part is cut by that section - which is what places it
    along the member when nothing else does.

    Membership is the view's **own** text, not whatever falls inside its
    bounding box. A box is a rectangle around scattered ink and views on a
    column sheet overlap badly: on K323 the E-E box covers half the
    elevation, and reading it as a rectangle gave E-E seven parts - six of
    them the elevation's, labelled against steel E-E never cuts. Segmentation
    has already assigned every text to exactly one view, so asking the view
    what it holds cannot double-count. The same sheet then reads E-E as one
    part, PT2, which is the cap plate that section is drawn to show.
    """
    by_id = {t.id: t for t in idx.texts}
    out: list[str] = []
    for tid in view.text_ids:
        t = by_id.get(tid)
        mark = label_owner(t.text) if t is not None else None
        if mark:
            out.append(mark)
    return sorted(set(out))


def section_lookup(marks: list[SectionMark]) -> dict[str, SectionMark]:
    """Marks by their section label, e.g. 'B - B'."""
    return {m.label: m for m in marks}


def is_section_label(text: str) -> bool:
    return bool(_SECTION_LABEL.match(text.strip()))


def lie_from_section(part, member, tol_mm: float = 3.0):
    """How a plate lies, read from which section dimension it was cut to match.

    A detailer sizes a fitting to the steel it meets, so the plate's own numbers
    say how it lies. On C11's HEA240:

      * F50 is 116 long - the web face to the flange tip, 120 - 7.5/2 = 116.25 -
        so it lies *in* the section, thickness running along the member;
      * F16 is 240 wide - the section width - so it lies against a flange,
        thickness through the depth, its other dimension running up the member;
    Only those two. A plate matching the clear depth between the flanges is *not*
    taken as lying against the web: P16 is 206 wide against a 206 clear depth by
    coincidence, and believing it turned a horizontal plate on its side.

    Returns (axis, ref, along_member) or None when nothing matches, in which case
    nothing is assumed. Getting this wrong is not a small error: F16 laid flat
    across the section ran straight through the web.
    """
    prof = getattr(member, "profile", None)
    if not prof or not (prof.depth_mm and prof.width_mm):
        return None
    b = float(prof.width_mm)
    d = float(prof.depth_mm)
    tw = float(prof.web_thickness_mm or 0.0)
    tf = float(prof.flange_thickness_mm or 0.0)
    w = float(part.width_mm or 0.0)
    L = float(part.manufacturing_length_mm or 0.0)
    if not (w and L):
        return None

    reach, clear = b / 2.0 - tw / 2.0, d - 2.0 * tf
    for value, is_width in ((w, True), (L, False)):
        other = L if is_width else w
        if abs(value - reach) <= tol_mm:
            # In the section: thickness along the member, the reach across it.
            ref = (0.0, 1.0, 0.0) if is_width else (0.0, 0.0, 1.0)
            return ((1.0, 0.0, 0.0), ref, "THICKNESS")
        if abs(value - b) <= tol_mm:
            # Against a flange: thickness through the depth, ``other`` up the member.
            ref = (0.0, 1.0, 0.0) if is_width else (0.0, 0.0, 1.0)
            return ((0.0, 0.0, 1.0), ref, "FACE" if is_width else "FACE")
        if abs(value - clear) <= tol_mm:
            # Matching the clear depth means the plate is let in *between* the
            # flanges - a horizontal plate seen in plan, its thickness running up
            # the member and that dimension lying parallel to the web. It does
            # not mean the plate stands against the web: a section taken down the
            # length draws such a plate as an outline with its holes showing,
            # which is what says it lies parallel to the cut.
            ref = (0.0, 0.0, 1.0) if is_width else (0.0, 1.0, 0.0)
            return ((1.0, 0.0, 0.0), ref, "THICKNESS")
    return None


def place_at_station(part, station_mm: float, member=None, behind=None,
                     datum: str = "UNDERSIDE",
                     basis: str = "SECTION_STATION") -> bool:
    """Put a plate on the member at a station dimensioned to its underside.

    A section's dimension is taken to the **underside of the plate** it details,
    not to the cutting plane: on C11 the C-C plane passes at about 3533 while the
    printed 3470 is F16's own face.

    What "underside" then means depends on how the plate lies, which its own
    dimensions say (see :func:`lie_from_section`). A plate lying *in* the section
    has its thickness along the member, so the station is its near face and it
    occupies the next 10 mm. A plate lying against a flange or the web has a face
    running up the member, so the station is its lower *edge* and it occupies its
    own length from there.

    ``behind`` is a plate this one tucks in behind, which fixes the side of the
    web it sits on.
    """
    if station_mm is None:
        return False
    loc = (part.instance_placements or [(0.0, 0.0, 0.0)])[0]
    x, y, z = float(station_mm), float(loc[1]), float(loc[2])
    axis, ref = (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)
    note = (f"x from the section station {station_mm:g} mm, taken to the "
            "underside of the plate")

    # A cap, end or base plate is none of these cases: it covers the section and
    # is centred on it, thickness along the member. Running it through the
    # web-seating and flange-lying rules put C13's baseplate off to one side and
    # stood its end plate 220 mm along the column.
    from .weld_rules import fits_section_extremity
    if member is not None and fits_section_extremity(part, member):
        part.instance_placements = [(round(float(station_mm), 2), 0.0, 0.0)]
        part.instance_labels = part.instance_labels or [f"{part.part_mark}-01"]
        # Which of the plate's two face dimensions runs up the depth. The
        # schedule prints them in whichever order suits the plate, so B19's F4
        # is 155 wide x 405 and its F6 290 wide x 150 - the same fit, written
        # the other way round. Taking width to mean across the member either way
        # stood F6 on its side, 290 across a 150 flange.
        prof = member.profile
        pw = float(part.width_mm or 0.0)
        pl = float(part.manufacturing_length_mm or 0.0)
        sw, sd = float(prof.width_mm or 0.0), float(prof.depth_mm or 0.0)
        upright = abs(pw - sw) + abs(pl - sd) <= abs(pl - sw) + abs(pw - sd)
        ref = (0.0, 1.0, 0.0) if upright else (0.0, 0.0, 1.0)
        part.instance_axes = [((1.0, 0.0, 0.0), ref)]
        part.instance_notes = [
            f"x from the station {station_mm:g} mm; it covers the section, so it is "
            "centred on it with its thickness along the member"
            + ("" if upright else "; its length runs across the depth, not the width")]
        part.placement_status = f"PLACED_FROM_{basis}"
        part.nc_block_reasons = [r for r in (part.nc_block_reasons or [])
                                 if not r.startswith("PART_PLACEMENT_")]
        return True

    lie = lie_from_section(part, member) if member is not None else None
    if lie is not None:
        axis, ref, lie_kind = lie
        third = (axis[1] * ref[2] - axis[2] * ref[1],
                 axis[2] * ref[0] - axis[0] * ref[2],
                 axis[0] * ref[1] - axis[1] * ref[0])
        if lie_kind == "THICKNESS":
            note += "; its thickness runs up the member from there"
        else:
            # A face runs up the member, and the solid is centred on its
            # placement across that dimension - so the station is the lower edge
            # and the placement sits half a length above it.
            along = (float(part.width_mm or 0.0) if abs(float(ref[0])) > 0.9
                     else float(part.manufacturing_length_mm or 0.0))
            x = float(station_mm) + along / 2.0
            note += (f"; it lies against the member with {along:g} mm running up "
                     "from that edge")
        prof = member.profile
        tw = float(prof.web_thickness_mm or 0.0)
        tf = float(prof.flange_thickness_mm or 0.0)
        hz = float(prof.depth_mm) / 2.0
        t = float(part.thickness_mm or 0.0)
        reach = float(prof.width_mm) / 2.0 - tw / 2.0
        if lie_kind == "FACE" and abs(float(axis[2])) > 0.9:
            # Against a flange: its inner face, the flange itself filling the
            # thickness beyond. Left where it was read it floated at mid-depth,
            # which is where the web is.
            side = 1.0 if z >= 0 else -1.0
            # Start a thickness back from the flange's inner face and sweep onto
            # it, so the plate lands against the flange rather than a thickness
            # clear of it.
            z = side * (hz - tf) - side * t
            axis = (0.0, 0.0, side)
            note += (f"; seated on the {'top' if side > 0 else 'bottom'} flange")
        elif lie_kind == "FACE" and abs(float(axis[1])) > 0.9:
            # Against the web, on the side it was read on.
            side = -1.0 if y < 0 else 1.0
            y = side * tw / 2.0
            axis = (0.0, side, 0.0)
            note += "; seated on the web face"
        if lie_kind == "THICKNESS":
            side = 1.0
            if behind is not None:
                host = (behind.instance_placements or [(0.0, 0.0, 0.0)])[0]
                side = -1.0 if float(host[1]) < 0 else 1.0
            y = side * (tw / 2.0 + reach / 2.0)
            note += (f"; it fits inside the flange, {reach:.1f} from the web face "
                     "to the tip" + (f", behind {behind.part_mark}"
                                     if behind is not None else ""))

    if datum.upper() == "HOLE_CENTRE":
        # The dimension goes to the critical element, and on a bolted fitting
        # that is normally the first hole centre - not an edge of the plate. So
        # the plate is shifted until its own first hole lands on the station.
        holes = sorted((h for h in ((part.features.holes if part.features else None)
                                    or []) if h.x_mm is not None),
                       key=lambda h: float(h.x_mm))
        if not holes:
            return False
        along = (float(part.width_mm or 0.0) if abs(float(ref[0])) > 0.9
                 else float(part.manufacturing_length_mm or 0.0))
        first = float(holes[0].x_mm)
        x = float(station_mm) - first + along / 2.0
        note = (f"x so the first hole centre lands on the stated {station_mm:g} mm"
                f"; the hole sits {first:g} mm from the plate's own edge")

    # Across the member a fitting starts at the face it bears on, not wherever
    # the reading left it: P16's near edge was 6.85 mm shy of the web, which is
    # a gap no weld can cross and no edge the weld rules can find.
    prof2 = getattr(member, "profile", None) if member is not None else None
    if prof2 and prof2.web_thickness_mm and abs(float(axis[0])) > 0.9:
        tw2 = float(prof2.web_thickness_mm)
        across = (float(part.width_mm or 0.0) if abs(float(ref[1])) > 0.9
                  else float(part.manufacturing_length_mm or 0.0))
        if across:
            side2 = -1.0 if y < 0 else 1.0
            y = side2 * (tw2 / 2.0 + across / 2.0)
            note += "; its near edge on the web face"

    part.instance_placements = [(round(x, 2), round(y, 2), round(z, 2))]
    part.instance_labels = part.instance_labels or [f"{part.part_mark}-01"]
    # A frame needs two directions that are actually different. The branches
    # above set the thickness direction from how the plate lies but leave the
    # reference as it was read, and where the two came out the same B19's F6 got
    # axis == ref: a degenerate placement whose solid will not build at all
    # ("Unexpected topology"), so the plate silently left the file.
    cross = (axis[1] * ref[2] - axis[2] * ref[1],
             axis[2] * ref[0] - axis[0] * ref[2],
             axis[0] * ref[1] - axis[1] * ref[0])
    if sum(c * c for c in cross) < 1e-9:
        ref = (0.0, 1.0, 0.0) if abs(float(axis[1])) < 0.9 else (0.0, 0.0, 1.0)
    part.instance_axes = [(axis, ref)]
    part.instance_notes = [note]
    part.placement_status = f"PLACED_FROM_{basis}"
    part.nc_block_reasons = [r for r in (part.nc_block_reasons or [])
                             if not r.startswith("PART_PLACEMENT_")]
    return True


def place_centred_on(part, host) -> bool:
    """Centre a plate along the member on another plate it sits with.

    Not every fitting carries a dimension of its own. A detailer who has already
    placed one plate will set the next one evenly on it and leave it at that -
    C11's F49 is centred on F50, and no ordinate on the sheet says where F49 is.
    So the position is *derived* from the host's, which is sound as long as the
    host's own position is known, and is recorded as derived rather than read.

    Only along the member. Where the plate sits across the section is a separate
    question and nothing here answers it.
    """
    host_locs = host.instance_placements or []
    if not host_locs:
        return False
    def along_member(p, i=0) -> float:
        """The extent that actually runs along the member for this instance.

        The solid is swept thickness-along-axis, width-along-ref and length along
        the third - so which of a plate's two face dimensions lies along the
        member depends on its frame, not on the schedule's wording. F49's 220 is
        its along-member extent; centring it on its 87 put it 43 mm out.
        """
        axes = p.instance_axes or []
        axis, ref = axes[i] if i < len(axes) else ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
        third = (axis[1] * ref[2] - axis[2] * ref[1],
                 axis[2] * ref[0] - axis[0] * ref[2],
                 axis[0] * ref[1] - axis[1] * ref[0])
        if abs(float(ref[0])) > 0.9:
            return float(p.width_mm or 0.0)
        if abs(float(third[0])) > 0.9:
            return float(p.manufacturing_length_mm or 0.0)
        return float(p.thickness_mm or 0.0)

    def span_along(p, i=0):
        """(lo, hi) of this instance along the member.

        The solid sweeps from the placement along its thickness but is *centred*
        on it across width and length. So a plate whose thickness runs along the
        member starts at its placement, and one whose face runs along it
        straddles it - and centring the two as though both started there put
        F49's centre 110 mm short of F50's.
        """
        axes = p.instance_axes or []
        axis, ref = axes[i] if i < len(axes) else ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
        third = (axis[1] * ref[2] - axis[2] * ref[1],
                 axis[2] * ref[0] - axis[0] * ref[2],
                 axis[0] * ref[1] - axis[1] * ref[0])
        x = float((p.instance_placements or [(0.0, 0.0, 0.0)])[i][0])
        if abs(float(ref[0])) > 0.9:
            w = float(p.width_mm or 0.0)
            return (x - w / 2.0, x + w / 2.0)
        if abs(float(third[0])) > 0.9:
            L = float(p.manufacturing_length_mm or 0.0)
            return (x - L / 2.0, x + L / 2.0)
        t = float(p.thickness_mm or 0.0) * (1.0 if float(axis[0]) >= 0 else -1.0)
        return tuple(sorted((x, x + t)))

    h_lo, h_hi = span_along(host)
    p_lo, p_hi = span_along(part)
    if h_hi <= h_lo:
        return False
    shift = (h_lo + h_hi) / 2.0 - (p_lo + p_hi) / 2.0
    loc = (part.instance_placements or [(0.0, 0.0, 0.0)])[0]
    part.instance_placements = [(round(float(loc[0]) + shift, 2),
                                 float(loc[1]), float(loc[2]))]
    part.instance_labels = part.instance_labels or [f"{part.part_mark}-01"]
    part.instance_notes = [
        f"centred along the member on {host.part_mark} "
        f"({h_lo:g} to {h_hi:g} mm)"
    ]
    part.placement_status = f"DERIVED_CENTRED_ON_{host.part_mark}"
    part.nc_block_reasons = [r for r in (part.nc_block_reasons or [])
                             if not r.startswith("PART_PLACEMENT_")]
    return True


def seat_outside_the_section(part, member, tol_mm: float = 0.5) -> bool:
    """Push a plate that overlaps the section out onto the face it bears on.

    A plate fixed to the outside of a member sits *on* the flange tip, not
    through it - two pieces of steel cannot share the same space. C11's F49 was
    read at 125 mm off the axis with its thickness running inward, so it spanned
    120 to 115 across a flange whose tip is at 120: half of it inside the
    section. Seating it moves it out by the overlap and no further, so a plate
    that was already clear is left alone.

    Only for a plate whose thickness runs across the member, which is the only
    way a fitting can foul the flange tip like this.
    """
    prof = getattr(member, "profile", None)
    if not prof or not prof.width_mm:
        return False
    tip = float(prof.width_mm) / 2.0
    t = float(part.thickness_mm or 0.0)
    axes = part.instance_axes or []
    locs = list(part.instance_placements or [])
    if not (t and locs):
        return False

    moved = False
    for i, loc in enumerate(locs):
        axis = axes[i][0] if i < len(axes) else (1.0, 0.0, 0.0)
        if abs(float(axis[1])) <= 0.9:
            continue                              # thickness is not across the member
        y0 = float(loc[1])
        y1 = y0 + float(axis[1]) * t              # the sweep runs this way
        lo, hi = sorted((y0, y1))
        side = 1.0 if (lo + hi) / 2.0 >= 0 else -1.0
        # Only a plate that *straddles* the tip: part of it outside the section
        # and part of it in. One lying wholly inside is a fitting on the web or a
        # flange and belongs there - pushing it out sent C11's P16 from the web
        # face to 10 mm beyond the flange tip.
        if not (lo < side * tip < hi):
            continue
        overlap = (tip - lo) if side > 0 else (hi + tip)
        if overlap <= tol_mm:
            continue                              # already clear of the section
        locs[i] = (float(loc[0]), round(y0 + side * overlap, 2), float(loc[2]))
        moved = True
    if not moved:
        return False
    part.instance_placements = locs
    part.instance_notes = (part.instance_notes or [""] * len(locs))
    for i, note in enumerate(part.instance_notes):
        part.instance_notes[i] = (
            f"{note}; seated on the flange tip - it cannot sit inside the flange"
        ).strip("; ")
    return True


FLUSH_FACES = ("TOP_FLANGE", "BOTTOM_FLANGE", "WEB")


def make_flush(part, member, face: str, tol_mm: float = 0.1) -> bool:
    """Level a plate's own face with a named face of the section.

    A detailer says "flush with the top flange" and means the two faces are level,
    which fixes the plate in that direction exactly - no measurement, no
    tolerance. Inside the section the face to meet is the flange's *inner* face,
    because the flange itself occupies the 12 mm above it and two pieces of steel
    cannot share that space.

    The plate is moved along the one axis the named face controls; everything
    else about its position is left alone.
    """
    prof = getattr(member, "profile", None)
    if not prof or not prof.depth_mm or not prof.width_mm:
        return False
    face = face.upper()
    if face not in FLUSH_FACES:
        return False
    hz = float(prof.depth_mm) / 2.0
    tf = float(prof.flange_thickness_mm or 0.0)
    tw = float(prof.web_thickness_mm or 0.0)

    locs = list(part.instance_placements or [])
    axes = part.instance_axes or []
    if not locs:
        return False
    moved = False
    for i, loc in enumerate(locs):
        axis, ref = (axes[i] if i < len(axes)
                     else ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)))
        third = (axis[1] * ref[2] - axis[2] * ref[1],
                 axis[2] * ref[0] - axis[0] * ref[2],
                 axis[0] * ref[1] - axis[1] * ref[0])
        k = 2 if face in ("TOP_FLANGE", "BOTTOM_FLANGE") else 1
        # How far the plate reaches either side of its placement on that axis.
        half = 0.0
        if abs(float(ref[k])) > 0.9:
            half = float(part.width_mm or 0.0) / 2.0
        elif abs(float(third[k])) > 0.9:
            half = float(part.manufacturing_length_mm or 0.0) / 2.0
        elif abs(float(axis[k])) > 0.9:
            half = float(part.thickness_mm or 0.0) / 2.0
        if half <= 0.0:
            continue
        here = float(loc[k])
        if face == "TOP_FLANGE":
            want = (hz - tf) - half            # top face on the flange underside
        elif face == "BOTTOM_FLANGE":
            want = -(hz - tf) + half
        else:
            want = (tw / 2.0 + half) * (1.0 if here >= 0 else -1.0)
        if abs(want - here) <= tol_mm:
            continue
        new = list(loc)
        new[k] = round(want, 2)
        locs[i] = tuple(new)
        moved = True
    if not moved:
        return False
    part.instance_placements = locs
    part.instance_notes = (part.instance_notes or [""] * len(locs))
    for i, note in enumerate(part.instance_notes):
        part.instance_notes[i] = (
            f"{note}; flush with the {face.lower().replace('_', ' ')}").strip("; ")
    return True


def station_lands_on(part, station_mm: float, tol_mm: float = 1.0) -> str:
    """What feature of the plate a station actually coincides with.

    A dimension goes to something real - an edge of the plate or a hole centre -
    and which of the two is not a detail: get it wrong and the plate is out by
    its own length, or by the edge distance. So the station is checked against
    both and the answer is reported rather than assumed.
    """
    locs = part.instance_placements or []
    if not locs or station_mm is None:
        return "NO_PLACEMENT"
    x0 = float(locs[0][0])
    axes = part.instance_axes or []
    axis, ref = (axes[0] if axes else ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)))
    third = (axis[1] * ref[2] - axis[2] * ref[1],
             axis[2] * ref[0] - axis[0] * ref[2],
             axis[0] * ref[1] - axis[1] * ref[0])

    if abs(float(axis[0])) > 0.9:                 # thickness runs along the member
        t = float(part.thickness_mm or 0.0)
        faces = {"NEAR_FACE": x0, "FAR_FACE": x0 + t}
        holes_along = []                          # holes pierce the faces, not the run
    else:
        along = (float(part.width_mm or 0.0) if abs(float(ref[0])) > 0.9
                 else float(part.manufacturing_length_mm or 0.0))
        faces = {"NEAR_EDGE": x0 - along / 2.0, "FAR_EDGE": x0 + along / 2.0}
        holes_along = [x0 - along / 2.0 + float(h.x_mm)
                       for h in ((part.features.holes if part.features else None) or [])
                       if h.x_mm is not None]

    for name, value in faces.items():
        if abs(value - float(station_mm)) <= tol_mm:
            return name
    for hx in holes_along:
        if abs(hx - float(station_mm)) <= tol_mm:
            return f"HOLE_CENTRE_AT_{hx:.0f}"
    return "NOTHING_ON_THE_PLATE"


def dimensions_in(idx, view) -> list[float]:
    """Printed numerals inside a view, as millimetres."""
    if not view.bbox:
        return []
    x0, y0, x1, y1 = view.bbox
    out = []
    for t in idx.texts:
        txt = t.text.strip()
        if txt.isdigit() and x0 <= t.cx <= x1 and y0 <= t.cy <= y1:
            out.append(float(txt))
    return out


def accumulate_to_section(values, profile, tol_mm: float = 2.0) -> list[dict]:
    """Which printed dimensions in a section add up to the section itself.

    A section view's dimensions run across the member, so they accumulate to its
    depth or its width - and which of the two they add up to says how the view is
    cut, and with it how anything detailed in it lies. Where a pair sums to the
    depth the section is cut across the depth; where it sums to the width, across
    the width. That is a check on orientation taken from the sheet's own numbers
    rather than from the shape of a plate.
    """
    if not profile:
        return []
    targets = {}
    if profile.depth_mm:
        targets["DEPTH"] = float(profile.depth_mm)
    if profile.width_mm:
        targets["WIDTH"] = float(profile.width_mm)
    vals = sorted(set(values))
    out = []
    for name, target in targets.items():
        for i, a in enumerate(vals):
            if abs(a - target) <= tol_mm:
                out.append({"sums_to": name, "target": target, "parts": [a],
                            "note": "stated outright"})
            for b in vals[i + 1:]:
                if abs(a + b - target) <= tol_mm:
                    out.append({"sums_to": name, "target": target, "parts": [a, b],
                                "note": "a pair accumulating across the section"})
                for c in vals[vals.index(b) + 1:]:
                    if abs(a + b + c - target) <= tol_mm:
                        out.append({"sums_to": name, "target": target,
                                    "parts": [a, b, c],
                                    "note": "three running across the section"})
    return out


def rebuild_rectangular_contour(part, tol_mm: float = 0.5) -> bool:
    """Re-cut a plate's outline to its corrected dimensions.

    A plate's solid is built from its outer contour, not from its length and
    width, so correcting a dimension on the part record changes the paperwork and
    leaves the steel alone - C11's P16 kept its 216 mm width through three
    corrections for exactly that reason.

    Only a plain rectangle is rebuilt, and only when it still matches the
    dimensions it was made from. A contour with a snipe, a chamfer or a radius in
    it was read from the drawing and carries more than two numbers can express;
    that one is left alone and reported instead, because redrawing it as a
    rectangle would quietly throw the shape away.
    """
    feats = part.features
    contour = next((c for c in (feats.contours if feats else []) if c.is_outer), None)
    if contour is None or len(contour.points) != 4:
        return False
    xs = [p[0] for p in contour.points]
    ys = [p[1] for p in contour.points]
    if sorted(set(round(v, 3) for v in xs)) != sorted(set(round(min(xs), 3) for _ in (0,))) +             sorted(set(round(max(xs), 3) for _ in (0,))):
        return False                       # not axis-aligned: leave it be
    L = float(part.manufacturing_length_mm or 0.0)
    w = float(part.width_mm or 0.0)
    if not (L and w):
        return False
    if abs((max(xs) - min(xs)) - L) <= tol_mm and abs((max(ys) - min(ys)) - w) <= tol_mm:
        return False                       # already agrees
    contour.points = [(0.0, 0.0), (L, 0.0), (L, w), (0.0, w)]
    return True


def flip_to_outer_flange(part, member) -> bool:
    """Move a flange-mounted plate from the inside of the flange to the outside.

    Which side of a flange a plate bears on is not always drawn plainly, and the
    two are a flange thickness apart. What decides it is that steel does not
    penetrate steel: C11's F16 sits at the same station as a pair of stiffeners
    that fill the space between the flanges, so it cannot be the inside - it
    bears on the outer face with the stiffeners beneath it.
    """
    prof = getattr(member, "profile", None)
    if not prof or not prof.depth_mm:
        return False
    hz = float(prof.depth_mm) / 2.0
    tf = float(prof.flange_thickness_mm or 0.0)
    t = float(part.thickness_mm or 0.0)
    axes = part.instance_axes or []
    locs = list(part.instance_placements or [])
    if not locs or not t:
        return False
    moved = False
    for i, loc in enumerate(locs):
        axis = axes[i][0] if i < len(axes) else (1.0, 0.0, 0.0)
        if abs(float(axis[2])) <= 0.9:
            continue                       # not a flange-mounted plate
        z0 = float(loc[2])
        inner = hz - tf
        side = 1.0 if z0 >= 0 else -1.0
        if abs(abs(z0) - (inner - t)) > 1.0:
            continue                       # not seated on the inner face
        locs[i] = (float(loc[0]), float(loc[1]), round(side * hz, 2))
        moved = True
    if not moved:
        return False
    part.instance_placements = locs
    part.instance_notes = (part.instance_notes or [""] * len(locs))
    for i, note in enumerate(part.instance_notes):
        part.instance_notes[i] = (
            f"{note}; bearing on the outer face of the flange").strip("; ")
    return True


def holes_from_section(idx, view, scale, member, part, band=None):
    """Holes drawn in a section, returned in the plate's own coordinates.

    A section taken down the member's length is drawn at true scale in both
    directions, so a circle in it gives a hole's position across the member
    directly - no ordinate chain, no compression. What the view fixes is the
    pair (y, z) in member coordinates: z from the member's own depth band, y
    from the section's width, both of which are drawn in the view beside the
    hole.

    The result is expressed in the plate's frame, because that is where a hole
    belongs, and the plate's frame is what says which way round its length and
    width run.
    """
    prof = getattr(member, "profile", None)
    if not (prof and prof.depth_mm and prof.width_mm and scale and view.bbox):
        return []
    band = band or member_band(idx.lines, view.bbox, scale, float(prof.depth_mm))
    if not band:
        return []
    top, bot = band
    z_centre = (top + bot) / 2.0

    # The section's own width, drawn true, gives the across-member datum: its
    # centre is the web, which is where member y is zero.
    want = float(prof.width_mm) * scale
    cols: dict[float, float] = {}
    for line in idx.lines:
        if abs(line.x0 - line.x1) > 0.4:
            continue
        x = round((line.x0 + line.x1) / 2.0, 1)
        if not (view.bbox[0] <= x <= view.bbox[2]):
            continue
        cols[x] = cols.get(x, 0.0) + abs(line.y1 - line.y0)
    xs = sorted(cols)
    edges = None
    for i, a in enumerate(xs):
        for b in xs[i + 1:]:
            if abs((b - a) - want) <= 2.0:
                if edges is None or min(cols[a], cols[b]) > edges[0]:
                    edges = (min(cols[a], cols[b]), a, b)
    if edges is None:
        return []
    y_centre = (edges[1] + edges[2]) / 2.0

    locs = part.instance_placements or []
    axes = part.instance_axes or []
    if not locs:
        return []
    loc = locs[0]
    axis, ref = (axes[0] if axes else ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)))
    third = (axis[1] * ref[2] - axis[2] * ref[1],
             axis[2] * ref[0] - axis[0] * ref[2],
             axis[0] * ref[1] - axis[1] * ref[0])
    L = float(part.manufacturing_length_mm or 0.0)
    w = float(part.width_mm or 0.0)

    out = []
    for c in idx.circles:
        if not (view.bbox[0] <= c.cx <= view.bbox[2]
                and view.bbox[1] <= c.cy <= view.bbox[3]):
            continue
        # Across the member, the sense of a section's page x against model y is
        # the one thing a single view cannot settle on its own - it depends which
        # way the cut is looked at. It is settled here against C-C, which draws
        # the plates off the web on the negative side and agrees with B-B: in a
        # section, page x increasing is model y increasing.
        y_mm = (c.cx - y_centre) / scale
        z_mm = (z_centre - c.cy) / scale
        d = (0.0, y_mm - float(loc[1]), z_mm - float(loc[2]))
        along = sum(d[k] * third[k] for k in range(3)) + L / 2.0
        across = sum(d[k] * ref[k] for k in range(3)) + w / 2.0
        out.append({"x_mm": round(along, 2), "y_mm": round(across, 2),
                    "diameter_mm": round(2.0 * c.r / scale, 1),
                    "member_y": round(y_mm, 1), "member_z": round(z_mm, 1)})
    return out


def bevel_from_section(idx, view, scale, member, part, min_mm: float = 40.0):
    """Cut the bevel a section draws across a plate into that plate's outline.

    A plate is rarely a rectangle. B-B draws P16 with a 45 degree bevel across
    one corner, 141.4 mm of it, and a contour rebuilt as a plain rectangle
    quietly loses it - the plate then carries steel the fabricator never cuts.

    The bevel is told from the hatching that shares its angle by length: the
    hatch strokes in that view are 10 to 17 mm and the bevel is 141. The line is
    extended to the plate's own edges, and everything on the far side of it is
    removed.
    """
    import math

    prof = getattr(member, "profile", None)
    if not (prof and prof.depth_mm and scale and view.bbox):
        return None
    band = member_band(idx.lines, view.bbox, scale, float(prof.depth_mm))
    if not band:
        return None
    z_centre = (band[0] + band[1]) / 2.0

    want = float(prof.width_mm) * scale
    cols: dict[float, float] = {}
    for line in idx.lines:
        if abs(line.x0 - line.x1) > 0.4:
            continue
        x = round((line.x0 + line.x1) / 2.0, 1)
        if view.bbox[0] <= x <= view.bbox[2]:
            cols[x] = cols.get(x, 0.0) + abs(line.y1 - line.y0)
    xs = sorted(cols)
    edges = None
    for i, a in enumerate(xs):
        for b in xs[i + 1:]:
            if abs((b - a) - want) <= 2.0 and (edges is None
                                               or min(cols[a], cols[b]) > edges[0]):
                edges = (min(cols[a], cols[b]), a, b)
    if edges is None:
        return None
    y_centre = (edges[1] + edges[2]) / 2.0

    best = None
    for line in idx.lines:
        if not (view.bbox[0] <= min(line.x0, line.x1)
                and max(line.x0, line.x1) <= view.bbox[2]
                and view.bbox[1] <= min(line.y0, line.y1)
                and max(line.y0, line.y1) <= view.bbox[3]):
            continue
        dx, dy = line.x1 - line.x0, line.y1 - line.y0
        if abs(dx) < 0.6 or abs(dy) < 0.6:
            continue
        length = math.hypot(dx, dy) / scale
        if length < min_mm:
            continue
        if best is None or length > best[0]:
            best = (length, line)
    if best is None:
        return None

    line = best[1]
    locs = part.instance_placements or []
    axes = part.instance_axes or []
    if not locs:
        return None
    loc = locs[0]
    axis, ref = (axes[0] if axes else ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)))
    third = (axis[1] * ref[2] - axis[2] * ref[1],
             axis[2] * ref[0] - axis[0] * ref[2],
             axis[0] * ref[1] - axis[1] * ref[0])
    L = float(part.manufacturing_length_mm or 0.0)
    w = float(part.width_mm or 0.0)

    def to_local(px, py):
        # The same across-member sense the holes use; reading the bevel the other
        # way round silently drops it, because its ends then fall off the plate -
        # which is exactly how P16's cut disappeared.
        d = (0.0, (px - y_centre) / scale - float(loc[1]),
             (z_centre - py) / scale - float(loc[2]))
        return (sum(d[k] * third[k] for k in range(3)) + L / 2.0,
                sum(d[k] * ref[k] for k in range(3)) + w / 2.0)

    a = to_local(line.x0, line.y0)
    b = to_local(line.x1, line.y1)
    if abs(b[0] - a[0]) < 1e-6:
        return None
    m = (b[1] - a[1]) / (b[0] - a[0])
    at_0 = a[1] + m * (0.0 - a[0])
    at_L = a[1] + m * (L - a[0])
    if not (0.0 <= at_0 <= w and 0.0 <= at_L <= w):
        return None
    # Keep the side of the line the plate's holes are on; that is the steel.
    holes = (part.features.holes if part.features else None) or []
    keep_above = True
    if holes:
        h = holes[0]
        keep_above = float(h.y_mm) > a[1] + m * (float(h.x_mm) - a[0])
    corner = w if keep_above else 0.0
    return [(0.0, at_0), (L, at_L), (L, corner), (0.0, corner)]


def section_datums(idx, view, scale, member, near=None):
    """(z of the member centre, y of the member centre) in page coordinates.

    A section is read against the member it cuts, not against the page: the
    member's own depth pair gives the level datum and its width pair gives the
    across datum. Both are drawn in the view at true scale, which is what makes a
    section worth reading in the first place.
    """
    prof = getattr(member, "profile", None)
    if not (prof and prof.depth_mm and prof.width_mm and scale):
        return None
    x0, y0, x1, y1 = (view.bbox if near is None else near)
    rows, cols = {}, {}
    for line in idx.lines:
        a, b = (line.x0 + line.x1) / 2.0, (line.y0 + line.y1) / 2.0
        if not (x0 <= a <= x1 and y0 <= b <= y1):
            continue
        if abs(line.y0 - line.y1) <= 0.4:
            rows[round(b, 1)] = rows.get(round(b, 1), 0.0) + abs(line.x1 - line.x0)
        if abs(line.x0 - line.x1) <= 0.4:
            cols[round(a, 1)] = cols.get(round(a, 1), 0.0) + abs(line.y1 - line.y0)

    def pair(bucket, target):
        keys, best = sorted(bucket), None
        for i, a in enumerate(keys):
            for b in keys[i + 1:]:
                if abs((b - a) - target * scale) > 2.0:
                    continue
                weight = min(bucket[a], bucket[b])
                if best is None or weight > best[0]:
                    best = (weight, a, b)
        return None if best is None else (best[1] + best[2]) / 2.0

    zc = pair(rows, float(prof.depth_mm))
    if zc is None:
        return None
    # The width pair has to belong to the *same* outline as the depth pair. A
    # section carries other things a section's width apart - B-B on C11 has a
    # second candidate 95 mm away - and picking the wrong one shifts everything
    # read from the view by that much, which is how a bevel ends up off its
    # plate. So the depth runs' own x-extent is what the width pair must sit in.
    span = [(min(line.x0, line.x1), max(line.x0, line.x1))
            for line in idx.lines
            if abs(line.y0 - line.y1) <= 0.4
            and abs((line.y0 + line.y1) / 2.0 - zc) <= float(prof.depth_mm) * scale / 2.0 + 2.0
            and x0 <= (line.x0 + line.x1) / 2.0 <= x1]
    if span:
        lo = min(a for a, _b in span) - 4.0
        hi = max(b for _a, b in span) + 4.0
        cols = {k: v for k, v in cols.items() if lo <= k <= hi}
    yc = pair(cols, float(prof.width_mm))
    return None if yc is None else (zc, yc)


def plates_in_section(idx, view, scale, member, near=None, min_mm=40.0):
    """Every plate a section cuts, as (thickness, z_lo, z_hi, y_lo, y_hi) in mm.

    A plate cut by the section shows as a pair of parallel runs its own thickness
    apart. Reading them together - the pair, its level, and how far it reaches
    across - is what turns a section into a plane of the model, instead of a
    dimension at a time.
    """
    d = section_datums(idx, view, scale, member, near)
    if d is None:
        return []
    zc, yc = d
    x0, y0, x1, y1 = (view.bbox if near is None else near)
    rows: dict[float, list[tuple[float, float]]] = {}
    for line in idx.lines:
        if abs(line.y0 - line.y1) > 0.4:
            continue
        a, b = min(line.x0, line.x1), max(line.x0, line.x1)
        yy = round((line.y0 + line.y1) / 2.0, 2)
        if not (x0 <= a and b <= x1 and y0 <= yy <= y1):
            continue
        if (b - a) / scale < min_mm:
            continue
        rows.setdefault(yy, []).append((a, b))

    out, ys = [], sorted(rows)
    for i, ya in enumerate(ys):
        for yb in ys[i + 1:]:
            t = (yb - ya) / scale
            if not (5.0 <= t <= 40.0):
                continue
            for a1, b1 in rows[ya]:
                for a2, b2 in rows[yb]:
                    if abs(a1 - a2) > 2.0 or abs(b1 - b2) > 2.0:
                        continue          # the same run, top and bottom of a plate
                    out.append({
                        "thickness_mm": round(t, 1),
                        "z_lo": round((zc - yb) / scale, 1),
                        "z_hi": round((zc - ya) / scale, 1),
                        "y_lo": round((a1 - yc) / scale, 1),
                        "y_hi": round((b1 - yc) / scale, 1),
                    })
    return out


def bevel_in_member_space(idx, view, scale, member, near=None, min_mm=40.0):
    """The long 45-degree cut a section draws, as two points in member (y, z).

    Returned in the member's own frame rather than a plate's, because the plate's
    frame moves: its width, station, side and the section's sense were each
    corrected after the cut was first read, and a bevel measured in a frame that
    has since changed simply falls off the plate and is dropped. The member's
    frame does not move.
    """
    import math

    d = section_datums(idx, view, scale, member, near)
    if d is None:
        return None
    zc, yc = d
    x0, y0, x1, y1 = (view.bbox if near is None else near)
    best = None
    for line in idx.lines:
        if not (x0 <= min(line.x0, line.x1) and max(line.x0, line.x1) <= x1
                and y0 <= min(line.y0, line.y1) and max(line.y0, line.y1) <= y1):
            continue
        dx, dy = line.x1 - line.x0, line.y1 - line.y0
        if abs(dx) < 0.6 or abs(dy) < 0.6:
            continue
        length = math.hypot(dx, dy) / scale
        if length < min_mm:
            continue
        if best is None or length > best[0]:
            best = (length, line)
    if best is None:
        return None
    line = best[1]
    return (((line.x0 - yc) / scale, (zc - line.y0) / scale),
            ((line.x1 - yc) / scale, (zc - line.y1) / scale), best[0])


def cut_bevel(part, member, a_yz, b_yz):
    """Cut a bevel given in member (y, z) into a plate's outline.

    Done after the plate is finally placed: the plate's frame is read as it
    stands, the line is brought into it, and the side carrying the plate's holes
    is kept as the steel.
    """
    locs = part.instance_placements or []
    axes = part.instance_axes or []
    if not locs:
        return None
    loc = locs[0]
    axis, ref = (axes[0] if axes else ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)))
    third = (axis[1] * ref[2] - axis[2] * ref[1],
             axis[2] * ref[0] - axis[0] * ref[2],
             axis[0] * ref[1] - axis[1] * ref[0])
    L = float(part.manufacturing_length_mm or 0.0)
    w = float(part.width_mm or 0.0)

    def to_local(y, z):
        d = (0.0, y - float(loc[1]), z - float(loc[2]))
        return (sum(d[k] * third[k] for k in range(3)) + L / 2.0,
                sum(d[k] * ref[k] for k in range(3)) + w / 2.0)

    a, b = to_local(*a_yz), to_local(*b_yz)
    if abs(b[0] - a[0]) < 1e-6:
        return None
    m = (b[1] - a[1]) / (b[0] - a[0])
    at_0 = a[1] + m * (0.0 - a[0])
    at_L = a[1] + m * (L - a[0])
    if not (-w <= at_0 <= 2 * w and -w <= at_L <= 2 * w):
        return None
    at_0, at_L = max(0.0, min(w, at_0)), max(0.0, min(w, at_L))
    holes = (part.features.holes if part.features else None) or []
    keep_above = True
    if holes:
        h = holes[0]
        keep_above = float(h.y_mm) > a[1] + m * (float(h.x_mm) - a[0])
    corner = w if keep_above else 0.0
    return [(0.0, round(at_0, 2)), (L, round(at_L, 2)),
            (L, corner), (0.0, corner)]


# Two readings of one bore never land on the same number: the detail and the
# elevation are drawn at different scales and dimensioned off different faces.
DUPLICATE_HOLE_MM = 8.0


def drop_repeat_readings(existing, incoming, tol_mm: float = DUPLICATE_HOLE_MM):
    """Holes from ``incoming`` that are not already in ``existing``.

    A part detailed once but fitted three times is drawn on the elevation three
    times, and its own detail draws the same bores again. Those are re-readings
    of one hole, not four holes a few millimetres apart - bored four times the
    plate comes out looking like fresh air. Returns ``(kept, dropped_count)``.
    """
    kept = []
    for h in incoming:
        twin = next(
            (g for g in list(existing) + kept
             if g.face == h.face
             and abs(float(g.x_mm) - float(h.x_mm)) <= tol_mm
             and abs(float(g.y_mm) - float(h.y_mm)) <= tol_mm),
            None,
        )
        if twin is None:
            kept.append(h)
    return kept, len(incoming) - len(kept)


# A section arrow is drawn far larger than a dimension arrowhead - on C11 the
# barbs run 28.7 pt against a dimension's 15.9 - which is what tells the two
# apart where both sit on the same cutting line.
SECTION_ARROW_MIN_PT = 20.0


def section_arrow_direction(idx, mark_x: float, tol_pt: float = 6.0):
    """Which way the section arrow at this cutting line points, on the page.

    **The arrow is what says which way the section is viewed.** Nothing in the
    section itself fixes it: a cut through a column can be looked at from either
    end, and read the wrong way round every depth in it is mirrored. C11's P16
    came out with its chamfer on the opposite corner for exactly this reason.

    Returns -1.0 or +1.0 for the page-x direction the arrow points, or None
    where no arrow is found. The barbs of an arrowhead splay *back* from its
    apex, so the apex is the extreme point in the direction of travel.
    """
    barbs = []
    for line in idx.lines:
        dx = line.x1 - line.x0
        dy = line.y1 - line.y0
        if abs(dx) < 1e-6 or abs(dy) < 1e-6:
            continue                              # a barb is always oblique
        if (dx * dx + dy * dy) ** 0.5 < SECTION_ARROW_MIN_PT:
            continue                              # a dimension arrowhead
        # Both barbs start at the apex, so they share an endpoint.
        barbs.append((line.x0, line.y0, line.x1, line.y1))

    apexes = {}
    for ax, ay, bx, by in barbs:
        apexes.setdefault((round(ax, 1), round(ay, 1)), []).append(bx)
    for (ax, _ay), tails in apexes.items():
        if len(tails) < 2:
            continue                              # one barb is not an arrowhead
        if abs(ax - mark_x) > tol_pt:
            continue                              # not this cutting line
        back = sum(tails) / len(tails)
        if abs(ax - back) < 1e-6:
            continue
        return 1.0 if ax > back else -1.0
    return None


def section_is_viewed_from(direction, station_increases_with_page_x: bool = True):
    """Which end of the member the section is looked at from.

    The arrow points toward the end the view is taken from, so an arrow running
    the way the stations increase is a view from the far end of the member - the
    top of a column. Stated by the fabricator and calibrated on C11, whose B-B
    arrow points toward increasing station and is a view from the top.
    """
    if direction is None:
        return None
    toward_high = (direction > 0) == station_increases_with_page_x
    return "TOP" if toward_high else "BOTTOM"


def plate_claims_the_hole(hole, spans, across_member: bool) -> bool:
    """Is this member hole really the plate's, drawn inside its outline?

    **A hole drawn inside a plate's outline belongs to the plate**, not to the
    member behind it - the member is only drilled where its own detail says so.
    Stated by the fabricator as "no detail, no hole", and it is the default:
    C13, B19 and B32 all shipped with a wrongly drilled member until it was.

    Two things have to hold. The hole must lie within the plate's footprint
    along the member, and it must be a hole a bolt through *this* plate could
    make: a plate bearing on the flange toes is bored across the member, so it
    may claim a web hole and never a flange one, whose bolt runs the other way.
    """
    x = getattr(hole, "x_mm", None)
    if x is None:
        return False
    # A hole the detailer stated as the member's stays the member's. The default
    # is for holes the *reader* found and had to attribute; it must not overrule
    # someone who has said where the hole belongs - B10's stated web run was
    # swallowed by the plate lying over it.
    if getattr(hole, "coordinate_status", "") == "STATED_BY_THE_DETAILER":
        return False
    faces = {"v"} if across_member else {"o", "u"}
    if hole.face not in faces:
        return False
    return any(a <= float(x) <= b for a, b in spans)


SECTION_LETTER_MIN_PT = 20.0    # the cutting marks are set large, like the titles


def _letter_station_x(idx, letter: str) -> float | None:
    """Page x of a cutting mark on the elevation.

    The pair of letters flanking the member - one above, one below - share an x;
    the view title "A - A" stands alone somewhere else on the sheet. Requiring
    two at the same x is what separates the mark from the title.
    """
    xs: dict[float, int] = {}
    for t in idx.texts:
        if t.text.strip() != letter or t.size < SECTION_LETTER_MIN_PT:
            continue
        key = next((k for k in xs if abs(k - t.cx) <= 6.0), round(t.cx, 1))
        xs[key] = xs.get(key, 0) + 1
    paired = [x for x, n in xs.items() if n >= 2]
    return min(paired) if len(paired) == 1 else (paired[0] if paired else None)


def end_plates_by_section(candidates, idx, layout) -> dict[str, str] | None:
    """Which end each of two differently-marked end plates belongs to.

    One mark with a quantity of two is settled by the length chain alone: there
    is a plate at each end and they are the same plate. A *different* mark at
    each end closes the very same chain - B34 is 10 + 3810 + 10 across F63 and
    F52 - but the chain cannot say which is which, and the two are not
    interchangeable once their bolt groups differ. The sections say it: the mark
    labelled inside the view titled "A - A" sits where the elevation's pair of A
    marks stand, so ordering the marks along the member orders the plates.

    Returns ``{part_mark: "START" | "FINISH"}``, or None when the sheet does not
    say - in which case nothing should be placed rather than a coin tossed.
    """
    if len(candidates) != 2:
        return None
    marks = {p.part_mark for p in candidates}

    station: dict[str, float] = {}
    for view in getattr(layout, "views", []) or []:
        label = (getattr(view, "label", None) or "").strip()
        if not is_section_label(label):
            continue
        here = set(parts_detailed_in(idx, view)) & marks
        if len(here) != 1:
            continue                       # says nothing, or says two things
        x = _letter_station_x(idx, label.split("-")[0].strip())
        if x is None:
            continue
        mark = here.pop()
        if mark in station:
            return None                    # two sections claim the same plate
        station[mark] = x

    if set(station) != marks:
        return None
    a, b = sorted(station, key=lambda m: station[m])
    if abs(station[a] - station[b]) < 1.0:
        return None                        # both cut at the same place: no answer
    return {a: "START", b: "FINISH"}
