"""Holes on a member sheet: the drawn mark says where across, the printed
station says where along.

Until this existed nothing read a hole on a rolled member at all. The flat
reader handles a plate drawn on its own sheet and refuses a beam, correctly -
a beam is not one view of one outline - so a member arrived in the model with
its section, its grade, its length and its end cuts, and no holes whatever.
That is 797 holes in this corpus and almost every one of them on a member.

Three things make a member different from a flat, and each decides a step:

**The views are shortened.** Every member elevation here is drawn with length
taken out of the middle - M1063 is 5,208 mm drawn across 832 points, which at
its own scale is 2,349 mm. So a station may not be measured along the view at
all, at any scale, and the printed dimension is the only honest source. What
is measured is the position *across* the member, which no break touches.

**The sheet prints the stations as ordinates**, a row of figures under the
view with one tick on the dimension line per figure. The figure is set a
fixed distance to the left of the tick it belongs to - 11.4 points on every
sheet in this corpus - so pairing them needs no guesswork: the offset is
measured from the row itself, and a row whose figures do not all share one
offset is not an ordinate row and is dropped.

**The scale is not printed, and is not assumed.** It comes from the section:
the elevation stands exactly the section's depth, the plan exactly its width,
the inset lines exactly a flange and a web thickness. Four independent
measurements of one number, which is why a scale is only accepted when two of
them agree - and why reading a member needed the section tables first.

The hole's size is not measured. These marks are plotted at one size whatever
the hole is - M4020's twenty-two millimetre holes and M1063's are both drawn
8.1 points across at different scales - so the diameter is taken from the
sheet's own note, "ALL HOLES: 22.0 Dia. UNO", and a hole that note does not
cover is left without one rather than given a measured guess.
"""

from __future__ import annotations

import collections
import re

#: The colour a hole mark is filled with. Every one of the 661 marks in this
#: corpus is this exact green, and nothing else on these sheets is.
GREEN = (0.329, 0.925, 0.329)
COLOUR_TOL = 0.02

#: A horizontal line this long, in points, is a member edge rather than a
#: dimension line, a leader or a rule in the title block.
EDGE_PT = 60.0

#: Two horizontal lines this close in y are one edge drawn twice.
ROW_TOL_PT = 0.5

#: How much of its length two edges must share before they are taken to be
#: edges of the same member. Not their endpoints: a bevelled member's outer
#: edges run past its inner lines - on M4036 by twelve points - and matching
#: ends split one elevation across two groups, which cost that sheet its
#: scale and all four of its holes.
SAME_EXTENT_FRACTION = 0.85

#: How closely two independently implied scales must agree. Half a percent is
#: already most of the rounding on a catalogued dimension read off a view a
#: few points tall.
SCALE_TOL = 0.006

#: How closely a band's height must match a section dimension at the settled
#: scale before the band is called that face.
BAND_TOL = 0.025

#: A mark smaller than this is a dimension tick, not a hole. The ticks are the
#: same green and the same shape, and there are more of them than there are
#: holes - they are what marks each ordinate on the dimension line.
DOT_MIN_PT = 2.0
TICK_MAX_PT = 2.0

#: A hole on the face you are not looking at is drawn as a centre cross -
#: four short green strokes with a gap where the hole is - not as a filled
#: disc. M1073 draws six of them and the reader found none, because a cross
#: arm is longer than a tick and carries no fill, so it fell between the
#: two filters and was ignored by both.
CROSS_ARM_MIN_PT = 1.6
CROSS_ARM_MAX_PT = 12.0
CROSS_GAP_MAX_PT = 14.0
CROSS_TOL_PT = 0.6

#: Which face a cross in a given view belongs to. A disc is the face the
#: view looks at; a cross is the one behind it.
#:
#: A far face exists where there is material on the other side to drill.
#: On an I section a web hole is a through hole - one disc seen from either
#: side - so a cross in an elevation is not a hole behind the web.
#:
#: A hollow section does have a second wall, and every one of the 378
#: face-h holes in this corpus is on a hollow section or a channel, never on
#: an I. That looked like the answer and it is not, because in a hollow
#: section's elevation a cross can be **either** wall behind the one being
#: looked at: M4025's crosses at (51, 54.8) are its export's face ``u`` at
#: (51.2, 54.9) - the bottom wall - not ``h`` at all. And a hole drilled
#: straight through appears on both ``v`` and ``h`` in the export, so the
#: count cannot settle it either.
#:
#: Keyed on the profile code it scored 8 right against 14 wrong, which is
#: the same trade as not keying on it. Telling a back-wall cross from a
#: bottom-wall one needs evidence the reader does not have yet - where
#: across the view it sits, against which edge - so none is claimed and the
#: 38 face-h holes stay unread rather than wrongly placed.
FAR_FACE = {"o": "u", "u": "o"}

