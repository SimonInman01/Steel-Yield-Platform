"""Read Eltham Steel (Australian, metric) single-member beam sheets.

One A4 landscape sheet per member, drawn in Tekla: a one-row MATERIAL LIST
FOR WORKSHOP (MARK, SECTION, GRADE, Qty, LENGTH ...), a title block with
DRAWING No. / CONTRACT / DRAWN BY / ISSUE DATE / REVISION No., and two views
of the member - the front elevation, looking at the web, and a flange view
above it (the top flange) or below it (the bottom flange).

The rule is the one the US readers keep: a feature's position is the printed
figure that dimensions it, and the drawing is only asked to agree. Positions
along the member are read from the running stations printed at each tick
("0", "181", "271" ...) and from the chains between ticks; a long member is
drawn broken, so a drawn-only position is read from the nearest printed
station on the same piece of the view and never measured across a break.

What is read
------------
* holes: true-size filled circles with a centre cross; holes behind a flange
  are a broken cross with no circle; a flange hole seen edge-on in the front
  view is a filled bar on the flange line. Callouts are ``n - dø``.
* gauges: the chains printed beside each view, anchored at the steel edge.
* end cuts: a raked end (front view) and a skewed or V-cut end (flange view),
  each turned into cut planes, with the printed slope triangles
  (``1000`` / ``87``) or offsets used where they are printed.

What is not modelled and is reported instead: a notch or cope that is not a
straight end cut.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from .fabrication_schema import (
    Assembly, Conflict, DrawingSheet, EndCut, FabricationProject, Hole, MaterialDef, Part,
    ProfileDef, Provenance, ReleaseState, SourceEvidence,
)

#: Kept out of catalogues/profiles/, whose files are all read by profile_normalise
#: in its own family/sections shape; this table is aliased and keyed differently.
_CATALOGUE = (Path(__file__).resolve().parent.parent
              / "catalogues" / "au_beam_sections.json")

#: printed and drawn positions must agree to this, in mm, at the drawing's scale
AGREE_MM = 1.5
#: Standard drawing scales for an A4 sheet; the scale is measured, these only
#: name it.
SCALES = (1, 2, 5, 10, 15, 20, 25, 30, 40, 50)
PT_PER_MM = 72 / 25.4


def catalogue_text() -> str:
    return _CATALOGUE.read_text()


def catalogue(designation: str) -> tuple[str | None, dict | None]:
    cat = json.loads(catalogue_text())
    key = designation.replace(" ", "").upper()
    name = cat["aliases"].get(key)
    if name is None:
        m = re.match(r"^(UB|UC|PFC)(\d+)\*(\d+)", key)
        if m:
            for alias, n in cat["aliases"].items():
                if alias.startswith(f"{m.group(1)}{m.group(2)}*{m.group(3)}"):
                    name = n
    return name, (cat["profiles"].get(name) if name else None)


# --------------------------------------------------------------------------
# Text
# --------------------------------------------------------------------------

@dataclass
class Text:
    text: str
    bbox: tuple[float, float, float, float]
    vertical: bool            # rotated to read upward
    angled: bool = False

    @property
    def cx(self):
        return (self.bbox[0] + self.bbox[2]) / 2

    @property
    def cy(self):
        return (self.bbox[1] + self.bbox[3]) / 2

    @property
    def number(self) -> float | None:
        t = self.text.strip().replace("°", "")
        return float(t) if re.fullmatch(r"\d+(?:\.\d+)?", t) else None


def texts(page) -> list[Text]:
    out = []
    for b in page.get_text("rawdict")["blocks"]:
        for ln in b.get("lines", []):
            t = "".join(c["c"] for s in ln["spans"] for c in s["chars"]).strip()
            if not t:
                continue
            dx, dy = ln["dir"]
            out.append(Text(t, tuple(ln["bbox"]), vertical=abs(dx) < 0.1 and dy < 0,
                            angled=abs(dx) > 0.1 and abs(dy) > 0.1))
    return out


# --------------------------------------------------------------------------
# Ink
# --------------------------------------------------------------------------

@dataclass
class Seg:
    x0: float
    y0: float
    x1: float
    y1: float
    w: float
    dashed: bool

    @property
    def length(self):
        return math.hypot(self.x1 - self.x0, self.y1 - self.y0)

    @property
    def horizontal(self):
        return abs(self.y1 - self.y0) < 0.05 and self.length > 0

    @property
    def vertical(self):
        return abs(self.x1 - self.x0) < 0.05 and self.length > 0

    @property
    def angle(self):
        return math.degrees(math.atan2(self.y1 - self.y0, self.x1 - self.x0)) % 180


@dataclass
class Ink:
    segs: list[Seg] = field(default_factory=list)
    circles: list[tuple[float, float, float]] = field(default_factory=list)   # cx, cy, d
    bars: list[tuple[float, float, float, float]] = field(default_factory=list)
    ticks: list[tuple[float, float]] = field(default_factory=list)            # terminators
    crosses: list[tuple[float, float, bool]] = field(default_factory=list)    # cx, cy, hidden
    elongated: dict = field(default_factory=dict)                             # (cx, cy) -> (w, h)


def ink(page, below: float) -> Ink:
    """Everything drawn above the material list (page y < ``below``)."""
    k = Ink()
    dots = []
    for d in page.get_drawings():
        r = d["rect"]
        if r.y0 > below:
            continue
        w = d.get("width") or 0.0
        dashed = bool((d.get("dashes") or "").strip("[] 0").strip())
        items = d["items"]
        if d["type"] == "f":
            fill = d.get("fill") or (1, 1, 1)
            if max(fill) > 0.2:
                continue                                   # white text boxes
            curves = [it for it in items if it[0] == "c"]
            size = max(r.width, r.height)
            if curves and size < 1.6:
                dots.append(((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2))
            elif len(curves) >= 4 and not any(it[0] == "l" and math.dist((it[1].x, it[1].y), (it[2].x, it[2].y)) > 0.4 for it in items):
                ends = [q for it in curves for q in (it[1], it[4])]
                cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
                rad = sum(math.hypot(q.x - cx, q.y - cy) for q in ends) / len(ends)
                k.circles.append((cx, cy, 2 * rad))
            elif len(curves) >= 2 and size < 40:
                # A filled obround: drawn elongated. Its width is the bore.
                k.circles.append(((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2, min(r.width, r.height)))
                k.elongated[(round((r.x0 + r.x1) / 2, 1), round((r.y0 + r.y1) / 2, 1))] = (r.width, r.height)
            elif all(it[0] == "l" for it in items) and len(items) >= 8 and size < 40:
                # a hole drawn as a polygon of chords: round, or drawn elongated
                cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
                k.circles.append((cx, cy, min(r.width, r.height)))
                if max(r.width, r.height) > 1.2 * min(r.width, r.height):
                    k.elongated[(round(cx, 1), round(cy, 1))] = (r.width, r.height)
            elif all(it[0] == "l" for it in items) and size < 40:
                k.bars.append((r.x0, r.y0, r.x1, r.y1))
            continue
        for it in items:
            if it[0] == "l":
                a, b = it[1], it[2]
                k.segs.append(Seg(a.x, a.y, b.x, b.y, round(w, 3), dashed))
            elif it[0] == "re":
                q = it[1]
                for (x0, y0, x1, y1) in ((q.x0, q.y0, q.x1, q.y0), (q.x1, q.y0, q.x1, q.y1),
                                         (q.x1, q.y1, q.x0, q.y1), (q.x0, q.y1, q.x0, q.y0)):
                    k.segs.append(Seg(x0, y0, x1, y1, round(w, 3), dashed))
    # De-duplicate: Tekla draws much of the outline twice.
    seen, segs = set(), []
    for s in k.segs:
        key = tuple(round(v, 1) for v in sorted([(s.x0, s.y0), (s.x1, s.y1)]) for v in v) + (s.dashed,)
        if key not in seen:
            seen.add(key)
            segs.append(s)
    k.segs = segs
    # Terminators: dots, and short oblique slashes of the dimension pen.
    k.ticks = dots + [((s.x0 + s.x1) / 2, (s.y0 + s.y1) / 2) for s in segs
                      if 5 < s.length < 12 and not s.dashed and s.w < 0.85
                      and 12 < (s.angle % 90) < 78]
    # Centre crosses: a horizontal and a vertical short stroke crossing at
    # their midpoints. Solid (0.992) marks a visible hole; a cross built of
    # broken pieces marks one behind steel.
    hs = [s for s in segs if s.horizontal and 3 < s.length < 30 and s.w > 0.9]
    vs = [s for s in segs if s.vertical and 3 < s.length < 30 and s.w > 0.9]
    for h in hs:
        mx, my = (h.x0 + h.x1) / 2, h.y0
        for v in vs:
            if abs((v.x0 + v.x1) / 2 - mx) < 0.4 and abs((v.y0 + v.y1) / 2 - my) < 0.4:
                k.crosses.append((mx, my, False))
                break
    # Rotated crosses (a hole on a raked web is marked square to the rake).
    obl = [s for s in segs if s.w > 0.9 and 15 < s.length < 30 and not s.horizontal and not s.vertical]
    used = set()
    for i, a in enumerate(obl):
        for j, b in enumerate(obl):
            if j <= i or i in used or j in used:
                continue
            ma = ((a.x0 + a.x1) / 2, (a.y0 + a.y1) / 2)
            mb = ((b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2)
            if math.dist(ma, mb) < 2.5 and abs(abs(a.angle - b.angle) - 90) < 3:
                k.crosses.append(((ma[0] + mb[0]) / 2, (ma[1] + mb[1]) / 2, False))
                used |= {i, j}
    # Broken crosses: four arms round an empty centre - a hole behind steel.
    hz = [s for s in segs if s.horizontal and 2 < s.length < 14 and not s.dashed]
    vt = [s for s in segs if s.vertical and 2 < s.length < 14 and not s.dashed]
    byy = defaultdict(list)
    for s in hz:
        byy[round(s.y0, 1)].append((min(s.x0, s.x1), max(s.x0, s.x1)))
    for y, arms in byy.items():
        arms.sort()
        for (a0, a1), (b0, b1) in zip(arms, arms[1:]):
            gap = b0 - a1
            if not 1.5 < gap < 12 or abs((a1 - a0) - (b1 - b0)) > 0.5:
                continue
            cx, cy = (a1 + b0) / 2, y
            ups = [v for v in vt if abs(v.x0 - cx) < 0.3]
            above = [v for v in ups if abs(max(v.y0, v.y1) - (cy - gap / 2)) < 0.6]
            below = [v for v in ups if abs(min(v.y0, v.y1) - (cy + gap / 2)) < 0.6]
            if above and below and not any(math.dist((cx, cy), c[:2]) < 2 for c in k.crosses):
                k.crosses.append((cx, cy, True))
    return k


# --------------------------------------------------------------------------
# Title block and material list
# --------------------------------------------------------------------------

def title_block(page) -> dict:
    words = page.get_text("words")
    W, H = page.rect.width, page.rect.height

    def right_of(label: str, gap: float = 60) -> str | None:
        hits = [w for w in words if w[4] == label.split()[-1] and w[1] > H * 0.8]
        for h in hits:
            row = sorted((w for w in words if abs(w[1] - h[1]) < 3 and h[2] < w[0] < h[2] + 90),
                         key=lambda w: w[0])
            if row:
                return " ".join(w[4] for w in row)
        return None

    def cell(label: str) -> str | None:
        """The value right of a label, matched on the vertical centre: the
        drawing number is set larger than its label."""
        lab = [w for w in words if w[4] == label and w[1] > H * 0.8]
        if not lab:
            return None
        lw = lab[0]
        cy = (lw[1] + lw[3]) / 2
        row = sorted((w for w in words if abs((w[1] + w[3]) / 2 - cy) < 4 and lw[2] + 2 < w[0] < lw[2] + 75
                      and not w[4].endswith(":")), key=lambda w: w[0])
        # one cell: stop at the first wide gap
        cellw = []
        for w in row:
            if cellw and w[0] - cellw[-1][2] > 12:
                break
            cellw.append(w)
        return " ".join(w[4] for w in cellw) or None

    dn = cell("No.")
    f = {
        # a drawing number is one word: the heading beside it ("BEAM") is not part of it
        "drawing_number": dn.split()[0] if dn else None,
        "contract": cell("CONTRACT:"),
        "drawn_by": cell("BY:"),
        "issue_date": next((w[4] for w in words if w[1] > H * 0.8
                            and re.fullmatch(r"\d{2}/\d{2}/\d{4}", w[4])), None),
        "revision": None,
    }
    # The heading beside the drawing number ("BEAM") and the project name
    # under it ("DROUIN SC").
    dn = [w for w in words if w[4] == "No." and w[1] > H * 0.8]
    if dn:
        y = dn[0][1]
        right = sorted((w for w in words if abs(w[1] - y) < 4 and w[0] > dn[0][2] + 60), key=lambda w: w[0])
        f["description"] = " ".join(w[4] for w in right) or None
        under = sorted((w for w in words if 4 < w[1] - y < 16 and w[0] > dn[0][2] + 60
                        and w[4] not in ("CONTRACT:",)), key=lambda w: w[0])
        f["project_name"] = " ".join(w[4] for w in under) or None
    # REVISION No. and its date sit to the right of their labels and are often blank.
    rv = [w for w in words if w[4] == "No:" and w[1] > H * 0.8]
    if rv:
        row = [w for w in words if abs(w[1] - rv[0][1]) < 3 and rv[0][2] < w[0] < rv[0][2] + 70]
        f["revision"] = " ".join(w[4] for w in row) or None
    return f


def material_list(page) -> list[dict]:
    words = page.get_text("words")
    head = [w for w in words if w[4] == "MARK"]
    if not head:
        return []
    hy = head[0][1]
    cols = {}
    for name in ("MARK", "SECTION", "GRADE", "Qty", "LENGTH", "AREA", "WEIGHT"):
        hit = [w for w in words if w[4] == name and abs(w[1] - hy) < 3]
        if hit:
            cols[name] = (hit[0][0] + hit[0][2]) / 2
    rows = defaultdict(list)
    for w in words:
        if hy + 5 < w[1] < hy + 40 and w[0] < 380 and w[4] not in ("MATERIAL", "LIST", "FOR", "WORKSHOP", "TOTAL"):
            rows[round(w[1])].append(w)
    out = []
    for y in sorted(rows):
        r = {}
        for w in rows[y]:
            cx = (w[0] + w[2]) / 2
            name = min(cols, key=lambda c: abs(cols[c] - cx))
            r[name] = (r.get(name, "") + " " + w[4]).strip()
        if r.get("MARK") and r.get("SECTION"):
            out.append(r)
    return out


# --------------------------------------------------------------------------
# Views
# --------------------------------------------------------------------------

@dataclass
class View:
    kind: str                      # FRONT or FLANGE
    edges: list[float]             # page y of the steel lines, top to bottom
    x0: float                      # page x extent of the steel
    x1: float
    scale: float                   # pt per mm
    breaks: list[tuple[float, float]] = field(default_factory=list)
    stations: list[tuple[float, float]] = field(default_factory=list)   # (page x, mm)
    flange: str | None = None      # FLANGE view: "o" top, "u" bottom
    length: float | None = None    # the member's overall length, mm

    @property
    def top(self):
        return self.edges[0]

    @property
    def bottom(self):
        return self.edges[-1]

    def segment(self, px: float) -> int:
        return sum(1 for b in self.breaks if px > (b[0] + b[1]) / 2)

    def station(self, px: float) -> float | None:
        """Millimetres along the member from the start, from the nearest printed
        station on the same piece of the view."""
        near = [s for s in self.stations if self.segment(s[0]) == self.segment(px)]
        if not near:
            # Nothing printed on this piece: the member's own ends anchor it -
            # the first piece from the start, the last from the finish.
            seg = self.segment(px)
            if seg == 0:
                return (px - self.x0) / self.scale
            if seg == len(self.breaks) and self.length:
                return self.length - (self.x1 - px) / self.scale
            return None
        ax, av = min(near, key=lambda s: abs(s[0] - px))
        return av + (px - ax) / self.scale


def _runs(segs: list[Seg], min_len: float) -> list[tuple[float, float, float, list[float]]]:
    """Horizontal steel lines joined across break gaps: (y, x0, x1, gaps)."""
    rows = defaultdict(list)
    for s in segs:
        if s.horizontal and not s.dashed:
            rows[round(s.y0, 1)].append((min(s.x0, s.x1), max(s.x0, s.x1)))
    out = []
    for y, spans in rows.items():
        spans.sort()
        cur = list(spans[0])
        gaps = []
        for a, b in spans[1:]:
            if a - cur[1] < 4:
                if a - cur[1] > 0.3:
                    gaps.append(((cur[1] + a) / 2))
                cur[1] = max(cur[1], b)
            else:
                if cur[1] - cur[0] >= min_len:
                    out.append((y, cur[0], cur[1], gaps))
                cur, gaps = [a, b], []
        if cur[1] - cur[0] >= min_len:
            out.append((y, cur[0], cur[1], gaps))
    return out


def find_views(k: Ink, prof: dict, dim_rows: set[float]) -> list[View]:
    """The front view is four steel lines spaced tf, d-2tf, tf at one scale; the
    flange view is two lines bf apart at that same scale."""
    d, bf, tf = prof["d"], prof["bf"], prof["tf"]
    runs = [r for r in _runs(k.segs, 40) if round(r[0], 1) not in dim_rows]
    best = None
    ys = sorted(runs, key=lambda r: r[0])
    for i, a in enumerate(ys):
        for b in ys[i + 1:]:
            span = b[0] - a[0]
            s = span / d
            # an A4 sheet is drawn between 1:1 and 1:30
            if not PT_PER_MM / 30 * 0.97 < s < PT_PER_MM * 1.03:
                continue
            if min(a[2], b[2]) - max(a[1], b[1]) < 0.6 * min(a[2] - a[1], b[2] - b[1]):
                continue
            inner = [r for r in ys if abs(r[0] - (a[0] + tf * s)) < 0.6 and
                     min(r[2], a[2]) - max(r[1], a[1]) > 0.5 * (a[2] - a[1])]
            inner2 = [r for r in ys if abs(r[0] - (b[0] - tf * s)) < 0.6 and
                      min(r[2], b[2]) - max(r[1], b[1]) > 0.5 * (b[2] - b[1])]
            if inner and inner2:
                # four lines of one member overlap each other along their length
                lo = max(a[1], b[1], inner[0][1], inner2[0][1])
                hi = min(a[2], b[2], inner[0][2], inner2[0][2])
                if hi - lo < 0.3 * min(a[2] - a[1], b[2] - b[1]):
                    continue
                score = (b[2] - b[1]) + (a[2] - a[1]) + 2 * (hi - lo)
                if best is None or score > best[0]:
                    best = (score, a, inner[0], inner2[0], b, s)
    if best is None:
        raise ValueError("no front elevation found: no four steel lines spaced like the section")
    _, a, ai, bi, b, s = best
    gaps = sorted(set(round(g, 1) for r in (a, b) for g in r[3]))
    breaks = _breaks(gaps, (a, b))
    front = View("FRONT", [a[0], ai[0], bi[0], b[0]], min(a[1], b[1]), max(a[2], b[2]), s, breaks)
    _clip_to_ends(k, front)
    views = [front]
    for i, p in enumerate(ys):
        for q in ys[i + 1:]:
            if abs((q[0] - p[0]) - bf * s) > max(0.8, 0.02 * bf * s):
                continue
            if p[0] < front.top - 1 and q[0] > front.top:
                continue
            if p[0] >= front.top - 1 and p[0] <= front.bottom + 1:
                continue
            # A member skewed in plan shifts one flange edge against the other
            # by bf x tan(skew), so the two overlap by less than their length.
            lp, lq = p[2] - p[1], q[2] - q[1]
            if min(p[2], q[2]) - max(p[1], q[1]) < 0.3 * min(lp, lq):
                continue
            if max(lp, lq) < 0.25 * (front.x1 - front.x0):
                continue
            if max(p[2], q[2]) < front.x0 - 10 or min(p[1], q[1]) > front.x1 + 10:
                continue
            gaps = sorted(set(round(g, 1) for r in (p, q) for g in r[3]))
            fl = View("FLANGE", [p[0], q[0]], min(p[1], q[1]), max(p[2], q[2]), s, _breaks(gaps, (p, q)))
            fl.flange = "o" if q[0] < front.top else "u"
            _clip_to_ends(k, fl)
            views.append(fl)
            break
        if len(views) > 1:
            break
    return views


def _clip_to_ends(k: Ink, v: View) -> None:
    """A view's steel ends where its end lines are.

    The top and bottom lines alone overstate it - they run on as extension lines
    to the gauge chains beside the view - and understate it at a V end, where
    the flange edges stop at the V's corners and the end lines run on to its
    tip. An end line leaves an outer line near the run's end and reaches at
    least the middle of the view.
    """
    h = v.bottom - v.top
    reach = 0.6 * h + 2
    ends = []
    for sg in k.segs:
        if sg.dashed or sg.horizontal or abs(sg.y1 - sg.y0) < 0.45 * h or sg.length > 1.6 * h + 2:
            continue
        if min(sg.y0, sg.y1) < v.top - 1 or max(sg.y0, sg.y1) > v.bottom + 1:
            continue
        pts = [(sg.x0, sg.y0), (sg.x1, sg.y1)]
        on_edge = [p for p in pts if abs(p[1] - v.top) < 1 or abs(p[1] - v.bottom) < 1]
        if not on_edge:
            continue
        if not all(v.x0 - reach <= p[0] <= v.x1 + reach for p in pts):
            continue
        ends.append(sg)
    if not ends:
        return
    xs = [x for sg in ends for x in (sg.x0, sg.x1)]
    lo, hi = min(xs), max(xs)
    if hi - lo > 0.3 * (v.x1 - v.x0):
        v.x0, v.x1 = lo, hi
        v.breaks = [b for b in v.breaks if v.x0 < b[0] < v.x1]


def _breaks(gaps, lines) -> list[tuple[float, float]]:
    """A break is a gap at the same x in both outer lines."""
    out = []
    for g in gaps:
        if all(any(abs(g - h) < 1.5 for h in r[3]) for r in lines):
            if not out or abs(out[-1][0] - g) > 2:
                out.append((g - 0.7, g + 0.7))
    return out


# --------------------------------------------------------------------------
# Dimensions
# --------------------------------------------------------------------------

@dataclass
class Node:
    at: float          # page x (for a horizontal row) or y (vertical column)
    value: float | None = None
    by: str = ""


@dataclass
class Row:
    axis: str          # "X": a horizontal dimension line; "Y": a vertical one
    pos: float         # its page y (or x)
    ticks: list[float]
    chains: list[tuple[float, float, float]] = field(default_factory=list)   # (a, b, mm)
    ordinates: list[tuple[float, float]] = field(default_factory=list)       # (tick, mm)
    zero: float | None = None


def dimension_rows(k: Ink, tx: list[Text]) -> list[Row]:
    rows = []
    for s in k.segs:
        if s.dashed or s.w > 0.85 or s.length < 4:
            continue
        if s.horizontal:
            on = sorted({round(t[0], 2) for t in k.ticks
                         if abs(t[1] - s.y0) < 0.8 and min(s.x0, s.x1) - 0.8 <= t[0] <= max(s.x0, s.x1) + 0.8})
            if len(on) >= 2:
                rows.append(Row("X", s.y0, on))
        elif s.vertical:
            on = sorted({round(t[1], 2) for t in k.ticks
                         if abs(t[0] - s.x0) < 0.8 and min(s.y0, s.y1) - 0.8 <= t[1] <= max(s.y0, s.y1) + 0.8})
            if len(on) >= 2:
                rows.append(Row("Y", s.x0, on))
    # Merge rows that are one dimension line drawn in pieces.
    merged: dict[tuple, Row] = {}
    for r in rows:
        key = (r.axis, round(r.pos, 0))
        if key in merged:
            merged[key].ticks = sorted(set(merged[key].ticks) | set(r.ticks))
        else:
            merged[key] = r
    rows = list(merged.values())
    for r in rows:
        ts = r.ticks
        for t in tx:
            v = t.number
            if v is None or t.angled:
                continue
            if r.axis == "X":
                along_flat = not t.vertical
                # A chain figure sits on the line between two ticks.
                if along_flat and -12 < r.pos - t.bbox[3] < 3.5:
                    for a, b in zip(ts, ts[1:]):
                        if a - 1 <= t.cx <= b + 1:
                            r.chains.append((a, b, v))
                            break
                    else:
                        # set outside a short span: the nearest span it heads
                        near = min(zip(ts, ts[1:]), key=lambda ab: min(abs(t.cx - ab[0]), abs(t.cx - ab[1])))
                        if min(abs(t.cx - near[0]), abs(t.cx - near[1])) < 14 and \
                                (near[1] - near[0]) < (t.bbox[2] - t.bbox[0]) + 4:
                            r.chains.append((near[0], near[1], v))
                # A running station stands on its tick, reading upward.
                if t.vertical and (abs(t.bbox[3] - r.pos) < 3.5 or abs(t.bbox[1] - r.pos) < 3.5 or
                                   -30 < r.pos - t.bbox[3] < 0 or 0 < t.bbox[1] - r.pos < 30):
                    tick = min(ts, key=lambda x: abs(x - t.cx))
                    # A station stands just left of its tick, reading upward.
                    if abs(tick - (t.bbox[2] + 0.5)) < 2.5 or abs(tick - t.cx) < 3.0:
                        if not any(abs(tk - tick) < 0.3 for tk, _ in r.ordinates):
                            r.ordinates.append((tick, v))
            else:
                if t.vertical and -12 < r.pos - t.bbox[2] < 3.5:
                    for a, b in zip(ts, ts[1:]):
                        if a - 1 <= t.cy <= b + 1:
                            r.chains.append((a, b, v))
                            break
                    else:
                        near = min(zip(ts, ts[1:]), key=lambda ab: min(abs(t.cy - ab[0]), abs(t.cy - ab[1])))
                        if min(abs(t.cy - near[0]), abs(t.cy - near[1])) < 14 and \
                                (near[1] - near[0]) < (t.bbox[3] - t.bbox[1]) + 4:
                            r.chains.append((near[0], near[1], v))
                if not t.vertical and -12 < r.pos - t.bbox[2] < 3.5 and 0 < 1:
                    pass
        # Stations of 0 mark the datum.
        z = [tk for tk, v in r.ordinates if v == 0]
        r.zero = z[0] if z else None
        # Chains are only one figure per span.
        uniq = {}
        for a, b, v in r.chains:
            uniq[(a, b)] = v
        r.chains = [(a, b, v) for (a, b), v in uniq.items()]
    return [r for r in rows if r.chains or r.ordinates]


def solve_axis(rows: list[Row], datum: float, tol: float = 0.6) -> dict[float, tuple[float, str]]:
    """Printed position of every tick, walking chains from the datum and taking
    running stations as they stand. Ticks within ``tol`` of each other on
    different rows are the same extension line."""
    nodes: list[float] = []

    def node(p):
        for n in nodes:
            if abs(n - p) < tol:
                return n
        nodes.append(p)
        return p

    edges = defaultdict(list)
    fixed = {}
    for r in rows:
        for a, b, v in r.chains:
            na, nb = node(a), node(b)
            edges[na].append((nb, v, f"+{v:g}"))
            edges[nb].append((na, -v, f"-{v:g}"))
        for t, v in r.ordinates:
            fixed[node(t)] = (v, f"station {v:g}")
    d0 = node(datum)
    known = {d0: (0.0, "datum")}
    for n, (v, why) in fixed.items():
        known.setdefault(n, (v, why))
    todo = list(known)
    while todo:
        n = todo.pop()
        v, why = known[n]
        for m, dv, lab in edges[n]:
            if m not in known:
                known[m] = (v + dv, f"{why} {lab}" if why != "datum" else lab.lstrip("+"))
                todo.append(m)
    return known


def _lookup(known: dict, p: float, tol: float = 0.7):
    best = min(known, key=lambda n: abs(n - p), default=None)
    if best is not None and abs(best - p) < tol:
        return known[best]
    return None


# --------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------

def read(pdf: str | Path, page_no: int = 0) -> dict:
    pdf = Path(pdf)
    doc = pymupdf.open(pdf)
    page = doc[page_no]
    words = page.get_text("words")
    mlist = [w for w in words if w[4] == "MARK"]
    below = (mlist[0][1] - 4) if mlist else page.rect.height * 0.85
    rows = material_list(page)
    if not rows:
        raise ValueError("no MATERIAL LIST FOR WORKSHOP row found")
    row = rows[0]
    name, prof = catalogue(row["SECTION"])
    if prof is None:
        raise ValueError(f"section {row['SECTION']} is not in the Australian catalogue")
    k = ink(page, below)
    tx = [t for t in texts(page) if t.bbox[1] < below and t.bbox[1] > 55]
    return {"pdf": pdf, "page_no": page_no, "page": page,
            "title": {"fields": title_block(page), "revisions": [], "shop_notes": []},
            "bom": {"rows": rows},
            "row": row, "rows": rows, "profile_name": name, "profile": prof,
            "ink": k, "texts": tx, "below": below,
            "assembly": _assembly_box(page)}


def _assembly_box(page) -> dict:
    """The small table at top left: Qty / In Assembly / Qty / Phase."""
    words = page.get_text("words")
    out = {}
    hdr = [w for w in words if w[4] == "Assembly" and w[1] < 60]
    if hdr:
        y = hdr[0][3]
        vals = sorted((w for w in words if y < w[1] < y + 14 and w[0] < 200), key=lambda w: w[0])
        if len(vals) >= 4:
            out = {"qty": vals[0][4], "assembly": vals[1][4], "qty_phase": vals[2][4], "phase": vals[3][4]}
    return out


def solve(sheet: dict) -> dict:
    k: Ink = sheet["ink"]
    prof = sheet["profile"]
    row = sheet["row"]
    L = float(row["LENGTH"])
    tx = sheet["texts"]
    rows = dimension_rows(k, tx)
    report = {"notes": [], "refused": [], "holes": [], "end_cuts": [], "checks": [],
              "unmodelled": []}
    # Dimension lines are not steel.
    dim_y = {round(r.pos, 1) for r in rows if r.axis == "X"}
    views = find_views(k, prof, dim_y)
    for v in views:
        v.length = L
    front = views[0]
    flange = views[1] if len(views) > 1 else None
    report["views"] = [{"kind": v.kind, "edges": v.edges, "x": (v.x0, v.x1), "breaks": v.breaks,
                        "flange": v.flange} for v in views]

    # ---- stations along the member -----------------------------------------
    # Each view has its own rows of dimensions - those on its side of the
    # other view - and its own datum: the two views are not drawn in exact
    # register, so one view's ticks are a point or two out in the other.
    xrows = [r for r in rows if r.axis == "X"]
    rd = [t for t in tx if t.text == "RD"]

    thin_v = [sg for sg in k.segs if sg.vertical and not sg.dashed and sg.w < 0.85]

    def reaches(r: Row, w: View) -> int:
        """How many of a row's ticks have an extension line running to the view."""
        n_ = 0
        for t in r.ticks:
            for sg in thin_v:
                if abs(sg.x0 - t) > 0.3:
                    continue
                lo, hi = sorted((sg.y0, sg.y1))
                if not lo - 1 <= r.pos <= hi + 1:
                    continue
                far = lo if abs(lo - r.pos) > abs(hi - r.pos) else hi
                if w.top - 3 <= far <= w.bottom + 3:
                    n_ += 1
                    break
        return n_

    def owner(r: Row) -> View:
        dist = {id(w): (0 if w.top <= r.pos <= w.bottom else min(abs(r.pos - w.top), abs(r.pos - w.bottom)))
                for w in views}
        return max(views, key=lambda w: (reaches(r, w), -dist[id(w)]))

    def rows_of(v: View) -> list[Row]:
        return [r for r in xrows if any(v.x0 - 30 <= t <= v.x1 + 30 for t in r.ticks) and owner(r) is v]

    known_by_view = {}
    for v in views:
        vr = rows_of(v)
        zeros = [r.zero for r in vr if r.zero is not None]
        my_rd = [t for t in rd if min(abs(t.cy - r.pos) for r in vr) < 25] if vr else []
        if zeros:
            datum, why = zeros[0], "the tick printed 0"
        elif my_rd and vr:
            datum = min((tk for r in vr for tk in r.ticks), key=lambda x: abs(x - my_rd[0].bbox[0]))
            why = "the tick under RD"
        else:
            datum, why = v.x0, "the member's start (no 0 or RD printed)"
        report["notes"].append(f"{v.kind}: datum {why}")
        known_by_view[v.kind] = solve_axis(vr, datum) if vr else {}

    # Scale, from printed spans that agree with the profile's drawn size.
    prof_scale = front.scale
    near = []
    for v in views:
        st = sorted((px, val) for px, (val, _) in known_by_view[v.kind].items())
        for (pa, va), (pb, vb) in zip(st, st[1:]):
            if vb - va > 20 and pb - pa > 8:
                r_ = (pb - pa) / (vb - va)
                if abs(r_ / prof_scale - 1) < 0.03:
                    near.append(r_)
    scale = sorted(near)[len(near) // 2] if near else prof_scale
    for v in views:
        v.scale = scale
    ratio = 1 / (scale / PT_PER_MM)
    named = min(SCALES, key=lambda n: abs(n - ratio))
    # Holes are drawn true size: a drawn bore against its callout is a third
    # kind of evidence for the scale.
    sizes = [float(m.group(2)) for t in tx
             for m in [re.fullmatch(r"(\d+)\s*-\s*(\d+(?:\.\d+)?)\s*ø", t.text.replace("Ø", "ø"))] if m]
    hole_ok = any(abs(dd / scale - sz) < 0.06 * sz for _, _, dd in k.circles for sz in sizes)
    evidence = ["PROFILE"] + (["DIMENSION"] if near else []) + (["HOLE"] if hole_ok else [])
    report["scale"] = {"pt_per_mm": scale, "ratio": f"1:{named}", "measured_ratio": round(ratio, 2),
                       "evidence": evidence}
    if len(evidence) < 2:
        report["refused"].append("SCALE: only the profile's drawn size supports the scale")

    for v in views:
        v.stations = sorted((px, val) for px, (val, _) in known_by_view[v.kind].items()
                            if v.x0 - 2 <= px <= v.x1 + 2)
        # A gap in the lines is a break only where the printed stations either
        # side say length was taken out there.
        real = []
        for b in v.breaks:
            g = (b[0] + b[1]) / 2
            left = [s_ for s_ in v.stations if s_[0] < g]
            right = [s_ for s_ in v.stations if s_[0] > g]
            if left and right:
                (pa, va), (pb, vb) = left[-1], right[0]
                if (vb - va) - (pb - pa) / scale > 2.0:
                    real.append(b)
            elif (v.x1 - v.x0) / scale < L - 2:
                real.append(b)
        v.breaks = real
        pieces = {v.segment(px) for px, _ in v.stations}
        if len(pieces) < len(v.breaks) + 1:
            report["notes"].append(f"{v.kind}: printed stations on {len(pieces)} of {len(v.breaks) + 1} pieces")
    def segments(v: View) -> list[dict]:
        edges = [v.x0] + [(b[0] + b[1]) / 2 for b in v.breaks] + [v.x1]
        out_ = []
        for i, (a_, b_) in enumerate(zip(edges, edges[1:])):
            sa, sb = v.station(a_ + 0.01), v.station(b_ - 0.01)
            out_.append({"id": i, "x_drawn": [round(a_, 2), round(b_, 2)],
                         "x_true": [round(sa, 1) if sa is not None else None,
                                    round(sb, 1) if sb is not None else None]})
        return out_

    report["views"] = [{"kind": v.kind, "edges": v.edges, "x": (v.x0, v.x1), "breaks": v.breaks,
                        "flange": v.flange, "segments": segments(v)} for v in views]
    known_x = known_by_view["FRONT"]
    stations = front.stations
    if front.breaks and len(views) > 1:
        # Front and flange view are drawn in register: lend stations between them.
        for v in views:
            o = views[1] if v is views[0] else views[0]
            if len(o.breaks) == len(v.breaks):
                have = {v.segment(px) for px, _ in v.stations}
                v.stations += [(px, val) for px, val in o.stations if v.segment(px) not in have]
    # The member length check: the extreme stations.
    ends = [val for _, val in stations]
    if ends and abs(max(ends) - L) > 0.5 and abs(max(ends) - min(ends) - L) > 0.5:
        report["notes"].append(f"longest printed station {max(ends):g} vs length {L:g}")

    # ---- heights: chains beside each view ----------------------------------
    yrows = [r for r in rows if r.axis == "Y"]

    def heights(v: View) -> dict:
        near_rows = [r for r in yrows if min(r.ticks) <= v.bottom + 1 and max(r.ticks) >= v.top - 1
                     and (r.pos < v.x0 + 40 or r.pos > v.x1 - 40)]
        known = solve_axis(near_rows, v.top) if near_rows else {}
        # A chain read from the other edge is just as good.
        if near_rows:
            other = solve_axis(near_rows, v.bottom)
            span = (v.bottom - v.top) / v.scale
            for n, (val, why) in other.items():
                if n not in known:
                    known[n] = (span - val if v.kind == "FRONT" else span - val, f"from far edge {why}")
        return known

    hf = heights(front)
    hp = heights(flange) if flange else {}

    # ---- holes --------------------------------------------------------------
    callouts = []
    for t in tx:
        m = re.fullmatch(r"(\d+)\s*-\s*(\d+(?:\.\d+)?)\s*ø", t.text.replace("Ø", "ø"))
        if m:
            callouts.append({"n": int(m.group(1)), "d": float(m.group(2)), "at": (t.cx, t.cy), "used": 0})

    def diameter_for(drawn: float | None, at) -> tuple[float | None, str]:
        if drawn is not None:
            ok = [c for c in callouts if abs(c["d"] - drawn) < 2.5]
            if ok:
                c = min(ok, key=lambda c: math.dist(c["at"], at))
                return c["d"], f"callout {c['n']} - {c['d']:g}ø"
        if callouts and drawn is None:
            c = min(callouts, key=lambda c: math.dist(c["at"], at))
            return c["d"], f"callout {c['n']} - {c['d']:g}ø (nearest)"
        return (round(drawn) if drawn else None), "drawn size only"

    n = 0
    # Web holes: filled circles with a cross, inside the front view's web.
    for cx, cy, dia in k.circles:
        if not (front.x0 - 2 <= cx <= front.x1 + 2 and front.top < cy < front.bottom):
            continue
        if dia < 2.0:
            continue                                  # a dimension's end dot
        n += 1
        report["holes"].append(_hole(f"H{n:02d}", "v", cx, cy, dia / scale, front, known_x, hf, prof,
                                     diameter_for(dia / scale, (cx, cy))))
        el = k.elongated.get((round(cx, 1), round(cy, 1)))
        if el:
            ln, wd = max(el) / scale, min(el) / scale
            report["holes"][-1]["validated"] = False
            report["holes"][-1]["problems"].append(f"drawn elongated {ln:.0f} x {wd:.0f} against a round callout")
    # Flange holes: in the flange view (filled with a cross, or a broken cross
    # behind steel); their size from the callout or from the edge-on bar.
    if flange:
        marks = [(cx, cy, False, d) for cx, cy, d in k.circles
                 if flange.x0 - 2 <= cx <= flange.x1 + 2 and flange.top < cy < flange.bottom and d >= 2.0]
        marks += [(cx, cy, True, None) for cx, cy, hid in k.crosses if hid
                  and flange.x0 - 2 <= cx <= flange.x1 + 2 and flange.top < cy < flange.bottom
                  and not any(math.dist((cx, cy), m[:2]) < 1.5 for m in marks)]
        bars = [b for b in k.bars if front.x0 - 2 <= (b[0] + b[2]) / 2 <= front.x1 + 2]
        # Both views show the member's extreme start as their leftmost point,
        # so a flange-view x maps into the front view by the difference of
        # their starts. The edge-on bars in the front view confirm it.
        shift = front.x0 - flange.x0
        hit = sum(1 for cx, cy, _, _ in marks if any(abs((b[0] + b[2]) / 2 - (cx + shift)) < 1.2 for b in bars))
        if marks and bars and hit == 0:
            shift = 0.0
        known_fl = dict(known_by_view["FLANGE"])
        for px, val in known_x.items():
            known_fl.setdefault(px - shift, (val[0], val[1] + " (front view)"))
        for cx, cy, hidden, dia in marks:
            drawn = dia / scale if dia else None
            el = k.elongated.get((round(cx, 1), round(cy, 1)))
            bar = [b for b in bars if abs((b[0] + b[2]) / 2 - (cx + shift)) < 1.5]
            if drawn is None and bar:
                drawn = (bar[0][2] - bar[0][0]) / scale
            face = flange.flange
            if bar:
                on_top = abs(bar[0][1] - front.top) < abs(bar[0][3] - front.bottom)
                face = "o" if on_top else "u"
            n += 1
            report["holes"].append(_hole(f"H{n:02d}", face, cx, cy, drawn, flange, known_fl, hp, prof,
                                         diameter_for(drawn, (cx, cy)), hidden=hidden,
                                         edge_bar=bool(bar),
                                         drawn_x=flange.station(cx) if flange.stations and any(
                                             flange.segment(p_) == flange.segment(cx) for p_, _ in flange.stations
                                             if p_ in dict(known_by_view["FLANGE"]))
                                         else front.station(cx + shift)))
            if el:
                ln, wd = max(el) / scale, min(el) / scale
                report["holes"][-1]["drawn_elongated"] = (round(ln, 1), round(wd, 1))
                report["holes"][-1]["validated"] = False
                report["holes"][-1]["problems"].append(
                    f"drawn elongated {ln:.0f} x {wd:.0f} against a round callout: slot or plumb hole in a sloping flange?")
    # Callout counts.
    for c in callouts:
        got = sum(1 for h in report["holes"] if h["diameter"] == c["d"])
        c["found"] = got
    by_d = defaultdict(int)
    for c in callouts:
        by_d[c["d"]] += c["n"]
    for d_, want in by_d.items():
        got = sum(1 for h in report["holes"] if h["diameter"] == d_)
        report["checks"].append({"what": f"{d_:g}ø holes", "printed": want, "found": got,
                                 "ok": got == want})
        if got != want:
            report["refused"].append(f"HOLE_COUNT: callouts give {want} x {d_:g}ø, the drawing shows {got}")

    # ---- end cuts -------------------------------------------------------------
    report["end_cuts"] = end_cuts(k, tx, front, flange, prof, L, report, rows)
    _from_cut_end(report, front, prof, L)
    return report


def _from_cut_end(report: dict, front: View, prof: dict, L: float) -> None:
    """For a web hole with no printed station: how far it sits from the cut end
    at its own height, on the web, measured on the drawing. A detailer sets end
    holes a fixed distance off the cut; the figure is for a reviewer to confirm
    and is not taken as the hole's position."""
    d = prof["d"]
    planes = end_cut_planes(report["end_cuts"], prof, L)
    for h in report["holes"]:
        if h["x"] is not None or h["face"] != "v" or h["drawn_x"] is None:
            continue
        z = d / 2 - h["drawn_from_edge"]
        near_start = h["drawn_x"] < L / 2
        end = "START" if near_start else "FINISH"
        mine = [c for c in planes if c.end == end]
        if mine:
            nx, ny, nz = mine[0].normal
            at = mine[0].x_at_centre - nz * z / nx
        else:
            at = 0.0 if near_start else L
        dist = abs(h["drawn_x"] - at)
        h["drawn_from_cut_end"] = round(dist, 1)
        h["problems"].append(f"station not printed; drawn {dist:.1f} from the cut end at its height")


def _hole(hid, face, cx, cy, drawn, view: View, known_x, known_y, prof, dia_by, hidden=False,
          edge_bar=False, drawn_x=None) -> dict:
    d, bf = prof["d"], prof["bf"]
    px = _lookup(known_x, cx)
    if drawn_x is None:
        drawn_x = view.station(cx)
    py = _lookup(known_y, cy)
    drawn_from_top = (cy - view.top) / view.scale
    problems = []
    x = px[0] if px else None
    if px is None:
        problems.append("no printed station")
    elif drawn_x is not None and abs(drawn_x - x) > AGREE_MM * max(1, 1 / (view.scale / PT_PER_MM) / 10):
        problems.append(f"printed {x:g} vs drawn {drawn_x:.1f}")
    from_top = py[0] if py else None
    if py is None:
        problems.append("no printed gauge")
    elif abs(from_top - drawn_from_top) > max(1.5, 0.8 / view.scale):
        problems.append(f"gauge printed {from_top:g} vs drawn {drawn_from_top:.1f}")
    dia, dia_why = dia_by
    if dia is None:
        problems.append("no size")
    # DSTV: a web hole is measured up from the underside; a flange hole from
    # the flange edge at -Y. Y+ is toward the viewer of the front view, so in a
    # flange view the edge away from the front view is -Y.
    # Where the gauge is not printed the drawn one stands in, and the hole is
    # held for review: it can go in a draft, it cannot be released.
    ft = from_top if from_top is not None else drawn_from_top
    if face == "v":
        y_mm = d - ft
    else:
        # flange view above the front: the far (-Y) edge is its top line
        y_mm = ft if view.flange == "o" else (bf - ft)
    return {"id": hid, "face": face, "page_xy": (cx, cy), "diameter": dia, "diameter_by": dia_by[1],
            "drawn_diameter": round(drawn, 2) if drawn else None,
            "x": x, "x_by": px[1] if px else None, "drawn_x": round(drawn_x, 1) if drawn_x is not None else None,
            "from_edge": from_top, "from_edge_by": py[1] if py else None,
            "drawn_from_edge": round(drawn_from_top, 1), "y_dstv": y_mm,
            "hidden": hidden, "edge_bar": edge_bar,
            "validated": not problems, "problems": problems}


# --------------------------------------------------------------------------
# End cuts
# --------------------------------------------------------------------------

def _slope_triangles(tx: list[Text], k: Ink) -> list[dict]:
    """Printed slope triangles: a horizontal leg figure and a vertical leg
    figure (one of them 1000), with an angle figure beside them."""
    out = []
    flat = [t for t in tx if not t.vertical and not t.angled and t.number]
    up = [t for t in tx if t.vertical and t.number]
    for h in flat:
        for v in up:
            if math.dist((h.cx, h.cy), (v.cx, v.cy)) < 30 and 1000 in (h.number, v.number):
                ang = [t for t in tx if "°" in t.text and math.dist((t.cx, t.cy), (h.cx, h.cy)) < 40]
                out.append({"dx": h.number, "dy": v.number, "at": ((h.cx + v.cx) / 2, (h.cy + v.cy) / 2),
                            "angle_text": ang[0].text if ang else None})
    # one triangle per place
    uniq = []
    for t in out:
        if not any(math.dist(t["at"], u["at"]) < 8 for u in uniq):
            uniq.append(t)
    return uniq


def _end_lines(k: Ink, view: View, end: str) -> list[Seg]:
    """Steel lines closing a view at one end: non-horizontal lines spanning most
    of the view's height, at its extreme left or right."""
    h = view.bottom - view.top
    cand = []
    for s in k.segs:
        if s.dashed or s.horizontal or s.length < 0.25 * h:
            continue
        ys = sorted((s.y0, s.y1))
        if ys[0] < view.top - 1 or ys[1] > view.bottom + 1:
            continue
        if min(s.x0, s.x1) < view.x0 - 1 or max(s.x0, s.x1) > view.x1 + 1:
            continue
        xs = (s.x0, s.x1)
        if end == "START" and min(xs) <= view.x0 + 0.35 * h + 2:
            cand.append(s)
        if end == "FINISH" and max(xs) >= view.x1 - 0.35 * h - 2:
            cand.append(s)
    return cand


def end_cuts(k: Ink, tx: list[Text], front: View, flange: View | None, prof: dict, L: float,
             report: dict, rows: list | None = None) -> list[dict]:
    """Each end as one or two planes x = x0 + a*z + b*y (mm, member frame: z up
    from the section centre, y toward the front view's viewer)."""
    d, bf = prof["d"], prof["bf"]
    rows = rows or []
    tris = _slope_triangles(tx, k)
    out = []
    for end in ("START", "FINISH"):
        # Rake, from the front view: the outermost end line.
        lines = _end_lines(k, front, end)
        a = 0.0
        a_by = "square"
        full = [s for s in lines if min(s.y0, s.y1) <= front.top + 0.8 and max(s.y0, s.y1) >= front.bottom - 0.8]
        if full:
            s = min(full, key=lambda s: min(s.x0, s.x1)) if end == "START" else max(full, key=lambda s: max(s.x0, s.x1))
            top = (s.x0, s.y0) if s.y0 < s.y1 else (s.x1, s.y1)
            bot = (s.x1, s.y1) if s.y0 < s.y1 else (s.x0, s.y0)
            dx = (top[0] - bot[0]) / front.scale
            dz = (bot[1] - top[1]) / front.scale
            if dz > 0 and abs(dx) > 0.5:
                a = dx / dz
                a_by = f"drawn {math.degrees(math.atan(abs(a))):.2f}°"
                # A printed offset between the end's top and bottom corners
                # (the "26" over a 298 deep section) states the rake.
                off = [v_ for r_ in rows for (p_, q_, v_) in r_.chains if r_.axis == "X"
                       and {round(p_), round(q_)} and abs(min(p_, q_) - min(top[0], bot[0])) < 1.0
                       and abs(max(p_, q_) - max(top[0], bot[0])) < 1.0]
                tri = _nearest_triangle(tris, (top[0] + bot[0]) / 2, (top[1] + bot[1]) / 2, front, flange)
                if off and abs(off[0] / d - abs(a)) < 0.15 * abs(a) + 0.01:
                    a = math.copysign(off[0] / d, a)
                    a_by = f"printed offset {off[0]:g} over {d:g}"
                elif tri and abs(abs(a) - tri["slope"]) < 0.25 * max(abs(a), 0.02):
                    a = math.copysign(tri["slope"], a)
                    a_by = f"printed {tri['txt']}"
        # Skew, from the flange view: one line (skew) or two meeting (V).
        b_list = []
        slants = []
        if flange:
            fl = _end_lines(k, flange, end)
            outer = [s for s in fl if (min(s.x0, s.x1) <= flange.x0 + 0.5 * (flange.bottom - flange.top) + 2
                                         if end == "START" else max(s.x0, s.x1) >= flange.x1 - 0.5 * (flange.bottom - flange.top) - 2)]
            slants = [s for s in outer if not s.vertical and abs(s.angle - 90) > 3]
            verts = [s for s in outer if s.vertical or abs(s.angle - 90) <= 3]
            spans_full = [s for s in slants if min(s.y0, s.y1) <= flange.top + 0.8 and max(s.y0, s.y1) >= flange.bottom - 0.8]
            # A corner clip: a slant from one flange edge to a point where a
            # square end line takes over to the other edge.
            clip = None
            for sl in slants:
                if spans_full:
                    break
                ends_ = [(sl.x0, sl.y0), (sl.x1, sl.y1)]
                on_edge = [p_ for p_ in ends_ if abs(p_[1] - flange.top) < 0.8 or abs(p_[1] - flange.bottom) < 0.8]
                inner = [p_ for p_ in ends_ if p_ not in on_edge]
                if len(on_edge) != 1 or len(inner) != 1:
                    continue
                for vl in verts:
                    vends = [(vl.x0, vl.y0), (vl.x1, vl.y1)]
                    if any(math.dist(inner[0], q) < 1.0 for q in vends) and any(
                            abs(q[1] - flange.top) < 0.8 or abs(q[1] - flange.bottom) < 0.8 for q in vends):
                        clip = (sl, inner[0])
                        break
                if clip:
                    break
            if clip:
                sl, P = clip
                bb = _skew(sl, flange, "clip")
                sign = 1 if flange.flange == "o" else -1
                bb["y_at"] = sign * (P[1] - (flange.top + flange.bottom) / 2) / flange.scale
                b_list.append({"b": 0.0, "half": None, "by": "square in plan (beside the clip)",
                               "mid": P, "y_at": None})
                b_list.append(bb)
            elif spans_full:
                s = spans_full[0]
                b_list.append(_skew(s, flange, None))
            else:
                halves = [s for s in slants if (min(s.y0, s.y1) <= flange.top + 0.8 or max(s.y0, s.y1) >= flange.bottom - 0.8)]
                # one per half, the outermost
                tops = [s for s in halves if min(s.y0, s.y1) <= flange.top + 0.8]
                bots = [s for s in halves if max(s.y0, s.y1) >= flange.bottom - 0.8]
                pick = lambda ss: (min(ss, key=lambda s: min(s.x0, s.x1)) if end == "START"
                                   else max(ss, key=lambda s: max(s.x0, s.x1))) if ss else None
                top_half = "far" if flange.flange == "o" else "near"
                bot_half = "near" if flange.flange == "o" else "far"
                for s, half in ((pick(tops), top_half), (pick(bots), bot_half)):
                    if s is not None:
                        b_list.append(_skew(s, flange, half))
            # A step in a flange edge near the end is a notch: an L-shaped
            # flange no set of cut planes makes, so it is reported, not cut.
            xe = flange.x0 if end == "START" else flange.x1
            hgt = flange.bottom - flange.top
            for sg in k.segs:
                if sg.dashed or not sg.horizontal:
                    continue
                if not (flange.top + 1.5 < sg.y0 < flange.bottom - 1.5):
                    continue
                if abs(sg.y0 - (flange.top + flange.bottom) / 2) < 0.08 * hgt:
                    continue                                    # the web line
                if min(abs(sg.x0 - xe), abs(sg.x1 - xe)) < 1.0 and sg.length < 0.4 * (flange.x1 - flange.x0):
                    report["unmodelled"].append(f"{end.lower()} end: a notch in the flange "
                                                f"({sg.length / flange.scale:.0f} mm long)")
                    report["refused"].append(f"FLANGE_NOTCH: the {end.lower()} end has a notch in the "
                                             "flange that is not modelled; IFC and NC show the flange uncut there")
                    break
            for bb in b_list:
                if bb.get("half") == "clip" or bb["b"] == 0.0:
                    pass
                tri = _nearest_triangle(tris, bb["mid"][0], bb["mid"][1], flange, None)
                if tri and abs(abs(bb["b"]) - tri["slope"]) < 0.1 * max(abs(bb["b"]), 0.02):
                    bb["b"] = math.copysign(tri["slope"], bb["b"])
                    bb["by"] = f"printed {tri['txt']}"
        if flange and slants and not any(abs(bb["b"]) > 1e-6 for bb in b_list):
            report["refused"].append(f"END_SHAPE_NOT_READ: the {end.lower()} end's outline in the flange "
                                     "view has slanted lines this reader could not turn into a cut")
        if abs(a) < 1e-6 and not b_list:
            continue
        planes = []
        if not b_list:
            planes.append({"a": a, "b": 0.0, "half": None, "a_by": a_by, "b_by": "square in plan"})
        for bb in b_list:
            planes.append({"a": a, "b": bb["b"], "half": bb["half"], "a_by": a_by, "b_by": bb["by"],
                           "y_at": bb.get("y_at")})
        out.append({"end": end, "planes": planes})
    # Anything else at the ends (a notch, a clipped corner) is not modelled here.
    return out


def _skew(s: Seg, view: View, half):
    top = (s.x0, s.y0) if s.y0 < s.y1 else (s.x1, s.y1)
    bot = (s.x1, s.y1) if s.y0 < s.y1 else (s.x0, s.y0)
    dx = (top[0] - bot[0]) / view.scale
    dyp = (bot[1] - top[1]) / view.scale
    # page down is +Y in a flange view above the front, -Y below it.
    sign = 1 if view.flange == "o" else -1
    b = (dx / dyp) * (-sign) if dyp > 0 else 0.0
    return {"b": b, "half": half, "by": f"drawn {math.degrees(math.atan(abs(b))):.2f}°",
            "mid": ((top[0] + bot[0]) / 2, (top[1] + bot[1]) / 2)}


def _nearest_triangle(tris, x, y, view, other):
    if not tris:
        return None
    t = min(tris, key=lambda t: math.dist(t["at"], (x, y)))
    if math.dist(t["at"], (x, y)) > 220:
        return None
    small = t["dy"] if t["dx"] == 1000 else t["dx"]
    big = 1000.0
    # Which leg is along the member decides the slope: dx along / dy across.
    slope = t["dx"] / t["dy"] if t["dy"] else None
    return {"slope": abs(slope) if slope else None, "txt": f"{t['dx']:g}/{t['dy']:g}",
            "small": small, "big": big}


# --------------------------------------------------------------------------
# Model
# --------------------------------------------------------------------------

def to_project(sheet: dict, report: dict) -> FabricationProject:
    pdf: Path = sheet["pdf"]
    data = pdf.read_bytes()
    f = sheet["title"]["fields"]
    row = sheet["row"]
    prof = sheet["profile"]
    name = sheet["profile_name"]
    L = float(row["LENGTH"])
    qty = int(row.get("Qty") or 1)
    status = "UNKNOWN"
    prov = Provenance(
        source_file=pdf.name, source_path=str(pdf),
        sha256=hashlib.sha256(data).hexdigest(), file_size=len(data),
        page_count=1, source_system="Tekla Structures", producer="Eltham Steel / Tekla",
        drawing_title=f.get("description"), drawing_number=f.get("drawing_number"),
        drawing_revision=f.get("revision"), drawing_status=status,
        drawing_date=f.get("issue_date"), project_name=f.get("project_name"),
        project_number=f.get("contract"), drawn_by=f.get("drawn_by"), sheet_format="A4",
        drawing_scale=report["scale"]["ratio"], language="en", units="mm")
    family = prof["family"]
    profile = ProfileDef(
        designation=name, raw_text=row["SECTION"], catalogue_id=f"AU:{name}",
        family="U" if family == "PFC" else family,
        ifc_profile_class="IfcUShapeProfileDef" if family == "PFC" else "IfcIShapeProfileDef",
        dstv_code="U" if family == "PFC" else "I", resolved=True,
        depth_mm=prof["d"], width_mm=prof["bf"], web_thickness_mm=prof["tw"],
        flange_thickness_mm=prof["tf"], fillet_radius_mm=prof.get("r"),
        mass_per_m=prof.get("mass_per_m"),
        evidence=SourceEvidence(extraction_method="SCHEDULE_TABLE", raw_value=row["SECTION"]))
    grade = row.get("GRADE") or "UNRESOLVED"
    material = MaterialDef(grade=grade, raw_text=grade, standard="AS/NZS 3679.1",
                           resolved=grade.upper() in ("300PLUS", "300", "350"),
                           evidence=SourceEvidence(extraction_method="SCHEDULE_TABLE", raw_value=grade))
    holes = []
    for h in report["holes"]:
        ok = h["validated"]
        x = h["x"] if h["x"] is not None else h["drawn_x"]
        holes.append(Hole(
            feature_id=h["id"], kind="ROUND", diameter_mm=h["diameter"],
            x_mm=round(x, 2) if x is not None else None,
            y_mm=round(h["y_dstv"], 2) if h["y_dstv"] is not None else None,
            face=h["face"], datum="START_END / DSTV face edge",
            coordinate_status=("PRINTED_AND_DRAWN_AGREE" if ok else "DRAWN_ONLY"
                               if h["x"] is None else "PRINTED_DRAWN_DISAGREE"),
            evidence_cx=h["page_xy"][0], drawn_hidden=h["hidden"],
            validation_status=ReleaseState.VALIDATED if ok else ReleaseState.REVIEW_REQUIRED,
            block_reason="; ".join(h["problems"]) or None,
            evidence=SourceEvidence(
                extraction_method="NATIVE_VECTOR",
                raw_value=f"x {h['x_by']} | edge {h['from_edge_by']} | {h['diameter_by']}",
                ink=(h["page_xy"][0] - 4, h["page_xy"][1] - 4, h["page_xy"][0] + 4, h["page_xy"][1] + 4))))
    cuts = end_cut_planes(report["end_cuts"], prof, L)
    part = Part(
        part_mark=row["MARK"], assembly_mark=row["MARK"], mark_kind="ASSEMBLY",
        part_type="MAIN_MEMBER", ifc_class="IfcBeam", profile=profile, material=material,
        quantity_per_assembly=1, quantity_in_project=qty,
        manufacturing_length_mm=L,
        mass_kg=round(float(row["WEIGHT"]) / qty, 2) if row.get("WEIGHT") else None,
        mass_kg_computed=round(prof["mass_per_m"] * L / 1000, 2),
        placement_xyz=(0.0, 0.0, 0.0), placement_status="VALIDATED",
        local_datum_convention="START_END_AS_DRAWN", profile_rotation_deg=0.0,
        end1_condition="CUT" if any(c.end == "START" for c in cuts) else "SQUARE",
        end2_condition="CUT" if any(c.end == "FINISH" for c in cuts) else "SQUARE",
        evidence=SourceEvidence(extraction_method="SCHEDULE_TABLE", raw_value=json.dumps(row)))
    part.features.holes = holes
    part.features.end_cuts = cuts
    asm = Assembly(assembly_mark=row["MARK"], quantity=qty, overall_length_mm=L,
                   total_mass_kg=part.mass_kg, total_mass_kg_computed=part.mass_kg_computed,
                   parts=[part])
    ds = DrawingSheet(
        sheet_id=f.get("drawing_number") or row["MARK"], provenance=prov, assemblies=[asm],
        general_notes=[], scale_pt_per_mm=report["scale"]["pt_per_mm"],
        scale_evidence=report["scale"]["evidence"])
    project = FabricationProject(project_name=f.get("project_name"), project_number=f.get("contract"),
                                 sheets=[ds])
    # Each refusal is an open question for the drawing office, and until it is
    # answered it holds the part back - not only a line in a report.
    for i, r in enumerate(report["refused"], 1):
        key = r.split(":", 1)[0]
        project.conflicts.append(Conflict(
            conflict_id=f"{row['MARK']}-{key}-{i}", semantic_key=f"{row['MARK']}.{key.lower()}",
            description=r))
    for c in cuts:
        if c.source != "DRAWING":
            project.conflicts.append(Conflict(
                conflict_id=f"{row['MARK']}-END-{c.end}", semantic_key=f"{row['MARK']}.end_cut.{c.end.lower()}",
                description=f"the {c.end.lower()} end cut is read from the drawn line only "
                            f"({c.evidence.raw_value}); no slope or offset is printed for it"))
    return project


def end_cut_planes(cuts: list[dict], prof: dict, L: float) -> list[EndCut]:
    """Planes x = c + a*z + b*y, cut together: the steel left at an end is on
    the inner side of every plane there, so a V (two planes), a clipped corner
    (an end plane and a clip plane that meet where the drawing shows) and a
    plain rake or skew are all the same construction. The planes keep their
    drawn relation to each other, and the whole end is then set so that its
    outermost point is at 0 or at the material list's length."""
    d, bf = prof["d"], prof["bf"]
    # the section's outline: flange edges top and bottom, and the web
    pts = [(y, z) for z in (-d / 2, d / 2) for y in [(-bf / 2) + bf * i / 8 for i in range(9)]]
    pts += [(0.0, -d / 2 + d * i / 8) for i in range(9)]
    out = []
    for c in cuts:
        end = c["end"]
        planes = c["planes"]
        offs = []
        for p in planes:
            # A clip plane meets the end plane at the drawn point y_at.
            offs.append(-p["b"] * p["y_at"] if p.get("y_at") is not None else 0.0)

        def surface(y, z):
            vals = [o + p["a"] * z + p["b"] * y for o, p in zip(offs, planes)]
            return max(vals) if end == "START" else min(vals)
        ext = (min if end == "START" else max)(surface(y, z) for y, z in pts)
        base = (0.0 - ext) if end == "START" else (L - ext)
        for o, p in zip(offs, planes):
            x0 = base + o
            # Normal points out of the member: -x at the start, +x at the finish.
            sgn = -1.0 if end == "START" else 1.0
            nx, ny, nz = sgn * 1.0, -sgn * p["b"], -sgn * p["a"]
            m = math.sqrt(nx * nx + ny * ny + nz * nz)
            ang = math.degrees(math.acos(min(1.0, abs(nx) / m)))
            printed = all(by.startswith(("printed", "square")) for by in (p["a_by"], p["b_by"]))
            out.append(EndCut(end=end, normal=(nx / m, ny / m, nz / m), x_at_centre=round(x0, 3),
                              angle_deg=round(ang, 3), source="DRAWING" if printed else "DRAWN_ONLY",
                              evidence=SourceEvidence(extraction_method="NATIVE_VECTOR",
                                                      raw_value=f"rake {p['a_by']}; plan {p['b_by']}"
                                                                + (f" ({p['half']})" if p["half"] else ""))))
    return out


def bundle(pdf: str | Path, page_no: int = 0):
    sheet = read(pdf, page_no)
    report = solve(sheet)
    project = to_project(sheet, report)
    from .nc_release import grade_project
    grade_project(project)
    return project, report, sheet
