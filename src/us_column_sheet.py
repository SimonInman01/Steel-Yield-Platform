"""The US column assembly sheet: a rolled column and every plate welded to it.

Issued with the ACY9 beams and read the same way - every printed figure tied to
the line it sits on and every line to the steel it measures - but a column is
an assembly, and the fittings are what make it one: a base plate with anchor
holes, slotted shear tabs on the flanges and the web, and on the heavier
columns doubler plates, stiffeners and a cap.

**Where a plate is.** No single view says. An elevation gives a plate's run
along the column and one transverse extent; the other elevation or a section
gives the other. So every view's plate outlines are found as rectangles, each
is put into the column's own frame, and two of them that share an axis are
fused into a box. A box is only believed if its three extents are, to a
sixteenth, the thickness, width and length the bill of material states for
some plate - which is what turns two rectangles into *that* plate.

**The frame.** X runs up the column from the end the base plate sits on;
Z is the section depth (page-up in the front elevation); Y the flange width
(page-up in the plan, which a US sheet sets above the front, third angle).
A section cut looking back toward the base has +Y to its right and +Z up.

**Holes and slots** are taken in the view that sees their plate face-on, and
each one's position is the printed figure that dimensions it - an ordinate
from RD along the column, a chain from the centreline across it - with the
drawing asked only to agree.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from .fabrication_schema import (Assembly, Conflict, Contour, Cope, DrawingSheet, FabricationProject,
                                 Hole, MaterialDef, Part, ProfileDef, Provenance,
                                 ReleaseState, SourceEvidence)
from .imperial import ImperialError, MM_PER_INCH, parse_inches
from .us_beam_sheet import (AGREE_IN, ISSUED_FOR_FABRICATION, Dimension, Figure, Ink,
                            Seg, _catalogue, bill_of_material, dimensions, figures,
                            ink, title_block)

#: Two rectangles describe the same run along the member if their ends agree
#: this closely, in inches.
SAME_IN = 0.08
#: A fused box is a plate from the bill of material if every extent matches.
SIZE_TOL_IN = 1.0 / 16.0


# --------------------------------------------------------------------------
# Views
# --------------------------------------------------------------------------

@dataclass
class View:
    name: str
    kind: str                                # FRONT | PLAN | SECTION
    region: tuple[float, float, float, float]
    scale: float                             # pt per inch
    # elevations
    start: float = 0.0                       # page x of the column's base end
    end: float = 0.0
    centre: float = 0.0                      # page y of the centreline
    breaks: list[tuple[float, float]] = field(default_factory=list)
    removed_in: float | None = 0.0
    #: how much each break takes out, in page order; None where unsolved
    removed: list | None = None
    # sections
    cx: float = 0.0
    cy: float = 0.0
    right_is_plus_y: bool = True
    station_px: float | None = None          # where it is cut, in the front elevation
    #: printed stations along a broken elevation: (page x, inches from the base end)
    anchors: list = field(default_factory=list)
    #: dimensions inside the region that belong to a neighbouring view
    foreign: set = field(default_factory=set)

    @property
    def normal(self) -> str:
        return {"FRONT": "Y", "PLAN": "Z", "SECTION": "X"}[self.kind]

    @property
    def axes(self) -> tuple[str, str]:
        """Member axes along page x and page y."""
        return {"FRONT": ("X", "Z"), "PLAN": ("X", "Y"), "SECTION": ("Y", "Z")}[self.kind]

    def segment(self, px: float) -> int:
        """Which piece of a broken view a page x is on: 0 before the first break."""
        return sum(1 for b in self.breaks if px > (b[0] + b[1]) / 2)

    def x_in(self, px: float) -> float | None:
        # A broken view is in pieces, and within a piece page position and
        # station march together. So a station is read from the nearest printed
        # station on the same piece, and never measured across a break.
        if self.breaks and self.anchors:
            seg = self.segment(px)
            near = [a for a in self.anchors if self.segment(a[0]) == seg]
            if near:
                ax, av = min(near, key=lambda a: abs(a[0] - px))
                return av + (px - ax) / self.scale
        v = (px - self.start) / self.scale
        crossed = [i for i, b in enumerate(self.breaks) if px > b[1] - 0.01]
        if not crossed:
            return v
        if self.removed is not None:
            if any(self.removed[i] is None for i in crossed):
                if len(crossed) == len(self.breaks) and self.removed_in is not None:
                    return v + self.removed_in
                return None
            return v + sum(self.removed[i] for i in crossed)
        if self.removed_in is None:
            return None
        return v + self.removed_in

    def to_member(self, px: float, py: float) -> dict[str, float | None]:
        if self.kind == "SECTION":
            h = (px - self.cx) / self.scale
            return {"Y": h if self.right_is_plus_y else -h, "Z": (self.cy - py) / self.scale}
        v = (self.centre - py) / self.scale
        return {"X": self.x_in(px), ("Z" if self.kind == "FRONT" else "Y"): v}


def _merge(segs: list[Seg], horizontal: bool, gap: float = 1.0) -> list[tuple[float, float, float]]:
    """Collinear strokes joined: (level, lo, hi). Bridges dashes and breaks."""
    by: dict[float, list[tuple[float, float]]] = {}
    for s in segs:
        if horizontal and s.horizontal:
            by.setdefault(round(s.y0, 1), []).append(tuple(sorted((s.x0, s.x1))))
        elif not horizontal and s.vertical:
            by.setdefault(round(s.x0, 1), []).append(tuple(sorted((s.y0, s.y1))))
    out = []
    for lvl, spans in by.items():
        spans.sort()
        cur = list(spans[0])
        for a, b in spans[1:]:
            if a <= cur[1] + gap:
                cur[1] = max(cur[1], b)
            else:
                out.append((lvl, cur[0], cur[1]))
                cur = [a, b]
        out.append((lvl, cur[0], cur[1]))
    return out


def _covered(lines, level, lo, hi, tol=0.35) -> bool:
    need = hi - lo
    if need <= 0:
        return False
    got = 0.0
    for lvl, a, b in lines:
        if abs(lvl - level) <= tol:
            got += max(0.0, min(b, hi + tol) - max(a, lo - tol))
    return got >= need * 0.9


def rectangles(segs: list[Seg], region) -> list[tuple[float, float, float, float]]:
    """Every axis-aligned rectangle whose four sides are drawn in steel.

    Sides, not corners: a stiffener seen in section is bounded by the doubler's
    face, the flange's inner face and the flange tip, and none of those strokes
    stops at the stiffener's corner. So every pair of drawn heights and every
    pair of drawn widths is tried, and a rectangle is kept where ink covers all
    four of its sides.
    """
    x0r, y0r, x1r, y1r = region
    inside = [s for s in segs if x0r <= min(s.x0, s.x1) and max(s.x0, s.x1) <= x1r
              and y0r <= min(s.y0, s.y1) and max(s.y0, s.y1) <= y1r]
    # A corner clipped at 45 degrees (a stiffener cleared for the root fillet)
    # is bridged with the two sides it cuts across, so the plate's outline is
    # still found as its rectangle; the clip itself is kept separately.
    bridged = list(inside)
    for d in inside:
        if d.horizontal or d.vertical or d.length > 14:
            continue
        if abs(abs(d.x1 - d.x0) - abs(d.y1 - d.y0)) > 0.3:
            continue
        for (px, py), (qx, qy) in (((d.x0, d.y0), (d.x1, d.y1)), ((d.x1, d.y1), (d.x0, d.y0))):
            bridged.append(Seg(px, py, qx, py, d.width))    # along the side P is on
            bridged.append(Seg(qx, py, qx, qy, d.width))
    H = _merge(bridged, True)
    V = _merge(bridged, False)
    hl: dict[float, list] = {}
    for lvl, a, b in H:
        hl.setdefault(lvl, []).append((lvl, a, b))
    vl: dict[float, list] = {}
    for lvl, a, b in V:
        vl.setdefault(lvl, []).append((lvl, a, b))
    ys, xs = sorted(hl), sorted(vl)
    out = set()
    for i, xa in enumerate(xs):
        for xb in xs[i + 1:]:
            if xb - xa < 0.8:
                continue
            for j, ya in enumerate(ys):
                if not _covered(hl[ya], ya, xa, xb, tol=0.05):
                    continue
                for yb in ys[j + 1:]:
                    if yb - ya < 0.8:
                        continue
                    if (_covered(hl[yb], yb, xa, xb, tol=0.05)
                            and _covered(vl[xa], xa, ya, yb, tol=0.05)
                            and _covered(vl[xb], xb, ya, yb, tol=0.05)):
                        out.add((round(xa, 2), round(ya, 2), round(xb, 2), round(yb, 2)))
    return sorted(out)


def refine_scale(v: View, dims: list[Dimension]) -> dict:
    """The view's scale from its printed dimensions, where enough of them agree.

    The catalogue gives a first figure, but a section is drawn to the detailer's
    dimensions and a W14 is not exactly 14.67 wide on every sheet; the printed
    figures are the scale the drawing was made at.
    """
    x0, y0, x1, y1 = v.region
    ratios = []
    for d in dims:
        if d.kind != "LINEAR" or not d.figure.inches or d.figure.inches < 0.9:
            continue
        if d.axis == "X":
            if not (y0 <= d.at <= y1 and x0 <= d.a and d.b <= x1):
                continue
            if any(d.a < b[0] < d.b for b in v.breaks):
                continue
        else:
            if not (x0 <= d.at <= x1 and y0 <= d.a and d.b <= y1):
                continue
        ratios.append(d.drawn_pt / d.figure.inches)
    # The figures near the section's own scale, agreeing among themselves.
    near = sorted(r for r in ratios if abs(r / v.scale - 1) < 0.02)
    if len(near) >= 2:
        med = near[len(near) // 2]
        agree = [r for r in near if abs(r / med - 1) < 0.005]
        if len(agree) >= 2:
            v.scale = sum(agree) / len(agree)
            return {"dimension_anchors": len(agree), "profile_agrees": True}
    return {"dimension_anchors": len(ratios), "profile_agrees": None}


def _long_horizontals(k: Ink, min_len=100.0) -> list[Seg]:
    return [s for s in k.steel if s.horizontal and s.length >= min_len]


def find_elevations(k: Ink, cat: dict) -> list[View]:
    """The two long views of the member, told apart by their flange lines.

    The front elevation looks at the web: each flange is two lines, so it is
    four lines whose spacings stand in the section's own proportion - the
    flange thickness at top and bottom, the depth overall. The plan looks at a
    flange: two lines, the flange width apart at the same scale. Recognised by
    that shape, not by how far apart lines happen to be on the page - a 30 in
    girder at 1:16 is deeper than any gap a fixed limit would allow.
    """
    imp = cat["imperial"]
    d_in, bf_in, tf_in = imp["d_in"], imp["bf_in"], imp["tf_in"]
    # A member line is drawn in pieces - one for each stretch between breaks,
    # and the end pieces can be short - so every horizontal steel stroke is
    # gathered by height and chained across gaps a break could leave.
    rows: dict[float, list] = {}
    for s_ in k.steel:
        if s_.horizontal:
            rows.setdefault(round(s_.y0, 1), []).append(s_)
    lines = []
    for y, segs in rows.items():
        segs.sort(key=lambda g: min(g.x0, g.x1))
        chain = [segs[0]]
        for g in segs[1:]:
            if min(g.x0, g.x1) - max(max(c.x0, c.x1) for c in chain) < 6:
                chain.append(g)
            else:
                if max(max(c.x0, c.x1) for c in chain) - min(min(c.x0, c.x1) for c in chain) >= 150:
                    break
                chain = [g]
        lo = min(min(g.x0, g.x1) for g in chain)
        hi = max(max(g.x0, g.x1) for g in chain)
        if hi - lo >= 150:
            lines.append((y, lo, hi, chain))
    lines.sort()

    def same_run(p, q):
        # The same stretch of member. An end can be cut back (a cope takes the
        # top flange line in from the end), so one end matching closely and the
        # two overlapping almost entirely is enough.
        ov = min(p[2], q[2]) - max(p[1], q[1])
        span = max(p[2], q[2]) - min(p[1], q[1])
        if (abs(p[1] - q[1]) < 3 or abs(p[2] - q[2]) < 3) and ov > 0.9 * span:
            return True
        # Coped at both ends: neither end matches, but a cope only ever takes
        # steel away, so the shorter line lies wholly within the longer.
        short, long_ = (p, q) if p[2] - p[1] < q[2] - q[1] else (q, p)
        return (short[1] >= long_[1] - 3 and short[2] <= long_[2] + 3
                and ov > 0.8 * span)

    views, used = [], set()
    for i, l0 in enumerate(lines):
        for j in range(i + 1, len(lines)):
            l3 = lines[j]
            if not same_run(l0, l3):
                continue
            depth = l3[0] - l0[0]
            scale = depth / d_in
            tf = tf_in * scale
            inner = [l for l in lines if same_run(l0, l) and
                     (abs(l[0] - (l0[0] + tf)) < max(0.6, 0.15 * tf) or
                      abs(l[0] - (l3[0] - tf)) < max(0.6, 0.15 * tf))]
            if len(inner) >= 2 and 1.0 < scale < 20:
                views.append(_elevation("FRONT", [l0, l3] + inner, scale))
                used |= {l0[0], l3[0]} | {l[0] for l in inner}
                break
        if views:
            break
    if not views:
        return []
    front = views[0]
    for i, l0 in enumerate(lines):
        if l0[0] in used:
            continue
        for l1 in lines[i + 1:]:
            if l1[0] in used or not same_run(l0, l1):
                continue
            if abs((l1[0] - l0[0]) / (bf_in * front.scale) - 1) < 0.04:
                views.append(_elevation("PLAN", [l0, l1], front.scale))
                break
        if len(views) == 2:
            break
    return views


def _elevation(kind, lines, scale) -> View:
    ys = sorted(l[0] for l in lines)
    start = min(l[1] for l in lines)
    end = max(l[2] for l in lines)
    outer = [l for l in lines if l[0] in (ys[0], ys[-1])]

    def gaps(segs):
        sp = sorted((min(g.x0, g.x1), max(g.x0, g.x1)) for g in segs)
        return [(a[1], b[0]) for a, b in zip(sp, sp[1:]) if 0.05 < b[0] - a[1] < 6]
    top, bot = gaps(outer[0][3]), gaps(outer[-1][3])
    breaks = [t for t in top if any(abs(t[0] - b[0]) < 0.6 for b in bot)]
    return View(name=kind, kind=kind, region=(start - 110, ys[0] - 130, end + 110, ys[-1] + 130),
                scale=scale, start=start, end=end, centre=(ys[0] + ys[-1]) / 2, breaks=breaks)


def find_sections(page, figs: list[Figure], k: Ink, cat: dict, front: View | None) -> list[View]:
    out = []
    d_in, bf_in = cat["imperial"]["d_in"], cat["imperial"]["bf_in"]
    for f in figs:
        m = re.fullmatch(r"([A-Z]) - \1", f.text)
        if not m:
            continue
        letter = m.group(1)
        region = (f.cx - 170, f.bbox[1] - 230, f.cx + 170, f.bbox[1])
        hs = [s for s in k.steel if s.horizontal and region[0] <= min(s.x0, s.x1)
              and max(s.x0, s.x1) <= region[2] and region[1] <= s.y0 <= region[3]]
        best = None
        H = _merge(hs, True, gap=0.6)
        for i, (ya, a0, a1) in enumerate(H):
            for yb, b0, b1 in H[i + 1:]:
                if abs(a0 - b0) > 0.6 or abs(a1 - b1) > 0.6 or abs(ya - yb) < 5:
                    continue
                width, depth = a1 - a0, abs(yb - ya)
                if abs((depth / width) / (d_in / bf_in) - 1) >= 0.04:
                    continue
                # A flange has two faces. A square plate in the same view has
                # the same proportions but no inner face a flange thickness in.
                tf = cat["imperial"]["tf_in"] * width / bf_in
                lo, hi = min(ya, yb), max(ya, yb)
                def face(y):
                    return any(abs(yy - y) < 0.5 and (abs(x0 - a0) < 0.8 or abs(x1 - a1) < 0.8)
                               for yy, x0, x1 in H)
                if face(lo + tf) and face(hi - tf):
                    if best is None or width > best[0]:
                        best = (width, a0, a1, min(ya, yb), max(ya, yb))
        if best is None:
            continue
        width, a0, a1, top, bot = best
        v = View(name=f"{letter}-{letter}", kind="SECTION",
                 region=(a0 - 90, top - 90, a1 + 90, bot + 90),
                 scale=width / bf_in, cx=(a0 + a1) / 2, cy=(top + bot) / 2)
        # Which way it looks: the cut's arrowheads in the front elevation.
        if front is not None:
            heads = _section_arrows(k, figs, letter, front)
            if heads:
                v.station_px, v.right_is_plus_y = heads
        out.append(v)
    return out


def _section_arrows(k: Ink, figs, letter, front: View):
    """The heavy triangles that mark a cut: where it is and which way it looks."""
    tri = [s for s in k_heavy(k) if not s.horizontal and not s.vertical and s.length < 12]
    cut_lines = [s for s in k_heavy(k) if s.vertical and 15 < s.length < 40]
    labels = [f for f in figs if f.text == letter and front.region[0] <= f.cx <= front.region[2]]
    stations = set()
    found = None
    for lab in labels:
        # The cut line beside its letter - not a rule of the bill of material,
        # which is drawn in the same heavy pen.
        beside = [s for s in cut_lines if min(s.y0, s.y1) - 25 <= lab.cy <= max(s.y0, s.y1) + 25]
        line = min(beside, key=lambda s: abs(s.x0 - lab.cx), default=None)
        if line is None or abs(line.x0 - lab.cx) > 20:
            continue
        near = [s for s in tri if abs((s.y0 + s.y1) / 2 - min(line.y0, line.y1)) < 8
                or abs((s.y0 + s.y1) / 2 - max(line.y0, line.y1)) < 8]
        if not near:
            continue
        xs = [p for s in near for p in (s.x0, s.x1)]
        tip = min(xs) if sum(1 for x in xs if abs(x - min(xs)) < 0.2) >= 2 else max(xs)
        looks_minus_x = tip < line.x0
        stations.add(round(line.x0, 0))
        if found is None:
            found = (line.x0, looks_minus_x)
    if found is None:
        return None
    # One section cut at several places (a typical detail at each tab) sees
    # each of them; there is no single station to hold it to.
    if len(stations) > 1:
        return None, found[1]
    return found


_HEAVY: dict[int, list[Seg]] = {}


def k_heavy(k: Ink) -> list[Seg]:
    return _HEAVY.get(id(k), [])


def heavy_ink(page, k: Ink) -> None:
    segs = []
    for dr in page.get_drawings():
        w = dr.get("width") or 0
        if 1.3 <= w <= 1.5:
            for it in dr["items"]:
                if it[0] == "l":
                    a, b = it[1], it[2]
                    segs.append(Seg(a.x, a.y, b.x, b.y, w))
    _HEAVY[id(k)] = segs


# --------------------------------------------------------------------------
# Plates
# --------------------------------------------------------------------------

_PLATE = re.compile(r"^(PL|FL|BAR)\s*(?P<t>[\d\s/]+)\"?\s*X\s*(?P<w>[\d\s/]+)\"?$", re.I)


def plate_size(desc: str, length: str) -> tuple[float, float, float] | None:
    m = _PLATE.match(desc.replace("”", '"').strip())
    if not m:
        return None
    try:
        return (parse_inches(m.group("t")), parse_inches(m.group("w")),
                parse_inches(length))
    except ImperialError:
        return None


@dataclass
class Rect:
    view: View
    page: tuple[float, float, float, float]
    ranges: dict[str, tuple[float, float]]
    #: ends of a range that stop on the column's own outline, where the plate
    #: goes on behind the flange and only its projecting part is drawn
    hidden: dict[str, set[str]] = field(default_factory=dict)
    #: drawn in hidden (dashed) ink: placed with less care than a solid outline
    dashed: bool = False


def view_rects(v: View, k: Ink, half: dict[str, float] | None = None) -> list[Rect]:
    """``half``: the column's half-depth (Z) and half-width (Y), in inches."""
    out = []
    # Steel drawn, then steel hidden behind it: a plate under a flange is
    # drawn dashed in the view that looks through the flange at it.
    found = rectangles(k.steel, v.region)
    solid = len(found)
    found += [r for r in rectangles(getattr(k, "hidden", []), v.region) if r not in found]
    for n, (x0, y0, x1, y1) in enumerate(found):
        a, b = v.to_member(x0, y1), v.to_member(x1, y0)
        ranges = {}
        for ax in v.axes:
            if a.get(ax) is None or b.get(ax) is None:
                break
            ranges[ax] = tuple(sorted((a[ax], b[ax])))
        else:
            hidden: dict[str, set[str]] = {}
            if half and v.kind != "SECTION":
                ax = v.axes[1]
                lo, hi = ranges[ax]
                h = half[ax]
                for end, val in (("lo", lo), ("hi", hi)):
                    if abs(abs(val) - h) < 0.1:
                        # The edge on the outline is only the edge if the
                        # plate stands off the column on that side.
                        other = hi if end == "lo" else lo
                        if abs(other) > h and (val > 0) == (other > 0):
                            hidden.setdefault(ax, set()).add(end)
            out.append(Rect(v, (x0, y0, x1, y1), ranges, hidden, dashed=n >= solid))
    return out


