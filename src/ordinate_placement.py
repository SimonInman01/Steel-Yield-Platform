"""Along-member placement from a printed ordinate chain.

A shortened elevation cannot be measured. Tekla draws the member at true scale
but removes chunks of it at break lines, so a page distance spanning a break
means nothing while a page distance *not* spanning one is exact. The printed
running-ordinate chain is what ties the two halves together, and it is an
explicit dimension - the highest authority on the sheet.

The chain is read as its own small coordinate system:

  * The ticks are the ends of the chained dimension-line segments, which are
    real geometry, not text. Their page x is exact.
  * The values come from the numerals along the row. A numeral is drawn beside
    its tick, not on it, so the offset is *solved* across the whole row rather
    than assumed - on C1 every label sits 17.3 pt to the left of its tick, and
    assuming zero would shift every part by 21 mm.
  * Between two ticks the drawing is either at true scale (no break) or not.
    That is tested, not guessed: where the local scale matches the calibrated
    one the segment is interpolated, and where it does not the feature is
    anchored to whichever tick is nearer, so a break is never crossed.

Anchoring to the nearer tick is what makes a face like a base plate outer face
resolvable at all: it sits 20 mm from the zero tick, on the near side of a
1104 mm break, so it is exactly measurable even though the rest of that segment
is not.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import NamedTuple

from .geometry_reconstruct import RectCandidate
from .weld_rules import fits_section_extremity

MAX_LABEL_OFFSET_PT = 60.0
TRUE_SCALE_TOL = 0.01          # fraction of the calibrated scale
MIN_SEGMENT_PT = 20.0
TICK_MATCH_PT = 6.0
MIN_CHAIN_SPAN_PT = 100.0


@dataclass
class OrdinateChain:
    """A running-dimension row: printed values bound to exact page positions."""

    ticks: list[tuple[float, float]]        # (value_mm, page_x), sorted by value
    scale: float                            # calibrated pt/mm
    row_y: float
    view_id: str | None = None
    label_offset_pt: float = 0.0
    notes: list[str] = field(default_factory=list)

    @property
    def span_mm(self) -> float:
        return self.ticks[-1][0] - self.ticks[0][0] if len(self.ticks) > 1 else 0.0

    def segment_kind(self, i: int) -> str:
        """TRUE_SCALE or BROKEN for the segment between tick i and i+1."""
        (v0, x0), (v1, x1) = self.ticks[i], self.ticks[i + 1]
        if v1 - v0 <= 0:
            return "BROKEN"
        local = (x1 - x0) / (v1 - v0)
        return ("TRUE_SCALE"
                if abs(local - self.scale) <= self.scale * TRUE_SCALE_TOL
                else "BROKEN")

    def to_mm(self, page_x: float) -> tuple[float | None, str]:
        """Member position for a page x, with the basis that produced it."""
        ticks = self.ticks
        if not ticks:
            return None, "NO_CHAIN"
        for i in range(len(ticks) - 1):
            (v0, x0), (v1, x1) = ticks[i], ticks[i + 1]
            if not (x0 - 0.5 <= page_x <= x1 + 0.5):
                continue
            if self.segment_kind(i) == "TRUE_SCALE":
                return v0 + (page_x - x0) / self.scale, "ORDINATE_CHAIN_TRUE_SCALE"
            # A broken segment: only the neighbourhood of each tick is honest.
            if (page_x - x0) <= (x1 - page_x):
                return v0 + (page_x - x0) / self.scale, "ORDINATE_TICK_LOCAL"
            return v1 - (x1 - page_x) / self.scale, "ORDINATE_TICK_LOCAL"
        # Outside the chain - a plate hanging off either end of the member.
        v, xt = min(ticks, key=lambda t: abs(t[1] - page_x))
        return v + (page_x - xt) / self.scale, "ORDINATE_TICK_EXTRAPOLATED"


def chain_at(chains, page_x):
    """The chain row with a tick nearest this page x - the only one that can speak.

    A sheet carries a chain row per view and per feature group, and a part
    falls where it falls. C10's second row runs 1325 straight to 3325 across a
    shortened stretch, and reading a plate drawn between them off *that* row
    measures 500 mm back from the far tick, over the break, which is the one
    thing a broken view forbids: it answers 2825. Another row on the same
    sheet prints 2325 and has its tick on the very edge of that plate.

    So the row is chosen by the outline, not fixed in advance. Same rule, and
    the same reason, as ``section_views._chain_for``.
    """
    usable = [c for c in chains if c is not None and getattr(c, "ticks", None)]
    if not usable:
        return None
    return min(usable,
               key=lambda c: min(abs(xt - page_x) for _v, xt in c.ticks))


def _tick_positions(segs, tol: float = 0.5) -> list[float]:
    """The ends of every segment on the row, deduplicated.

    Emphatically *not* a merge of abutting runs. A running chain is drawn as
    segments laid end to end, and each junction is a tick - fusing 0-2074,
    2074-2470 and 2470-5785 into one 0-5785 run throws away every interior
    ordinate and leaves the chain unusable.
    """
    ends: list[float] = []
    for a, b in segs:
        ends.extend((a, b))
    out: list[float] = []
    for v in sorted(ends):
        if not out or v - out[-1] > tol:
            out.append(v)
        else:
            out[-1] = (out[-1] + v) / 2.0
    return [round(v, 2) for v in out]


def _bind_row(ticks_x: list[float], labels, length_mm: float):
    """Bind printed values to tick positions, or None if this row is not a chain.

    The label-to-tick offset is solved, not assumed: every numeral on the row
    votes, outliers beyond a label's width are ignored, and the median wins. On
    C1 that offset is 17.3 pt and taking it as zero would move every part 21 mm.
    """
    if len(labels) < 3:
        return None
    offsets = []
    for t in labels:
        d = min(ticks_x, key=lambda x: abs(x - t.cx)) - t.cx
        if abs(d) <= MAX_LABEL_OFFSET_PT:
            offsets.append(d)
    if len(offsets) < 3:
        return None
    offsets.sort()
    offset = offsets[len(offsets) // 2]

    bound: dict[float, float] = {}
    for t in labels:
        try:
            val = float(t.text.strip())
        except ValueError:
            continue
        if not (-1.0 <= val <= length_mm + 1.0):
            continue
        tx = min(ticks_x, key=lambda x: abs(x - (t.cx + offset)))
        if abs(tx - (t.cx + offset)) > TICK_MATCH_PT:
            continue
        prev = bound.get(tx)
        if prev is None or abs(val - prev) < 1e-6:
            bound[tx] = val
    if len(bound) < 3:
        return None
    ticks = sorted((v, x) for x, v in bound.items())
    # A running chain increases in both value and page position, and it has to
    # span the member: anything else is a local dimension that shares this row.
    if any(b[1] <= a[1] for a, b in zip(ticks, ticks[1:])):
        return None
    if ticks[0][0] > 1.0 or abs(ticks[-1][0] - length_mm) > max(2.0, length_mm * 0.01):
        return None
    return ticks, offset


def find_ordinate_chains(lines, texts, scale: float, length_mm: float,
                         view_bbox=None) -> list[OrdinateChain]:
    """Every running-dimension row that spans the member, richest first.

    A row qualifies only if its ticks carry printed values running from about
    zero to about the member length: that is what separates the along-member
    chain from a local plate dimension that happens to share a y.
    """
    if not scale or length_mm <= 0:
        return []
    x0v, y0v, x1v, y1v = view_bbox or (-1e9, -1e9, 1e9, 1e9)

    rows: dict[int, list[tuple[float, float]]] = {}
    for L in lines:
        if abs(L.y0 - L.y1) > 0.4 or abs(L.x1 - L.x0) < MIN_SEGMENT_PT:
            continue
        y = (L.y0 + L.y1) / 2.0
        xa, xb = sorted((L.x0, L.x1))
        if not (x0v - 40 <= xa and xb <= x1v + 40 and y0v - 200 <= y <= y1v + 200):
            continue
        rows.setdefault(round(y * 2), []).append((xa, xb))

    numerals = [t for t in texts if t.text.strip().replace(".", "", 1).isdigit()]

    chains: list[OrdinateChain] = []
    for key, segs in rows.items():
        ticks_x = _tick_positions(segs)
        if len(ticks_x) < 3:
            continue
        row_y = key / 2.0
        # A cheap pre-filter only, and deliberately not scaled off the member
        # length: the whole point of a shortened view is that the chain spans far
        # less page than the member would at true scale. B22's chain covers 415 pt
        # of a 5613 mm member, so a "20 % of true scale" test threw away the one
        # row that could place its plate. What actually identifies a running chain
        # is that its printed values run from zero to the member length, and
        # _bind_row already insists on exactly that.
        if (ticks_x[-1] - ticks_x[0]) < MIN_CHAIN_SPAN_PT:
            continue

        near = [t for t in numerals if abs(t.cy - row_y) <= 90.0]
        # Tekla rotates the *cumulative* ordinates and leaves the incremental
        # ones upright, so the running chain can be read off the rotation alone.
        # Both are tried, rotated first, because a sheet that does not follow
        # that habit still has to be readable.
        for labels in ([t for t in near if getattr(t, "vertical", False)], near):
            solved = _bind_row(ticks_x, labels, length_mm)
            if solved:
                ticks, offset = solved
                chains.append(OrdinateChain(
                    ticks=ticks, scale=scale, row_y=row_y,
                    label_offset_pt=round(offset, 2),
                ))
                break

    chains.sort(key=lambda c: (-len(c.ticks), c.row_y))
    return chains


#: A plate standing on the member face: how near a side must come to the face
#: to count as reaching it, and how near the two sides must be to the ends of
#: the top edge.
FACE_TOL_PT = 1.5
#: Collinear segments this far apart in x are the same edge.
EDGE_TOL_PT = 0.6

#: How far outside a view's box its own geometry may lie.
#:
#: A view's box is the smallest one round the geometry a label managed to
#: claim, and the claim is by containment - so a stroke outside the box can
#: never get in and the box can never grow to hold it. K324 hangs a pair of
#: L70/7 angles over the end of the column, 3 mm past the end line, and the
#: Bovenaanzicht's box stops 0.03 pt short of them.
#:
#: ``_in_bbox`` has always allowed an outline this much slack for exactly that
#: reason. Gathering the strokes an outline is *made of* under a tighter rule
#: than the one the finished outline is accepted under is the bug: the angles'
#: six edges were thrown out of the pool before anything could be walked, so
#: the only view that draws the pair apart drew nothing, and one of the two sat
#: on the origin. One tolerance, used in both places.
VIEW_BOX_PAD_PT = 5.0


def _padded(bbox, pad: float = VIEW_BOX_PAD_PT):
    x0, y0, x1, y1 = bbox
    return (x0 - pad, y0 - pad, x1 + pad, y1 + pad)


def _merged_verticals(lines, view_bbox, tol: float = EDGE_TOL_PT):
    """Vertical runs, with collinear segments at one x joined into one edge.

    A plate's side is routinely drawn as two segments because something meets
    it partway - K323 splits P1308's near side where the base plate lands on
    it, into 931.5-944.3 and 944.3-1024.5. Each half on its own is too short
    to be the side of anything, so the outline is never closed and a 200 x 205
    plate the sheet draws in full goes unread.

    This is a merge of *abutting collinear* segments, which is a different
    thing from merging the runs of an ordinate chain: there each junction is a
    tick and fusing them destroys the reading. Here the junction is an artefact
    of what else touches the line.
    """
    x0v, y0v, x1v, y1v = view_bbox
    by_x: dict[float, list[tuple[float, float, str]]] = {}
    for ln in lines:
        if abs(ln.x0 - ln.x1) > 0.8 or not ln.is_contour:
            continue
        x = (ln.x0 + ln.x1) / 2.0
        if not (x0v <= x <= x1v):
            continue
        lo, hi = sorted((ln.y0, ln.y1))
        if hi < y0v or lo > y1v:
            continue
        key = next((k for k in by_x if abs(k - x) <= tol), x)
        by_x.setdefault(key, []).append((lo, hi, ln.id))

    out: list[tuple[float, float, float, list[str]]] = []
    for x, runs in by_x.items():
        runs.sort()
        lo, hi, ids = runs[0][0], runs[0][1], [runs[0][2]]
        for a, b, i in runs[1:]:
            if a <= hi + tol:                      # abutting or overlapping
                hi = max(hi, b)
                ids.append(i)
            else:
                out.append((x, lo, hi, ids))
                lo, hi, ids = a, b, [i]
        out.append((x, lo, hi, ids))
    return out


def plates_on_the_member_face(lines, band, view_bbox, min_pt: float = 3.0):
    """Outlines a plate drawn standing on the member's own face.

    A fitting welded to the top or bottom of a member is drawn with three
    sides: the far edge, and one side at each end. The fourth is the member's
    face, already on the sheet and running the whole length of it, so the
    outline is closed by a line that is not the plate's at all.

    A rectangle finder looking for four edges of its own extent cannot see
    that, and neither can one looking for two sides of equal span when one of
    them is split by whatever else lands on it. K323's P1308 is both at once -
    200 x 205 mm, drawn in full at the column base, and read as nothing.

    So the face is taken as the closing edge: a horizontal clear of the face,
    with a side at each of its ends reaching from it to the face.
    """
    if not band:
        return []
    verticals = _merged_verticals(lines, view_bbox)
    x0v, y0v, x1v, y1v = view_bbox
    out = []
    for face in band:
        for ln in lines:
            if abs(ln.y0 - ln.y1) > 0.8 or not ln.is_contour:
                continue
            y = (ln.y0 + ln.y1) / 2.0
            if abs(y - face) <= min_pt or not (y0v <= y <= y1v):
                continue
            # Clear of the member, not inside it: the plate stands off the face.
            if min(band) - 0.5 <= y <= max(band) + 0.5:
                continue
            a, b = sorted((ln.x0, ln.x1))
            if b - a < min_pt or not (x0v <= a and b <= x1v):
                continue
            lo, hi = sorted((y, face))
            sides = []
            for end in (a, b):
                hit = next((v for v in verticals
                            if abs(v[0] - end) <= FACE_TOL_PT
                            and v[1] <= lo + FACE_TOL_PT
                            and v[2] >= hi - FACE_TOL_PT), None)
                if hit is None:
                    break
                sides.append(hit)
            if len(sides) != 2:
                continue
            out.append(RectCandidate(
                x0=a, y0=lo, x1=b, y1=hi,
                line_ids=[ln.id] + [i for s in sides for i in s[3]]))
    return out


def plates_drawn_hidden(paths, view_bbox, min_pt: float = 1.0):
    """Outlines a part drawn behind the steel in front of it.

    A fitting on the far face is drawn dashed, and the dashed copy is the
    complete one: where the part passes behind something the solid copy stops
    and only the hidden outline carries on. K323 packs a 185 x 219 plate under
    each of three UNP240 brackets, one on the column's upper face and one on
    its lower, and draws all six that way - three in the Bovenaanzicht, three
    in the Onderaanzicht, every one of them read as nothing.

    The hidden strokes are walked as their own pool, never alongside the solid
    ones: see ``outline_trace.hidden_loops`` for why mixing them closes
    neither outline.

    ``min_pt`` is far below what a rectangle search dares use, because a
    closed loop is a much stronger claim than four lines that happen to meet:
    the elevation draws each of those plates on edge, 15 mm thick, which is
    2.4 pt on an A1 sheet, and a 3 pt floor silently threw away the very
    outline that says which face the plate is on.
    """
    from .outline_trace import hidden_loops

    return _rects_from_loops(hidden_loops(paths, _padded(view_bbox)), "hidden",
                             min_pt, hidden=True)


def plates_drawn_across_an_ink_change(paths, view_bbox, min_pt: float = 1.0):
    """Outlines a part that passes behind other steel part of the way.

    Such a part is drawn in both inks, the line going from solid to dashed
    exactly where it goes behind and back again on the far side. Neither pool
    closes it alone: K323's three stub plates each have all four edges drawn
    solid-dashed-solid, switching at the column's two faces and at the
    bracket's two flanges, and 429 x 465, 441 x 465 and 352 x 465 of steel
    read as nothing.

    See ``outline_trace.loops_across_an_ink_change``. These are **not** marked
    hidden: a part the view draws solid for part of its run is a part the view
    faces, and the side test is entitled to ask which face it is on.
    """
    from .outline_trace import loops_across_an_ink_change

    return _rects_from_loops(
        loops_across_an_ink_change(paths, _padded(view_bbox)),
        "ink_change", min_pt, hidden=False)


def plates_behind_a_nearer_part(paths, view_bbox, covers, min_pt: float = 1.0):
    """Outlines whose edge is cut away where another part crosses in front.

    The exporter does not draw such an edge dashed - it stops drawing it, and
    the edge arrives as two stubs sticking out either side of whatever is in
    front, with nothing between them. Three sides and two stubs close nothing.

    K345's UNP220 brackets are the case: a pair at each of three stations, one
    on each long face of the column, drawn in the plan 220 mm along the member
    by the channel's 80 mm flange. A 199 x 175.5 stiffener stands across the
    inner edge of each, leaving 9 mm of it either side. The elevation draws
    the pair on top of one another and can only ever count one of them, so six
    brackets read as three and three sat on the assembly origin.

    ``covers`` are the outlines already found in this view. The gap is closed
    by the covering part's own outline, which the sheet does draw, so its
    width is measured rather than assumed. Not marked hidden: a part the view
    draws solid is a part the view faces.
    """
    from .outline_trace import loops_behind_a_nearer_part

    return _rects_from_loops(
        loops_behind_a_nearer_part(paths, _padded(view_bbox), covers),
        "behind_a_nearer_part", min_pt, hidden=False)


def plates_the_view_covers(lines, view_bbox):
    """Rectangles found over the area a view covers, not over the lines a
    label managed to claim.

    A section mark's box is laid out to hold the section *and its leaders*,
    so it can be enormous: K352's ``B - B`` reaches 1631 pt down the sheet and
    swallows the left third of the Bovenaanzicht, the elevation and the
    Onderaanzicht on the way. Every line it swallows leaves the long view that
    actually drew it, and a rectangle whose four sides end up in two different
    boxes closes in neither.

    P1318's outline at the first stub is exactly that: three of its sides went
    to ``B - B`` and the fourth, 19 pt the other side of a boundary, to
    ``D - D``. The same plate at the other two stubs is drawn identically and
    read without trouble, because no section box happens to lie over them.

    Which view a rectangle found this way belongs to is not decided here. It
    is decided where it is decided for every other outline - by the member
    centreline it sits nearest, in ``_assign_rects`` - so an overlap is
    resolved once, by the geometry, rather than by whichever label got there
    first.
    """
    from .geometry_reconstruct import find_rectangles

    x0, y0, x1, y1 = _padded(view_bbox)
    inside = [l for l in lines
              if x0 <= min(l.x0, l.x1) and max(l.x0, l.x1) <= x1
              and y0 <= min(l.y0, l.y1) and max(l.y0, l.y1) <= y1]
    return find_rectangles(inside)


def _rects_from_loops(loops, tag: str, min_pt: float, hidden: bool):
    out = []
    for i, loop in enumerate(loops):
        xs = [p[0] for p in loop]
        ys = [p[1] for p in loop]
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        if x1 - x0 < min_pt or y1 - y0 < min_pt:
            continue
        out.append(RectCandidate(x0=x0, y0=y0, x1=x1, y1=y1,
                                 line_ids=[f"{tag}_loop_{i:03d}"],
                                 hidden=hidden))
    return out


def member_band(lines, scale: float, target_mm: float, view_bbox,
                tol_mm: float = 1.5, avoid_y=(), avoid_bands=()):
    """The pair of long parallels a known section dimension apart, in one view.

    ``avoid_y`` names page rows this band may not be built from. An ordinate
    chain's row line runs the whole length of the member and outweighs the
    member's own edges: on K352 it paired with the far edge of the
    Onderaanzicht to give a band one section-width above the real one, which
    mirrored every fitting in that view onto a face it is not on.

    It names a *row*, though, and a row can hold both. The veto therefore
    falls on the annotation and not on the steel: K345 prints the last
    ordinate of its Onderaanzicht along the member's own near face, a navy
    line 104 pt long lying on a black contour 2433 pt long, and vetoing the
    row deleted the face. The band then came back 339 mm up the page, every
    offset in that view was measured from it, and the two UNP220 brackets at
    each station - one on each long face, read correctly in the
    Bovenaanzicht - no longer agreed with the Bovenaanzicht about where they
    were, so twelve outlines were counted for six brackets and the quantity
    cap declined all of them. Black is the part; see ``LineObj.is_contour``.

    ``avoid_bands`` names stretches of the page another view's member
    already occupies, which this one may not overlap. The view boxes
    overlap, so the best parallels inside the Onderaanzicht's box can be the
    elevation's own two edges: on K354 both views came back with the same
    centreline, and that sheet placed 9 of its 43 fittings instead of 39.
    Naming the two rows alone was not enough - K345's answer simply moved
    2.6 pt and stayed in the same steel. One member, one band, one view.
    See ``_long_views``.
    """
    x0v, y0v, x1v, y1v = view_bbox
    # Bucketed only to group collinear fragments; the y that comes back is the
    # matched line's own coordinate. Returning the bucket instead puts the
    # centreline up to half a bucket out, which lands straight on every offset
    # measured from it.
    runs: dict[int, list[float]] = {}
    for L in lines:
        if abs(L.y0 - L.y1) > 0.4:
            continue
        y = (L.y0 + L.y1) / 2.0
        if not (y0v - 5 <= y <= y1v + 5):
            continue
        xa, xb = sorted((L.x0, L.x1))
        if xb < x0v - 5 or xa > x1v + 5:
            continue
        if (any(abs(y - a) <= 1.0 for a in avoid_y)
                and not L.is_contour):
            continue
        slot = runs.setdefault(round(y * 2), [0.0, y])
        slot[0] += xb - xa
    keys = sorted(runs)
    best = None
    for i, ka in enumerate(keys):
        wa, ya = runs[ka]
        for kb in keys[i + 1:]:
            wb, yb = runs[kb]
            if abs((yb - ya) / scale - target_mm) > tol_mm:
                continue
            if any(ya <= hi and lo <= yb for lo, hi in avoid_bands):
                continue
            weight = min(wa, wb)
            if best is None or weight > best[0]:
                best = (weight, ya, yb)
    return (best[1], best[2]) if best else None


def place_inclined_plates(assembly, chain: OrdinateChain, scale: float,
                          elevation_bbox, depth_mm: float, lines,
                          end_cut: dict | None = None,
                          tol_mm: float = 1.5) -> dict:
    """Place a plate drawn as a parallel pair of edges in the elevation.

    A cap welded to a raked cut is not axis aligned, so it has no rectangle to
    match and the rectangle-based pass skips it. What it does have is its two
    long faces, drawn as equal parallel lines the plate length long and its
    thickness apart - which fixes position *and* orientation together, including
    the rake, rather than squaring the plate off and calling it placed.
    """
    report: dict[str, dict] = {}
    main = assembly.main_part
    if main is None or chain is None or not elevation_bbox:
        return report
    band = member_band(lines, scale, depth_mm, elevation_bbox)
    if not band:
        return report
    c_elev = (band[0] + band[1]) / 2.0
    x0v, y0v, x1v, y1v = elevation_bbox

    cand = []
    for L in lines:
        dx, dy = L.x1 - L.x0, L.y1 - L.y0
        n = (dx * dx + dy * dy) ** 0.5
        if n < 1e-6:
            continue
        xm, ym = (L.x0 + L.x1) / 2.0, (L.y0 + L.y1) / 2.0
        if not (x0v - 5 <= xm <= x1v + 5 and y0v - 5 <= ym <= y1v + 5):
            continue
        # Direction normalised to a half-circle so opposing edges pair up.
        ux, uy = (dx / n, dy / n) if dx >= 0 else (-dx / n, -dy / n)
        cand.append((n / scale, ux, uy, xm, ym, L))

    for part in assembly.parts:
        if part is main or part.part_type != "PLATE":
            continue
        if part.placement_status.startswith("VALIDATED"):
            continue
        t = float(part.thickness_mm or 0.0)
        L_mm = float(part.manufacturing_length_mm or 0.0)
        if not (t and L_mm):
            continue
        # One instance only. With several the pairing is ambiguous - any face of
        # one instance pairs just as well with a face of another - and guessing
        # collapses the whole set onto a single wrong position.
        if (part.quantity_per_assembly or 1) != 1:
            continue
        edges = [c for c in cand if abs(c[0] - L_mm) <= tol_mm]
        hits = []
        for i, a in enumerate(edges):
            for b in edges[i + 1:]:
                if abs(a[1] * b[1] + a[2] * b[2]) < 0.999:      # not parallel
                    continue
                sx, sy = b[3] - a[3], b[4] - a[4]
                # Separation across the faces, not along them.
                gap = abs(sx * -a[2] + sy * a[1]) / scale
                if abs(gap - t) > tol_mm:
                    continue
                # An axis-aligned pair is the rectangle pass's business. If that
                # pass left the part behind, an upright pair here is a coincidence
                # of some other outline, not this plate.
                if abs(a[2]) < 0.035 or abs(a[1]) < 0.035:
                    continue
                hits.append((abs(gap - t), a, b))
        # Ambiguity is reported by staying out of the way, not resolved by
        # picking the closest fit.
        distinct = {(round(h[1][3], 1), round(h[1][4], 1),
                     round(h[2][3], 1), round(h[2][4], 1)) for h in hits}
        if len(distinct) != 1:
            continue
        _, a, b = hits[0]
        cx, cy = (a[3] + b[3]) / 2.0, (a[4] + b[4]) / 2.0
        x_mm, basis = chain.to_mm(cx)
        if x_mm is None:
            continue
        z_mm = (c_elev - cy) / scale
        # Page y runs down the sheet and model z runs up it, so the thickness
        # normal flips sign in z on the way into the model.
        nx, nz = -a[2], -a[1]
        norm = (nx * nx + nz * nz) ** 0.5 or 1.0
        nx, nz = nx / norm, nz / norm
        if nx < 0:
            nx, nz = -nx, -nz
        # The pair of faces gives the plate's *mid-thickness*, but the writer
        # sweeps the solid from the placement point along the thickness axis.
        # Handing it the middle pushes the plate half a thickness outboard -
        # 5 mm past the printed envelope on C1 - so step back to the inner face.
        x_mm -= nx * t / 2.0
        z_mm -= nz * t / 2.0
        if end_cut is not None:
            # A cap is welded flat onto the end of the member, so its inner face
            # *is* the cut plane. Measured off two drawn edges it lands within a
            # fraction of a millimetre of that, but a fraction is still a gap, and
            # a gap is what the weld rules and any clash check will report. Snap
            # the orientation and seat the face on the plane so the two agree
            # exactly, and record how far it moved.
            cn = end_cut["normal"]
            gap = ((x_mm - end_cut["x_at_centre"]) * cn[0] + z_mm * cn[2])
            x_mm -= gap * cn[0]
            z_mm -= gap * cn[2]
            nx, nz = cn[0], cn[2]
            seated = f"; seated on the end cut (moved {abs(gap):.2f} mm)"
            # A cap plate fits the extremity of the cross section, so it is
            # centred on it - the fabricator's rule, and the only thing that
            # fixes where it sits *in* the cut plane. Measured off the drawn face
            # pair, C11's came out 9.4 mm down the rake: hanging 16 mm below the
            # bottom flange and 4.4 mm short of the top.
            if fits_section_extremity(part, main):
                x_mm, z_mm = float(end_cut["x_at_centre"]), 0.0
                seated += "; centred on the section, which a cap plate fits"
        else:
            seated = ""
        part.instance_placements = [(round(x_mm, 2), 0.0, round(z_mm, 2))]
        part.instance_labels = [f"{part.part_mark}-01"]
        part.instance_axes = [((round(nx, 6), 0.0, round(nz, 6)), (0.0, 1.0, 0.0))]
        part.instance_notes = [
            f"x from ordinate chain ({basis}); orientation from the drawn face pair "
            f"({_incline_deg(nx, nz):.1f} deg off the member axis){seated}"
        ]
        part.placement_status = "VALIDATED_FROM_DRAWN_FACE_PAIR"
        part.nc_block_reasons = [
            r for r in (part.nc_block_reasons or [])
            if not r.startswith("PART_PLACEMENT_")
        ]
        report[part.part_mark] = {
            "instances": 1,
            "placements": part.instance_placements,
            "basis": [basis],
            "incline_deg": round(_incline_deg(nx, nz), 2),
        }
    return report


def _incline_deg(nx: float, nz: float) -> float:
    import math
    return abs(math.degrees(math.atan2(nz, nx)))


def _in_bbox(r, bbox, pad: float = VIEW_BOX_PAD_PT) -> bool:
    x0, y0, x1, y1 = bbox
    return (x0 - pad <= r.x0 and r.x1 <= x1 + pad
            and y0 - pad <= r.y0 and r.y1 <= y1 + pad)


def _match(r, scale, a_mm, b_mm, tol_mm: float = 1.2) -> bool:
    """Does this rectangle measure a_mm across the page and b_mm down it?"""
    if not (a_mm and b_mm):
        return False
    return (abs((r.x1 - r.x0) / scale - a_mm) <= tol_mm
            and abs((r.y1 - r.y0) / scale - b_mm) <= tol_mm)


def _is_fitting(part) -> bool:
    """Anything fixed to the member, not only a plate.

    A column carries cleats, brackets and stubs as well as plates: K323 has 29
    angles at 100 mm, three more at 250 and three UNP240 stubs, and every one
    of them is drawn with its own outline. Read as plates only, none of them
    was ever looked at - the rectangles were on the sheet the whole time.

    Ported from the September working copy, which had this and was never
    merged. The counting rules that came with it there are deliberately NOT
    brought over: they wrote 60 parts onto a K324 that has 24, and the clash
    check caught them interpenetrating. This admits a part to be looked at;
    what decides how many of it there are is left as it is.
    """
    return part.part_type in ("PLATE", "SECONDARY_MEMBER")


#: The three member axes, in the order the long views read them:
#: along the member, across the width, through the depth.
_MEMBER_AXES = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))

#: What each long view reads, and which way round it reads it.
#:
#:   ``axis``   which member axis runs down the page: 1 across the width,
#:              2 through the depth.
#:   ``sign``   +1 where page-down is that axis's positive direction.
#:   ``faces``  the axis and direction of the side the view looks *from*.
#:              A view draws, as a solid outline, only what is on its own
#:              side of the member; the rest is behind the steel and is
#:              drawn chain-dot if at all, so it leaves no rectangle.
#:
#: The two entries that existed before - the plan reading page-down as +y,
#: the elevation reading page-up as +z - are kept exactly, and the other
#: four are their mirrors. An ``Onderaanzicht`` is a plan seen from
#: underneath, so its page-down is the plan's page-up; an elevation of the
#: far side is the near one mirrored in the same way.
_VIEW_READS = {
    "TOP":       (1, +1.0, (2, +1.0)),
    "PLAN":      (1, +1.0, (2, +1.0)),
    "BOTTOM":    (1, -1.0, (2, -1.0)),
    "FRONT":     (2, -1.0, (1, +1.0)),
    "ELEVATION": (2, -1.0, (1, +1.0)),
    "REAR":      (2, +1.0, (1, -1.0)),
}

#: How far off the member's centreline a fitting may sit and still be taken
#: as straddling it, so that both of the views either side of it draw it.
#: A fitting genuinely on one face clears this by its own half-thickness
#: plus half the section - K352's P1468 sits 132.5 mm off a 250 column - so
#: the tolerance only ever covers a plate the sheet draws through the middle.
STRADDLE_TOL_MM = 1.0


class _LongView(NamedTuple):
    """One of the views that runs the length of the member."""

    kind: str                            # TOP / FRONT / BOTTOM / REAR
    axis: int                            # 1 across the width, 2 through depth
    sign: float                          # page-down, in that axis's terms
    faces: tuple[int, float]             # the side this view looks from
    bbox: tuple[float, float, float, float]
    centre: float                        # the member centreline, in page y
    rects: list                          # the outlines this view draws


def _long_views(kinds_and_boxes, lines, scale, width_mm, depth_mm, avoid_y=()):
    """Each named long view, with its own member band measured in it.

    A view whose band cannot be found contributes nothing: without the
    centreline there is no offset to read, and a view measured against the
    wrong pair of lines puts steel on the wrong face. The others still
    place what they draw - refusing all of them because one is missing left
    every fitting on sheets that draw them in a single view at the origin.
    """
    out: list[_LongView] = []
    taken: list[tuple[float, float]] = []
    for kind, bbox in kinds_and_boxes:
        read = _VIEW_READS.get(kind)
        if bbox is None or read is None:
            continue
        axis, sign, faces = read
        band = member_band(lines, scale,
                           width_mm if axis == 1 else depth_mm, bbox,
                           avoid_y=avoid_y, avoid_bands=taken)
        if band is None:
            continue
        taken.append((min(band), max(band)))
        out.append(_LongView(kind, axis, sign, faces, tuple(bbox),
                             (band[0] + band[1]) / 2.0, []))
    return out


def _assign_rects(rects, views) -> None:
    """Give each outline to the one view that draws it.

    The view boxes overlap. They are built from whatever geometry a label
    claimed, and on K352 the ``Onderaanzicht``'s box reaches 200 pt up into
    the ``Vooraanzicht`` - far enough to swallow every cleat drawn there. An
    outline counted in two views is a piece of steel counted twice, so each
    one goes to a single view: the one whose member centreline it is nearest,
    which is the view it was drawn against.
    """
    for v in views:
        del v.rects[:]
    for r in rects:
        mid = (r.y0 + r.y1) / 2.0
        home = None
        for v in views:
            if not _in_bbox(r, v.bbox):
                continue
            if home is None or abs(mid - v.centre) < abs(mid - home.centre):
                home = v
        if home is not None:
            home.rects.append(r)


def _opposed(views) -> set[int]:
    """The axes where the sheet draws the view from *both* sides.

    The side test below is only a statement about the drawing where both
    views exist. A sheet with a ``Bovenaanzicht`` and an ``Onderaanzicht``
    divides the fittings between them, and an outline in one is a different
    piece from an outline in the other. A sheet with only a top view draws
    everything in it, near side and far, so asking which side a piece is on
    refuses the far ones and places nothing - which is what happened to
    C11's F53 and F54, four plates each, the moment the test was applied
    unconditionally.
    """
    out = set()
    for a in (1, 2):
        dirs = {v.faces[1] for v in views if v.axis == a}
        if len(dirs) > 1:
            out.add(a)
    return out


def _mm(v: float) -> float:
    """A measurement rounded to the hundredth, and never a negative zero.

    A view read with a -1 sign gives -0.004 for a fitting on the centreline,
    which rounds to -0.0: the same number as 0.0 and six different characters
    in every recorded reading of every sheet. The ``+ 0.0`` leaves -0.01
    alone and turns -0.0 back into 0.0.
    """
    return round(v, 2) + 0.0


def _span(r, view: _LongView, scale: float) -> tuple[float, float]:
    """How far an outline reaches either way from its view's centreline, in mm."""
    a = view.sign * (r.y0 - view.centre) / scale
    b = view.sign * (r.y1 - view.centre) / scale
    return (a, b) if a <= b else (b, a)