#: How far from its tick row an ordinate figure may sit, measured to whichever
#: end of the figure is nearer. Either end, because the figure is set below
#: the dimension line on one view and above it on the next, and the figure
#: itself is as long as it has digits. They are also staggered on a crowded
#: sheet - M4020 prints alternate figures on two lines, M4086 over four - so
#: the window takes those as well. It can be this generous because what
#: actually decides the row is the one offset that puts every figure on a
#: tick of its own, not nearness to the line.
LABEL_WINDOW_PT = 45.0

#: How far from its tick a figure may be set and still belong to it.
MAX_OFFSET_PT = 40.0

#: How close a hole has to stand to a labelled station to take it. The hole
#: and its ordinate tick are drawn from the same coordinate, so this is
#: plotting noise and nothing else.
STATION_TOL_PT = 1.5

#: How far under the sheet's general hole note a mark has to plot before it
#: is taken to be a different hole rather than the same one drawn loosely.
#: Across this corpus a 22 plots between 22.00 and 25.11 and an 18 between
#: 18.00 and 18.80 - never under, and the two never overlap - so the band
#: that separates them is wide and the choice is not a close one.
UNO_UNDERSIZE = 0.93

#: A mark is never drawn smaller than the hole, so a measurement is an upper
#: bound on it. This is how much over the measurement a catalogued size may
#: still sit and be taken as the one meant.
MARK_SLACK = 1.02

_NUMBER = re.compile(r"^\d+(?:\.\d+)?$")


def _is_green(colour) -> bool:
    return (colour is not None
            and all(abs(a - b) < COLOUR_TOL for a, b in zip(colour, GREEN)))


# --------------------------------------------------------------------------
# the drawn member


def edge_rows(page) -> list[tuple[float, float, float]]:
    """Every long horizontal black line, as (y, x_left, x_right).

    Black only, for the same reason the bevel reader takes black only: the
    dimension lines and the leaders are drawn in grey and several of them are
    long and horizontal.
    """
    rows: dict[float, list[float]] = collections.defaultdict(list)
    for item in page.get_drawings():
        if item.get("color") != (0.0, 0.0, 0.0):
            continue
        for shape in item["items"]:
            if shape[0] != "l":
                continue
            a, b = shape[1], shape[2]
            if abs(a.y - b.y) >= 0.4 or abs(b.x - a.x) <= EDGE_PT:
                continue
            key = next((k for k in rows if abs(k - a.y) < ROW_TOL_PT), a.y)
            rows[key] += [min(a.x, b.x), max(a.x, b.x)]
    return sorted((y, min(xs), max(xs)) for y, xs in rows.items())


def families(rows) -> list[list[tuple[float, float, float]]]:
    """Rows grouped by the two ends they run between.

    One member's views all span the same x, because they are the same member
    drawn from different sides. The title block's rules span a different one,
    and that is what separates them - no assumption about where on the sheet
    the part is drawn.
    """
    out: list[list] = []
    for row in rows:
        for group in out:
            if _shares_length(group[0], row):
                group.append(row)
                break
        else:
            out.append([row])
    out.sort(key=lambda g: (-len(g), -(g[0][2] - g[0][1])))
    return out


def _shares_length(a, b) -> bool:
    """Do these two edges run along the same stretch of the sheet?

    Both ways round, so that a short rule inside a long one is not swept in
    with it: the title block's full-width lines overlap the member's entirely
    and are not the member.
    """
    overlap = min(a[2], b[2]) - max(a[1], b[1])
    longer = max(a[2] - a[1], b[2] - b[1])
    return overlap > 0 and overlap >= SAME_EXTENT_FRACTION * longer