def _agree(r1, r2, tol=SAME_IN) -> bool:
    return abs(r1[0] - r2[0]) <= tol and abs(r1[1] - r2[1]) <= tol


def fuse(rects: list[Rect]) -> list[dict]:
    """Boxes from two rectangles in different views that share an axis."""
    boxes = []
    for i, a in enumerate(rects):
        for b in rects[i + 1:]:
            if a.view is b.view:
                continue
            shared = set(a.ranges) & set(b.ranges)
            if len(shared) != 1:
                continue
            ax = shared.pop()
            ra, rb = a.ranges[ax], b.ranges[ax]
            ha, hb = a.hidden.get(ax, set()), b.hidden.get(ax, set())
            if not _agree_hidden(ra, ha, rb, hb):
                continue
            box = dict(a.ranges)
            box.update(b.ranges)
            # The shared axis: the fuller of the two, where one was cut short
            # by the column standing in front of it.
            box[ax] = (min(ra[0], rb[0]) if ("lo" in ha or "lo" in hb) else ra[0],
                       max(ra[1], rb[1]) if ("hi" in ha or "hi" in hb) else ra[1])
            if set(box) != {"X", "Y", "Z"}:
                continue
            # A section sees only what is behind its cut, toward the base.
            for r in (a, b):
                if r.view.kind == "SECTION" and r.view.station_px is not None:
                    front_x = _front_x(rects, r.view)
                    if front_x is not None and box["X"][0] > front_x + SAME_IN:
                        break
            else:
                boxes.append({"box": box, "from": (a, b)})
    # Where the same plate is fused more than once, a box from solid outlines
    # is the one kept: a dashed outline confirms, it does not measure.
    boxes.sort(key=lambda bx: sum(r.dashed for r in bx["from"]))
    return boxes