def _draws(drawn, lo: float, hi: float, opposed: set[int]) -> bool:
    """Would any of these views draw a piece reaching from ``lo`` to ``hi``?

    The extent, not the middle. K323's cleats reach from 125 to 155 mm above
    the column and are drawn from above, not from below; a stiffener filling
    a beam's depth reaches both ways and is drawn from both. A midpoint test
    calls both of them one-sided.

    ``drawn`` is every view that drew this piece. Where the sheet shows it
    from both sides, both sides can carry its depth outline too; where only
    one of the opposed views exists at all, that view draws everything and
    the question does not arise. See ``_opposed``.
    """
    for view, r in drawn:
        if view.axis not in opposed:
            return True
        if getattr(r, "hidden", False):
            # The view drew this piece dashed, which is the sheet saying it is
            # behind the steel in front of it. K323's P1308 stands above the
            # column and the Onderaanzicht draws it through the member; asking
            # whether the underside "faces" it refuses the one outline that
            # says which face it is on, and splits one plate into two.
            return True
        _axis, direction = view.faces
        if (hi if direction > 0 else -lo) >= -STRADDLE_TOL_MM:
            return True
    return False


class _Turn(NamedTuple):
    """One way a fitting could be turned, with the frame that would build it."""

    name: str
    axis: tuple[float, float, float]     # the direction the solid is swept
    ref: tuple[float, float, float]      # the direction the profile's X runs
    plan: tuple[float, float]            # the outline the plan would show
    elev: tuple[float, float]            # the outline the elevation would show
    lead: float                          # placement point behind the near edge
    dims: tuple[float, float, float] = (0.0, 0.0, 0.0)   # extent per member axis