def _dimensions(profile) -> list[tuple[float, str]]:
    """The section's own dimensions, each a yardstick for the scale."""
    out = []
    for value, what in ((getattr(profile, "depth_mm", None), "depth"),
                        (getattr(profile, "width_mm", None), "width"),
                        (getattr(profile, "flange_thickness_mm", None),
                         "flange"),
                        (getattr(profile, "web_thickness_mm", None), "web"),
                        (getattr(profile, "thickness_mm", None), "wall")):
        if value and value > 0:
            out.append((float(value), what))
    return out


#: Two printed stations have to stand this far apart, on the member and on
#: the page, before the gap between them is worth measuring a scale on. Each
#: figure is rounded to the millimetre and each tick is drawn to within a
#: fraction of a point, so a short gap carries all of that as error - and the
#: error is one-sided here, because this reading is used as a floor. M4053 is
#: drawn at 0.189 pt/mm and a pair of its ordinates 84 mm apart reads 0.1992,
#: which would have ruled the true scale out and did.
SCALE_SPAN_MM = 60.0
SCALE_SPAN_PT = 40.0


def scale_from_stations(printed) -> float | None:
    """Points per millimetre, from the issuer's own figures.

    Two ordinates on one view are a ruler: the page distance between their
    ticks against the difference of the numbers printed on them. The catch is
    the break - a pair with length taken out between them reads short - and
    the answer to it is that a break can only ever shorten. Every pair that
    does not cross one reads the same true scale, and every pair that does
    reads less, so the largest ratio is the scale and the rest are evidence
    of where the view was cut.

    This is the drawing stating its own scale, which is why it is taken over
    the section standing in the views: that reading is a measurement of a few
    points and this one is a measurement of hundreds.
    """
    ratios = []
    for i, (x1, v1) in enumerate(printed):
        for x2, v2 in printed[i + 1:]:
            if abs(v2 - v1) < SCALE_SPAN_MM or abs(x2 - x1) < SCALE_SPAN_PT:
                continue
            ratios.append(abs(x2 - x1) / abs(v2 - v1))
    if not ratios:
        return None
    ratios.sort()
    top = ratios[-1]
    # The largest alone would take any one mis-paired figure at its word.
    # The value is the biggest group that agrees with the largest.
    agree = [r for r in ratios if r >= top * (1 - 2 * SCALE_TOL)]
    return sum(agree) / len(agree)


#: How much below the printed stations' reading a scale may fall. A break can
#: only shorten a view, so no pair of ordinates can read larger than the true
#: scale - but each figure is rounded, and over a short pair that rounding is
#: worth a percent or two.
PRINTED_SLACK = 0.03


def scale_candidates(group, profile, expect: float | None = None
                     ) -> list[tuple[float, list[str]]]:
    """Every scale the section standing in these views could be read at,
    best supported first.

    Each gap between two of the member's edges is some dimension of the
    section - the whole depth, the whole width, a flange, a web - and each
    reading gives a scale. A scale is only a candidate when two *different*
    dimensions agree on it, because a single gap matching a single dimension
    is a coincidence waiting to happen and a sheet of several views offers a
    great many gaps.

    More than one can survive that, which is why this returns a list rather
    than an answer. M4036 carries a pair of edges reading 0.653 pt/mm as
    convincingly as the right pair reads 0.354, and nothing inside the
    section can choose between them; what settles it is that the views the
    wrong one implies sit edge to edge, and two views of a member are drawn
    apart.

    Where the sheet's own ordinates have been read they put a floor under
    all of this: a break can only ever shorten a view, so no scale below
    what the printed stations already demonstrate can be right.
    """
    dims = _dimensions(profile)
    if len(dims) < 2:
        return []
    ys = [r[0] for r in group]
    claims = []
    for i, top in enumerate(ys):
        for bottom in ys[i + 1:]:
            height = bottom - top
            if height < 0.5:
                continue
            for value, what in dims:
                s = height / value
                if 0.02 <= s <= 3.0:
                    claims.append((s, what, height))
    if expect:
        claims = [c for c in claims if c[0] >= expect * (1 - PRINTED_SLACK)]
    ranked = {}
    for s, _what, _h in claims:
        agree = [c for c in claims if abs(c[0] - s) <= SCALE_TOL * s]
        kinds = {c[1] for c in agree}
        if len(kinds) < 2:
            continue
        # The tallest agreeing gap settles the value: it is the same half
        # point of plotting noise spread over the most millimetres.
        tallest = max(agree, key=lambda c: c[2])
        rank = (len(kinds), len(agree), tallest[2])
        ranked[round(tallest[0], 6)] = (rank, tallest[0], sorted(kinds))
    return [(v[1], v[2]) for v in sorted(ranked.values(), reverse=True)]