def _agree_hidden(ra, ha, rb, hb, tol=SAME_IN) -> bool:
    for i, end in ((0, "lo"), (1, "hi")):
        hid_a, hid_b = end in ha, end in hb
        if hid_a and hid_b:
            continue
        if hid_a:
            # a stops at the outline; b must reach at least that far in
            if (rb[i] > ra[i] + tol) if end == "lo" else (rb[i] < ra[i] - tol):
                return False
        elif hid_b:
            if (ra[i] > rb[i] + tol) if end == "lo" else (ra[i] < rb[i] - tol):
                return False
        elif abs(ra[i] - rb[i]) > tol:
            return False
    return True


def _front_x(rects, sec: View):
    fronts = [r.view for r in rects if r.view.kind == "FRONT"]
    if not fronts or sec.station_px is None:
        return None
    return fronts[0].x_in(sec.station_px)


NEAR_IN = 0.25


def match_plates(boxes: list[dict], plates: list[dict]) -> dict[str, list[dict]]:
    """Each BOM plate's instances: boxes whose sorted extents are its size.

    A plate the bill lists that no box matches exactly is tried once more
    against boxes within a quarter inch on one extent - a plate drawn shorter
    or longer than it is scheduled. Those are kept, marked with the drawn
    size, so the disagreement is raised rather than the plate quietly lost.
    """
    found = _match(boxes, plates, SIZE_TOL_IN)
    for p in plates:
        if found[p["mark"]]:
            continue
        near = _match(boxes, [p], NEAR_IN)[p["mark"]]
        taken = [b for q in found.values() for b in q]
        near = [n for n in near if not any(all(_agree(n["box"][ax], t["box"][ax], 0.1) for ax in AXES)
                                           for t in taken)]
        for n in near:
            n["size_disagrees"] = True
        found[p["mark"]] = near
    return found


def _match(boxes: list[dict], plates: list[dict], tol: float) -> dict[str, list[dict]]:
    found: dict[str, list[dict]] = {p["mark"]: [] for p in plates}
    for b in boxes:
        ext = {ax: b["box"][ax][1] - b["box"][ax][0] for ax in "XYZ"}
        got = sorted(ext.values())
        for p in plates:
            want = sorted(p["size"])
            off = [abs(g - w) for g, w in zip(got, want)]
            if all(o <= SIZE_TOL_IN for o in off) or (tol > SIZE_TOL_IN and max(off) <= tol
                                                       and sum(o > SIZE_TOL_IN for o in off) == 1):
                same = next((x for x in found[p["mark"]] if all(
                    _agree(x["box"][ax], b["box"][ax], 0.1) for ax in "XYZ")), None)
                if same is None:
                    found[p["mark"]].append({"box": b["box"], "extent": ext,
                                             "views": sorted({r.view.name for r in b["from"]})})
                else:
                    same["views"] = sorted(set(same["views"]) | {r.view.name for r in b["from"]})
    return found


# --------------------------------------------------------------------------
# Closed outlines, holes and slots straight from the drawing's paths
# --------------------------------------------------------------------------

@dataclass
class Outline:
    pts: list[tuple[float, float]]           # page points, closed

    @property
    def bbox(self):
        xs = [p[0] for p in self.pts]
        ys = [p[1] for p in self.pts]
        return (min(xs), min(ys), max(xs), max(ys))


@dataclass
class Feature:
    kind: str                                # ROUND | SLOT
    cx: float
    cy: float
    w_pt: float                              # across (diameter for a round hole)
    l_pt: float                              # overall length (= w for round)
    long_axis: str | None                    # "x" | "y" on the page, for a slot