def _turns(part, t: float, w: float, L: float) -> list[_Turn]:
    """Every way this fitting could be turned, each with the frame that builds it.

    A solid is made by sweeping one dimension along an axis - a plate's
    thickness, a section's length - while the other two form the profile. The
    writer centres the profile on the placement point but runs the sweep *from*
    it, so a turn fixes three things at once and they cannot be chosen apart:
    which outline the views should show, which frame the element is written in,
    and where along the member the placement point sits relative to the
    outline's near edge.

    That coupling is the point. Two of the six used to be written out by hand
    against one frame, and a third was offered to non-plates only, with a
    comment saying exactly why: the dimensions a part is recognised by have to
    be the dimensions it is built from. Deriving the frame from the turn keeps
    that true for all six instead of for two, and the sheets draw all six -
    K324's P1317 stands on edge along the member, its P1468 lies flat across
    it, and neither was reachable before.

    A fitting that is not a plate is swept along its *length*, and its two
    transverse extents are its section's width and depth, not its material
    thickness. An ``L60/10`` measures 60 whichever way you look at it; reading
    the 10 as a projected extent asked the sheet for a rectangle it never drew,
    which is why K323's 29 cleats could only ever match in one view at a time.
    """
    if part.part_type == "PLATE":
        sweep, px, py = t, w, L
    else:
        prof = getattr(part, "profile", None)
        sweep, px = L, w
        py = float(getattr(prof, "depth_mm", None) or 0.0) or t
    if not (sweep and px and py):
        return []
    out: list[_Turn] = []
    for i_s in range(3):
        for i_x in range(3):
            if i_x == i_s:
                continue
            i_y = 3 - i_s - i_x
            by_axis = [0.0, 0.0, 0.0]
            by_axis[i_s], by_axis[i_x], by_axis[i_y] = sweep, px, py
            out.append(_Turn(
                name="".join("XYZ"[i] for i in (i_s, i_x, i_y)),
                axis=_MEMBER_AXES[i_s], ref=_MEMBER_AXES[i_x],
                plan=(by_axis[0], by_axis[1]),
                elev=(by_axis[0], by_axis[2]),
                dims=(by_axis[0], by_axis[1], by_axis[2]),
                # Swept along the member, the placement is the near face and
                # nothing is owed; centred on it, the placement is the middle.
                lead=0.0 if i_s == 0 else by_axis[0] / 2.0,
            ))
    return out