def bands(group, scale: float, profile) -> list[dict]:
    """The member's views, each as a face and the two edges that bound it.

    A view is a pair of the member's edges standing exactly one section
    dimension apart. Which dimension says which view: the depth is the
    elevation, looking at the web; the width is a flange seen in plan.

    Where depth and width are the same - a square hollow section, a universal
    column - the heights cannot tell them apart and the lines inside do. The
    elevation carries a flange thickness in from each outer edge; the plan
    carries the web down the middle of it. One is a pair of lines near the
    edges and the other a pair near the centre, and they are never confused.
    """
    depth = getattr(profile, "depth_mm", None)
    width = getattr(profile, "width_mm", None)
    ys = [r[0] for r in group]
    found = []
    for i, top in enumerate(ys):
        for bottom in ys[i + 1:]:
            height = bottom - top
            kinds = []
            if depth and abs(height - depth * scale) <= BAND_TOL * height:
                kinds.append("WEB")
            if width and abs(height - width * scale) <= BAND_TOL * height:
                kinds.append("FLANGE")
            if not kinds:
                continue
            inner = [y for y in ys if top + 0.2 < y < bottom - 0.2]
            found.append({"top": top, "bottom": bottom, "height": height,
                          "kinds": kinds, "inner": inner})
    # Nested pairs: (top, bottom) and (top, an inner line) can both match when
    # depth and width are close. The outermost wins, and anything it swallows
    # is one of its own inside lines.
    found.sort(key=lambda b: (b["top"], -b["height"]))
    kept: list[dict] = []
    for band in found:
        if any(k["top"] <= band["top"] and band["bottom"] <= k["bottom"]
               for k in kept):
            continue
        kept.append(band)
    for band in kept:
        band["kind"] = _kind_of(band)
    return [b for b in kept if b["kind"]]


#: Two views of one member are drawn apart from each other. Less of a gap
#: than this and they are not two views - they are one wrong reading cut in
#: two at a line that happens to lie inside it.
VIEW_GAP_PT = 4.0


def _touching(found) -> bool:
    """Do any two of these views share an edge?

    They never do on a real sheet, so a set that does is the tell that the
    scale was read wrong. It is what separates M4036's two candidate scales,
    which the section alone cannot: the wrong one splits one elevation into
    an elevation and a plan meeting along the line between them.
    """
    edges = sorted((b["top"], b["bottom"]) for b in found)
    return any(b[0] - a[1] < VIEW_GAP_PT for a, b in zip(edges, edges[1:]))


def _kind_of(band) -> str:
    """WEB, FLANGE, or neither, from the lines inside the band.

    Where the depth and the width differ the height has already decided and
    this only confirms it. Where they do not - a square hollow section, a
    universal column - the lines inside are the evidence: an elevation shows
    a flange thickness in from each edge, a plan shows the web down the
    middle.

    A hollow section shows both, and that is not a failure to decide: all
    four of its faces really are alike, and no measurement of the section can
    say which view is which. It is left open here and settled by where on the
    sheet the view is drawn.
    """
    if len(band["kinds"]) == 1:
        return band["kinds"][0]
    inner = band["inner"]
    if not inner:
        return "EITHER"
    height = band["height"]
    # Where each inside line sits, as a fraction of the way across the view.
    across = [min(y - band["top"], band["bottom"] - y) / height for y in inner]
    at_edge = any(a < 0.25 for a in across)
    at_middle = any(a > 0.35 for a in across)
    if at_edge and not at_middle:
        return "WEB"
    if at_middle and not at_edge:
        return "FLANGE"
    return "EITHER"