def outlines_and_features(page, frame) -> tuple[list[Outline], list[Feature]]:
    """Closed steel outlines (a clipped stiffener is not a rectangle), and holes.

    A hole is a filled circle; a slot is a filled obround drawn as straight
    chords. Both are drawn true size, so the drawn size is evidence of its own.
    """
    outlines, feats = [], []
    fx0, fy0, fx1, fy1 = frame
    for dr in page.get_drawings():
        r = dr["rect"]
        if r.x0 < fx0 or r.x1 > fx1 or r.y0 < fy0 or r.y1 > fy1:
            continue
        items = dr["items"]
        kinds = "".join(i[0] for i in items)
        filled = dr.get("fill") is not None and dr.get("width") is None
        if filled and kinds and set(kinds) == {"c"} and len(kinds) >= 4 and r.width > 2.5:
            pts = [i[1] for i in items]
            cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
            rad = sum(math.hypot(p.x - cx, p.y - cy) for p in pts) / len(pts)
            feats.append(Feature("ROUND", cx, cy, 2 * rad, 2 * rad, None))
        elif filled and kinds and set(kinds) == {"l"} and len(kinds) >= 8 and min(r.width, r.height) > 2.5:
            w, h = r.width, r.height
            feats.append(Feature("SLOT", (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2,
                                 min(w, h), max(w, h), "x" if w > h else "y"))
        elif not filled and 0.5 <= (dr.get("width") or 0) <= 0.65 and set(kinds) == {"l"} \
                and len(items) >= 5:
            pts = [(items[0][1].x, items[0][1].y)] + [(i[2].x, i[2].y) for i in items]
            if math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 0.3:
                # A closed path that is not simply four sides: keep its shape.
                diag = any(abs(a[0] - b[0]) > 0.3 and abs(a[1] - b[1]) > 0.3
                           for a, b in zip(pts, pts[1:]))
                if diag:
                    outlines.append(Outline(pts[:-1]))
    return outlines, feats


def outline_rects(v: View, outlines: list[Outline], half) -> list[Rect]:
    out = []
    for o in outlines:
        x0, y0, x1, y1 = o.bbox
        if not (v.region[0] <= x0 and x1 <= v.region[2] and v.region[1] <= y0 and y1 <= v.region[3]):
            continue
        a, b = v.to_member(x0, y1), v.to_member(x1, y0)
        if any(a.get(ax) is None for ax in v.axes):
            continue
        r = Rect(v, (x0, y0, x1, y1), {ax: tuple(sorted((a[ax], b[ax]))) for ax in v.axes})
        r.outline = o
        out.append(r)
    return out


def _callouts(figs: list[Figure]) -> list[dict]:
    out = []
    for f in figs:
        t = f.text.replace("”", '"')
        m = re.search(r'\(([\d /]+)"\s*x\s*([\d /]+)"\)\s*SLOTS', t)
        if m:
            try:
                out.append({"kind": "SLOT", "w": parse_inches(m.group(1)),
                            "l": parse_inches(m.group(2)), "fig": f})
            except ImperialError:
                pass
            continue
        m = re.fullmatch(r'([\d /]+)"\s*Ø', t)
        if m:
            try:
                out.append({"kind": "ROUND", "w": parse_inches(m.group(1)),
                            "l": parse_inches(m.group(1)), "fig": f})
            except ImperialError:
                pass
    return out


# --------------------------------------------------------------------------
# Printed positions: each view's dimensions as a graph from its datum
# --------------------------------------------------------------------------

def _graph(edges: list[tuple[float, float, float, Dimension]], anchor: float,
           sign: float = 1.0) -> dict[float, tuple[float, list[str]]]:
    """Values of every node reachable from the anchor, by printed figures only.

    ``edges`` are (page_lo, page_hi, inches, dim). Moving to a higher page
    coordinate adds ``sign * inches``. A node is a page coordinate; two within
    0.35 pt are the same node.
    """
    known: dict[float, tuple[float, list[str]]] = {anchor: (0.0, [])}

    def find(p):
        for q in known:
            if abs(q - p) <= 0.35:
                return q
        return None

    changed = True
    while changed:
        changed = False
        for lo, hi, val, d in edges:
            ql, qh = find(lo), find(hi)
            if ql is not None and qh is None:
                base, path = known[ql]
                known[hi] = (base + sign * val, path + [d.figure.text])
                changed = True
            elif qh is not None and ql is None:
                base, path = known[qh]
                known[lo] = (base - sign * val, path + [d.figure.text])
                changed = True
    return known


def _lookup(values: dict[float, tuple[float, list[str]]], p: float, tol=0.35):
    best = None
    for q, v in values.items():
        if abs(q - p) <= tol and (best is None or abs(q - p) < best[0]):
            best = (abs(q - p), v)
    return best[1] if best else None


def assign_between_views(els: list[View], dims: list[Dimension], k: Ink, half: dict) -> None:
    """A row of stations printed between two elevations belongs to the one its
    extension lines run to. The views are not quite aligned on the page, so a
    station read in the wrong one is a point or two out - a third of an inch."""
    def band(v):
        h = half["Z" if v.kind == "FRONT" else "Y"] * v.scale
        return v.centre - h, v.centre + h

    for d in dims:
        if d.axis != "X":
            continue
        claim = [v for v in els if v.region[1] <= d.at <= v.region[3]]
        if len(claim) < 2:
            continue
        ends = [d.b] if d.kind == "ORDINATE" else [d.a, d.b]
        reach = []
        for x in ends:
            for g in k.dim:
                if g.vertical and abs(g.x0 - x) < 0.3 and min(g.y0, g.y1) - 1 <= d.at <= max(g.y0, g.y1) + 1:
                    far = max((g.y0, g.y1), key=lambda y: abs(y - d.at))
                    reach.append(far)
        if not reach:
            continue
        far = max(reach, key=lambda y: abs(y - d.at))
        owner = min(claim, key=lambda v: min(abs(far - y) for y in band(v)))
        for v in claim:
            if v is not owner:
                v.foreign.add(id(d))


def printed_positions(v: View, dims: list[Dimension]) -> dict[str, dict]:
    """Per member axis seen in this view, the printed value at each page node."""
    x0, y0, x1, y1 = v.region
    hor, ver = [], []
    for d in dims:
        if id(d) in v.foreign:
            continue
        a = v.start if d.kind == "ORDINATE" else d.a
        if d.axis == "X" and y0 <= d.at <= y1 and x0 - 2 <= min(a, d.b) and max(a, d.b) <= x1 + 2:
            hor.append((min(a, d.b), max(a, d.b), d.figure.inches, d))
        elif d.axis == "Y" and x0 <= d.at <= x1 and y0 - 2 <= d.a and d.b <= y1 + 2:
            ver.append((d.a, d.b, d.figure.inches, d))
    if v.kind == "SECTION":
        return {"Y": _graph(hor, v.cx, 1.0 if v.right_is_plus_y else -1.0),
                "Z": _graph(ver, v.cy, -1.0)}
    return {"X": _graph(hor, v.start, 1.0),
            ("Z" if v.kind == "FRONT" else "Y"): _graph(ver, v.centre, -1.0)}


# --------------------------------------------------------------------------
# Reading a sheet
# --------------------------------------------------------------------------

AXES = ("X", "Y", "Z")
UNIT = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}
POS_TOL_IN = 3.0 / 64.0


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _neg(a):
    return tuple(-x for x in a)


def read(pdf: str | Path) -> dict:
    pdf = Path(pdf)
    page = pymupdf.open(pdf)[0]
    W, H = page.rect.width, page.rect.height
    figs = figures(page)
    tb = title_block(page)
    bom = bill_of_material(page)
    rows = bom.get("rows") or []
    member_row = next((r for r in rows if re.match(
        r"^W\d+X\d+", (r.get("description") or "").replace(" ", "").upper())), None)
    if member_row is None:
        raise ValueError("no rolled section in the bill of material")
    asm_row = next((r for r in rows if r.get("mark") and r is not member_row
                    and not plate_size(r.get("description") or "", r.get("length") or "")), None)
    designation = member_row["description"].replace(" ", "").upper()
    cat = _catalogue(designation)
    if cat is None:
        raise ValueError(f"{designation} is not in the AISC catalogue")
    plates = []
    for r in rows:
        if r is member_row or r is asm_row:
            continue
        size = plate_size(r.get("description") or "", r.get("length") or "")
        if size and r.get("mark"):
            plates.append({"mark": r["mark"], "size": size, "row": r})
    # Drawing ink: everything outside the title block and the bill.
    bx = bom.get("bbox") or (W, H, W, H)
    frame = (40, 40, W - 40, H - 40)
    k = ink(page, frame)
    heavy_ink(page, k)
    k.dim = [s for s in k.dim if not (min(s.x0, s.x1) >= bx[0] - 2 and min(s.y0, s.y1) >= bx[1] - 2)]
    # The title block starts at its revision table's header row; a fixed corner
    # of the page cuts off a section label set low beside it.
    rev = [w for w in page.get_text("words") if w[4] == "REV." and w[0] > W * 0.6]
    tb_x, tb_y = (min(w[0] for w in rev) - 2, min(w[1] for w in rev) - 2) if rev else (W * 0.68, H * 0.62)
    in_drawing = [f for f in figs if not (f.cx > tb_x and f.cy > tb_y)
                  and not (f.cx >= bx[0] - 2 and f.cy >= bx[1] - 25)]
    dims = dimensions(in_drawing, k, 0.0)
    return {"page": page, "pdf": pdf, "figures": in_drawing, "title": tb, "bom": bom,
            "member_row": member_row, "asm_row": asm_row, "designation": designation,
            "catalogue": cat, "plates": plates, "ink": k, "dimensions": dims}


