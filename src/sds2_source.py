"""Read an SDS2 beam detail into the canonical fabrication model.

Everything here comes from the drawing. The AISC catalogue supplies the section
once its designation has been read, and nothing else is consulted.

Three things make an SDS2 sheet unlike the Tekla ones:

  * its text is vector outlines, recovered by :mod:`vector_text`;
  * its dimensions are feet-inches-fractions, parsed by :mod:`imperial`;
  * its elevation is drawn at true scale locally and compressed between the
    detail groups, so along-member positions come from the printed ordinates and
    never from a page measurement - the same rule as a Tekla shortened view.

The member is drawn horizontal even when it is erected on a slope; the slope
shows only as the work line through the two work-point elevations, and it is
what sets the rake of the end cuts.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from .imperial import ImperialError, parse_inches

MM_PER_INCH = 25.4
BOLT_MARK = "◉"
# Holes this close together on the page are one column of a bolt group.
COLUMN_TOL_PT = 3.0

# The designation runs straight into the length - W16x26x27-3 11/16 - so it has
# to stop at the "x" that begins the length rather than run on through it.
_PROFILE = re.compile(r"\b([WMSH]P?\d+[Xx][\d.]+?)(?=[Xx]\d|\b)")
_GRADE = re.compile(r"\b(A\d{3}[A-Z]?)\b")
_PP = re.compile(r"P/P\s*([\d\- /]+?)\s*\)")
_WP = re.compile(r"Wp\s*EL\s*([\d\- /]+)")


@dataclass
class Sds2Reading:
    """What the sheet says, before any of it is turned into geometry."""

    piece_mark: str | None = None
    profile: str | None = None
    grade: str | None = None
    cut_length_in: float | None = None
    pp_length_in: float | None = None
    weight_lb: float | None = None
    work_points_in: list[float] = field(default_factory=list)
    hole_marks: list[tuple[float, float]] = field(default_factory=list)
    ordinates_in: list[tuple[float, float]] = field(default_factory=list)  # (page_x, inches)
    notes: list[str] = field(default_factory=list)

    @property
    def slope_deg(self) -> float | None:
        """Fall between the work points, over the span between them."""
        if len(self.work_points_in) < 2 or not self.pp_length_in:
            return None
        fall = abs(self.work_points_in[0] - self.work_points_in[1])
        return math.degrees(math.atan(fall / self.pp_length_in))


def _value(text: str) -> float | None:
    try:
        return parse_inches(text)
    except ImperialError:
        return None


def read(runs) -> Sds2Reading:
    """Pull the piece's identity and dimensions out of the decoded strings."""
    out = Sds2Reading()
    joined = " ".join(r.text for r in runs)

    m = _PROFILE.search(joined.upper())
    if m:
        out.profile = m.group(1)
    g = _GRADE.search(joined)
    if g:
        out.grade = g.group(1)

    # "ONE BEAM 44B1" names the piece.
    for r in runs:
        mk = re.match(r"^ONE\s+BEAM\s+(\S+)$", r.text.strip())
        if mk:
            out.piece_mark = mk.group(1)

    # The header line carries both lengths: the cut length twice, and the P/P.
    for r in runs:
        t = r.text
        if "P/P" in t:
            pp = _PP.search(t)
            if pp:
                out.pp_length_in = _value(pp.group(1))
        if out.profile and out.profile in t.upper():
            # ...x27-3 11/16)  - the cut length, stated straight after the
            # section and closed by the bracket that opened the header.
            tail = t.upper().split(out.profile, 1)[1]
            cut = re.match(r"\s*[Xx]\s*([0-9][0-9\- /]*?)\s*\)", tail)
            if cut:
                out.cut_length_in = _value(cut.group(1))

    for r in runs:
        w = _WP.search(r.text)
        if w:
            v = _value(w.group(1))
            if v is not None:
                out.work_points_in.append(v)

    for r in runs:
        if r.text.strip() == BOLT_MARK:
            out.hole_marks.append(((r.x0 + r.x1) / 2.0, (r.y0 + r.y1) / 2.0))

    return out