def _across(r, centre: float, scale: float, view: str) -> float:
    """A rectangle's offset from its view's member centreline, in millimetres.

    Page y runs down the sheet. In the plan that is the model's +y and the two
    run together; in the elevation the model's z runs *up* the sheet, so the
    sign flips. Getting this backwards mirrors a fitting onto the far face of
    the member, which passes every count and is still the wrong steel.

    Which way round is now asked of ``_VIEW_READS`` rather than being a test
    for one view name, because a sheet draws more than two: an
    ``Onderaanzicht`` reads the same axis as the plan and reads it backwards,
    and reading it forwards would put every cleat under the column on top of
    it. An unknown name is read as a plan, which is what this did before.
    """
    mid = (r.y0 + r.y1) / 2.0
    sign = _VIEW_READS.get(view, _VIEW_READS["PLAN"])[1]
    return sign * (mid - centre) / scale


def _fitting_dims(part):
    """(thickness, width, length), falling back to the section.

    A schedule gives a plate its thickness in the profile string, and an angle
    or a channel its thickness only through the resolved section - so a part
    whose own thickness is unset takes the section's.
    """
    prof = getattr(part, "profile", None)
    t = float(part.thickness_mm or (getattr(prof, "thickness_mm", None) or 0.0))
    w = float(part.width_mm or (getattr(prof, "width_mm", None) or 0.0))
    L = float(part.manufacturing_length_mm or 0.0)
    return t, w, L