def solve(sheet: dict) -> dict:
    k, cat, dims = sheet["ink"], sheet["catalogue"], sheet["dimensions"]
    imp = cat["imperial"]
    half = {"Z": imp["d_in"] / 2, "Y": imp["bf_in"] / 2}
    report: dict = {"refused": [], "notes": [], "checks": [], "views": []}
    els = find_elevations(k, cat)
    front = next((v for v in els if v.kind == "FRONT"), None)
    plan = next((v for v in els if v.kind == "PLAN"), None)
    if front is None:
        raise ValueError("no front elevation of the column found")
    secs = find_sections(sheet["page"], sheet["figures"], k, cat, front)
    views = els + secs
    assign_between_views(els, dims, k, half)
    for v in views:
        info = refine_scale(v, [d for d in dims if id(d) not in v.foreign])
        report["views"].append({"view": v.name, "kind": v.kind,
                                "scale_pt_per_in": round(v.scale, 4),
                                "scale": f"1:{72 / v.scale:.1f}".replace(".0", ""),
                                "dimension_anchors": info["dimension_anchors"],
                                "looks": (None if v.kind != "SECTION" else
                                          ("toward base, +Y right" if v.right_is_plus_y
                                           else "toward top, +Y left"))})

    # The breaks. Each takes out an unknown length; every printed dimension
    # along the member that crosses one or more of them is an equation
    #     printed = drawn / scale + (what the breaks it crosses took out)
    # Solved together, and then every one of them has to agree again.
    import numpy as np
    length_in = parse_inches(sheet["member_row"]["length"])
    for v in els:
        if not v.breaks:
            continue
        rows, rhs, used = [], [], []
        for d in dims:
            if id(d) in v.foreign:
                continue
            if d.axis != "X" or not (v.region[1] <= d.at <= v.region[3]) or not d.figure.inches:
                continue
            lo = v.start if d.kind == "ORDINATE" else min(d.a, d.b)
            hi = d.b if d.kind == "ORDINATE" else max(d.a, d.b)
            row = [1.0 if lo < b[0] < hi else 0.0 for b in v.breaks]
            if not any(row):
                continue
            rows.append(row)
            rhs.append(d.figure.inches - (hi - lo) / v.scale)
            used.append(d)
        if not rows:
            v.removed_in, v.removed = None, [None] * len(v.breaks)
            report["refused"].append(f"BREAK_UNMEASURED in {v.name}")
            continue
        A, y = np.array(rows), np.array(rhs)
        sol, *_ = np.linalg.lstsq(A, y, rcond=None)
        # A break no equation separates from the others is not solved alone.
        removed = []
        for i in range(len(v.breaks)):
            e = np.zeros(len(v.breaks))
            e[i] = 1.0
            solvable = np.linalg.matrix_rank(np.vstack([A, e])) == np.linalg.matrix_rank(A)
            removed.append(float(sol[i]) if solvable else None)
        v.removed = removed
        full = [r for r, row in zip(rhs, rows) if all(row)]
        v.removed_in = float(np.dot(sol, np.ones(len(v.breaks)))) if (
            all(r is not None for r in removed) or full) else None
        for d, row, r in zip(used, rows, rhs):
            pred = float(np.dot(sol, row))
            ok = abs(pred - r) <= POS_TOL_IN
            report["checks"].append({"what": f"{v.name}: {d.figure.text} across "
                                             f"{int(sum(row))} break{'s' if sum(row) > 1 else ''}",
                                     "printed_in": d.figure.inches,
                                     "drawn_in": d.figure.inches - r + pred, "ok": ok})
            if not ok:
                report["refused"].append(f"BREAK_INCONSISTENT in {v.name}: {d.figure.text}")
        report["notes"].append(f"{v.name}: {len(v.breaks)} break(s) remove "
                               + ", ".join("?" if r is None else f"{r:.3f} in" for r in removed))
    # The printed stations on each broken elevation. Two stations on the same
    # piece must be as far apart on the page as their difference at the
    # view's scale; a pair that is not has a break between them that the ink
    # did not show, and neither is used to place anything.
    for v in els:
        if not v.breaks:
            continue
        known = printed_positions(v, dims)["X"]
        anchors = sorted((px, val) for px, (val, _) in known.items())
        bad = set()
        for i, (pa, va) in enumerate(anchors):
            for pb, vb in anchors[i + 1:]:
                if v.segment(pa) == v.segment(pb) and abs((pb - pa) / v.scale - (vb - va)) > POS_TOL_IN:
                    bad |= {pa, pb}
        v.anchors = [a for a in anchors if a[0] not in bad]
        segs = {v.segment(a[0]) for a in v.anchors}
        report["notes"].append(f"{v.name}: {len(v.breaks) + 1} pieces, printed stations on "
                               f"{len(segs)}" + (f"; {len(bad)} disagree" if bad else ""))
        if bad:
            report["refused"].append(f"BREAK_INCONSISTENT in {v.name}: printed stations "
                                     "on one piece disagree with the drawing")
    # The front and the plan are one projection, side by side: a piece of one
    # with no printed station takes the stations printed on the same piece of
    # the other - but only where every break lines up between them at one page
    # shift, which is what proves the two views are drawn in register.
    for v in els:
        for o in els:
            if o is v or not v.breaks or len(o.breaks) != len(v.breaks):
                continue
            shift = o.start - v.start
            if any(abs((ob[0] + ob[1]) / 2 - (vb[0] + vb[1]) / 2 - shift) > 0.3
                   for ob, vb in zip(o.breaks, v.breaks)):
                continue
            have = {v.segment(a[0]) for a in v.anchors}
            lent = [(ax - shift, val) for ax, val in o.anchors
                    if o.segment(ax) not in have]
            if lent:
                v.anchors = sorted(v.anchors + lent)
                report["notes"].append(f"{v.name}: {len(lent)} printed station(s) taken from "
                                       f"{o.name}, drawn in register {shift:+.2f} pt along")
    for v in secs:
        v.station_x_in = front.x_in(v.station_px) if v.station_px is not None else None
    # The column's own length, against the overall dimension less the base plate.
    report["member_length_in"] = length_in

    # Plates.
    rects = [r for v in views for r in view_rects(v, k, half)]
    outlines, feats = outlines_and_features(sheet["page"], (40, 40, sheet["page"].rect.width - 40,
                                                            sheet["page"].rect.height - 40))
    for v in views:
        rects += outline_rects(v, outlines, half)
    boxes = fuse(rects)
    found = match_plates(boxes, sheet["plates"])
    for b in boxes:                       # keep the outline a box came from
        for r in b["from"]:
            if getattr(r, "outline", None) is not None:
                for inst in found.values():
                    for i in inst:
                        if all(_agree(i["box"][ax], b["box"][ax], 0.1) for ax in AXES):
                            i.setdefault("outline", (r.view, r.outline))
    # Two plates cannot occupy the same steel. Where the bill wants fewer of a
    # plate than were fused, an instance lying inside another plate's box is a
    # phantom: in the plan a short tab seen edge-on falls inside a longer one's
    # strip, and that strip fused with the short tab's own section gives the
    # long tab a second instance exactly where the short one is (101C10: p29
    # over p9).
    asm_q0 = int((sheet["asm_row"] or {}).get("qty_total") or 1)
    def _vol(a, b):
        v = 1.0
        for ax in AXES:
            lo, hi = max(a[ax][0], b[ax][0]), min(a[ax][1], b[ax][1])
            if hi - lo <= 0.05:
                return 0.0
            v *= hi - lo
        return v
    for p in sheet["plates"]:
        row = p["row"]
        want = int(row.get("qty_total") or 0) // max(asm_q0, 1) or int(row.get("qty_each") or 1)
        inst = found[p["mark"]]
        if len(inst) <= want:
            continue
        others = [i for q, li in found.items() if q != p["mark"] for i in li]
        keep = [i for i in inst if not any(_vol(i["box"], o["box"]) > 0 for o in others)]
        if len(keep) >= want:
            keep.sort(key=lambda i: -len(i["views"]))
            dropped = len(inst) - want
            found[p["mark"]] = keep[:want]
            report["notes"].append(f"{p['mark']}: {dropped} fused box(es) inside another plate discarded")
    plates_out = []
    for p in sheet["plates"]:
        row = p["row"]
        asm_q = int((sheet["asm_row"] or {}).get("qty_total") or 1)
        want = int(row.get("qty_total") or 0) // max(asm_q, 1) or int(row.get("qty_each") or 1)
        inst = found[p["mark"]]
        plates_out.append({"mark": p["mark"], "size_in": p["size"], "row": row,
                           "per_assembly": want, "instances": inst,
                           "placed": len(inst) == want})
        if len(inst) != want:
            report["refused"].append(
                f"PLATE_NOT_PLACED: {p['mark']} - the bill wants {want} per column, "
                f"{len(inst)} found in two views at its size")

    # Holes and slots: each in the view that sees its plate face-on.
    callouts = _callouts(sheet["figures"])
    printed = {v.name: printed_positions(v, dims) for v in views}
    member_feats = []
    for f in feats:
        placed = False
        for v in sorted(views, key=lambda v: v.kind != "SECTION"):
            x0, y0, x1, y1 = v.region
            if not (x0 <= f.cx <= x1 and y0 <= f.cy <= y1):
                continue
            mc = v.to_member(f.cx, f.cy)
            if any(mc.get(ax) is None for ax in v.axes):
                continue
            for p in plates_out:
                for n, inst in enumerate(p["instances"]):
                    box = inst["box"]
                    t_axis = min(AXES, key=lambda ax: box[ax][1] - box[ax][0])
                    if t_axis != v.normal:
                        continue
                    if _hidden_by_column(v, box, mc, half):
                        continue
                    if all(box[ax][0] - 0.1 <= mc[ax] <= box[ax][1] + 0.1 for ax in v.axes):
                        inst.setdefault("features", []).append(_feature(f, v, mc, printed[v.name], callouts))
                        placed = True
                        break
                if placed:
                    break
            if placed:
                break
            if v.kind != "SECTION" and abs(mc[v.axes[1]]) <= half[v.axes[1]] + 0.05:
                member_feats.append(_feature(f, v, mc, printed[v.name], callouts))
                placed = True
                break
    report["member_features"] = member_feats
    report["plates"] = plates_out
    report["views_obj"] = views
    report["front"], report["plan"] = front, plan
    # Weld sizes, as printed beside their symbols: recorded, not modelled.
    used = {id(d.figure) for d in dims}
    report["weld_sizes"] = sorted({f.text for f in sheet["figures"] if id(f) not in used
                                   and re.fullmatch(r"\d+/\d+", f.text)})
    return report


def _hidden_by_column(v: View, box: dict, mc: dict, half: dict) -> bool:
    """Is this plate behind the column, where the feature is drawn?

    The plan is looked at from +Z: inside the flange width, the top flange is
    the nearest steel, and a plate below it cannot be what a solid hole mark
    there belongs to - on 111C15 six holes in that flange sit straight over the
    p20 web plates and were given to them. The front is looked at from -Y: the
    web hides whatever stands on its far side between the flanges.
    """
    if v.kind == "PLAN":
        return abs(mc["Y"]) <= half["Y"] and box["Z"][1] < half["Z"] - 0.01
    if v.kind == "FRONT":
        return abs(mc["Z"]) <= half["Z"] and box["Y"][0] > 0.0
    return False


def _feature(f: Feature, v: View, mc: dict, printed: dict, callouts) -> dict:
    out = {"kind": f.kind, "view": v.name, "page": (round(f.cx, 2), round(f.cy, 2)),
           "drawn": {ax: mc[ax] for ax in v.axes}, "printed": {}, "by": {}}
    page_of = {v.axes[0]: f.cx, v.axes[1]: f.cy}
    for ax in v.axes:
        hit = _lookup(printed.get(ax, {}), page_of[ax])
        if hit is not None:
            out["printed"][ax] = hit[0]
            out["by"][ax] = " + ".join(hit[1]) if hit[1] else "datum"
    w = f.w_pt / v.scale
    l = f.l_pt / v.scale
    out["drawn_size"] = (w, l)
    if f.kind == "SLOT":
        out["slot_along"] = v.axes[0] if f.long_axis == "x" else v.axes[1]
    same_view = [c for c in callouts if v.region[0] <= c["fig"].cx <= v.region[2]
                 and v.region[1] <= c["fig"].cy <= v.region[3]]
    size = None
    for c in sorted(same_view, key=lambda c: math.hypot(c["fig"].cx - f.cx, c["fig"].cy - f.cy)):
        if c["kind"] == f.kind and abs(c["w"] - w) <= 1 / 16 and abs(c["l"] - l) <= 1 / 16:
            size = (c["w"], c["l"], c["fig"].text)
            break
    if size is None and f.kind == "ROUND" and abs(w - 13 / 16) <= 1 / 16:
        size = (13 / 16, 13 / 16, "13/16Ø U.N.O (title block)")
    out["size"] = size
    problems = []
    for ax in v.axes:
        if ax not in out["printed"]:
            problems.append(f"no printed {ax}")
        elif mc[ax] is not None and abs(out["printed"][ax] - mc[ax]) > POS_TOL_IN:
            problems.append(f"{ax} printed {out['printed'][ax]:.4f} drawn {mc[ax]:.4f}")
    if size is None:
        problems.append("size not stated")
    out["problems"] = problems
    out["validated"] = not problems
    return out