def section_band(page, scale: float, depth_mm: float, tol_mm: float = 2.0):
    """Top and bottom of the member in the elevation, from its own outline."""
    rows: dict[float, float] = {}
    for path in page.get_drawings():
        if path.get("type") != "s":
            continue
        for item in path["items"]:
            if item[0] != "l":
                continue
            a, b = item[1], item[2]
            if abs(a.y - b.y) > 0.3 or abs(b.x - a.x) < 40:
                continue
            if not (250 < a.y < 520):
                continue
            rows[round(a.y, 2)] = rows.get(round(a.y, 2), 0.0) + abs(b.x - a.x)
    ys = sorted(rows)
    best = None
    for i, top in enumerate(ys):
        for bot in ys[i + 1:]:
            if abs((bot - top) / scale - depth_mm) > tol_mm:
                continue
            weight = min(rows[top], rows[bot])
            if best is None or weight > best[0]:
                best = (weight, top, bot)
    return (best[1], best[2]) if best else None


def calibrate(hole_marks, gauge_in: float, tol: float = 0.02) -> float | None:
    """Points per millimetre, from a bolt gauge drawn at true scale.

    The elevation is compressed lengthwise between the detail groups, so the
    scale cannot be taken from the overall length - it has to be measured inside
    a group, where the drawing is true. Two columns of one bolt group are a
    known gauge apart, and the same spacing recurring across several groups is
    what makes the reading trustworthy rather than a single lucky pair.
    """
    if not hole_marks or gauge_in <= 0:
        return None
    xs = sorted({round(x, 2) for x, _y in hole_marks})
    want = gauge_in * MM_PER_INCH
    votes: list[float] = []
    for i, a in enumerate(xs):
        for b in xs[i + 1:]:
            scale = (b - a) / want
            # Only a pair actually one gauge apart; anything else is a different
            # group and is compressed by an unknown amount.
            if 0.15 < scale < 0.40:
                votes.append(scale)
    if not votes:
        return None
    votes.sort()
    median = votes[len(votes) // 2]
    kept = [v for v in votes if abs(v - median) <= tol * median]
    return sum(kept) / len(kept) if kept else median


def hole_positions(marks, band, scale, ordinates, member_end_x, length_mm):
    """Holes in member-local mm, as (x, z, basis).

    Across the depth the elevation is true, so z is measured from the section's
    own centreline. Along the member it is not - the view is compressed between
    the detail groups - so x comes from a printed ordinate wherever a group has
    one, and only falls back to measurement from the proven member end for a
    group that does not. Which of the two was used travels with every hole.
    """
    top, bottom = band
    centre = (top + bottom) / 2.0
    # Columns, not raw x values. A bolt group at a sloping beam's end is set
    # plumb, so its three holes sit a fraction of a point apart on the page;
    # treated as three columns, one binds to the ordinate and the other two fall
    # back to a measured position on a compressed view - 1.3 m adrift.
    cols: list[float] = []
    for x in sorted(x for x, _y in marks):
        if cols and x - cols[-1] <= COLUMN_TOL_PT:
            continue
        cols.append(round(x, 2))

    def column_of(px: float) -> float:
        return min(cols, key=lambda c: abs(c - px))

    # The ordinate is drawn beside the column it dimensions, not on it, and by
    # the same offset every time - about 17 pt on drawing 10. Solve that offset
    # across all of them rather than assume zero, exactly as the Tekla chain
    # does; assuming zero binds nothing and every hole falls back to a measured
    # position on a view that is compressed.
    offsets = []
    for ox, _val in ordinates:
        if cols:
            near = column_of(ox)
            if abs(near - ox) <= 40.0:
                offsets.append(near - ox)
    offsets.sort()
    shift = offsets[len(offsets) // 2] if offsets else 0.0

    bound = {}
    for ox, val in ordinates:
        if not cols:
            break
        near = column_of(ox + shift)
        if abs(near - (ox + shift)) <= 2.5:
            bound[near] = val

    out = []
    for px, py in sorted(marks):
        z = (centre - py) / scale
        col = column_of(px) if cols else None
        if col is not None and col in bound:
            x = bound[col] * MM_PER_INCH
            basis = "ORDINATE"
        else:
            # Measure the column, not the individual hole. A plumb bolt line on
            # a sloping beam drifts across the page, so measuring each hole
            # separately spreads one station into three a few millimetres apart.
            ref = col if col is not None else px
            x = (ref - member_end_x) / scale
            basis = "MEASURED_FROM_MEMBER_END"
        out.append((round(x, 2), round(z, 2), basis))
    return out


def end_cut_normals(slope_deg: float):
    """Both ends, cut plumb, so raked off square by the erected slope.

    They are parallel to each other by construction - the same plane at both
    ends - which is what the detailer means by parallel cuts.
    """
    a = math.radians(slope_deg)
    return (math.cos(a), 0.0, -math.sin(a)), (-math.cos(a), 0.0, math.sin(a))


def find_copes(page, band, scale, length_mm, member_x0, member_x1,
               flange_mm, printed_in=(), radius_range=(3.0, 25.0)):
    """End reliefs, from the step drawn in the flange line.

    The step is a horizontal line set in from a flange face by the cope depth,
    running from the end of the member to where the flange resumes. What is
    drawn is the *flat* of the cope: it stops at the fillet that turns back up
    to the flange. So the flat is measured, the printed callout is matched
    against it, and the difference - if it is a plausible fillet - is the radius.
    On drawing 10 the flat measures 133.3 mm against a printed 5 3/4, and the
    12.7 mm between them is a half-inch fillet exactly. ``printed_in`` is given
    as (page_x, inches) so each cope takes the callout beside it.

    Two things are deliberately not copes: a line one flange thickness in, which
    is the flange face itself, and anything outside the member, which belongs to
    the supporting steel drawn for context.
    """
    top, bottom = band
    rows: dict[float, list[tuple[float, float]]] = {}
    for path in page.get_drawings():
        if path.get("type") != "s":
            continue
        for item in path["items"]:
            if item[0] != "l":
                continue
            a, b = item[1], item[2]
            if abs(a.y - b.y) > 0.3 or abs(b.x - a.x) < 4:
                continue
            if not (top - 2 < a.y < bottom + 2):
                continue
            x0, x1 = min(a.x, b.x), max(a.x, b.x)
            if x1 < member_x0 - 1.0 or x0 > member_x1 + 1.0:
                continue                      # supporting steel, not this piece
            rows.setdefault(round(a.y, 2), []).append((x0, x1))

    found: dict[tuple[str, str], dict] = {}
    for y, spans in rows.items():
        for flange, face in (("BOTTOM", bottom), ("TOP", top)):
            depth = abs(face - y) / scale
            if depth < 2.0 or depth > 120.0:
                continue
            if abs(depth - flange_mm) < 1.0:
                continue                      # the flange face, not a relief
            for x0, x1 in spans:
                for end, edge in (("START", member_x0), ("FINISH", member_x1)):
                    if min(abs(x0 - edge), abs(x1 - edge)) > 2.0:
                        continue
                    flat = abs(x1 - x0) / scale
                    if flat < 10.0 or flat > length_mm / 4.0:
                        continue
                    # Match the callout that sits beside *this* cope, not the
                    # one that happens to fit the arithmetic best. Both 5 1/2
                    # and 5 3/4 leave a plausible fillet against a 133 mm flat,
                    # and picking the closer number labelled the left-hand cope
                    # with the right-hand one's dimension.
                    radius = stated = None
                    best_d = None
                    for px, p_in in printed_in:
                        gap = p_in * MM_PER_INCH - flat
                        if not (radius_range[0] <= gap <= radius_range[1]):
                            continue
                        near = abs(px - (x0 + x1) / 2.0)
                        if best_d is None or near < best_d:
                            best_d, stated, radius = near, p_in, gap
                    key = (end, flange)
                    cand = {
                        "end": end, "flange": flange,
                        "flat_mm": round(flat, 2),
                        "depth_mm": round(depth, 2),
                        "length_mm": round(stated * MM_PER_INCH, 2) if stated else round(flat, 2),
                        "radius_mm": round(radius, 2) if radius else None,
                        "printed_length_in": stated,
                    }
                    if key not in found or cand["flat_mm"] > found[key]["flat_mm"]:
                        found[key] = cand
    return list(found.values())