def faces(kept, code: str | None, rows=()) -> list[dict]:
    """A DSTV face for each view, from where it is drawn.

    The elevation is the face the sheet looks at straight on. A plan drawn
    above it is the top flange and one drawn below it is the bottom - which
    is the projection these sheets are drawn in, checked against the exports
    rather than assumed from a convention.
    """
    from .dstv_faces import faces_of

    allowed = set(faces_of(code)) or {"v", "o", "u", "h"}
    webs = [b for b in kept if b["kind"] == "WEB"]
    if not webs:
        # A hollow section, whose four faces are alike. Which view is the
        # elevation is then a question about the sheet rather than about the
        # steel, and the sheet answers it the same way every time: the
        # elevation is drawn lowest and the plans above it. M4021's ten holes
        # are all in its upper view and all of them come out right read as a
        # plan - and all ten come out mirrored, 160.5 for 39.5, read as an
        # elevation, which is a column bolted on the wrong side.
        lowest = max((b for b in kept if b["kind"] == "EITHER"),
                     key=lambda b: b["bottom"], default=None)
        if lowest is not None:
            lowest["kind"] = "WEB"
            webs = [lowest]
    out = []
    for band in kept:
        if band["kind"] == "WEB":
            band["face"] = "v"
        elif webs:
            above = band["bottom"] <= min(w["top"] for w in webs) + 1.0
            band["face"] = "o" if above else "u"
        else:
            # A plan and no elevation to place it against. The member's other
            # edges still say which side of it the view sits on, which is the
            # same evidence one step further back: M4091's elevation is on the
            # sheet, drawn below its plan, with only its flange lines long
            # enough to be found. The plan is above them and is the top one.
            band["face"] = _side_of(band, rows)
        if band["face"] in allowed:
            out.append(band)
    return out


def _side_of(band, rows) -> str | None:
    """Top flange or bottom, from where the member's other edges lie."""
    below = sum(1 for r in rows if r[0] > band["bottom"] + VIEW_GAP_PT)
    above = sum(1 for r in rows if r[0] < band["top"] - VIEW_GAP_PT)
    if below > above:
        return "o"
    if above > below:
        return "u"
    return None


def diameter_of(width_pt: float, scale: float, uno: float | None
                ) -> tuple[float | None, str]:
    """How big the hole is: the sheet's note, unless the mark says otherwise.

    "ALL HOLES: 22.0 Dia. UNO" is the issuer stating it, and that beats any
    measurement of a mark that is drawn a little over size. But *unless noted
    otherwise* is part of what it says, and fourteen sheets here carry a hole
    it does not cover - M4021's two eighteens among its twenty-twos. Taking
    the note for all of them puts a 22 where an 18 belongs, which on a
    machine is a hole that will not hold the bolt it was sized for.

    The mark is what catches it. It plots at the hole's size or a little
    over, never under, so a mark well under the note is a smaller hole and a
    mark at or above it is the noted one drawn loosely. The two never come
    close to meeting.
    """
    from .part_detail import catalogued_diameter

    measured = width_pt / scale
    if uno and measured >= uno * UNO_UNDERSIZE:
        return float(uno), ("stated by the sheet's general hole note; the "
                            f"mark plots {measured:.2f} mm")
    snapped, how = catalogued_diameter(measured)
    if snapped and snapped <= measured * MARK_SLACK:
        return snapped, (f"the mark plots {measured:.2f} mm, under the "
                         f"sheet's note: a {snapped:g} mm hole, not one the "
                         "note covers")
    # Not the note. A mark well under it is the one case the note's own
    # "unless noted otherwise" is about, so answering with the note here
    # states the one size the evidence rules out. Nothing is claimed instead,
    # and the release gate refuses a hole with no diameter.
    return None, (
        f"the mark plots {measured:.2f} mm, which is neither the sheet's "
        f"note nor a catalogued hole - {how}; no size is claimed")


def across_mm(band, cy: float, scale: float) -> float:
    """How far across the face a mark stands, from the edge that face counts
    from.

    Not the same edge for every face, and the difference is not cosmetic: on
    M1063 it is the whole reading. Its two flange holes sit 25 and 76.6 mm
    across a 101 mm flange, and measuring from the wrong edge gives 76 and 25
    - both values, on the wrong holes, with nothing out of range to notice.
    Only the export caught it.

    On the elevation the count runs up from the bottom flange, which is how
    the front of a member is dimensioned. On a flange seen in plan it runs
    from the edge *away* from the elevation, because the view is the flange
    folded out about the edge it shares with the web: the fold reverses it.
    """
    if band["face"] == "o":
        return (cy - band["top"]) / scale
    return (band["bottom"] - cy) / scale