def place_plates(assembly, rects, chain: OrdinateChain, scale: float,
                 elevation_bbox, plan_bbox, depth_mm: float, width_mm: float,
                 lines, texts=(), extra_views=(), chain_rows=(),
                 chains=()) -> dict:
    """Locate every unplaced fitting from its own outlines, in every long view.

    A sheet draws a fitting in the view that faces the face it is fixed to,
    and a column sheet has more than two such views: these carry a
    ``Vooraanzicht``, a ``Bovenaanzicht`` and - on five of the six columns in
    the corpus - an ``Onderaanzicht`` as well. Reading only the first two
    meant everything under the column was invisible. K352 draws 28 of its 30
    P1468 cleats there and placed twelve, off the thin edge-on strips the
    elevation shows of them.

    Along the member, no view is measured: x comes from the ordinate chain.
    Across it, each view supplies the one offset it can see, and which of the
    two that is - through the width or through the depth - is the view's own
    property rather than its position in the argument list.

    ``extra_views`` is ``[(kind, bbox), ...]`` for the long views beyond the
    elevation and the plan, named by the sheet's own labels.
    """
    report: dict[str, dict] = {}
    main = assembly.main_part
    if main is None or chain is None:
        return report

    member_length = float(main.manufacturing_length_mm or 0.0)
    # One band is enough. A view whose member band was not found cannot be
    # measured against, so it contributes no outlines - but the others still
    # can, and refusing all of them because one is missing placed nothing at
    # all on sheets that draw every fitting in the elevation.
    views = _long_views(
        [("PLAN", plan_bbox), ("ELEVATION", elevation_bbox),
         *(extra_views or ())],
        lines, scale, width_mm, depth_mm,
        avoid_y=[chain.row_y, *(chain_rows or ())])
    if not views:
        return report
    _assign_rects(rects, views)
    #: Reported under the names this has always used, any further view
    #: appearing beside them rather than renaming the two.
    names = {"PLAN": "plan", "ELEVATION": "elevation"}

    for part in assembly.parts:
        if part is main or not _is_fitting(part):
            continue
        # Leave alone anything a stronger statement has already placed. Not
        # every such status begins "VALIDATED" - an end-plate pair proven by
        # the member's own length chain reads CENTRED_BY_CONVENTION_FACE_NOT
        # _DRAWN - and testing the prefix let B35's F47, proven at the two
        # ends of an 11570 beam, be dragged onto F13's stations as soon as a
        # matching outline came within reach. The station is the test the
        # rest of this work already uses: the writer withholds geometry at a
        # zero x and the NC gate blocks on it, so a non-zero x is an answer
        # and an answer is not overwritten by a rectangle.
        if part.placement_status.startswith("VALIDATED") or any(
                abs(float(p[0])) > 1e-9
                for p in (part.instance_placements or [])):
            continue
        t, w, L = _fitting_dims(part)
        # A channel or an angle has no single thickness the way a plate does -
        # a catalogued section gives a web and a flange - so a thickness is not
        # required to look at one. What is required is an outline to match: a
        # width and a length. Demanding a thickness skipped K323's UNP240
        # brackets outright, and the outline the sheet draws for them, 240 deep
        # by 700 long, needs none of it.
        if not (w and L):
            continue
        # Which way the fitting is turned is read off the drawing, not
        # assumed: each turn predicts an outline in each view, and the turn
        # that the sheet actually draws is the one that wins. See ``_turns``
        # for why the frame has to come from the turn rather than beside it.
        best = None
        for turn in _turns(part, t, w, L):
            got = [sorted((r for r in v.rects
                           if _match(r, scale, turn.dims[0], turn.dims[v.axis])),
                          key=lambda r: (r.x0, r.y0))
                   for v in views]
            if not any(got):
                continue
            # An outline drawn at one station by two views at right angles is
            # a far stronger statement than one drawn by a single view, so it
            # is ranked first and the sheer number of rectangles only breaks
            # the tie. Where two of the fitting's dimensions are equal - a
            # 238 x 238 cap, an equal angle - several turns predict the same
            # outline and no reading of the sheet can tell them apart; the
            # first then wins, which is the arbitrary choice between two
            # indistinguishable ones and not a guess between two different
            # ones.
            deep_x = [r.x0 for i, v in enumerate(views) if v.axis == 2
                      for r in got[i]]
            pairs = sum(1 for i, v in enumerate(views) if v.axis == 1
                        for r in got[i]
                        if any(abs(q - r.x0) <= 1.0 for q in deep_x))
            rank = (pairs, sum(len(g) for g in got))
            if best is None or rank > best[0]:
                best = (rank, turn, got)
        if best is None:
            continue
        _rank, turn, got = best
        axis, ref, lead = turn.axis, turn.ref, turn.lead

        # Two plates of the same size match the same outlines, so size alone
        # cannot say whose they are. The mark can: B35 labels six F46 across the
        # plan and its single F59 only in section B-B, so the plan's rectangles
        # are F46's and F59 must be placed from its own detail. Letting both
        # claim them gave the qty-1 plate three instances at the qty-7 plate's
        # stations.
        #
        # Asked of whichever view carries the outlines, and of the plan first
        # where several do, because that is the view the rule was measured on.
        named_in = next((v.bbox for i, v in enumerate(views) if got[i]), None)
        if _claimed_by_another(part, assembly, texts, named_in, scale):
            continue
        for i, v in enumerate(views):
            owned = _rects_owned_by(part, assembly, texts, v.bbox, got[i], scale)
            if owned is not None:
                got[i] = owned
        if not any(got):
            continue

        # One slot per piece of steel. A view that reads across the width
        # draws one outline per piece, so each of those outlines opens a
        # slot; a view that reads through the depth draws the near face and
        # the far one on top of each other, so its outlines are matched into
        # the slots already open rather than opening more of them.
        #
        # Matched by station *and* by side. The two views either side of the
        # member each draw the fittings on their own face, and an outline
        # from one paired with an outline from the other makes a single plate
        # out of two: K323 carries a cleat above the column and a cleat below
        # it at the same station. ``_draws`` asks whether a view would have
        # drawn a piece sitting where the other view says this one sits.
        # A slot is one piece of steel: [x0, the views across the width that
        # drew it, the view through the depth that drew it].
        #
        # A top view and a bottom view are one drawing seen twice. K352's
        # Bovenaanzicht and Onderaanzicht carry the same P1468 lugs at the
        # same stations, labelled in both, and K323's carry the same cleats;
        # counting an outline in each made two plates out of one, eight
        # against a schedule of four on C11, and the quantity cap then
        # declined every one of them. So two outlines at one station and one
        # offset across the member are one piece - and two pieces that
        # really were stacked there would be drawn on top of one another and
        # could not be told apart by these views in any case. What separates
        # them is the depth, and the elevation is the view that reads it: its
        # outlines open the further slots, below.
        slots: list[list] = []
        opposed = _opposed(views)
        for i, v in enumerate(views):
            if v.axis != 1:
                continue
            for r in got[i]:
                off = _across(r, v.centre, scale, v.kind)
                same = next(
                    (sl for sl in slots
                     if abs(sl[0] - r.x0) <= 1.0
                     and all(u is not v for u, _q in sl[1])
                     and abs(_across(sl[1][0][1], sl[1][0][0].centre, scale,
                                     sl[1][0][0].kind) - off) <= 1.0),
                    None)
                if same is not None:
                    same[1].append((v, r))
                else:
                    slots.append([r.x0, [(v, r)], None])

        for i, v in enumerate(views):
            if v.axis != 2:
                continue
            for r in got[i]:
                lo, hi = _span(r, v, scale)
                free = [sl for sl in slots
                        if abs(sl[0] - r.x0) <= 1.0 and sl[2] is None
                        and _draws(sl[1], lo, hi, opposed)]
                if free:
                    free[0][2] = (v, r)
                else:
                    slots.append([r.x0, [], (v, r)])
        slots.sort(key=lambda sl: sl[0])

        # More outlines than the schedule counts means the set is not this
        # part's alone: another plate of the same size is drawn in the same
        # view, or the match caught something that is not a part. Which of
        # them to keep is a guess, and a guess here invents steel - C11's
        # F50 is scheduled once and collected two stations. So the whole set
        # is declined and the part stays where a reviewer can see it.
        # One way out of that, and only one: the views that read across the
        # width are the views that *count* - each draws one outline per piece
        # and each outline opens a slot. A depth outline does not count
        # anything; it is matched into a slot already open, and only opens one
        # of its own when it finds none free. So a slot no counting view
        # drew is an outline that found no partner, and where dropping those
        # leaves exactly the scheduled quantity, they are the strangers.
        #
        # C11 is the case. F54 is a 10 x 110 x 206 plate, four of them, each
        # drawn in the plan and in the underside. P16 is a 10 x 206 x 216 cap
        # whose elevation outline is also 10 x 206 - the same strip, read in
        # the one view that cannot tell them apart - and counting it as a
        # fifth F54 declined all four.
        qty = part.quantity_per_assembly
        if qty and len(slots) > qty:
            counted = [sl for sl in slots if sl[1]]
            if len(counted) == qty:
                slots = counted
            else:
                report[part.part_mark] = {
                    "status": "NOT_PLACED",
                    "turn": turn.name,
                    "why": (f"{len(slots)} outlines drawn against a scheduled "
                            f"quantity of {qty}, {len(counted)} of them in a "
                            f"view that counts pieces"),
                }
                continue

        locs, labels, notes, axes, bases = [], [], [], [], []
        rows = [c for c in (chains or ()) if c is not None] or [chain]
        for i, (x0, wide, deep) in enumerate(slots):
            # The row that has a tick at this outline, not the first row on the
            # sheet. See ``chain_at``: reading C10's middle F7 off a row whose
            # nearest tick is 500 mm away put it 500 mm from where the sheet
            # prints it, on a row of its own, at exactly that x.
            x_mm, basis = (chain_at(rows, x0) or chain).to_mm(x0)
            if x_mm is None:
                continue
            x_mm += lead
            y_mm = (_across(wide[0][1], wide[0][0].centre, scale,
                            wide[0][0].kind) if wide else 0.0)
            z_mm = (_across(deep[1], deep[0].centre, scale, deep[0].kind)
                    if deep else 0.0)
            drawn = [v.kind.lower() for v, _r in wide]
            if deep is not None:
                drawn.append(deep[0].kind.lower())
            locs.append((_mm(x_mm), _mm(y_mm), _mm(z_mm)))
            labels.append(f"{part.part_mark}-{i + 1:02d}")
            axes.append((axis, ref))
            notes.append(
                f"x from ordinate chain ({basis}); turned {turn.name} from "
                f"the outline drawn in the {' and the '.join(drawn)}"
                + ("" if wide and deep else
                   "; not drawn in a view across it, so centred on the "
                   "member centreline by convention")
            )
            bases.append(basis)
        if not locs:
            continue

        # An instance a view does not draw takes the offset its own drawn
        # siblings agree on, rather than the centreline. Six of B35's seven
        # F46 are the same plate on the same side of the web, 80 mm off it;
        # the plan draws four of them and centring the other two put two
        # plates where there is no plate. Only where the siblings agree -
        # a pair either side of a web disagree by design, and there the
        # convention is the centreline and the note says so.
        def _has(sl, j):
            return bool(sl[1]) if j == 1 else sl[2] is not None

        for k in range(len(slots)):
            for j in (1, 2):
                if _has(slots[k], j):
                    continue
                agreed = {round(locs[m][j], 1) for m in range(len(slots))
                          if _has(slots[m], j)}
                if len(agreed) != 1:
                    continue
                v = agreed.pop()
                if abs(v) < 1e-9:
                    continue
                locs[k] = tuple(v if a == j else locs[k][a] for a in range(3))
                notes[k] = notes[k].replace(
                    "so centred on the member centreline by convention",
                    f"so the offset its drawn instances agree on is used "
                    f"({v:g} mm)")

        # Outlines the rectangle search missed, recovered from the part marks.
        # An identical pair of plates cannot be told apart by size - B35's F46
        # and F59 are both 10 x 170 x 286, so every rectangle matched both and
        # the qty-1 plate collected the qty-7 plate's stations. The mark says
        # which. It is drawn beside its plate at a fixed offset, so the offset is
        # solved against the outlines that *were* found and then used to place
        # the marks that have none.
        # From the plan only, which is the view it was written against and
        # the view where instances are countable. Let loose on an elevation
        # it solved the mark-to-outline offset against outlines that are one
        # per station rather than one per piece, and put fifteen of K324's
        # thirty P1468 cleats at stations between 66 and 248 mm from any
        # real one - beside fourteen it had already read to a tenth of a
        # millimetre. Padding the rest at the origin says less and is true.
        plan_i = next((i for i, v in enumerate(views) if v.kind == "PLAN"), None)
        if plan_i is not None and len(got[plan_i]) > 1:
            locs, labels, notes, axes, bases = _instances_from_marks(
                part, texts, views[plan_i].bbox, got[plan_i], locs, labels,
                notes, axes, bases, chain, scale, lead, axis, ref,
                member_length,
            )
        # Finding fewer outlines than the schedule counts means instances are
        # hidden, coincident or drawn only in a view this pass did not read. The
        # ones found may well be right, but the set is incomplete, so it is not
        # called validated - a part silently short of its own quantity is worse
        # than one still marked unresolved.
        complete = qty is None or len(locs) == qty
        if not complete and qty and len(locs) < qty:
            # Place the instances that were found and keep the rest. Dropping the
            # ones whose outline is not drawn would quietly shrink the assembly -
            # a part missing from a fabrication model is a worse error than one
            # sitting at the datum with its position openly unresolved.
            prior = list(part.instance_placements or [])
            for k in range(len(locs), qty):
                locs.append(prior[k] if k < len(prior) else (0.0, 0.0, 0.0))
                labels.append(f"{part.part_mark}-{k + 1:02d}")
                axes.append((axis, ref))
                notes.append("along-member position UNRESOLVED: no outline for "
                             "this instance in any long view")
        part.instance_placements = locs
        part.instance_labels = labels
        part.instance_notes = notes
        part.instance_axes = axes
        if complete:
            part.placement_status = "VALIDATED_FROM_ORDINATE_CHAIN"
            part.nc_block_reasons = [
                r for r in (part.nc_block_reasons or [])
                if not r.startswith("PART_PLACEMENT_")
            ]
        else:
            part.placement_status = "PARTIAL_FROM_ORDINATE_CHAIN"
        outlines = {names.get(v.kind, v.kind.lower()): len(got[i])
                    for i, v in enumerate(views)}
        outlines.setdefault("plan", 0)
        outlines.setdefault("elevation", 0)
        outlines["stations"] = len(slots)
        report[part.part_mark] = {
            "instances": len(locs),
            "placements": locs,
            "basis": sorted(set(bases)),
            "turn": turn.name,
            "outlines": outlines,
            "expected_qty": qty,
            "complete": complete,
        }
    return report


