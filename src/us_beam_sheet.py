"""The US single-member beam sheet: one rolled section, holes and copes, feet and inches.

Issued from Tekla on an ANSI B page for the ACY9 job (KERR² template): one
elevation of the member, a running ordinate set along it from an ``RD`` datum,
two-tick chains for the hole gauges, a BILL OF MATERIAL and a title block whose
revision table states what the sheet is for.

The general reader cannot read these, and the reasons are all in the ink:

* The holes are drawn as **filled true-size dots** under a crosshair, not as
  stroked circles, so a circle detector sees none and there is no HOLE anchor.
* Every dimension is in feet, inches and sixteenths. A fraction reaches a text
  extractor as a whole number, a raised numerator, a lowered denominator and a
  solidus, as four separate pieces.
* The elevation is **broken**: the flange lines stop either side of a gap
  0.57 pt wide, and the member drawn is ~0.85 in shorter than the member stated.
  Nothing drawn past the break can be measured from the near end without
  knowing how much the break removed.

So this module reads them the way a checker would. Each printed figure is put
back together from its pieces, tied to the dimension line it sits on, and that
line tied by its extension lines to the steel or the hole it measures. A hole's
position is then what the sheet *prints* - the explicit value - and the drawing
is only asked to agree with it. A hole the sheet locates and the drawing agrees
with is VALIDATED; one the sheet does not locate stays a candidate.

The amount the break removed is not assumed either. It is taken from a printed
dimension that crosses it (the overall length) and must then predict every
other dimension that crosses it to a sixty-fourth before anything past the
break is trusted.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from .fabrication_schema import (Assembly, Cope, DrawingSheet, FabricationProject,
                                 GeometryStatus, Hole, MaterialDef, Part,
                                 ProfileDef, Provenance, ReleaseState,
                                 SourceEvidence)
from .imperial import ImperialError, MM_PER_INCH, parse_inches

_CATALOGUE = (Path(__file__).resolve().parent.parent
              / "catalogues" / "profiles" / "aisc_profiles.json")

#: A dimension and the ink it measures agree if they differ by less than this.
#: A detailer rounds to the sixteenth, so a thirty-second either way is the
#: whole of the rounding and anything more is a disagreement.
AGREE_IN = 1.0 / 32.0

#: Pen widths on these sheets. Steel is drawn at 0.567, dimensions and
#: extension lines at 0.283, hole crosshairs at 0.85.
STEEL_PEN = (0.5, 0.65)
DIM_PEN = (0.2, 0.35)
CROSS_PEN = (0.8, 0.9)

#: The largest drawing scale on these sheets is 1:4, 18 pt to the inch.
MAX_PT_PER_IN = 18.0


# --------------------------------------------------------------------------
# Printed figures
# --------------------------------------------------------------------------

@dataclass
class Figure:
    """One printed piece of text, with any stacked fraction put back."""
    text: str
    bbox: tuple[float, float, float, float]
    horizontal: bool
    inches: float | None = None
    used_by: str | None = None

    @property
    def cx(self) -> float:
        return (self.bbox[0] + self.bbox[2]) / 2

    @property
    def cy(self) -> float:
        return (self.bbox[1] + self.bbox[3]) / 2


def _chars(page) -> list[dict]:
    out = []
    for b in page.get_text("rawdict")["blocks"]:
        for line in b.get("lines", []):
            d = line["dir"]
            for s in line["spans"]:
                for c in s["chars"]:
                    x0, y0, x1, y1 = c["bbox"]
                    out.append({"c": c["c"], "size": s["size"],
                                "dir": (round(d[0], 2), round(d[1], 2)),
                                "bbox": (x0, y0, x1, y1)})
    return out


def figures(page) -> list[Figure]:
    """Every run of text, with a stacked fraction read as ``n/d``.

    A fraction is set as a numerator raised and a denominator lowered, both a
    size smaller than the figure they belong to, with the solidus between them.
    Which is which is decided by height above the baseline - along the reading
    direction they overlap - so a vertical figure is read the same way as a
    horizontal one once its axes are turned.
    """
    chars = _chars(page)
    groups: dict[tuple, list] = {}
    for c in chars:
        groups.setdefault(c["dir"], []).append(c)
    out: list[Figure] = []
    for d, cs in groups.items():
        dx, dy = d
        ux, uy = dy, -dx                       # "up" for this reading direction

        def along(c):
            x0, y0, x1, y1 = c["bbox"]
            xs = (x0 * dx + y0 * dy, x1 * dx + y1 * dy)
            return min(xs), max(xs)

        def up(c):
            x0, y0, x1, y1 = c["bbox"]
            return ((x0 + x1) / 2) * ux + ((y0 + y1) / 2) * uy

        # Band by baseline height first, then split on gaps along the line.
        cs = sorted(cs, key=up)
        bands: list[list] = []
        for c in cs:
            if bands and abs(up(c) - up(bands[-1][-1])) < 4.0:
                bands[-1].append(c)
            else:
                bands.append([c])
        for band in bands:
            band.sort(key=lambda c: along(c)[0])
            runs: list[list] = [[band[0]]]
            for c in band[1:]:
                reach = max(along(p)[1] for p in runs[-1])
                if along(c)[0] - reach < 2.5:
                    runs[-1].append(c)
                else:
                    runs.append([c])
            for run0 in runs:
                for run in _levels(run0, up, along):
                    # Fraction digits overlap each other along the line, so
                    # order them by where they start, numerator first.
                    run.sort(key=lambda c: (round(along(c)[0], 1), -up(c)))
                    out.append(_compose(run, up, horizontal=abs(dx) > 0.5))
    return out


def _levels(run, up, along) -> list[list]:
    """Split a run whose figures sit on two baselines.

    A tight chain staggers its figures, one above the line and the next below.
    Their fraction digits sit between the two rows and join them into one run,
    so the run is split by the baseline of its full-size characters, each small
    digit going to the nearer row, then split again on gaps along the line.
    """
    if not run:
        return [run]
    # Full size is judged against everything in the run, the fraction bar
    # included: in a bare "1/4" every digit is small and there is no second row.
    big = max(c["size"] for c in run) - (0.36 if any(c["c"] == "/" for c in run) else 0.0)
    fulls = sorted((c for c in run if c["size"] > big - 0.5 and c["c"] != "/"), key=up)
    if not fulls:
        # Bare fractions stacked one over the other - a weld size for each
        # side, "5/8" over "5/8" - have no full-size digit to split by, so
        # split by their bars: each digit goes with the nearer bar.
        bars = sorted((c for c in run if c["c"] == "/"), key=up)
        rows_b: list[list] = []
        for b in bars:
            if rows_b and abs(up(b) - up(rows_b[-1][-1])) < 3.0:
                rows_b[-1].append(b)
            else:
                rows_b.append([b])
        if len(rows_b) < 2:
            return [run]
        levels = [sum(up(b) for b in r) / len(r) for r in rows_b]
        groups = [[] for _ in rows_b]
        for c in run:
            i = min(range(len(levels)), key=lambda j: abs(up(c) - levels[j]))
            groups[i].append(c)
        return [g for g in groups if g]
    rows: list[list] = []
    for c in fulls:
        if rows and abs(up(c) - up(rows[-1][-1])) < 2.0:
            rows[-1].append(c)
        else:
            rows.append([c])
    if len(rows) < 2:
        return [run]
    centres = [sum(up(c) for c in r) / len(r) for r in rows]
    groups: list[list] = [[] for _ in rows]
    for c in run:
        if c in fulls:
            i = next(i for i, r in enumerate(rows) if c in r)
        else:
            # A small digit belongs to the row of the full-size figure it is
            # set against: the nearest one along the line, among the two rows.
            near = min(fulls, key=lambda f: (abs(along(f)[1] - along(c)[0]) if along(f)[1] <= along(c)[0] + 0.5
                                             else 99) + 0.01 * abs(up(f) - up(c)))
            i = next(i for i, r in enumerate(rows) if near in r)
        groups[i].append(c)
    out = []
    for g in groups:
        g.sort(key=lambda c: along(c)[0])
        cur = [g[0]]
        for c in g[1:]:
            if along(c)[0] - max(along(p)[1] for p in cur) < 2.5:
                cur.append(c)
            else:
                out.append(cur)
                cur = [c]
        out.append(cur)
    return out


def _compose(run, up, horizontal: bool, along=None) -> Figure:
    """Put a run of characters back together, each fraction where it was set.

    Walking the run in reading order, a stretch of small digits is one stacked
    fraction: the raised ones the numerator, the lowered ones the denominator.
    It is written in place, so "(1 1/16"x1 5/16") SLOTS" keeps both of its
    fractions inside the brackets instead of collecting them at the end.
    """
    big = max(c["size"] for c in run)
    has_small = any(c["size"] < big - 0.5 and c["c"].isdigit() for c in run)
    out: list[str] = []
    frac: list[dict] = []

    def flush():
        if not frac:
            return
        mid = sum(up(c) for c in frac) / len(frac)
        num = "".join(c["c"] for c in frac if up(c) > mid)
        den = "".join(c["c"] for c in frac if up(c) <= mid)
        piece = f"{num}/{den}" if num and den else "".join(c["c"] for c in frac)
        if out and out[-1][-1:].isdigit():
            out.append(" ")
        out.append(piece)
        frac.clear()

    for c in run:
        if c["c"] == "/" and has_small and c["size"] > big - 0.01:
            continue                          # the fraction bar
        if c["size"] < big - 0.5 and c["c"].isdigit():
            frac.append(c)
            continue
        flush()
        out.append(c["c"])
    flush()
    text = "".join(out)
    x0 = min(c["bbox"][0] for c in run)
    y0 = min(c["bbox"][1] for c in run)
    x1 = max(c["bbox"][2] for c in run)
    y1 = max(c["bbox"][3] for c in run)
    fig = Figure(text=text.strip(), bbox=(x0, y0, x1, y1), horizontal=horizontal)
    fig.inches = _value(fig.text)
    return fig


def _value(text: str) -> float | None:
    t = text.strip()
    m = re.match(r"^([0-9'\-\s/\"]+?)\s*\((?:[^()]*\bx\b[^()]*)\)$", t)
    if m:                                     # "17'-3 (W12X72 x 17'-1 3/4)"
        t = m.group(1)
    elif " x " in t:                          # "W12X16 x 9'-1 3/4"
        t = t.split(" x ", 1)[1]
    t = t.replace("Ø", "").strip()
    if t.startswith("(") and t.endswith(")"):
        return None                           # a setback note, not a dimension
    try:
        return parse_inches(t)
    except ImperialError:
        return None


# --------------------------------------------------------------------------
# Ink
# --------------------------------------------------------------------------

@dataclass
class Seg:
    x0: float
    y0: float
    x1: float
    y1: float
    width: float

    @property
    def horizontal(self) -> bool:
        return abs(self.y0 - self.y1) < 0.05

    @property
    def vertical(self) -> bool:
        return abs(self.x0 - self.x1) < 0.05

    @property
    def length(self) -> float:
        return math.hypot(self.x1 - self.x0, self.y1 - self.y0)


@dataclass
class Dot:
    cx: float
    cy: float
    diameter_pt: float


@dataclass
class Ink:
    steel: list[Seg] = field(default_factory=list)
    dim: list[Seg] = field(default_factory=list)
    cross: list[Seg] = field(default_factory=list)
    dots: list[Dot] = field(default_factory=list)
    terminators: list[tuple[float, float]] = field(default_factory=list)
    arcs: list[tuple] = field(default_factory=list)
    #: steel behind other steel: the dimension pen, dashed
    hidden: list[Seg] = field(default_factory=list)


def ink(page, frame: tuple[float, float, float, float]) -> Ink:
    """Sort the drawing's vector ink by what it is drawn as."""
    out = Ink()
    fx0, fy0, fx1, fy1 = frame
    for dr in page.get_drawings():
        r = dr["rect"]
        if r.y0 < fy0 or r.y1 > fy1 or r.x0 < fx0 or r.x1 > fx1:
            continue
        items = dr["items"]
        kinds = "".join(i[0] for i in items)
        if dr.get("fill") is not None and dr.get("width") is None:
            if kinds and set(kinds) == {"c"} and len(kinds) >= 4 and r.width > 3:
                # A filled true-size hole. The curve end points lie on the
                # circle (the control points do not), so the size is read from
                # them rather than from the box, which the controls inflate.
                pts = [i[1] for i in items] + [items[-1][4]]
                # The box is symmetric about the centre even though the
                # control points overshoot it; the end points then give the
                # radius. Averaging the end points instead leans the centre
                # toward wherever the path happened to start.
                cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
                rad = sum(math.hypot(p.x - cx, p.y - cy) for p in pts) / len(pts)
                out.dots.append(Dot(cx, cy, 2 * rad))
            elif r.width < 0.6 and r.height < 0.6:
                out.terminators.append(((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2))
            continue
        w = dr.get("width") or 0.0
        dashed = bool((dr.get("dashes") or "").strip("[] 0").strip())
        for it in items:
            if it[0] == "l":
                a, b = it[1], it[2]
                s = Seg(a.x, a.y, b.x, b.y, w)
                if STEEL_PEN[0] <= w <= STEEL_PEN[1]:
                    out.steel.append(s)
                elif DIM_PEN[0] <= w <= DIM_PEN[1]:
                    # Dimension and extension lines are solid; the same pen
                    # dashed draws steel hidden behind other steel.
                    (out.hidden if dashed else out.dim).append(s)
                elif CROSS_PEN[0] <= w <= CROSS_PEN[1]:
                    out.cross.append(s)
            elif it[0] == "c" and STEEL_PEN[0] <= w <= STEEL_PEN[1]:
                out.arcs.append((it[1], it[4]))
    # A dimension ends either in a dot or in an architect's oblique tick: one
    # short slash whose middle is the end point. (An arrowhead is two short
    # strokes that *end* at the point, so it is not mistaken for one.)
    for s in out.dim:
        if s.length < 6.5 and not s.horizontal and not s.vertical:
            out.terminators.append(((s.x0 + s.x1) / 2, (s.y0 + s.y1) / 2))
    return out


# --------------------------------------------------------------------------
# The member as drawn
# --------------------------------------------------------------------------

@dataclass
class Elevation:
    left: float
    right: float
    top: float
    bottom: float
    breaks: list[tuple[float, float]]
    #: per end: (length_pt, depth_pt, corner radius pt) of a top-flange cope
    copes: dict[str, tuple[float, float, float]]


def elevation(ink_: Ink) -> Elevation:
    hs = [s for s in ink_.steel if s.horizontal and s.length > 20]
    vs = [s for s in ink_.steel if s.vertical and s.length > 20]
    top = min(s.y0 for s in hs)
    bottom = max(s.y0 for s in hs)
    left = min(min(s.x0, s.x1) for s in vs)
    right = max(max(s.x0, s.x1) for s in vs)
    # A break is a gap in the top line and the bottom line at the same place.
    def gaps(y):
        segs = sorted((min(s.x0, s.x1), max(s.x0, s.x1)) for s in hs
                      if abs(s.y0 - y) < 0.05)
        return [(a[1], b[0]) for a, b in zip(segs, segs[1:]) if 0.05 < b[0] - a[1] < 6]
    breaks = [g for g in gaps(top) if any(abs(g[0] - h[0]) < 0.5 for h in gaps(bottom))]

    copes: dict[str, tuple[float, float, float]] = {}
    top_xs = [(min(s.x0, s.x1), max(s.x0, s.x1)) for s in hs if abs(s.y0 - top) < 0.05]
    top_from = min(a for a, _ in top_xs)
    top_to = max(b for _, b in top_xs)
    for end, x_end, top_edge in (("START", left, top_from), ("FINISH", right, top_to)):
        end_line = [s for s in vs if abs(s.x0 - x_end) < 0.05]
        if not end_line:
            continue
        end_top = min(min(s.y0, s.y1) for s in end_line)
        length = abs(top_edge - x_end)
        depth = end_top - top
        if length > 1 and depth > 1:
            # The re-entrant corner is rounded, drawn here as a run of short
            # strokes. The floor stops short of the back wall by the radius,
            # and the back wall stops short of the floor by the radius; both
            # are read and they have to agree.
            floor = [s for s in ink_.steel if s.horizontal and abs(s.y0 - end_top) < 0.05
                     and min(abs(s.x0 - x_end), abs(s.x1 - x_end)) < 0.05]
            wall = [s for s in ink_.steel if s.vertical and abs(s.x0 - top_edge) < 0.05]
            r1 = r2 = None
            if floor:
                reach = (max(max(s.x0, s.x1) for s in floor) if end == "START"
                         else min(min(s.x0, s.x1) for s in floor))
                r1 = abs(top_edge - reach)
            if wall:
                r2 = abs(end_top - max(max(s.y0, s.y1) for s in wall))
            radius = r1 if (r1 is not None and r2 is not None and abs(r1 - r2) < 0.1) else 0.0
            copes[end] = (length, depth, radius)
    return Elevation(left, right, top, bottom, breaks, copes)


# --------------------------------------------------------------------------
# Dimensions
# --------------------------------------------------------------------------

@dataclass
class Dimension:
    figure: Figure
    kind: str                                # LINEAR | ORDINATE
    axis: str                                # X | Y
    a: float                                 # page coordinate of each end
    b: float
    at: float                                # where the dimension line runs

    @property
    def drawn_pt(self) -> float:
        return abs(self.b - self.a)


def _arrow_tip(seg: Seg, ink_: Ink) -> float | None:
    """The end of a dimension line two short strokes converge on, if any."""
    for x, y in ((seg.x0, seg.y0), (seg.x1, seg.y1)):
        heads = [s for s in ink_.dim if s.length < 8 and not s.horizontal
                 and not s.vertical and any(
                     abs(px - x) < 0.05 and abs(py - y) < 0.05
                     for px, py in ((s.x0, s.y0), (s.x1, s.y1)))]
        if len(heads) >= 2:
            return x if seg.horizontal else y
    return None


def dimensions(figs: list[Figure], ink_: Ink, origin_x: float) -> list[Dimension]:
    """Tie each printed figure to the dimension line it is written on."""
    out: list[Dimension] = []
    for f in figs:
        if f.inches is None or "Ø" in f.text:
            continue                          # a hole callout is on a leader
        x0, y0, x1, y1 = f.bbox
        # A figure sits on its line, or - where a chain is too tight for every
        # figure to sit on it - just under it, staggered. On the line wins.
        best = None
        for s in ink_.dim:
            if f.horizontal and s.horizontal:
                lo, hi = sorted((s.x0, s.x1))
                for gap, pen in ((s.y0 - y1, 0.0), (y0 - s.y0, 5.0)):
                    if -1.5 <= gap <= 4.0 and lo - 1 <= f.cx <= hi + 1:
                        if best is None or gap + pen < best[0]:
                            best = (gap + pen, s)
            elif not f.horizontal and s.vertical:
                lo, hi = sorted((s.y0, s.y1))
                for gap, pen in ((s.x0 - x1, 0.0), (x0 - s.x0, 5.0)):
                    if -1.5 <= gap <= 4.0 and lo - 1 <= f.cy <= hi + 1:
                        if best is None or gap + pen < best[0]:
                            best = (gap + pen, s)
        if best is None:
            continue
        s = best[1]
        tip = _arrow_tip(s, ink_)
        if tip is not None and f.horizontal:
            # A running ordinate: measured from the RD datum to the arrow.
            out.append(Dimension(f, "ORDINATE", "X", origin_x, tip, s.y0))
            continue
        # A linear dimension runs between its two terminator ticks. Where the
        # figure would not fit it is written beside the line, on a stroke that
        # carries on past the tick, so the stroke's own ends are not the
        # measurement - the ticks are. In a chain, the pair either side of the
        # figure; failing that, the nearest pair.
        # The stroke the figure sits on, joined to any stroke that touches it
        # end to end: a figure written outside its dimension sits on a
        # continuation of the same line.
        if f.horizontal:
            at, c = s.y0, f.cx
            same = [g for g in ink_.dim if g.horizontal and abs(g.y0 - at) < 0.2]
            span = [min(s.x0, s.x1), max(s.x0, s.x1)]
            ends = lambda g: (min(g.x0, g.x1), max(g.x0, g.x1))
        else:
            at, c = s.x0, f.cy
            same = [g for g in ink_.dim if g.vertical and abs(g.x0 - at) < 0.2]
            span = [min(s.y0, s.y1), max(s.y0, s.y1)]
            ends = lambda g: (min(g.y0, g.y1), max(g.y0, g.y1))
        grew = True
        while grew:
            grew = False
            for g in same:
                lo, hi = ends(g)
                if lo < span[0] - 0.01 and hi >= span[0] - 0.5:
                    span[0], grew = lo, True
                if hi > span[1] + 0.01 and lo <= span[1] + 0.5:
                    span[1], grew = hi, True
        if f.horizontal:
            ticks = sorted({round(x, 2) for x, y in ink_.terminators
                            if abs(y - at) < 0.3 and span[0] - 0.5 <= x <= span[1] + 0.5})
        else:
            ticks = sorted({round(y, 2) for x, y in ink_.terminators
                            if abs(x - at) < 0.3 and span[0] - 0.5 <= y <= span[1] + 0.5})
        if len(ticks) == 1 and f.horizontal:
            # A stub with one tick: a running dimension, from the RD datum to
            # the station the tick marks. A break only ever takes length away,
            # so the drawn run can never be longer than the printed value at
            # the largest scale these sheets use; a weld size sitting on a
            # ticked reference line fails that at once.
            if abs(ticks[0] - origin_x) <= f.inches * MAX_PT_PER_IN + 3.0:
                out.append(Dimension(f, "ORDINATE", "X", origin_x, ticks[0], at))
            continue
        pairs = list(zip(ticks, ticks[1:]))
        if not pairs:
            # No ticks, no dimension: a weld size on its reference line, a
            # leader's shelf. Taking the stroke's own ends would measure it.
            continue
        else:
            inside = [p for p in pairs if p[0] <= c <= p[1]]
            a, b = inside[0] if inside else min(
                pairs, key=lambda p: min(abs(p[0] - c), abs(p[1] - c)))
        out.append(Dimension(f, "LINEAR", "X" if f.horizontal else "Y", a, b, at))
    return out


def _reaches(ink_: Ink, axis: str, at: float, toward: float, frm: float,
             tol: float = 6.0) -> bool:
    """Does an extension line leave the dimension at ``at`` and come near ``toward``?

    ``frm`` is where the dimension line runs, so the extension has to start
    near it as well as end near the feature - a line that merely passes the
    same coordinate somewhere else on the sheet does not tie the two.
    """
    for s in ink_.dim:
        if axis == "X" and s.vertical and abs(s.x0 - at) < 0.2:
            lo, hi = sorted((s.y0, s.y1))
            if lo - tol <= toward <= hi + tol and lo - tol <= frm <= hi + tol:
                return True
        if axis == "Y" and s.horizontal and abs(s.y0 - at) < 0.2:
            lo, hi = sorted((s.x0, s.x1))
            if lo - tol <= toward <= hi + tol and lo - tol <= frm <= hi + tol:
                return True
    return False


# --------------------------------------------------------------------------
# Title block and bill of material
# --------------------------------------------------------------------------

def _lines(page, region) -> list[tuple[float, float, list]]:
    """Words in a region gathered into lines: (y, x0, words)."""
    rx0, ry0, rx1, ry1 = region
    words = [w for w in page.get_text("words")
             if rx0 <= w[0] and w[2] <= rx1 and ry0 <= w[1] and w[3] <= ry1]
    words.sort(key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    lines: list[list] = []
    for w in words:
        cy = (w[1] + w[3]) / 2
        if lines and abs(cy - lines[-1][0]) < 2.0:
            lines[-1][1].append(w)
        else:
            lines.append([cy, [w]])
    out = []
    for cy, ws in lines:
        ws.sort(key=lambda w: w[0])
        out.append((cy, ws[0][0], ws))
    return out


_REV_ROW = re.compile(r"^(?P<rev>[A-Z0-9]{1,2})\s+(?P<date>\d{2}/\d{2}/\d{4})\s+"
                      r"(?P<desc>.+?)\s+(?P<by>[A-Z]{2,3})\s+(?P<chk>[A-Z]{2,3})$")


def title_block(page) -> dict:
    """The labelled fields and the revision table.

    Labels sit in the left column of each row and the value to their right on
    the same line. The revision rows are recognised by their shape - a rev, a
    date, a description, two sets of initials - rather than by where the header
    is, because on the Rev A sheets the first revision row was laid straight
    over the header and the notes line below it.
    """
    W, H = page.rect.width, page.rect.height
    region = (W * 0.68, H * 0.60, W, H)
    lines = _lines(page, region)
    fields: dict[str, str] = {}
    labels = {"PROJECT NAME": "project_name", "LOCATION": "location",
              "CONTRACTOR": "contractor", "DESCRIPTION": "description",
              "DRAWN BY": "drawn_by", "CHECKED BY": "checked_by",
              "FAB CODE": "fab_code"}
    revisions = []
    for cy, x0, ws in lines:
        text = " ".join(w[4] for w in ws)
        m = _REV_ROW.match(text)
        if m:
            revisions.append({k: m.group(k) for k in ("rev", "date", "desc", "by", "chk")}
                             | {"y": round(cy, 1)})
            continue
        for label, key in labels.items():
            n = len(label.split())
            if [w[4] for w in ws[:n]] == label.split() and len(ws) > n:
                # The value stops where the next cell starts (a DATE column).
                vals = []
                for w in ws[n:]:
                    if w[4] in ("DATE", "DRG", "JOB", "SEQ"):
                        break
                    vals.append(w[4])
                if vals:
                    fields.setdefault(key, " ".join(vals))
    words = page.get_text("words")
    def after(label_words, limit=120):
        seq = [w for w in words if region[0] <= w[0]]
        for i, w in enumerate(seq):
            if [x[4] for x in seq[i:i + len(label_words)]] == label_words:
                last = seq[i + len(label_words) - 1]
                cy = (last[1] + last[3]) / 2
                return [v[4] for v in sorted(seq, key=lambda v: v[0])
                        if abs((v[1] + v[3]) / 2 - cy) < 4 and last[2] < v[0] < last[2] + limit]
        return []
    drg = after(["DRG", "No."])
    if drg:
        fields["drawing_number"] = drg[0]
        if len(drg) > 1:
            fields["revision_mark"] = drg[1]
    job = after(["JOB", "No."])
    if job:
        fields["job_number"] = job[0]
    dates = [w for w in words if re.fullmatch(r"\d{2}/\d{2}/\d{4}", w[4])
             and region[0] <= w[0] and region[1] <= w[1]
             and not any(abs((w[1] + w[3]) / 2 - r["y"]) < 2 for r in revisions)]
    # Drawn, then checked: by their place on the sheet, not the order the
    # file happens to list them in.
    dates = [w[4] for w in sorted(dates, key=lambda w: w[1])]
    if dates:
        fields["drawn_date"] = dates[0]
        if len(dates) > 1:
            fields["checked_date"] = dates[1]
    # Revision rows are listed newest at the top.
    revisions.sort(key=lambda r: r["y"])
    # The shop notes are the column under "SHOP NOTE:", read on their own -
    # the fabricator's address shares their lines.
    notes = []
    shop = next((w for w in words if w[4] == "SHOP" and region[0] <= w[0]), None)
    if shop:
        for cy, x0, ws in lines:
            col = [w[4] for w in ws if w[0] >= shop[0] - 2 and cy > shop[3]]
            if col and cy < shop[3] + 60:
                notes.append(" ".join(col))
    m = re.search(r"SPC-SP\d+", " ".join(w[4] for w in words))
    fields["surface_prep"] = m.group(0) if m else None
    return {"fields": fields, "revisions": revisions, "shop_notes": notes}


def bill_of_material(page) -> dict:
    """The BILL OF MATERIAL, read cell by cell between the table's own rules.

    The headings are stacked two lines deep ("Qty" over "Ea.", "Piece" over
    "Mark"), so a heading is everything written in a column above the first
    row, joined. The rows are the bands between the table's horizontal rules.
    """
    words = page.get_text("words")
    title = [w for w in words if w[4] == "BILL"]
    if not title:
        return {"found": False}
    t = title[0]
    top = t[3]
    tcy = (t[1] + t[3]) / 2
    segs = [(it[1], it[2]) for dr in page.get_drawings() for it in dr["items"]
            if it[0] == "l"]
    # The table's own side rules are the nearest verticals either side of its
    # title. Everything else below the title - the sheet frame, the title
    # block beside it - is not this table.
    sides = [a.x for a, b in segs if abs(a.x - b.x) < 0.05
             and min(a.y, b.y) - 1 <= tcy <= max(a.y, b.y) + 1]
    x_lo = max((x for x in sides if x < t[0]), default=None)
    x_hi = min((x for x in sides if x > t[2]), default=None)
    if x_lo is None or x_hi is None:
        return {"found": False}
    hs, vs = [], []
    for a, b in segs:
        if min(a.y, b.y) < top - 1:
            continue
        if abs(a.y - b.y) < 0.05 and min(a.x, b.x) >= x_lo - 1 and max(a.x, b.x) <= x_hi + 1 \
                and abs(a.x - b.x) > 100:
            hs.append((a.y, min(a.x, b.x), max(a.x, b.x)))
        elif abs(a.x - b.x) < 0.05:
            vs.append((a.x, min(a.y, b.y), max(a.y, b.y)))
    ys = sorted({round(h[0], 1) for h in hs if h[1] <= x_lo + 2})
    cols = sorted({round(v[0], 1) for v in vs if x_lo - 1 <= v[0] <= x_hi + 1})
    bands = list(zip(ys, ys[1:]))

    def cell_words(y0, y1):
        return [w for w in words if y0 - 0.5 <= (w[1] + w[3]) / 2 <= y1 + 0.5
                and x_lo <= w[0] <= x_hi]

    def by_col(ws):
        row = {}
        for w in ws:
            cx = (w[0] + w[2]) / 2
            for c0, c1 in zip(cols, cols[1:]):
                if c0 <= cx <= c1:
                    row.setdefault((c0, c1), []).append(w)
        return {k: " ".join(x[4] for x in sorted(v, key=lambda x: (x[1], x[0])))
                for k, v in row.items()}

    # The heading band is the one the column rules start in.
    head = None
    for y0, y1 in bands:
        ws = cell_words(y0, y1)
        if any(w[4] in ("Qty", "Piece") for w in ws):
            head = (y0, y1)
            break
    if head is None:
        return {"found": False}
    headings = by_col(cell_words(*head))
    names = {}
    for k, h in headings.items():
        hn = h.lower().replace(".", "")
        if hn.startswith("qty ea"):
            names[k] = "qty_each"
        elif hn.startswith("qty tot"):
            names[k] = "qty_total"
        elif hn.startswith("remarks"):
            names[k] = "remarks"
        elif "piece" in hn or hn.startswith("mark"):
            names[k] = "mark"
        elif hn.startswith("description"):
            names[k] = "description"
        elif hn.startswith("length"):
            names[k] = "length"
        elif hn.startswith("weight"):
            names[k] = "weight_lb"
        elif hn.startswith("remarks"):
            names[k] = "remarks"
        elif "mill" in hn:
            names[k] = "mill"
        elif "grade" in hn:
            names[k] = "grade"
    rows = []
    for y0, y1 in bands:
        if y0 < head[1] - 0.1:
            continue
        cells = by_col(cell_words(y0, y1))
        row = {names[k]: v for k, v in cells.items() if k in names}
        if row:
            row["_y"] = round((y0 + y1) / 2, 1)
            rows.append(row)
    return {"found": True, "headings": {names.get(k, "?"): v for k, v in headings.items()},
            "rows": rows, "bbox": (x_lo, ys[0], x_hi, ys[-1])}


# --------------------------------------------------------------------------
# Reading the sheet
# --------------------------------------------------------------------------

def catalogue_text() -> str:
    """The AISC catalogue as text. One function, so a packaged build of the
    converter can hand over its embedded copy instead of a file."""
    return _CATALOGUE.read_text(encoding="utf-8")


def _catalogue(designation: str) -> dict | None:
    data = json.loads(catalogue_text())
    for name, fam in data.items():
        if name.startswith("_") or not isinstance(fam, dict):
            continue
        sec = (fam.get("sections") or {}).get(designation)
        if sec:
            return sec
    return None


def read(pdf: str | Path) -> dict:
    """Everything the sheet states and draws, before any of it is believed."""
    pdf = Path(pdf)
    page = pymupdf.open(pdf)[0]
    W, H = page.rect.width, page.rect.height
    figs = figures(page)
    tb = title_block(page)
    bom = bill_of_material(page)
    # The drawing area: inside the frame, above the title block and the BOM.
    frame = (40, 40, W - 40, (bom.get("bbox") or (0, H * 0.75))[1] - 1)
    k = ink(page, frame)
    el = elevation(k)
    # Only figures around the elevation are its dimensions. The little
    # web/flange table under the assembly title ("W 12" x 1/4"") is drawn in
    # the same pen on its own rules, and on 101B36 Rev 0, where the view sits
    # higher on the page, its 4" otherwise lands on a rule and is read as a
    # dimension crossing the break.
    near = (el.left - 90, el.top - 130, el.right + 90, el.bottom + 70)
    dims = dimensions([f for f in figs if near[0] <= f.cx <= near[2]
                       and near[1] <= f.cy <= near[3]], k, el.left)
    return {"page": page, "figures": figs, "title": tb, "bom": bom,
            "ink": k, "elevation": el, "dimensions": dims, "pdf": pdf}


@dataclass
class Check:
    what: str
    printed_in: float
    drawn_in: float
    ok: bool


def solve(sheet: dict) -> dict:
    """Scale, break and every feature, each from the printed figure that states it."""
    el: Elevation = sheet["elevation"]
    k: Ink = sheet["ink"]
    dims: list[Dimension] = sheet["dimensions"]
    bom = sheet["bom"]
    report: dict = {"anchors": {}, "checks": [], "refused": [], "notes": []}

    # --- what the member is -------------------------------------------------
    rows = bom.get("rows") or []
    member_row = next((r for r in rows if r.get("description") and
                       re.match(r"^W\d+X\d+", r["description"].replace(" ", ""))), None)
    asm_row = next((r for r in rows if r.get("mark") and r is not member_row), None)
    if member_row is None:
        raise ValueError("no rolled section found in the bill of material")
    designation = member_row["description"].replace(" ", "").upper()
    cat = _catalogue(designation)
    mark = (member_row.get("mark") or (asm_row or {}).get("mark")
            or sheet["title"]["fields"].get("drawing_number"))
    if not member_row.get("mark"):
        report["notes"].append(
            f"the {designation} row carries no piece mark of its own; it takes "
            f"{mark} from the assembly line above it")
    length_in = parse_inches(member_row["length"])

    # --- scale: three independent kinds of anchor ---------------------------
    anchors: dict[str, list[float]] = {"PROFILE": [], "HOLE": [], "DIMENSION": []}
    if cat:
        d_in = cat["imperial"]["d_in"]
        anchors["PROFILE"].append((el.bottom - el.top) / d_in)
    hole_figs = [f for f in sheet["figures"] if "Ø" in f.text and f.inches]
    if hole_figs and k.dots:
        dia = hole_figs[0].inches
        anchors["HOLE"] += [d.diameter_pt / dia for d in k.dots]
    def crosses_break(a, b):
        lo, hi = sorted((a, b))
        return any(lo < g[0] < hi for g in el.breaks)
    for d in dims:
        if d.figure.inches and not (d.axis == "X" and crosses_break(d.a, d.b)):
            anchors["DIMENSION"].append(d.drawn_pt / d.figure.inches)
    kinds = {k_: sorted(v) for k_, v in anchors.items() if v}
    med = {k_: v[len(v) // 2] for k_, v in kinds.items()}
    if not med:
        raise ValueError("no scale anchors on the sheet")
    ref = sorted(med.values())[len(med) // 2]
    agreeing = [k_ for k_, m in med.items() if abs(m / ref - 1) < 0.01]
    if len(agreeing) < 2:
        report["refused"].append(f"SCALE_UNRESOLVED: anchors disagree {med}")
        scale = None
    else:
        pool = [v for k_ in agreeing for v in kinds[k_] if abs(v / ref - 1) < 0.01]
        scale = sum(pool) / len(pool)
    report["anchors"] = {k_: {"n": len(v), "median_pt_per_in": round(med[k_], 4)}
                         for k_, v in kinds.items()}
    report["scale_pt_per_in"] = scale
    report["scale_kinds_agreeing"] = agreeing
    if scale:
        report["scale_ratio"] = f"1:{72 / scale:.2f}".rstrip("0").rstrip(".")
    for d in dims:
        d.figure.used_by = d.kind

    # --- how much the break took out ---------------------------------------
    removed_in = 0.0
    if el.breaks and scale:
        over = [d for d in dims if d.axis == "X" and crosses_break(d.a, d.b)]
        overall = next((d for d in over if abs(d.a - el.left) < 0.3
                        and abs(d.b - el.right) < 0.3), None)
        if overall is None:
            report["refused"].append("BREAK_UNMEASURED: no printed dimension spans the whole member")
            removed_in = None
        else:
            removed_in = overall.figure.inches - overall.drawn_pt / scale
            for d in over:
                pred = d.drawn_pt / scale + removed_in
                ok = abs(pred - d.figure.inches) <= AGREE_IN
                report["checks"].append(Check(
                    f"across the break: {d.figure.text}", d.figure.inches, pred, ok).__dict__)
                if not ok:
                    removed_in = None
                    report["refused"].append(
                        f"BREAK_INCONSISTENT: {d.figure.text} predicts {pred:.4f} in")
                    break
    report["break_removed_in"] = removed_in

    def drawn_x_in(x):
        """Inches from the start end, as drawn, the break put back."""
        v = (x - el.left) / scale
        if any(x > g[1] for g in el.breaks):
            if removed_in is None:
                return None
            v += removed_in
        return v

    # --- the overall length --------------------------------------------------
    overall = next((d for d in dims if d.axis == "X" and abs(d.a - el.left) < 0.3
                    and abs(d.b - el.right) < 0.3), None)
    if overall:
        ok = abs(overall.figure.inches - length_in) <= AGREE_IN
        report["checks"].append(Check("member length, elevation vs bill of material",
                                      length_in, overall.figure.inches, ok).__dict__)

    # --- holes ---------------------------------------------------------------
    centres = []
    for s in k.cross:
        if s.horizontal:
            for t in k.cross:
                if t.vertical and min(s.x0, s.x1) <= t.x0 <= max(s.x0, s.x1) \
                        and min(t.y0, t.y1) <= s.y0 <= max(t.y0, t.y1):
                    centres.append((t.x0, s.y0))
    holes = []
    hole_dia = hole_figs[0].inches if hole_figs else None
    for i, dot in enumerate(sorted(k.dots, key=lambda d: (d.cx, d.cy)), 1):
        c = min(centres, key=lambda p: math.hypot(p[0] - dot.cx, p[1] - dot.cy)) \
            if centres else (dot.cx, dot.cy)
        h = {"id": f"H{i:02d}", "page_xy": (round(c[0], 2), round(c[1], 2)),
             "dot_diameter_in": dot.diameter_pt / scale if scale else None}
        # Diameter: the callout whose leader starts at this hole.
        callout = None
        for s in k.dim:
            if math.hypot(s.x0 - c[0], s.y0 - c[1]) < 0.3 or \
                    math.hypot(s.x1 - c[0], s.y1 - c[1]) < 0.3:
                far = (s.x1, s.y1) if math.hypot(s.x0 - c[0], s.y0 - c[1]) < 0.3 else (s.x0, s.y0)
                for f in hole_figs:
                    if f.bbox[0] - 8 <= far[0] <= f.bbox[2] + 8 and abs(far[1] - f.bbox[3]) < 4:
                        callout = f
        h["diameter_in"] = callout.inches if callout else None
        h["diameter_source"] = "CALLOUT" if callout else None
        if callout is None and hole_dia and dot.diameter_pt and scale and \
                abs(dot.diameter_pt / scale - hole_dia) <= AGREE_IN:
            # The general note says 13/16 unless noted, and the drawn dot agrees.
            h["diameter_in"] = hole_dia
            h["diameter_source"] = "OPEN_HOLES_NOTE_AND_DRAWN_SIZE"
        # Station along the member: a horizontal dimension ending on an
        # extension line through this hole.
        h["x_in"] = None
        for d in dims:
            if d.axis != "X":
                continue
            if abs(d.b - c[0]) < 0.3 and _reaches(k, "X", d.b, c[1], d.at):
                start_ok = abs(d.a - el.left) < 0.3
                if d.kind == "ORDINATE" or start_ok:
                    h["x_in"], h["x_by"] = d.figure.inches, d.figure.text
                    h["x_kind"] = d.kind
        # Gauge down from the top of steel: walk the vertical chain that
        # starts at the top and ends on this hole's extension line.
        h["from_top_in"] = None
        for d in dims:
            if d.axis != "Y" or abs(d.b - c[1]) > 0.3:
                continue
            if not _reaches(k, "Y", d.b, c[0], d.at):
                continue
            total, end, path, at = d.figure.inches, d.a, [d.figure.text], d.at
            guard = 0
            while abs(end - el.top) > 0.3 and guard < 10:
                nxt = next((e for e in dims if e.axis == "Y" and abs(e.at - at) < 0.3
                            and abs(e.b - end) < 0.3), None)
                if nxt is None:
                    break
                total += nxt.figure.inches
                end = nxt.a
                path.insert(0, nxt.figure.text)
                guard += 1
            if abs(end - el.top) <= 0.3:
                h["from_top_in"], h["from_top_by"] = total, " + ".join(path)
        # Cross-check every printed value against the drawing.
        problems = []
        if scale:
            dx = drawn_x_in(c[0])
            dy = (c[1] - el.top) / scale
            h["drawn_x_in"], h["drawn_from_top_in"] = dx, dy
            if h["x_in"] is not None and dx is not None and abs(dx - h["x_in"]) > AGREE_IN:
                problems.append(f"station {h['x_by']} drawn at {dx:.3f} in")
            if h["from_top_in"] is not None and abs(dy - h["from_top_in"]) > AGREE_IN:
                problems.append(f"gauge {h['from_top_by']} drawn at {dy:.3f} in")
            if h["diameter_in"] and abs(dot.diameter_pt / scale - h["diameter_in"]) > AGREE_IN:
                problems.append(f"diameter drawn {dot.diameter_pt / scale:.3f} in")
        if h["x_in"] is None:
            problems.append("no printed station")
        if h["from_top_in"] is None:
            problems.append("no printed gauge")
        if not h["diameter_in"]:
            problems.append("no diameter")
        h["problems"] = problems
        h["validated"] = not problems
        holes.append(h)
    report["holes"] = holes

    # --- copes ---------------------------------------------------------------
    copes = []
    for end, (lpt, dpt, rpt) in el.copes.items():
        x_end = el.left if end == "START" else el.right
        x_back = x_end + lpt if end == "START" else x_end - lpt
        y_floor = el.top + dpt
        L = next((d for d in dims if d.axis == "X" and d.kind == "LINEAR"
                  and {round(d.a, 1), round(d.b, 1)} == {round(min(x_end, x_back), 1),
                                                         round(max(x_end, x_back), 1)}), None)
        D = next((d for d in dims if d.axis == "Y" and abs(d.a - el.top) < 0.3
                  and abs(d.b - y_floor) < 0.3 and abs(d.at - x_end) < 40), None)
        cope = {"end": end, "drawn_length_in": lpt / scale, "drawn_depth_in": dpt / scale,
                "drawn_radius_in": rpt / scale if rpt else None,
                "length_in": L.figure.inches if L else None,
                "depth_in": D.figure.inches if D else None}
        cope["validated"] = bool(L and D and
                                 abs(L.figure.inches - lpt / scale) <= AGREE_IN and
                                 abs(D.figure.inches - dpt / scale) <= AGREE_IN)
        copes.append(cope)
    report["copes"] = copes

    # --- the setback notes, recorded but not applied ------------------------
    report["setbacks"] = [f.text for f in sheet["figures"]
                          if re.fullmatch(r"\(-?\s*[\d /]+\)", f.text)]
    report["member"] = {"mark": mark, "designation": designation, "catalogue": cat,
                        "length_in": length_in, "row": member_row, "assembly_row": asm_row}
    return report


# --------------------------------------------------------------------------
# The fabrication model
# --------------------------------------------------------------------------

#: What a US revision table calls a sheet issued to the shop. The release gate
#: in nc_release keys on these, so they are what makes Rev 0 releasable and
#: "For Approval" not.
ISSUED_FOR_FABRICATION = ("ISSUE FOR FABRICATION", "ISSUED FOR FABRICATION",
                          "FOR FABRICATION", "IFF")


def to_project(sheet: dict, report: dict) -> FabricationProject:
    pdf: Path = sheet["pdf"]
    data = pdf.read_bytes()
    tb = sheet["title"]
    f = tb["fields"]
    revs = tb["revisions"]
    rev_mark = f.get("revision_mark")
    current = next((r for r in revs if r["rev"] == rev_mark), revs[0] if revs else None)
    status = current["desc"].upper() if current else "UNKNOWN"
    if status in ISSUED_FOR_FABRICATION:
        status_token = "ISSUED FOR FABRICATION"
    else:
        status_token = status
    m = report["member"]
    cat = m["catalogue"] or {}
    imp = cat.get("imperial", {})
    mm = MM_PER_INCH
    L = m["length_in"] * mm
    prov = Provenance(
        source_file=pdf.name, source_path=str(pdf),
        sha256=hashlib.sha256(data).hexdigest(), file_size=len(data), page_count=1,
        source_system="Tekla Structures", producer="KERR2 / Tekla",
        drawing_title=f.get("description"), drawing_number=f.get("drawing_number"),
        drawing_revision=rev_mark or (current or {}).get("rev"),
        drawing_status=status_token,
        drawing_date=(current or {}).get("date") or f.get("drawn_date"),
        project_name=f.get("project_name"), project_number=f.get("job_number"),
        drawn_by=f.get("drawn_by"), sheet_format="ANSI B",
        drawing_scale=report.get("scale_ratio"), language="en", units="in")

    profile = ProfileDef(
        designation=m["designation"], raw_text=m["row"]["description"],
        catalogue_id=f"AISC:{m['designation']}" if cat else None, family="W",
        ifc_profile_class="IfcIShapeProfileDef", dstv_code="I", resolved=bool(cat),
        depth_mm=cat.get("h"), width_mm=cat.get("b"), web_thickness_mm=cat.get("tw"),
        flange_thickness_mm=cat.get("tf"), fillet_radius_mm=cat.get("r"),
        mass_per_m=cat.get("mass_per_m"),
        evidence=SourceEvidence(extraction_method="SCHEDULE_TABLE",
                                raw_value=m["row"]["description"]))
    grade = m["row"].get("grade") or "UNRESOLVED"
    material = MaterialDef(grade=grade, raw_text=grade, standard="ASTM", resolved=grade == "A992",
                           evidence=SourceEvidence(extraction_method="SCHEDULE_TABLE",
                                                   raw_value=grade))
    depth_mm = cat.get("h")

    holes = []
    for h in report["holes"]:
        ok = h["validated"]
        x = h["x_in"] if h["x_in"] is not None else h.get("drawn_x_in")
        t = h["from_top_in"] if h["from_top_in"] is not None else h.get("drawn_from_top_in")
        holes.append(Hole(
            feature_id=h["id"], kind="ROUND",
            diameter_mm=round(h["diameter_in"] * mm, 3) if h["diameter_in"] else None,
            x_mm=round(x * mm, 2) if x is not None else None,
            # DSTV measures a web hole up from the underside of the section.
            y_mm=round(depth_mm - t * mm, 2) if (t is not None and depth_mm) else None,
            face="v", datum="START_END / UNDERSIDE (DSTV v)",
            coordinate_status=("PRINTED_AND_DRAWN_AGREE" if ok else
                               "DRAWN_ONLY" if h["x_in"] is None else "PRINTED_DRAWN_DISAGREE"),
            evidence_cx=h["page_xy"][0],
            validation_status=ReleaseState.VALIDATED if ok else ReleaseState.REVIEW_REQUIRED,
            block_reason="; ".join(h["problems"]) or None,
            evidence=SourceEvidence(
                extraction_method="NATIVE_VECTOR",
                raw_value=f"x {h.get('x_by')} | gauge {h.get('from_top_by')} | "
                          f"Ø{h['diameter_in']}",
                ink=(h["page_xy"][0] - 4, h["page_xy"][1] - 4,
                     h["page_xy"][0] + 4, h["page_xy"][1] + 4))))

    copes = []
    for c in report["copes"]:
        if c["length_in"] is None or c["depth_in"] is None:
            continue
        copes.append(Cope(
            end=c["end"], flange="TOP", length_mm=round(c["length_in"] * mm, 2),
            depth_mm=round(c["depth_in"] * mm, 2),
            radius_mm=round(c["drawn_radius_in"] * mm, 2) if c["drawn_radius_in"] else None,
            source="DRAWING" if c["validated"] else "DRAWN_ONLY",
            evidence=SourceEvidence(extraction_method="NATIVE_VECTOR",
                                    raw_value=f"{c['length_in']} x {c['depth_in']} in")))

    asm_row = m["assembly_row"] or {}
    asm_qty = int(asm_row.get("qty_total") or 0) or None
    tot = int(m["row"].get("qty_total") or 0) or None
    per = (tot // asm_qty) if (tot and asm_qty and tot % asm_qty == 0) else None
    weight_lb = float(m["row"]["weight_lb"]) if m["row"].get("weight_lb") else None
    part = Part(
        part_mark=m["mark"], assembly_mark=m["mark"], mark_kind="ASSEMBLY",
        part_type="MAIN_MEMBER", ifc_class="IfcBeam", profile=profile, material=material,
        quantity_per_assembly=per, quantity_in_project=tot,
        manufacturing_length_mm=round(L, 2),
        mass_kg=round(weight_lb * 0.45359237 / tot, 2) if (weight_lb and tot) else None,
        mass_kg_computed=round(cat["mass_per_m"] * L / 1000, 2) if cat else None,
        placement_xyz=(0.0, 0.0, 0.0), placement_status="VALIDATED",
        local_datum_convention="START_END_TOP_OF_STEEL_AS_DRAWN", profile_rotation_deg=0.0,
        end1_condition="COPED_TOP" if any(c.end == "START" for c in copes) else "SQUARE",
        end2_condition="COPED_TOP" if any(c.end == "FINISH" for c in copes) else "SQUARE",
        evidence=SourceEvidence(extraction_method="SCHEDULE_TABLE",
                                raw_value=json.dumps({k_: v for k_, v in m["row"].items()
                                                      if k_ != "_y"})))
    part.features.holes = holes
    part.features.cope_features = copes
    part.features.copes = len(copes)
    asm = Assembly(assembly_mark=m["mark"], quantity=asm_qty, overall_length_mm=round(L, 2),
                   total_mass_kg=part.mass_kg, total_mass_kg_computed=part.mass_kg_computed,
                   finish=f"paint SEE SPEC, surface prep {f.get('surface_prep')}",
                   parts=[part])
    scale = report["scale_pt_per_in"]
    ds = DrawingSheet(
        sheet_id=f"{f.get('drawing_number')}{'-' + rev_mark if rev_mark else ''}",
        provenance=prov, assemblies=[asm],
        general_notes=list(tb["shop_notes"]) + [f"end setbacks {s}" for s in report["setbacks"]],
        scale_pt_per_mm=scale / mm if scale else None,
        scale_evidence=[f"{k_}: {v}" for k_, v in report["anchors"].items()])
    project = FabricationProject(project_name=f.get("project_name"),
                                 project_number=f.get("job_number"), sheets=[ds])
    project.blockers.extend(report["refused"])
    return project


def bundle(pdf: str | Path) -> tuple[FabricationProject, dict, dict]:
    sheet = read(pdf)
    report = solve(sheet)
    project = to_project(sheet, report)
    from .nc_release import grade_project
    grade_project(project)
    return project, report, sheet