# --------------------------------------------------------------------------
# the printed stations


def _ticks(page) -> dict[float, list[float]]:
    """The marks on a dimension line, one per ordinate, grouped by row."""
    rows: dict[float, set] = collections.defaultdict(set)
    for item in page.get_drawings():
        if not _is_green(item.get("fill")):
            continue
        r = item["rect"]
        if r.width > TICK_MAX_PT or r.width < 0.2:
            continue
        key = next((k for k in rows if abs(k - r.y0) < 2.0), round(r.y0, 1))
        rows[key].add(round((r.x0 + r.x1) / 2.0, 2))
    return {y: sorted(xs) for y, xs in rows.items() if len(xs) >= 2}


def _figures(page) -> list[tuple[float, float, float, float]]:
    """Every figure written up the page, as (value, left, top, bottom).

    An ordinate is set turned on its side against its extension line. Reading
    the horizontal text as well would pick up the chain dimensions, the
    section sizes and the title block, none of which mark a station.

    Both ends of the box are carried because a turned figure is as long as it
    has digits, and the end that touches the dimension line is whichever one
    the sheet put there - M1063 sets one view's ordinates below the line and
    the next view's above it.
    """
    out = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            dx, dy = line["dir"]
            if not (abs(dx) < 0.02 and dy < -0.99):
                continue
            for span in line["spans"]:
                text = span["text"].strip()
                if _NUMBER.match(text):
                    bb = span["bbox"]
                    out.append((float(text), bb[0], bb[1], bb[3]))
    return out


def stations(page) -> list[tuple[float, float]]:
    """Where each printed station stands on the page, as (page x, mm).

    The figure is not written on its tick - it is set a fixed distance to the
    left of it, so that it clears the extension line. That distance is not
    guessed at and not carried in from another sheet: it is whatever makes
    the row's figures and the row's ticks line up one for one, and a row
    where no single distance does that is not an ordinate row and says
    nothing. On every sheet here it comes out at 11.4 points.
    """
    pairs = _pairings(page)
    if not pairs:
        return []
    offset = max(pairs, key=lambda o: len(pairs[o]))
    out: dict[float, float] = {}
    for x, value in pairs[offset]:
        out[round(x, 2)] = value
    return sorted(out.items())


def _pairings(page) -> dict[float, list[tuple[float, float]]]:
    """What each possible figure-to-tick distance would buy, sheet-wide.

    The distance is one number for the whole sheet, so it is settled on the
    whole sheet rather than row by row: every figure and every tick near it
    proposes one, and the proposal the most figures agree with wins. Doing it
    per row and by nearest tick instead got M4024 wrong in a way that read
    perfectly - its figure 39 stands two points to the right of the tick for
    0 and eleven to the left of its own, so nearest handed it the wrong tick,
    the row's distances disagreed, and the row carrying every station on the
    sheet was thrown away.

    Nothing here needs to know which view a row belongs to. Every view of a
    member is drawn over the same x, broken in the same places, so a station
    proved anywhere on the sheet is that station everywhere on it.
    """
    ticks = [(x, y) for y, xs in _ticks(page).items() for x in xs]
    figures = _figures(page)
    near = [(f, t) for f in figures for t in ticks
            if abs(t[0] - f[1]) < MAX_OFFSET_PT
            and min(abs(t[1] - f[2]), abs(t[1] - f[3])) < LABEL_WINDOW_PT]
    out: dict[float, list] = {}
    for offset in sorted({round(t[0] - f[1], 2) for f, t in near}):
        taken, got = set(), []
        for f, t in near:
            if abs(f[1] + offset - t[0]) >= STATION_TOL_PT:
                continue
            key = (round(t[0], 2), round(t[1], 1))
            if key in taken:
                continue            # one figure to a tick, and one only
            taken.add(key)
            got.append((t[0], f[0]))
        if len(got) >= 2:
            out[offset] = got
    return out


# --------------------------------------------------------------------------
# the holes