ANGLE_RE = __import__("re").compile(r"(\d+(?:[.,]\d+)?)\s*°")
END_CUT_SQUARE_TOL_DEG = 0.2


def end_cut_from_drawing(texts, length_mm: float, depth_mm: float,
                         lines=None, scale: float | None = None,
                         elevation_bbox=None, tol_mm: float = 1.0) -> dict | None:
    """Read a raked end off the drawing, two independent ways, and agree them.

    A shortened elevation cannot be measured, but the sheet states the cut twice
    over and both statements are exact:

      * the pair of end ordinates - C1 prints 5747 and 5785 against a 230 deep
        section, so the run is 38 over 230 and the cut is atan(38/230) off square;
      * the angle callout beside the cut - 80.5 deg to the member axis, which is
        the same 9.5 deg off square.

    Neither is trusted alone. Where both are present they must agree, and the
    disagreement between them is reported as the precision of the result: the
    ordinates are printed rounded, so they are worth about a tenth of a degree.
    """
    import math

    # Both ordinates have to lie *at the end*, not merely be large. A rake steep
    # enough to matter still runs less than about a section depth and a half, so
    # that is the window - without it C1's intermediate 3315 pairs with 5785 and
    # reports an 85 degree cut.
    reach = max(depth_mm * 1.5, tol_mm) if depth_mm else tol_mm
    ends = sorted({
        v for v in (_as_float(t.text) for t in texts)
        if v is not None and length_mm - reach <= v <= length_mm + tol_mm
    })
    by_ordinate = None
    if len(ends) >= 2 and depth_mm:
        run = ends[-1] - ends[0]
        if run > tol_mm:
            by_ordinate = math.degrees(math.atan2(run, depth_mm))

    by_angle = None
    for t in texts:
        m = ANGLE_RE.search(t.text)
        if not m:
            continue
        try:
            a = float(m.group(1).replace(",", "."))
        except ValueError:
            continue
        if 30.0 <= a < 90.0:
            by_angle = 90.0 - a
            break

    angle = by_ordinate if by_ordinate is not None else by_angle
    if angle is None or angle <= END_CUT_SQUARE_TOL_DEG:
        return None
    # A cut has to be bound to the drawn shape, never inferred from numerals
    # alone. Two values near the end of the member are not evidence of a rake -
    # on B22 the nearest pair are feature dimensions, 5498 and 5613, and reading
    # them as end ordinates invented a 40.8 degree mitre on a square-cut beam.
    # So the angle must be corroborated: either the sheet states it outright, or
    # the end is actually drawn on the slant.
    if by_ordinate is not None and by_angle is not None:
        if abs(by_ordinate - by_angle) > END_CUT_AGREE_TOL_DEG:
            return None
    elif not _end_is_drawn_raked(lines, angle, scale, depth_mm, elevation_bbox):
        return None
    run = math.tan(math.radians(angle)) * depth_mm
    nx, nz = depth_mm, -run
    n = math.hypot(nx, nz)
    parts = []
    if by_ordinate is not None:
        parts.append(f"end ordinates {ends[0]:g} and {ends[-1]:g} over depth {depth_mm:g}"
                     f" -> {by_ordinate:.3f} deg")
    if by_angle is not None:
        parts.append(f"angle callout -> {by_angle:.3f} deg")
    return {
        "end": "FINISH",
        "normal": (round(nx / n, 6), 0.0, round(nz / n, 6)),
        "x_at_centre": round(length_mm - run / 2.0, 3),
        "angle_deg": round(angle, 3),
        "agreement_deg": (round(abs(by_ordinate - by_angle), 3)
                          if (by_ordinate is not None and by_angle is not None) else None),
        "evidence": "; ".join(parts),
    }