# --------------------------------------------------------------------------
# Holes through the column's own flanges
# --------------------------------------------------------------------------

def _crosses(page, region) -> list[tuple[float, float]]:
    """Hole centre marks, solid or dashed: where a vertical and a horizontal
    run of the centre-mark pen cross."""
    hs, vs = [], []
    x0r, y0r, x1r, y1r = region
    for dr in page.get_drawings():
        if not 0.8 <= (dr.get("width") or 0) <= 0.9:
            continue
        for it in dr["items"]:
            if it[0] != "l":
                continue
            a, b = it[1], it[2]
            if not (x0r <= a.x <= x1r and y0r <= a.y <= y1r):
                continue
            if abs(a.y - b.y) < 0.05:
                hs.append(Seg(a.x, a.y, b.x, b.y, 0.85))
            elif abs(a.x - b.x) < 0.05:
                vs.append(Seg(a.x, a.y, b.x, b.y, 0.85))
    H = _merge(hs, True, gap=4.0)
    V = _merge(vs, False, gap=4.0)
    out = []
    for x, ya, yb in V:
        for y, xa, xb in H:
            if xa - 0.3 <= x <= xb + 0.3 and ya - 0.3 <= y <= yb + 0.3 and yb - ya < 40 and xb - xa < 40:
                out.append((x, y))
    return out


def member_flange_holes(sheet: dict, report: dict) -> list[dict]:
    """Holes in the column's flanges, seen edge-on in the front elevation.

    The front view looks at the web, so a hole through a flange is drawn as a
    filled bar the hole's width across and the flange's thickness deep. That
    gives its station and which flange; where it sits across the flange comes
    from the plan, which marks each hole with a centre cross, and is printed
    as a gauge in a section through it.
    """
    front, plan = report["front"], report["plan"]
    cat = sheet["catalogue"]
    imp = cat["imperial"]
    page = sheet["page"]
    tf = imp["tf_in"] * front.scale
    top_out = front.centre - imp["d_in"] / 2 * front.scale
    bot_out = front.centre + imp["d_in"] / 2 * front.scale
    callouts = [c for c in _callouts(sheet["figures"]) if c["kind"] == "ROUND"]
    printed_front = printed_positions(front, sheet["dimensions"])
    crosses = _crosses(page, plan.region) if plan else []
    printed_plan = printed_positions(plan, sheet["dimensions"]) if plan else {}
    sections = [v for v in report["views_obj"] if v.kind == "SECTION"]
    out = []
    for dr in page.get_drawings():
        r = dr["rect"]
        kinds = "".join(i[0] for i in dr["items"])
        if not (dr.get("fill") is not None and dr.get("width") is None and kinds == "llll"):
            continue
        if not (front.start < r.x0 and r.x1 < front.end):
            continue
        flange = None
        if abs(r.y0 - top_out) < 0.5 and abs(r.height - tf) < 0.5:
            flange = "TOP"
        elif abs(r.y1 - bot_out) < 0.5 and abs(r.height - tf) < 0.5:
            flange = "BOTTOM"
        if flange is None:
            continue
        cx = (r.x0 + r.x1) / 2
        dia_drawn = r.width / front.scale
        x_drawn = front.x_in(cx)
        hit = _lookup(printed_front.get("X", {}), cx)
        size = None
        for c in callouts:
            if abs(c["w"] - dia_drawn) <= 1 / 16:
                size = (c["w"], c["fig"].text)
                break
        ys = sorted({round((plan.centre - y) / plan.scale, 4) for x, y in crosses
                     if abs(x - cx) < 0.5}) if plan else []
        for yd in ys or [None]:
            h = {"kind": "ROUND", "flange": flange, "page": (round(cx, 2), round(r.y0, 2)),
                 "drawn": {"X": x_drawn, "Y": yd}, "printed": {}, "by": {},
                 "drawn_size": (dia_drawn, dia_drawn), "size": size and (size[0], size[0], size[1])}
            if hit:
                h["printed"]["X"], h["by"]["X"] = hit[0], " + ".join(hit[1]) or "datum"
            if yd is not None:
                # The gauge: printed in the plan, or in a section whose flange
                # shows the same hole, at the same distance off the centre.
                py = plan.centre - yd * plan.scale
                g = _lookup(printed_plan.get("Y", {}), py)
                if g is None:
                    for sv in sections:
                        ps = printed_positions(sv, sheet["dimensions"]).get("Y", {})
                        px = sv.cx + (yd if sv.right_is_plus_y else -yd) * sv.scale
                        g = _lookup(ps, px)
                        if g:
                            h["by"]["Y_view"] = sv.name
                            break
                if g is not None:
                    h["printed"]["Y"], h["by"]["Y"] = g[0], " + ".join(g[1]) or "datum"
            problems = []
            for ax in ("X", "Y"):
                if h["drawn"].get(ax) is None:
                    problems.append(f"no drawn {ax}")
                elif ax not in h["printed"]:
                    problems.append(f"no printed {ax}")
                elif abs(h["printed"][ax] - h["drawn"][ax]) > POS_TOL_IN:
                    problems.append(f"{ax} printed {h['printed'][ax]:.4f} drawn {h['drawn'][ax]:.4f}")
            if size is None:
                problems.append("size not stated")
            h["problems"], h["validated"] = problems, not problems
            # The PDF draws some of these twice, one over the other.
            if not any(o["flange"] == h["flange"] and abs((o["drawn"]["X"] or 0) - (h["drawn"]["X"] or 0)) < 0.05
                       and (o["drawn"]["Y"] or 0) == (h["drawn"]["Y"] or 0) for o in out):
                out.append(h)
    return out


# --------------------------------------------------------------------------
# The fabrication model
# --------------------------------------------------------------------------

def _plate_frame(box: dict, size: tuple[float, float, float]):
    t, w, L = size
    ext = {ax: box[ax][1] - box[ax][0] for ax in AXES}
    t_ax = min(AXES, key=lambda a: abs(ext[a] - t))
    rest = [a for a in AXES if a != t_ax]
    l_ax = min(rest, key=lambda a: abs(ext[a] - L))
    w_ax = next(a for a in rest if a != l_ax)
    return t_ax, l_ax, w_ax


def _local(pt: dict, box, l_ax, w_ax, flip_l, flip_w):
    x = (box[l_ax][1] - pt[l_ax]) if flip_l else (pt[l_ax] - box[l_ax][0])
    y = (box[w_ax][1] - pt[w_ax]) if flip_w else (pt[w_ax] - box[w_ax][0])
    return x, y


def _pattern(inst, l_ax, w_ax, flips):
    out = []
    for f in inst.get("features", []):
        pt = {ax: (f["printed"].get(ax, f["drawn"].get(ax))) for ax in f["drawn"]}
        if any(pt.get(a) is None for a in (l_ax, w_ax)):
            continue
        out.append(_local(pt, inst["box"], l_ax, w_ax, *flips))
    return sorted((round(x, 2), round(y, 2)) for x, y in out)


def _chamfers(page_ink: Ink, views, inst, t_ax, l_ax, w_ax, flips) -> list[dict]:
    """45-degree corner clips, read in the view that sees the plate face-on."""
    out = []
    for v in views:
        if v.normal != t_ax:
            continue
        # project the box onto the page
        pts = []
        for a0 in inst["box"][v.axes[0]]:
            for a1 in inst["box"][v.axes[1]]:
                pts.append({v.axes[0]: a0, v.axes[1]: a1})
        for s in page_ink.steel:
            if s.horizontal or s.vertical or s.length > 14:
                continue
            if abs(abs(s.x1 - s.x0) - abs(s.y1 - s.y0)) > 0.3:
                continue
            ends = [v.to_member(s.x0, s.y0), v.to_member(s.x1, s.y1)]
            if any(e.get(a) is None for e in ends for a in v.axes):
                continue
            box = inst["box"]
            inside = all(box[a][0] - 0.05 <= e[a] <= box[a][1] + 0.05 for e in ends for a in v.axes)
            # A clip runs from one side of the plate to the next: each end on
            # the outline, on different sides. A fillet line inside the plate's
            # outline (the column seen in section over a base plate) is not one.
            def side(e):
                for a in v.axes:
                    for b in box[a]:
                        if abs(e[a] - b) < 0.06:
                            return (a, b)
                return None
            s0, s1 = side(ends[0]), side(ends[1])
            if not inside or s0 is None or s1 is None or s0[0] == s1[0]:
                continue
            leg = abs(ends[0][v.axes[0]] - ends[1][v.axes[0]])
            cx = {a: min(box[a], key=lambda b: abs(b - (ends[0][a] + ends[1][a]) / 2)) for a in v.axes}
            corner = _local({**cx}, box, l_ax, w_ax, *flips)
            if not any(abs(o["corner"][0] - corner[0]) < 0.01 and abs(o["corner"][1] - corner[1]) < 0.01
                       for o in out):
                out.append({"corner": corner, "leg_in": round(leg * 16) / 16, "view": v.name})
        if out:
            break
    return out