def marks(page) -> list[dict]:
    """The drawn hole marks: a filled green disc, big enough not to be a tick."""
    out = []
    for item in page.get_drawings():
        if not _is_green(item.get("fill")):
            continue
        if not any(shape[0] == "c" for shape in item["items"]):
            continue
        r = item["rect"]
        if r.width < DOT_MIN_PT or abs(r.width - r.height) > 1.5:
            continue
        out.append({"cx": (r.x0 + r.x1) / 2.0, "cy": (r.y0 + r.y1) / 2.0,
                    "w": r.width, "hidden": False,
                    "ink": (r.x0, r.y0, r.x1, r.y1)})
    out.sort(key=lambda d: (d["cy"], d["cx"]))
    return out


def _arm_pairs(arms):
    """Two arms of one cross, facing each other across the hole.

    Yields the midpoint of the gap and the gap itself. The gap is where the
    hole is, so it is also the only size a centre cross states.
    """
    arms = sorted(arms)
    for i, (_a0, a1) in enumerate(arms):
        for b0, _b1 in arms[i + 1:]:
            gap = b0 - a1
            if gap > CROSS_GAP_MAX_PT:
                break
            if gap >= 0:
                yield (a1 + b0) / 2.0, gap


def _grouped(items):
    """Strokes sharing a line, within the tolerance the sheet draws to."""
    out: dict[float, list] = {}
    for at, lo, hi in sorted(items):
        key = next((k for k in out if abs(k - at) <= CROSS_TOL_PT), at)
        out.setdefault(key, []).append((lo, hi))
    return out


def cross_marks(page) -> list[dict]:
    """Holes on the face the view does not look at, drawn as centre crosses.

    Four separate strokes, two across and two up, with a gap in the middle
    where the hole is. On M1073 each arm is 4.15 pt and the gap 4.17 pt.

    All four are required. A dimension tick is a single short green stroke
    and there are far more ticks on a sheet than holes, so anything less than
    a whole cross is not evidence of one.
    """
    hor, ver = [], []
    for item in page.get_drawings():
        if item.get("fill") is not None or not _is_green(item.get("color")):
            continue
        for shape in item["items"]:
            if shape[0] != "l":
                continue
            a, b = shape[1], shape[2]
            dx, dy = abs(b.x - a.x), abs(b.y - a.y)
            if dy <= 0.15 and CROSS_ARM_MIN_PT <= dx <= CROSS_ARM_MAX_PT:
                hor.append((a.y, min(a.x, b.x), max(a.x, b.x)))
            elif dx <= 0.15 and CROSS_ARM_MIN_PT <= dy <= CROSS_ARM_MAX_PT:
                ver.append((a.x, min(a.y, b.y), max(a.y, b.y)))

    across = [(cx, y, gap)
              for y, arms in _grouped(hor).items()
              for cx, gap in _arm_pairs(arms)]
    upright = [(x, cy, gap)
               for x, arms in _grouped(ver).items()
               for cy, gap in _arm_pairs(arms)]

    out, taken = [], set()
    for cx, cy, gap_x in across:
        for i, (x, y, gap_y) in enumerate(upright):
            if i in taken:
                continue
            if abs(x - cx) <= CROSS_TOL_PT and abs(y - cy) <= CROSS_TOL_PT:
                taken.add(i)
                gap = (gap_x + gap_y) / 2.0
                out.append({"cx": (cx + x) / 2.0, "cy": (cy + y) / 2.0,
                            "w": gap, "hidden": True,
                            "ink": (cx - gap, cy - gap, cx + gap, cy + gap)})
                break
    out.sort(key=lambda d: (d["cy"], d["cx"]))
    return out


def view_model(page, profile, code: str | None) -> dict:
    """What the sheet's views are: the scale, the faces, the printed stations.

    Derived once, because everything read off a member's views rests on the
    same three answers, and two readers disagreeing about the scale of one
    sheet would be a worse fault than either of them being wrong.
    """
    printed = stations(page)
    expect = scale_from_stations(printed)
    for group in families(edge_rows(page))[:4]:
        if len(group) < 3:
            continue
        for candidate, kinds in scale_candidates(group, profile, expect):
            seen = bands(group, candidate, profile)
            if not seen or _touching(seen):
                continue
            # The scale is settled by the views standing at it. Naming the
            # faces is the next question and may fail on its own; falling
            # through to the next candidate when it does would answer a
            # question about faces by changing the scale.
            return {
                "scale": candidate, "bands": faces(seen, code, group),
                "rows": group, "stations": printed,
                "why": (f"SCALE_FROM_SECTION: {candidate:.5f} pt/mm, agreed "
                        f"by the {', '.join(kinds)} standing in the views"),
            }
    return {"scale": None, "bands": [], "rows": [], "stations": printed,
            "why": "NO_VIEWS: the member's views were not identified"}