def _as_float(raw: str):
    raw = raw.strip().replace(",", ".")
    try:
        return float(raw)
    except ValueError:
        return None


END_CUT_AGREE_TOL_DEG = 0.5


def _end_is_drawn_raked(lines, angle_deg: float, scale: float | None,
                        depth_mm: float, elevation_bbox=None,
                        tol_deg: float = 1.5) -> bool:
    """Is there actually a slanted edge at the member end, at this angle?

    The corroboration of last resort, and the one that keeps a cut tied to the
    drawing rather than to arithmetic on numerals. A genuine rake is a line: it
    runs at the derived angle off vertical and is about a section depth long
    measured along the slope. If nothing like that is drawn, the member is cut
    square whatever the nearby dimensions happen to read.
    """
    import math

    if not scale or not depth_mm:
        return False
    want = math.radians(angle_deg)
    want_len = depth_mm / max(math.cos(want), 1e-6)
    x0v, y0v, x1v, y1v = elevation_bbox or (-1e9, -1e9, 1e9, 1e9)
    for L in lines:
        dx, dy = L.x1 - L.x0, L.y1 - L.y0
        if abs(dx) < 0.4 or abs(dy) < 0.4:
            continue                                  # axis aligned: not a rake
        xm, ym = (L.x0 + L.x1) / 2.0, (L.y0 + L.y1) / 2.0
        if not (x0v - 5 <= xm <= x1v + 5 and y0v - 5 <= ym <= y1v + 5):
            continue
        got = math.degrees(math.atan2(abs(dx), abs(dy)))    # off vertical
        if abs(got - angle_deg) > tol_deg:
            continue
        if abs(math.hypot(dx, dy) / scale - want_len) <= max(3.0, want_len * 0.05):
            return True
    return False


FLANGE_EDGE_TOL_PT = 0.6
HOLE_DIA_RANGE_MM = (8.0, 60.0)