def _contour(L, W, chamfers):
    corners = [(0.0, 0.0), (L, 0.0), (L, W), (0.0, W)]
    pts = []
    for i, c in enumerate(corners):
        ch = next((x for x in chamfers if abs(x["corner"][0] - c[0]) < 0.01
                   and abs(x["corner"][1] - c[1]) < 0.01), None)
        if ch is None:
            pts.append(c)
            continue
        leg = ch["leg_in"]
        prev, nxt = corners[i - 1], corners[(i + 1) % 4]
        def toward(a, b):
            dx, dy = b[0] - a[0], b[1] - a[1]
            n = math.hypot(dx, dy)
            return (a[0] + dx / n * leg, a[1] + dy / n * leg)
        pts += [toward(c, prev), toward(c, nxt)]
    return pts


def _fi(x: float) -> str:
    from .imperial import format_imperial
    try:
        return format_imperial(x)
    except Exception:
        return f"{x:.3f} in"


def to_project(sheet: dict, report: dict) -> FabricationProject:
    mm = MM_PER_INCH
    pdf: Path = sheet["pdf"]
    data = pdf.read_bytes()
    tb = sheet["title"]
    f = tb["fields"]
    revs = tb["revisions"]
    rev_mark = f.get("revision_mark")
    current = next((r for r in revs if r["rev"] == rev_mark), revs[0] if revs else None)
    status = current["desc"].upper() if current else "UNKNOWN"
    status_token = "ISSUED FOR FABRICATION" if status in ISSUED_FOR_FABRICATION else status
    cat = sheet["catalogue"]
    mrow, arow = sheet["member_row"], sheet["asm_row"] or {}
    mark = mrow.get("mark") or arow.get("mark") or f.get("drawing_number")
    asm_qty = int(arow.get("qty_total") or 1)
    length_in = parse_inches(mrow["length"])
    views = report["views_obj"]

    prov = Provenance(
        source_file=pdf.name, source_path=str(pdf), sha256=hashlib.sha256(data).hexdigest(),
        file_size=len(data), page_count=1, source_system="Tekla Structures",
        producer="KERR2 / Tekla", drawing_title=f.get("description"),
        drawing_number=f.get("drawing_number"), drawing_revision=rev_mark,
        drawing_status=status_token, drawing_date=(current or {}).get("date") or f.get("drawn_date"),
        project_name=f.get("project_name"), project_number=f.get("job_number"),
        drawn_by=f.get("drawn_by"), sheet_format="ANSI B",
        drawing_scale=", ".join(sorted({v["scale"] for v in report["views"]})),
        language="en", units="in")

    def material(grade):
        return MaterialDef(grade=grade or "UNRESOLVED", raw_text=grade, standard="ASTM",
                           resolved=bool(grade), evidence=SourceEvidence(
                               extraction_method="SCHEDULE_TABLE", raw_value=grade))

    # --- the column
    holes = []
    d_mm, bf_mm = cat["h"], cat["b"]
    for i, h in enumerate(report.get("member_holes", []), 1):
        X = h["printed"].get("X", h["drawn"]["X"])
        Y = h["printed"].get("Y", h["drawn"]["Y"])
        holes.append(Hole(
            feature_id=f"MH{i:02d}", kind="ROUND",
            diameter_mm=round(h["size"][0] * mm, 3) if h["size"] else None,
            x_mm=round(X * mm, 2) if X is not None else None,
            # Flange holes: y across the flange from its -Y edge, as the writer
            # and the repo's NC1 audit read a DSTV o/u face.
            y_mm=round(Y * mm + bf_mm / 2, 2) if Y is not None else None,
            face="o" if h["flange"] == "TOP" else "u",
            coordinate_status="PRINTED_AND_DRAWN_AGREE" if h["validated"] else "DRAWN_ONLY",
            validation_status=ReleaseState.VALIDATED if h["validated"] else ReleaseState.REVIEW_REQUIRED,
            block_reason="; ".join(h["problems"]) or None,
            evidence=SourceEvidence(extraction_method="NATIVE_VECTOR",
                                    raw_value=f"x {h['by'].get('X')} | gauge {h['by'].get('Y')} "
                                              f"({h['by'].get('Y_view', 'PLAN')}) | {h['size'] and h['size'][2]}")))
    member = Part(
        part_mark=mark, assembly_mark=mark, mark_kind="ASSEMBLY", part_type="MAIN_MEMBER",
        ifc_class="IfcColumn",
        profile=ProfileDef(designation=sheet["designation"], raw_text=mrow["description"],
                           catalogue_id=f"AISC:{sheet['designation']}", family="W",
                           ifc_profile_class="IfcIShapeProfileDef", dstv_code="I", resolved=True,
                           depth_mm=cat["h"], width_mm=cat["b"], web_thickness_mm=cat["tw"],
                           flange_thickness_mm=cat["tf"], fillet_radius_mm=cat.get("r"),
                           mass_per_m=cat.get("mass_per_m")),
        material=material(mrow.get("grade")),
        quantity_per_assembly=1, quantity_in_project=asm_qty,
        manufacturing_length_mm=round(length_in * mm, 2),
        mass_kg=round(float(mrow["weight_lb"]) * 0.45359237 / asm_qty, 2) if mrow.get("weight_lb") else None,
        mass_kg_computed=round(cat["mass_per_m"] * length_in * mm / 1000, 2),
        placement_xyz=(0.0, 0.0, 0.0), placement_status="VALIDATED",
        local_datum_convention="BASE_END_CENTRELINE", profile_rotation_deg=0.0,
        end1_condition="SQUARE (base plate)", end2_condition="SQUARE")
    for j, mh in enumerate(report.get("member_features", []), 1):
        if mh.get("view") != "FRONT":
            continue
        X = mh["printed"].get("X", mh["drawn"].get("X"))
        Z = mh["printed"].get("Z", mh["drawn"].get("Z"))
        sz = mh.get("size")
        slot = mh.get("kind") == "SLOT"
        holes.append(Hole(
            feature_id=f"MW{j:02d}",
            kind="SLOT" if slot else "ROUND",
            diameter_mm=round(sz[0] * mm, 3) if sz else round(mh["drawn_size"][0] * mm, 3),
            slot_length_mm=round((sz[1] - sz[0]) * mm, 3) if (slot and sz) else None,
            slot_axis=("LENGTH" if mh.get("slot_along") == "X" else "WIDTH") if slot else None,
            x_mm=round(X * mm, 2) if X is not None else None,
            y_mm=round(Z * mm + d_mm / 2, 2) if Z is not None else None,
            face="v",
            coordinate_status="PRINTED_AND_DRAWN_AGREE" if mh.get("validated") else "DRAWN_ONLY",
            validation_status=ReleaseState.VALIDATED if mh.get("validated") else ReleaseState.REVIEW_REQUIRED,
            block_reason="; ".join(mh.get("problems", [])) or None,
            evidence=SourceEvidence(
                extraction_method="NATIVE_VECTOR",
                raw_value=f"x {mh['by'].get('X')} | z {mh['by'].get('Z')} | {sz and sz[2]}",
            ),
        ))
    member.features.holes = holes
    fr = report.get("front")
    if fr is not None and d_mm and cat.get("tf"):
        from .sds2_source import find_copes
        half_pt = (d_mm / mm / 2.0) * fr.scale
        printed_in = [(d.at, d.figure.inches) for d in sheet.get("dimensions", [])
                      if getattr(d.figure, "inches", None)]
        raw_copes = find_copes(
            sheet["page"],
            (fr.centre - half_pt, fr.centre + half_pt),
            fr.scale / mm,
            length_in * mm,
            fr.start,
            fr.end,
            cat["tf"],
            printed_in,
        )
        y_dims = [d for d in sheet.get("dimensions", []) if d.axis == "Y" and getattr(d.figure, "inches", None)]
        cope_objs = []
        for c in raw_copes:
            x_edge = fr.start if c["end"] == "START" else fr.end
            y_face = (fr.centre - half_pt) if c["flange"] == "TOP" else (fr.centre + half_pt)
            depth_mm = c["depth_mm"]
            for yd in y_dims:
                if abs(yd.at - x_edge) < 45 and min(abs(yd.a - y_face), abs(yd.b - y_face)) < 2.0:
                    if abs(yd.figure.inches * mm - depth_mm) <= 2.5:
                        depth_mm = round(yd.figure.inches * mm, 2)
                        break
            cope_objs.append(
                Cope(
                    end=c["end"],
                    flange=c["flange"],
                    length_mm=c["length_mm"],
                    depth_mm=depth_mm,
                    radius_mm=c.get("radius_mm"),
                    evidence=SourceEvidence(
                        extraction_method="NATIVE_VECTOR",
                        raw_value=f"{c['flange']} cope {c['length_mm']:g} x {depth_mm:g} at {c['end']}",
                    ),
                )
            )
        member.features.cope_features = cope_objs
        member.features.copes = len(member.features.cope_features)
        if any(c.end == "START" for c in member.features.cope_features):
            member.end1_condition = "COPED"
        if any(c.end == "FINISH" for c in member.features.cope_features):
            member.end2_condition = "COPED"

    parts = [member]
    mismatch_conflicts: list[Conflict] = []
    for p in report["plates"]:
        t, w, L = p["size_in"]
        row = p["row"]
        part = Part(part_mark=p["mark"], assembly_mark=mark, mark_kind="PART", part_type="PLATE",
                    ifc_class="IfcPlate",
                    profile=ProfileDef(designation=row["description"], raw_text=row["description"],
                                       family="PL", dstv_code="B", resolved=True,
                                       thickness_mm=round(t * mm, 3), width_mm=round(w * mm, 3),
                                       depth_mm=round(w * mm, 3)),
                    material=material(row.get("grade")),
                    quantity_per_assembly=p["per_assembly"],
                    quantity_in_project=int(row.get("qty_total") or 0) or None,
                    manufacturing_length_mm=round(L * mm, 2), width_mm=round(w * mm, 2),
                    thickness_mm=round(t * mm, 3), local_datum_convention="PLATE_CORNER_DSTV",
                    profile_rotation_deg=0.0,
                    mass_kg=round(float(row["weight_lb"]) * 0.45359237 / int(row.get("qty_total") or 1), 2)
                    if row.get("weight_lb") else None,
                    mass_kg_computed=round(t * w * L * mm ** 3 * 7.85e-6, 2))
        insts = p["instances"]
        if not insts:
            part.placement_status = "UNRESOLVED"
            part.validation_messages.append("no two views agree on where this plate is")
            parts.append(part)
            continue
        if any(i.get("size_disagrees") for i in insts):
            ext = {ax: insts[0]["box"][ax][1] - insts[0]["box"][ax][0] for ax in AXES}
            drawn = sorted(ext.values())
            want = sorted(p["size_in"])
            k_off = max(range(3), key=lambda j: abs(drawn[j] - want[j]))
            ax_off = min(AXES, key=lambda a: abs(ext[a] - drawn[k_off]))
            lo, hi = insts[0]["box"][ax_off]
            note = (f"{p['mark']} is drawn {_fi(drawn[k_off])} along {ax_off} ({_fi(lo)} to {_fi(hi)}) "
                    f"but the bill of material makes it {_fi(want[k_off])}")
            if ax_off == "X" and hi >= length_in - 0.02:
                note += (f"; it is drawn to the column's top, {_fi(length_in)}, so at the bill's "
                         f"length it would run {_fi(want[k_off] - drawn[k_off])} past it, into the cap")
            mismatch_conflicts.append(Conflict(
                conflict_id=f"{p['mark']}-SIZE", semantic_key=f"{p['mark']}.size_drawn_vs_bill",
                description=note + ". Which governs?",
                candidates=[{"source": "BILL_OF_MATERIAL", "value_in": want[k_off]},
                            {"source": "DRAWING", "value_in": drawn[k_off]}]))
            # The bill is the cutting authority (schedule outranks drawn
            # geometry), so the part is cut to it, laid from the drawn start.
            for i in insts:
                b = dict(i["box"])
                b[ax_off] = (b[ax_off][0], b[ax_off][0] + want[k_off])
                i["box"] = b
        t_ax, l_ax, w_ax = _plate_frame(insts[0]["box"], p["size_in"])
        ref = max(insts, key=lambda i: len(i.get("features", [])))
        # The plate's own frame starts at the corner nearest the column - the
        # edge it is welded on - so the same plate reads the same whichever
        # side of the column a sheet happens to put it.
        ref_flips = tuple(abs(ref["box"][ax][1]) < abs(ref["box"][ax][0]) - 1e-6
                          for ax in (l_ax, w_ax))
        ref_pat = _pattern(ref, l_ax, w_ax, ref_flips)
        placements, axes_, labels, notes = [], [], [], []
        mismatch = []
        for n, inst in enumerate(insts):
            best = None
            for flips in ((False, False), (True, False), (False, True), (True, True)):
                pat = _pattern(inst, l_ax, w_ax, flips)
                if inst is ref:
                    score = 0 if flips == ref_flips else 1
                elif not pat:
                    natural = tuple(abs(inst["box"][ax][1]) < abs(inst["box"][ax][0]) - 1e-6
                                    for ax in (l_ax, w_ax))
                    score = 0 if flips == natural else 1
                elif len(pat) != len(ref_pat):
                    score = 1000 + abs(len(pat) - len(ref_pat))
                else:
                    score = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in zip(pat, ref_pat))
                if best is None or score < best[0]:
                    best = (score, flips)
            score, flips = best
            if inst is not ref and _pattern(inst, l_ax, w_ax, flips) and score > 0.1:
                mismatch.append(n + 1)
            inst["flips"] = flips
            Lv = tuple(-c if flips[0] else c for c in UNIT[l_ax])
            Wv = tuple(-c if flips[1] else c for c in UNIT[w_ax])
            Tv = _cross(Wv, Lv)
            centre = {ax: (inst["box"][ax][0] + inst["box"][ax][1]) / 2 for ax in AXES}
            loc = tuple((centre[ax] - Tv[i] * t / 2) * mm for i, ax in enumerate(AXES))
            placements.append(tuple(round(c, 2) for c in loc))
            axes_.append((Tv, Wv))
            labels.append(f"{p['mark']}-{n + 1}" if len(insts) > 1 else p["mark"])
            notes.append(f"seen in {', '.join(inst['views'])}")
        part.instance_placements, part.instance_axes = placements, axes_
        part.instance_labels, part.instance_notes = labels, notes
        part.placement_xyz = placements[0]
        part.placement_status = "VALIDATED" if p["placed"] else "PARTIAL"
        if not p["placed"]:
            part.validation_messages.append(
                f"the bill wants {p['per_assembly']} per column, {len(insts)} placed")
        if mismatch:
            diffs = []
            for n in mismatch:
                other = _pattern(insts[n - 1], l_ax, w_ax, insts[n - 1]["flips"])
                diffs.append(max(max(abs(a[0] - b[0]), abs(a[1] - b[1])) for a, b in zip(other, ref_pat)))
            part.validation_messages.append(
                f"instances {mismatch} do not carry the same printed hole pattern as the one "
                f"modelled (up to {max(diffs):.4f} in apart)")
            mismatch_conflicts.append(Conflict(
                conflict_id=f"{p['mark']}-PATTERN",
                semantic_key=f"{p['mark']}.hole_pattern_between_instances",
                description=(f"{p['mark']} is one mark drawn {len(insts)} times, but the printed "
                             f"positions put its holes up to {max(diffs):.4f} in differently in "
                             "one instance than the other. One part cannot be both; which governs?"),
                candidates=[{"instance": i + 1, "pattern_in": _pattern(x, l_ax, w_ax, x["flips"])}
                            for i, x in enumerate(insts)]))
        # Holes, in the reference instance's own frame.
        k = 0
        for fe in ref.get("features", []):
            pt = {ax: fe["printed"].get(ax, fe["drawn"].get(ax)) for ax in fe["drawn"]}
            x, y = _local(pt, ref["box"], l_ax, w_ax, *ref_flips)
            k += 1
            sz = fe["size"]
            slot = fe["kind"] == "SLOT"
            part.features.holes.append(Hole(
                feature_id=f"{p['mark']}-H{k:02d}", kind="SLOT" if slot else "ROUND",
                diameter_mm=round(sz[0] * mm, 3) if sz else round(fe["drawn_size"][0] * mm, 3),
                # The sheet prints width x overall; the model holds travel.
                slot_length_mm=round((sz[1] - sz[0]) * mm, 3) if (slot and sz) else None,
                slot_axis=("LENGTH" if fe.get("slot_along") == l_ax else "WIDTH") if slot else None,
                x_mm=round(x * mm, 2), y_mm=round(y * mm, 2), face="v",
                datum="PLATE_CORNER",
                coordinate_status="PRINTED_AND_DRAWN_AGREE" if fe["validated"] else "DRAWN_ONLY",
                validation_status=ReleaseState.VALIDATED if fe["validated"] else ReleaseState.REVIEW_REQUIRED,
                block_reason="; ".join(fe["problems"]) or None,
                evidence=SourceEvidence(
                    extraction_method="NATIVE_VECTOR",
                    raw_value=" | ".join(f"{a} {fe['by'].get(a)}" for a in fe["drawn"]) + f" | {sz and sz[2]}",
                    ink=(fe["page"][0] - 3, fe["page"][1] - 3, fe["page"][0] + 3, fe["page"][1] + 3))))
        ch = _chamfers(sheet["ink"], views, ref, t_ax, l_ax, w_ax, ref_flips)
        pts = _contour(L, w, ch)
        if ch:
            part.corner_relief = "MITRE"
            part.corner_relief_mm = round(ch[0]["leg_in"] * mm, 2)
        part.features.contours = [Contour(contour_id=f"{p['mark']}-OUTER",
                                          points=[(round(a * mm, 2), round(b * mm, 2)) for a, b in pts],
                                          is_outer=True, closed=True, simple=True,
                                          status="FROM_BILL_SIZE" + (" WITH_CLIPS" if ch else ""))]
        part.features.validation_status = ReleaseState.VALIDATED
        part._frame = {"t": t_ax, "l": l_ax, "w": w_ax, "chamfers": ch}
        parts.append(part)

    asm = Assembly(assembly_mark=mark, quantity=asm_qty,
                   overall_length_mm=round((length_in + max((p["size_in"][0] for p in report["plates"]
                                                              if p["instances"] and p["instances"][0]["box"]["X"][1] <= 0.01),
                                                             default=0.0)) * mm, 2),
                   total_mass_kg=round(sum((x.mass_kg or 0) * (x.quantity_per_assembly or 1) for x in parts), 2),
                   finish=f"paint SEE SPEC, surface prep {f.get('surface_prep')}", parts=parts)

    ds = DrawingSheet(sheet_id=f"{f.get('drawing_number')}{'-' + rev_mark if rev_mark else ''}",
                      provenance=prov, assemblies=[asm],
                      general_notes=list(tb["shop_notes"]),
                      scale_pt_per_mm=report["front"].scale / mm,
                      scale_evidence=[f"{v['view']}: {v['scale']} ({v['dimension_anchors']} dimension anchors)"
                                      for v in report["views"]])
    project = FabricationProject(project_name=f.get("project_name"),
                                 project_number=f.get("job_number"), sheets=[ds])
    project.blockers.extend(report["refused"])
    project.conflicts.extend(mismatch_conflicts)
    return project


def bundle(pdf: str | Path):
    sheet = read(pdf)
    report = solve(sheet)
    report["member_holes"] = member_flange_holes(sheet, report)
    project = to_project(sheet, report)
    from .us_welds import weld_assembly
    report["welds"] = weld_assembly(sheet, report, project)
    from .nc_release import grade_project
    grade_project(project)
    return project, report, sheet