def read(page, profile, code: str | None, length_mm: float | None = None,
         uno_diameter: float | None = None, view: dict | None = None
         ) -> tuple[list[dict], list[str]]:
    """Every hole the sheet draws and dimensions, or an honest shortfall.

    A mark is only turned into a hole when all three of its coordinates are
    proven: the face and the position across from the view it is drawn in,
    the station from a figure the issuer printed. A mark that lands in no
    view, or at no printed station, is counted and reported and not placed.
    """
    # Both kinds of mark. A disc is a hole in the face the view looks at; a
    # centre cross is one in the face behind it, and the corpus states 96
    # holes on those two faces that nothing was reading.
    found = marks(page) + cross_marks(page)
    found.sort(key=lambda d: (d["cy"], d["cx"]))
    if not found:
        return [], []
    notes: list[str] = []
    view = view if view is not None else view_model(page, profile, code)
    scale, view_bands, printed = view["scale"], view["bands"], view["stations"]
    if not scale or not view_bands:
        return [], [f"HOLES_NOT_PLACED: {len(found)} hole marks are drawn and "
                    "none could be placed - the member's views were not "
                    "identified, so no mark has a face or a position across"]
    notes.append(view["why"])

    placed, odd, no_view, no_station = [], [], 0, 0
    for dot in found:
        band = next((b for b in view_bands
                     if b["top"] - 1.0 <= dot["cy"] <= b["bottom"] + 1.0), None)
        if band is None:
            no_view += 1
            continue
        at = [v for x, v in printed if abs(x - dot["cx"]) < STATION_TOL_PT]
        if not at:
            no_station += 1
            continue
        far = FAR_FACE.get(band["face"])
        if dot.get("hidden") and far is None:
            no_view += 1
            continue
        if dot.get("hidden"):
            # A centre cross marks where the hole is, not how big it is: the
            # gap between its arms is a drawing convention and plots nowhere
            # near the diameter - 4.17 pt against a 22 mm hole on M1073, which
            # would read as a 15. So the sheet's note is the only size there
            # is, and where the note does not reach, nothing is claimed.
            size = uno_diameter
            how_big = ("the size from the sheet's note - a centre cross marks "
                       "where the hole is and not how big it is")
        else:
            size, how_big = diameter_of(dot["w"], scale, uno_diameter)
            if uno_diameter and size != uno_diameter:
                odd.append(f"{size:g} at {at[0]:g}" if size
                           else f"unreadable at {at[0]:g}")
        placed.append({
            "face": far if dot.get("hidden") else band["face"],
            "x_mm": round(at[0], 2),
            "y_mm": round(across_mm(band, dot["cy"], scale), 1),
            "diameter_mm": size,
            "cx": round(dot["cx"], 2),
            "ink": dot["ink"],
            "how": ("the station as the sheet prints it; the position across "
                    "measured in the view, which no break crosses; "
                    + how_big),
        })
    placed.sort(key=lambda h: (h["face"], h["x_mm"], h["y_mm"]))
    if no_view:
        notes.append(f"HOLE_OUTSIDE_THE_VIEWS: {no_view} drawn hole marks sit "
                     "in no identified view of the member, so neither their "
                     "face nor their position across is known")
    if no_station:
        notes.append(f"HOLE_STATION_NOT_PRINTED: {no_station} drawn hole marks "
                     "stand at no printed ordinate. The views are shortened, "
                     "so a station cannot be measured along them at any scale "
                     "and the hole is left unplaced rather than guessed")
    if odd:
        notes.append("HOLE_NOT_THE_NOTED_SIZE: " + ", ".join(odd)
                     + f" - the sheet's note says {uno_diameter:g} unless "
                     "noted otherwise, and these marks are drawn smaller")
    if placed and uno_diameter is None:
        notes.append("HOLE_DIAMETER_FROM_THE_MARK: the sheet prints no "
                     "general hole note, so each diameter is the drawn mark "
                     "snapped to a catalogued clearance hole")
    return placed, notes