def flange_stations_from_elevation(lines, band, scale: float, tf: float, chain,
                                   pair_tol_mm: float = 1.5) -> dict:
    """Which flange each hole goes through, read off the elevation.

    A plan view sees both flanges square on and draws them on top of each other,
    so it cannot say whether a hole is through the top or the bottom - B22 has no
    view from underneath, and every one of its flange holes came out of the plan
    as a candidate. The elevation does say, plainly: the flange is edge-on there,
    so a hole through it is drawn as two short vertical lines spanning exactly
    that flange's thickness, a diameter apart. Which band they sit in is the
    answer.

    Returns ``{"o": [station_mm, ...], "u": [...]}``.
    """
    out: dict[str, list[float]] = {"o": [], "u": []}
    if not (band and scale and tf and chain):
        return out
    _x0, y_top, _x1, y_bot = band
    spans = {
        "o": (y_top, y_top + tf * scale),
        "u": (y_bot - tf * scale, y_bot),
    }
    for face, (lo, hi) in spans.items():
        edges = []
        for L in lines:
            if abs(L.x0 - L.x1) > 0.4:
                continue
            a, b = sorted((L.y0, L.y1))
            if abs(a - lo) <= FLANGE_EDGE_TOL_PT and abs(b - hi) <= FLANGE_EDGE_TOL_PT:
                edges.append(round((L.x0 + L.x1) / 2.0, 2))
        edges = sorted(set(edges))
        # Two edges a hole's width apart are one bore. Anything else on this band
        # is the section's own outline or a cut, and is left alone.
        used = set()
        for i, a in enumerate(edges):
            if a in used:
                continue
            for b in edges[i + 1:]:
                gap = (b - a) / scale
                if gap < HOLE_DIA_RANGE_MM[0]:
                    continue
                if gap > HOLE_DIA_RANGE_MM[1]:
                    break
                mm, _basis = chain.to_mm((a + b) / 2.0)
                if mm is not None:
                    out[face].append(round(mm, 2))
                used.add(a)
                used.add(b)
                break
    return out


def apply_flange_faces(holes, stations: dict, tol_mm: float = 2.5) -> int:
    """Set each flange hole's face from the station the elevation drew it at."""
    fixed = 0
    for h in holes:
        if h.face not in ("o", "u") or h.x_mm is None:
            continue
        hit = None
        for face, xs in stations.items():
            for x in xs:
                if abs(float(h.x_mm) - x) <= tol_mm:
                    hit = face
                    break
            if hit:
                break
        if hit is None or hit == h.face:
            continue
        h.face = hit
        h.block_reason = None
        if h.evidence:
            h.evidence.note = (
                (h.evidence.note or "")
                + "; flange decided by the edge-on pair in the elevation"
            ).strip("; ")
        fixed += 1
    return fixed


MARK_OFFSET_WINDOW_PT = 320.0
MARK_HIT_TOL_PT = 4.0


def _instances_from_marks(part, texts, plan_bbox, p_rects, locs, labels, notes,
                          axes, bases, chain, scale, lead, axis, ref,
                          member_length):
    """Add the instances whose outline was not found, located by their mark.

    Only ever *adds*, and only up to the scheduled quantity. The offset between
    a mark and its outline is solved from the pairs that did match rather than
    assumed, and a station is accepted only if it lands on the member - the same
    marks read with the offset one station out put B35's last plate at 12785 on
    an 11570 beam, which is how the sign was settled.
    """
    qty = part.quantity_per_assembly
    if not qty or len(locs) >= qty or not p_rects or plan_bbox is None:
        return locs, labels, notes, axes, bases
    mark = (part.part_mark or "").strip()
    if not mark:
        return locs, labels, notes, axes, bases


    # The marks spread wider than the box cut around the view's geometry - B35
    # labels its last F46 178 pt outside the plan bbox, and a tight window lost
    # that plate and left its two bolts on the member. The real guard is not a
    # page window but that the station lands on the member, checked below.
    marks = _marks_in(texts, mark, plan_bbox, pad_x=600.0, pad_y=200.0)
    if len(marks) < 2:
        return locs, labels, notes, axes, bases

    centres = sorted((r.x0 + r.x1) / 2.0 for r in p_rects)
    offsets = []
    for m in marks:
        near = min(centres, key=lambda c: abs(c - m))
        if abs(near - m) <= MARK_OFFSET_WINDOW_PT:
            offsets.append(near - m)
    if len(offsets) < 3:
        return locs, labels, notes, axes, bases
    offsets.sort()
    offset = offsets[len(offsets) // 2]

    half = (p_rects[0].x1 - p_rects[0].x0) / 2.0
    known = {round(v[0], 1) for v in locs}
    added = 0
    for m in marks:
        if len(locs) + 0 >= qty:
            break
        page_c = m + offset
        if any(abs(page_c - c) <= MARK_HIT_TOL_PT for c in centres):
            continue                      # this one already has its outline
        x_mm, basis = chain.to_mm(page_c - half)
        if x_mm is None:
            continue
        x_mm += lead
        if not (-1.0 <= x_mm <= (member_length or 0.0) + 1.0):
            continue                      # off the end: the offset, not a plate
        if any(abs(x_mm - k) <= 2.0 for k in known):
            continue
        known.add(round(x_mm, 1))
        ref_loc = locs[0]
        locs.append((round(x_mm, 2), ref_loc[1], ref_loc[2]))
        labels.append(f"{part.part_mark}-{len(locs):02d}")
        axes.append((axis, ref))
        notes.append(
            f"x from ordinate chain ({basis}) via the part mark, its outline not "
            f"found in the plan; across and through the depth taken from the "
            f"instances that were drawn")
        bases.append(basis)
        added += 1
    if added:
        order = sorted(range(len(locs)), key=lambda i: locs[i][0])
        locs = [locs[i] for i in order]
        notes = [notes[i] for i in order]
        axes = [axes[i] for i in order]
        bases = [bases[i] for i in order]
        labels = [f"{part.part_mark}-{i + 1:02d}" for i in range(len(locs))]
    return locs, labels, notes, axes, bases


def _marks_in(texts, mark: str, bbox, pad_x: float = 120.0,
              pad_y: float = 200.0) -> list[float]:
    """Page x of every occurrence of this part mark inside a view."""
    if bbox is None or not mark:
        return []
    x0, y0, x1, y1 = bbox
    return sorted(
        t.cx for t in texts
        if t.text.strip() == mark
        and x0 - pad_x <= t.cx <= x1 + pad_x
        and y0 - pad_y <= t.cy <= y1 + pad_y
    )


def _same_size(a, b, tol: float = 1.2) -> bool:
    def dims(q):
        return (float(q.thickness_mm or 0.0), float(q.width_mm or 0.0),
                float(q.manufacturing_length_mm or 0.0))
    return all(abs(u - v) <= tol for u, v in zip(dims(a), dims(b)))


def _claimed_by_another(part, assembly, texts, plan_bbox, scale) -> bool:
    """Do this plate's outlines in the plan actually belong to a twin of it?

    Only ever fires when another plate is the same size *and* is marked in that
    view while this one is not. Where neither is marked, or both are, nothing is
    decided here and both go on to be placed as before - a rule that guesses
    between twins is worse than one that declines to.
    """
    mine = _marks_in(texts, part.part_mark, plan_bbox)
    if mine:
        return False
    for _asm, other in [(assembly, q) for q in assembly.parts]:
        if other is part or other.part_type != "PLATE":
            continue
        if not _same_size(part, other):
            continue
        if _marks_in(texts, other.part_mark, plan_bbox):
            return True
    return False


def _rects_owned_by(part, assembly, texts, plan_bbox, p_rects, scale):
    """Keep only the outlines this plate's own marks point at.

    Where twins are *both* marked in the view - B26 labels F46 and F59 across the
    same plan - declining to choose leaves each claiming all of them, and the
    qty-2 plate ends up with four instances. Each outline is therefore given to
    the nearest mark rather than to every part of that size. The mark-to-outline
    offset is one drawing convention, so it is solved once over all the twins
    together and then applied.

    Returns None when there is nothing to decide, and the caller keeps what it
    had.
    """
    if not p_rects or plan_bbox is None:
        return None
    family = [q for q in assembly.parts
              if q.part_type == "PLATE" and (q is part or _same_size(part, q))]
    if len(family) < 2:
        return None
    marks: list[tuple[str, float]] = []
    for q in family:
        for cx in _marks_in(texts, q.part_mark, plan_bbox, pad_x=600.0):
            marks.append((q.part_mark, cx))
    if not marks or len({m for m, _ in marks}) < 2:
        return None

    centres = [((r.x0 + r.x1) / 2.0, r) for r in p_rects]
    offs = []
    for c, _r in centres:
        near = min(marks, key=lambda m: abs(m[1] - c))
        offs.append(c - near[1])
    offs.sort()
    offset = offs[len(offs) // 2]

    mine = []
    for c, r in centres:
        owner = min(marks, key=lambda m: abs((m[1] + offset) - c))
        if owner[0] == part.part_mark:
            mine.append(r)
    return mine
