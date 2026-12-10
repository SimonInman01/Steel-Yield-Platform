"""Voortman machine weldment sheets: the 012- drawings.

A different kind of sheet from everything else this reader handles. These are
mechanical-CAD weldment drawings, exported through CIDEON, and the facts sit in
different places:

- **The parts list states every part outright.** ``Cutting plate 168x227x15``,
  ``HEM-profile 160 L=2960``, ``Flat bar 100x12 L=140`` - section, size and
  length in the description, the grade beside it, the quantity in its own
  column. Nothing on the sheet has to be measured to know what the parts are.
- **Each part is detailed on its own drawing.** The material column carries
  that drawing's number (012-5875). The weldment sheet shows how the parts go
  together; a plate's outline and its holes are on 012-5875, not here. So a
  part read from this sheet is a correct inventory line and an incomplete NC
  program, and it is blocked as such rather than written as a blank rectangle.
- **Welds are ISO 2553 callouts** - ``a6 2x40(60)`` is two 40 mm runs of a 6 mm
  throat fillet at 60 mm pitch - so weld metal is read from the symbols, not
  generated from part contact.
- **Every line is black.** The CAD's stroke weight, not its colour, separates
  outline (0.96 pt) from thin and dimension lines, and a hole is drawn as a ring
  of sixteen-odd short straight strokes rather than as a circle.
- **The title block puts each value beside or below its label**, and the
  barcode repeats the drawing number as hidden text a little to the right.

What this module does not do is place parts in 3D or assign holes to them: the
views carry no positioning chains for that, and a hole read off a weldment view
belongs to the part drawing that details it. Hole rings are reported for the
sheet, measured at its printed scale and marked as such.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

#: Header words that identify the parts list, in reading order.
HEADER_WORDS = ("no", "qty", "material", "description", "raw")

#: Steel density for the masses computed from stated sizes, kg/mm^3.
STEEL_KG_PER_MM3 = 7.85e-6

#: Outline strokes. Measured on the 012- set: 0.96 pt outline, 0.72 / 0.48 /
#: 0.36 pt for hidden, thread and dimension lines.
OUTLINE_MIN_WIDTH = 0.8

#: A ring of strokes counts as a hole when its vertices sit this close to one
#: radius, as a share of it. A tessellated circle sits within 1-2 %; the
#: isometric view draws holes as ellipses, which this rejects on purpose.
ROUND_TOL = 0.08
RING_MIN_SEGMENTS = 8

#: Sideways reach from a throat ("a6") to the size written after it, in points.
WELD_REACH_PT = 70.0

#: How far a computed total may stand off the title block's stated weight and
#: still be called agreement. The title weight is the CAD's own, from the real
#: outlines; the computed one is from the stated rectangles, which ignores holes,
#: copes and bevels, so a few per cent is expected.
WEIGHT_AGREE = 0.05

TITLE_LABELS = ("Description", "Material", "Document Id", "Version", "Papersize",
                "Sheet", "Weight", "Surface area", "Scale", "Drawn by", "Date",
                "Colour", "Treatment")

#: The old EN 10025:1990 grade names, still printed on older sheets, and the
#: current designation each one became.
GRADE_ALIASES = {"S235JRG2": "S235JR", "S235JRG1": "S235JR", "FE360B": "S235JR",
                 # The C suffix is cold-forming quality, kept in the new name.
                 "S235JRG2C": "S235JRC",
                 "S355J2G3": "S355J2", "ST37-2": "S235JR", "ST52-3": "S355J2"}

_NUM = r"\d+(?:[.,]\d+)?"

#: Bought-in items a parts list carries beside the steel: 012-6741 lists a
#: "Connection nut M6x18 ZPL". They are counted, never cut.
HARDWARE = re.compile(r"\b(nut|bolt|screw|washer|pin|bush(?:ing)?|insert|rivet|stud|"
                      r"grease nipple|spring|bearing|DIN \d+|ISO \d+)\b", re.I)


def _f(text: str) -> float:
    return float(text.replace(",", "."))


@dataclass
class Word:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2.0


def _words(page) -> list[Word]:
    return [Word(w[0], w[1], w[2], w[3], w[4]) for w in page.get_text("words")]


def _lines(words: list[Word], tol: float = 2.5) -> list[list[Word]]:
    """Words grouped into printed lines by their vertical centre."""
    out: list[list[Word]] = []
    for w in sorted(words, key=lambda w: (w.cy, w.x0)):
        if out and abs(out[-1][0].cy - w.cy) <= tol:
            out[-1].append(w)
        else:
            out.append([w])
    return [sorted(line, key=lambda w: w.x0) for line in out]


# --------------------------------------------------------------------------
# Identification
# --------------------------------------------------------------------------

def _header(words: list[Word]) -> list[Word] | None:
    """The parts list's heading row: No, Qty, Material, ... Raw material."""
    for line in _lines(words):
        low = [w.text.lower().rstrip(":") for w in line]
        # "Raw material" is not on every list (012-6566 has none), so it is
        # not asked for.
        if "qty" in low and "description" in low and "material" in low and "no" in low:
            return line
    return None


def is_mech_sheet(pdf: str | Path) -> bool:
    """Whether the sheet carries this family's parts list on any page."""
    import pymupdf

    with pymupdf.open(pdf) as doc:
        return any(_header(_words(p)) for p in doc)


# --------------------------------------------------------------------------
# Parts list
# --------------------------------------------------------------------------

@dataclass
class Row:
    item: str
    qty: int
    material_no: str | None
    version: str | None
    description: str
    raw_material: str | None
    ink: tuple[float, float, float, float]


def _columns(header: list[Word]) -> list[tuple[str, float]]:
    """Each column's name and the x it starts at."""
    cols: list[tuple[str, float]] = []
    i = 0
    while i < len(header):
        w = header[i]
        t = w.text.lower()
        nxt = header[i + 1].text.lower() if i + 1 < len(header) else ""
        if t == "no":
            cols.append(("item", w.x0))
        elif t == "qty":
            cols.append(("qty", w.x0))
        elif t == "version":
            cols.append(("version", w.x0))
        elif t == "material" and nxt == "description":
            cols.append(("description", w.x0))
            i += 1
        elif t == "raw":
            cols.append(("raw", w.x0))
            i += 1
        elif t == "material":
            cols.append(("material_no", w.x0))
        i += 1
    return cols


def read_parts_list(page) -> list[Row]:
    """The rows above the heading, read upward until the table stops.

    The list grows up from its heading, one row per part. A row is accepted
    only if its quantity is a whole number and it has a description; the first
    line that is not such a row ends the table, which keeps the "Needed for
    material" box that sits above some lists out of it.
    """
    words = _words(page)
    header = _header(words)
    if not header:
        return []
    cols = _columns(header)
    left = min(x for _n, x in cols) - 15.0
    hy = header[0].cy

    def column(w: Word) -> str | None:
        best = None
        for name, x in cols:
            if w.x0 >= x - 3.0:
                best = name
        return best

    above = [w for w in words if w.cy < hy - 2.0 and w.x0 >= left]
    rows: list[Row] = []
    last_y = hy
    for line in sorted(_lines(above), key=lambda ln: -ln[0].cy):
        if last_y - line[0].cy > 30.0:
            break
        cells: dict[str, list[str]] = {}
        for w in line:
            name = column(w)
            if name:
                cells.setdefault(name, []).append(w.text)
        qty = " ".join(cells.get("qty", []))
        desc = " ".join(cells.get("description", []))
        if not any(k in cells for k in ("item", "qty", "material_no", "description")):
            # Ink outside the row's own columns - 012-6638 prints a revision
            # letter just over its top row - is not a row and not the end.
            continue
        if not re.fullmatch(r"\d+", qty) or not desc:
            break
        mat = " ".join(cells.get("material_no", [])) or None
        # Some lists run the material number into the description column.
        m = re.match(r"^(\d{3}-\d{4})\s+(.*)$", desc)
        if m and not mat:
            mat, desc = m.group(1), m.group(2)
        rows.append(Row(
            item=" ".join(cells.get("item", [])) or str(len(rows) + 1),
            qty=int(qty), material_no=mat,
            version=" ".join(cells.get("version", [])) or None,
            description=desc,
            raw_material=" ".join(cells.get("raw", [])) or None,
            ink=(min(w.x0 for w in line), min(w.y0 for w in line),
                 max(w.x1 for w in line), max(w.y1 for w in line))))
        last_y = line[0].cy
    return list(reversed(rows))


# --------------------------------------------------------------------------
# What a description says
# --------------------------------------------------------------------------

@dataclass
class Stated:
    """The part a parts-list description states."""

    kind: str                       # PLATE, FOLDED_PLATE, FLAT, SQUARE_BAR, SECTION, UNKNOWN
    designation: str | None = None  # catalogue key for a section
    length_mm: float | None = None
    width_mm: float | None = None
    thickness_mm: float | None = None
    legs_mm: list[float] = field(default_factory=list)
    note: str | None = None


def describe(text: str) -> Stated:
    s = re.sub(r"\s+", " ", text.strip())
    low = s.lower()
    if HARDWARE.search(s):
        return Stated("HARDWARE", note=f"bought-in item, not fabricated: {s!r}")
    length = re.search(rf"L\s*=\s*({_NUM})", s)
    L = _f(length.group(1)) if length else None
    dims = [_f(d) for d in re.findall(_NUM, re.sub(rf"L\s*=\s*{_NUM}", "", s))]

    if low.startswith("cutting plate") and len(dims) >= 3:
        a, b, t = dims[0], dims[1], dims[2]
        return Stated("PLATE", length_mm=max(a, b), width_mm=min(a, b), thickness_mm=t)
    if low.startswith("folded plate") and len(dims) >= 3:
        t, rest = dims[-1], dims[:-1]
        length_ = max(rest)
        legs = list(rest)
        legs.remove(length_)
        return Stated("FOLDED_PLATE", length_mm=length_, width_mm=sum(legs),
                      thickness_mm=t, legs_mm=legs,
                      note=(f"folded plate {s}: {length_:g} long with legs "
                            f"{' + '.join(f'{x:g}' for x in legs)} at {t:g} thick; "
                            "the developed width ignores bend allowance"))
    if low.startswith("flat bar") and len(dims) >= 2:
        return Stated("FLAT", length_mm=L, width_mm=dims[0], thickness_mm=dims[1])
    if low.startswith("square bar") and len(dims) >= 2:
        return Stated("SQUARE_BAR", length_mm=L, width_mm=dims[0], thickness_mm=dims[1])
    hem = re.match(rf"^(HE[ABM]|IPE|UNP|UPE)[- ]?(?:profile)?\s*({_NUM})", s, re.I)
    if hem:
        return Stated("SECTION", designation=f"{hem.group(1).upper()}{hem.group(2)}",
                      length_mm=L)
    if low.startswith("square tube") and len(dims) >= 3:
        return Stated("SECTION", designation=f"SHS{dims[0]:g}X{dims[1]:g}X{dims[2]:g}",
                      length_mm=L)
    if low.startswith("rectangular tube") and len(dims) >= 3:
        return Stated("SECTION", designation=f"RHS{dims[0]:g}X{dims[1]:g}X{dims[2]:g}",
                      length_mm=L)
    if (low.startswith("angle profile") or re.match(r"^profile l\b", low)) and len(dims) >= 3:
        return Stated("SECTION", designation=f"L{dims[0]:g}*{dims[1]:g}*{dims[2]:g}",
                      length_mm=L)
    return Stated("UNKNOWN", length_mm=L,
                  note=f"description not recognised: {s!r}")


def _grade(raw: str | None) -> tuple[str | None, str | None]:
    """(grade, note) from '1.0038 , S235JR' or 'S235JRG2'."""
    if not raw:
        return None, None
    tokens = [t for t in re.split(r"[\s,]+", raw) if t]
    grade = next((t.upper() for t in tokens if re.match(r"^S\d{3}", t, re.I)), None)
    if not grade:
        return None, f"no steel grade in {raw!r}"
    if grade in GRADE_ALIASES:
        return GRADE_ALIASES[grade], (f"{grade} is the EN 10025:1990 name; "
                                      f"read as {GRADE_ALIASES[grade]}")
    return grade, None


# --------------------------------------------------------------------------
# Title block
# --------------------------------------------------------------------------

def read_title_block(page) -> dict[str, dict]:
    """{label: {"value", "ink"}} for the labels this family prints.

    A value is on the label's own line to its right, or on the line below
    starting under the label. Only the run of words that starts nearest the
    label is taken, which leaves out the barcode's hidden copy of the same
    number printed further right.
    """
    words = _words(page)
    lines = _lines(words)
    found: dict[str, dict] = {}
    label_boxes: list[tuple[float, float, float, float]] = []
    labels: list[tuple[str, Word, Word]] = []
    for line in lines:
        for i, w in enumerate(line):
            for lab in TITLE_LABELS:
                parts = lab.split()
                seg = line[i:i + len(parts)]
                if len(seg) != len(parts):
                    continue
                if [x.text.rstrip(":") for x in seg] != parts or not seg[-1].text.endswith(":"):
                    continue
                # A label starts its own phrase. "- Needed for Material:" on
                # the 2011 sheets ends in the same word and is not the field.
                if i and seg[0].x0 - line[i - 1].x1 < 20.0:
                    continue
                labels.append((lab, seg[0], seg[-1]))
                label_boxes.append((seg[0].x0, seg[0].y0, seg[-1].x1, seg[-1].y1))

    def is_label(w: Word) -> bool:
        return any(b[0] - 0.5 <= w.x0 <= b[2] + 0.5 and abs((b[1] + b[3]) / 2 - w.cy) < 2
                   for b in label_boxes)

    def run(cands: list[Word], start_x: float) -> list[Word]:
        cands = sorted((w for w in cands if not is_label(w)), key=lambda w: w.x0)
        if not cands:
            return []
        first = min(cands, key=lambda w: abs(w.x0 - start_x))
        if abs(first.x0 - start_x) > 90:
            return []
        out = [first]
        for w in cands:
            if w.x0 > out[-1].x0 and w.x0 - out[-1].x1 < 12.0 and w not in out:
                out.append(w)
        return out

    for lab, a, b in labels:
        same = [w for w in words if abs(w.cy - b.cy) < 3 and b.x1 < w.x0 < b.x1 + 120]
        got = run(same, b.x1 + 15)
        if not got:
            # The value is set larger than its label and its box starts a
            # little above the label's foot, so it is found by its centre.
            below = [w for w in words if b.cy + 4 < w.cy < b.y1 + 18
                     and a.x0 - 5 < w.x0 < a.x0 + 260]
            nearest = min((w.cy for w in below), default=None)
            below = [w for w in below if nearest is not None and abs(w.cy - nearest) < 3]
            got = run(below, a.x0 + 4)
        value = " ".join(w.text for w in got).strip()
        if not value or value == "-":
            value = None
        entry = {"value": value,
                 "ink": ((min(w.x0 for w in got), min(w.y0 for w in got),
                          max(w.x1 for w in got), max(w.y1 for w in got)) if got else None)}
        # The first "Material:" is the drawing's own number; the second, lower
        # down, is a raw-material field that is usually blank.
        key = lab if lab not in found else f"{lab} (2)"
        found[key] = entry
    return found


def printed_scale(title: dict) -> float | None:
    """Points per real millimetre from the printed "1:2"."""
    raw = (title.get("Scale") or {}).get("value") or ""
    m = re.fullmatch(rf"({_NUM})\s*:\s*({_NUM})", raw.strip())
    if not m:
        return None
    return 72.0 / 25.4 * _f(m.group(1)) / _f(m.group(2))


#: Agreeing dimensions needed before a measured scale overrules a printed one.
SCALE_QUORUM = 3
#: Two readings of the same scale, as a share of it.
SCALE_AGREE = 0.01


def measured_scale(page) -> tuple[float | None, int]:
    """(points per mm, how many dimensions agree) from the sheet's own figures.

    A printed dimension states a length and its dimension line spans it, so
    the two together are a scale with nothing assumed. Each figure is paired
    with a thin line along its own reading direction, under or beside it and
    centred on it; the ratio the most figures agree on is the scale. Reading
    direction comes from the PDF's text direction, because a turned three-digit
    figure has a square box and its shape says nothing.
    """
    flat, upright = [], []
    for d in page.get_drawings():
        if (d.get("width") or 0) >= OUTLINE_MIN_WIDTH:
            continue
        for it in d["items"]:
            if it[0] != "l":
                continue
            a, b = it[1], it[2]
            if abs(a.y - b.y) < 0.2 and abs(a.x - b.x) > 4:
                flat.append((min(a.x, b.x), max(a.x, b.x), a.y))
            elif abs(a.x - b.x) < 0.2 and abs(a.y - b.y) > 4:
                upright.append((min(a.y, b.y), max(a.y, b.y), a.x))
    ratios: list[float] = []
    for blk in page.get_text("dict")["blocks"]:
        for ln in blk.get("lines", []):
            dx, dy = ln["dir"]
            for sp in ln["spans"]:
                m = re.fullmatch(rf"\(?({_NUM})\)?", sp["text"].strip())
                if not m or _f(m.group(1)) < 5:
                    continue
                v = _f(m.group(1))
                x0, y0, x1, y1 = sp["bbox"]
                cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                if abs(dx) > 0.9:
                    spans = [e - s for s, e, y in flat
                             if y0 - 2 < y < y1 + 6 and abs((s + e) / 2 - cx) < 3]
                elif abs(dy) > 0.9:
                    spans = [e - s for s, e, x in upright
                             if x0 - 6 < x < x1 + 2 and abs((s + e) / 2 - cy) < 3]
                else:
                    spans = []
                ratios.extend(L / v for L in spans)
    best, group = None, []
    for r in ratios:
        g = [q for q in ratios if abs(q - r) <= SCALE_AGREE * r]
        if len(g) > len(group):
            group = g
            best = sorted(g)[len(g) // 2]
    return best, len(group)


def _ratio(pt_per_mm: float | None) -> str | None:
    if not pt_per_mm:
        return None
    k = 72.0 / 25.4 / pt_per_mm
    return f"1:{k:.3g}" if k >= 1 else f"{1 / k:.3g}:1"


def settle_scale(printed: float | None, measured: tuple[float | None, int]):
    """(scale to use, account of why).

    The printed scale stands unless the sheet's own dimensions say otherwise
    with a quorum. 012-6741 prints 2:1 and fourteen of its dimensions measure
    1:2; a sheet does not get to be four times bigger than it is drawn.
    """
    m, n = measured
    how = {"printed": _ratio(printed), "measured": _ratio(m), "agreeing": n}
    agree = bool(printed and m and abs(m - printed) <= SCALE_AGREE * printed)
    if agree:
        how.update(used=_ratio(printed), basis="PRINTED_AND_MEASURED_AGREE")
        return printed, how
    if m and n >= SCALE_QUORUM:
        how.update(used=_ratio(m), basis="MEASURED", contradicted=bool(printed))
        return m, how
    if printed:
        how.update(used=_ratio(printed), basis="PRINTED_UNCORROBORATED",
                   disputed=bool(m))
        return printed, how
    how.update(used=None, basis="UNRESOLVED")
    return None, how


# --------------------------------------------------------------------------
# Welds
# --------------------------------------------------------------------------

@dataclass
class WeldCallout:
    throat_mm: float
    count: int | None
    length_mm: float | None
    pitch_mm: float | None
    raw: str
    note: str | None
    ink: tuple[float, float, float, float]
    page: int
    #: "(8x)" in the tail: the same weld at eight joints.
    places: int = 1

    @property
    def total_mm(self) -> float | None:
        """Weld metal length this line calls for; None where ISO 2553 leaves
        it to the joint (no size means the full length of the joint)."""
        if self.length_mm is None:
            return None
        return self.length_mm * (self.count or 1) * self.places


def read_welds(page, page_no: int = 1) -> list[WeldCallout]:
    """Every "aN ..." on the sheet, one weld per line of the symbol.

    A symbol drawn above and below its reference line is two welds, one each
    side of the joint, and each is read where it is printed.
    """
    words = _words(page)
    out: list[WeldCallout] = []
    for w in words:
        m = re.fullmatch(rf"a({_NUM})", w.text)
        if not m:
            continue
        same = sorted((x for x in words if abs(x.cy - w.cy) < 3
                       and w.x1 < x.x0 < w.x1 + WELD_REACH_PT), key=lambda x: x.x0)
        chain, edge = [], w.x1
        for x in same:
            # The fillet triangle sits between throat and size; a gap wider
            # than that ends the callout.
            if x.x0 - edge > 30.0:
                break
            if re.fullmatch(r"a" + _NUM, x.text):
                break
            chain.append(x)
            edge = x.x1
        size = " ".join(x.text for x in chain)
        tail = None
        m2 = re.match(rf"^(\d+)\s*[x×]\s*({_NUM})\s*(?:\(\s*({_NUM})\s*\))?(.*)$", size)
        m1 = re.match(rf"^({_NUM})(?!\s*[x×])(.*)$", size)
        if m2:
            count, length = int(m2.group(1)), _f(m2.group(2))
            pitch = _f(m2.group(3)) if m2.group(3) else None
            tail = m2.group(4).strip() or None
        elif m1:
            count, length, pitch, tail = 1, _f(m1.group(1)), None, m1.group(2).strip() or None
        else:
            count = length = pitch = None
            tail = size or None
        left = [x.text for x in words if abs(x.cy - w.cy) < 3 and w.x0 - 40 < x.x1 <= w.x0]
        # The multiplier sits past the symbol's fork, further out than the
        # size, and on either side of it.
        places = 1
        for x in words:
            mx = re.fullmatch(r"\((\d+)\s*x\)", x.text)
            if mx and abs(x.cy - w.cy) < 3 and w.x0 - 60 < x.x0 < w.x1 + 140:
                places = int(mx.group(1))
                break
        notes = [t for t in (tail, " ".join(left) or None) if t]
        if places > 1:
            notes.append(f"at {places} joints")
        ink = tuple([min([w.x0] + [x.x0 for x in chain]), w.y0,
                     max([w.x1] + [x.x1 for x in chain]), w.y1])
        out.append(WeldCallout(throat_mm=_f(m.group(1)), count=count, length_mm=length,
                               pitch_mm=pitch, raw=f"{w.text} {size}".strip(),
                               note="; ".join(notes) or None, ink=ink, page=page_no,
                               places=places))
    return out


# --------------------------------------------------------------------------
# Holes
# --------------------------------------------------------------------------

@dataclass
class Ring:
    cx: float
    cy: float
    r_pt: float
    segments: int
    page: int

    def diameter_mm(self, pt_per_mm: float | None) -> float | None:
        return round(2 * self.r_pt / pt_per_mm, 1) if pt_per_mm else None


def find_rings(page, page_no: int = 1) -> list[Ring]:
    """Closed rings of short outline strokes that sit on one radius.

    The CAD exports a circle as a run of straight strokes, each its own path,
    so a hole is found by joining strokes end to end and keeping the loops
    that close and are round.
    """
    segs = []
    for d in page.get_drawings():
        if (d.get("width") or 0) < OUTLINE_MIN_WIDTH:
            continue
        for it in d["items"]:
            if it[0] == "l":
                a, b = it[1], it[2]
                if 0.05 < math.hypot(b.x - a.x, b.y - a.y) < 40.0:
                    segs.append(((a.x, a.y), (b.x, b.y)))

    def key(p):
        return (round(p[0] * 10), round(p[1] * 10))

    adj: dict[tuple, list[int]] = {}
    for i, (a, b) in enumerate(segs):
        adj.setdefault(key(a), []).append(i)
        adj.setdefault(key(b), []).append(i)

    seen: set[int] = set()
    rings: list[Ring] = []
    for start in range(len(segs)):
        if start in seen:
            continue
        # Flood the component of strokes joined end to end.
        comp, stack = [], [start]
        seen.add(start)
        while stack:
            i = stack.pop()
            comp.append(i)
            for p in segs[i]:
                for j in adj[key(p)]:
                    if j not in seen:
                        seen.add(j)
                        stack.append(j)
        if len(comp) < RING_MIN_SEGMENTS or len(comp) > 200:
            continue
        nodes = {key(p) for i in comp for p in segs[i]}
        if any(len(adj[n]) != 2 for n in nodes) or len(nodes) != len(comp):
            continue                       # not a single closed loop
        pts = [segs[i][0] for i in comp]
        cx = sum(p[0] for p in pts) / len(pts)
        cy = sum(p[1] for p in pts) / len(pts)
        radii = [math.hypot(p[0] - cx, p[1] - cy) for p in pts]
        r = sum(radii) / len(radii)
        if r <= 0.3 or (max(radii) - min(radii)) / r > ROUND_TOL:
            continue
        rings.append(Ring(cx, cy, r, len(comp), page_no))
    return rings


# --------------------------------------------------------------------------
# Assembly
# --------------------------------------------------------------------------

def _profile(st: Stated, cat, ev):
    from .fabrication_schema import ProfileDef

    if st.kind in ("PLATE", "FOLDED_PLATE", "FLAT", "SQUARE_BAR"):
        return ProfileDef(
            designation=f"PLT{st.thickness_mm:g}*{st.width_mm:g}",
            raw_text=ev.raw_value, family="PLT",
            ifc_profile_class="IfcArbitraryClosedProfileDef", dstv_code="B",
            resolved=st.kind != "FOLDED_PLATE",
            thickness_mm=st.thickness_mm, width_mm=st.width_mm,
            block_reason=("FOLDED_PLATE_DEVELOPMENT_UNRESOLVED"
                          if st.kind == "FOLDED_PLATE" else None),
            evidence=ev)
    if st.kind == "SECTION" and st.designation:
        return cat.resolve_profile(st.designation, ev)
    return ProfileDef(designation=ev.raw_value or "?", raw_text=ev.raw_value,
                      resolved=False, block_reason="PROFILE_NOT_IN_CATALOGUE",
                      evidence=ev)


def _mass(st: Stated, prof) -> float | None:
    if st.kind in ("PLATE", "FOLDED_PLATE", "FLAT", "SQUARE_BAR"):
        if st.length_mm and st.width_mm and st.thickness_mm:
            return st.length_mm * st.width_mm * st.thickness_mm * STEEL_KG_PER_MM3
        return None
    if prof is not None and prof.mass_per_m and st.length_mm:
        return prof.mass_per_m * st.length_mm / 1000.0
    return None


def build(pdf: str | Path):
    """(FabricationProject, report) for one weldment sheet."""
    import pymupdf

    from .fabrication_schema import (Assembly, Contour, DrawingSheet, FabricationProject,
                                     MaterialDef, Part, Provenance, ReleaseState,
                                     SourceEvidence, Weld)
    from .nc_release import grade_project
    from .profile_normalise import Catalogues

    pdf = Path(pdf)
    data = pdf.read_bytes()
    doc = pymupdf.open(pdf)
    list_page = next((i for i, p in enumerate(doc) if _header(_words(p))), None)
    if list_page is None:
        raise ValueError("no weldment parts list on this sheet")
    page = doc[list_page]
    title = read_title_block(page)

    def tv(label):
        return (title.get(label) or {}).get("value")

    number = tv("Material") or pdf.stem
    report: dict = {"reader": "mech_sheet", "title_block": {k: v["value"] for k, v in title.items()},
                    "parts_list_page": list_page + 1}

    cat = Catalogues()
    rows = read_parts_list(page)
    parts: list = []
    hardware: list[dict] = []
    for row in rows:
        st = describe(row.description)
        if st.kind == "HARDWARE":
            # Counted for the order, but not a fabricated part: no solid, no
            # NC, no steel weight.
            hardware.append({"item": row.item, "qty": row.qty,
                             "material_no": row.material_no,
                             "description": row.description})
            continue
        ev = SourceEvidence(page=list_page + 1, extraction_method="SCHEDULE_TABLE",
                            raw_value=row.description, ink=row.ink, note=st.note)
        prof = _profile(st, cat, ev)
        grade, gnote = _grade(row.raw_material)
        mass = _mass(st, prof)
        is_plate = st.kind in ("PLATE", "FOLDED_PLATE", "FLAT", "SQUARE_BAR")
        part = Part(
            part_mark=row.material_no or f"{number}-{row.item}",
            assembly_mark=number, mark_kind="PART",
            part_type="PLATE" if is_plate else ("SECONDARY_MEMBER" if st.kind == "SECTION" else "UNKNOWN"),
            ifc_class="IfcPlate" if is_plate else "IfcMember",
            profile=prof,
            material=MaterialDef(grade=grade or "", raw_text=row.raw_material,
                                 resolved=bool(grade),
                                 evidence=SourceEvidence(page=list_page + 1,
                                                         extraction_method="SCHEDULE_TABLE",
                                                         raw_value=row.raw_material,
                                                         note=gnote)),
            quantity_per_assembly=row.qty,
            manufacturing_length_mm=st.length_mm,
            width_mm=st.width_mm, thickness_mm=st.thickness_mm,
            mass_kg_computed=round(mass, 3) if mass is not None else None,
            evidence=ev)
        part.instance_placements = [(0.0, 0.0, 0.0)] * row.qty
        if is_plate and st.length_mm and st.width_mm:
            # The blank the list states, so the plate can be drawn and its
            # steel counted. Its real outline - bevels, copes, holes - is on
            # its own drawing; NC stays blocked on exactly that below.
            L, W = st.length_mm, st.width_mm
            part.features.contours.append(Contour(
                contour_id=f"{part.part_mark}-BLANK",
                points=[(0.0, 0.0), (L, 0.0), (L, W), (0.0, W), (0.0, 0.0)],
                is_outer=True, closed=True, simple=True, area_mm2=L * W,
                status="STATED_BLANK_NOT_FINISHED_OUTLINE",
                evidence=SourceEvidence(page=list_page + 1,
                                        extraction_method="SCHEDULE_TABLE",
                                        raw_value=row.description, ink=row.ink,
                                        note="rectangle of the stated size; the "
                                             "finished outline is on drawing "
                                             f"{row.material_no or '?'}")))
        part.validation_messages.append(
            f"PARTS_LIST_ROW: item {row.item}, {row.qty} off, {row.description!r}"
            + (f", version {row.version}" if row.version else ""))
        if st.note:
            part.validation_messages.append(st.note)
        # The part's outline and holes are on its own drawing. Without that
        # drawing an NC program would be a blank of the stated size, which a
        # machine would cut without complaint.
        part.nc_block_reasons.append(
            f"PART_DETAILED_ON_OWN_DRAWING:{row.material_no or '?'}")
        if st.kind == "UNKNOWN":
            part.nc_block_reasons.append("PART_DESCRIPTION_UNREAD")
        parts.append(part)

    # The member the rest are fitted to: the heaviest rolled section, if any.
    sections = [p for p in parts if p.part_type == "SECONDARY_MEMBER"]
    if sections:
        main = max(sections, key=lambda p: (p.mass_kg_computed or 0) * (p.quantity_per_assembly or 1))
        main.part_type = "MAIN_MEMBER"

    _lay_out(parts, number)

    # Weight: the title block's, which is the CAD's own from real outlines,
    # against the sum of the stated sizes.
    stated_w = tv("Weight")
    m = re.match(rf"^({_NUM})\s*kg", stated_w or "")
    title_kg = _f(m.group(1)) if m else None
    computed = sum((p.mass_kg_computed or 0) * (p.quantity_per_assembly or 1) for p in parts)
    unknown_mass = [p.part_mark for p in parts if p.mass_kg_computed is None]
    weight = {"title_kg": title_kg, "computed_kg": round(computed, 2),
              "parts_without_mass": unknown_mass}
    if title_kg:
        weight["difference_pct"] = round(100 * (computed - title_kg) / title_kg, 1)
        weight["agrees"] = (not unknown_mass
                            and abs(computed - title_kg) <= WEIGHT_AGREE * title_kg)

    # Welds, every page.
    welds: list = []
    callouts: list[WeldCallout] = []
    for i, pg in enumerate(doc):
        callouts.extend(read_welds(pg, i + 1))
    for k, c in enumerate(callouts, 1):
        reasons = []
        if c.length_mm is None:
            # No size on an ISO 2553 symbol means the whole joint, whose
            # length is in the parts' geometry and not printed anywhere.
            reasons.append("WELD_FULL_JOINT_LENGTH_NOT_PRINTED"
                           + (f" ({c.note})" if c.note else ""))
        welds.append(Weld(
            weld_id=f"{number}-W{k:02d}", weld_type="FILLET", throat_a_mm=c.throat_mm,
            leg_z_mm=round(c.throat_mm * math.sqrt(2), 2),
            length_mm=c.length_mm,
            count=(c.count or 1) * c.places if c.length_mm is not None else c.places,
            intermittent=bool(re.search(r"\d\s*[x×]", c.raw)) or c.pitch_mm is not None,
            pitch_mm=c.pitch_mm, standard="ISO 2553", source="DRAWING_SYMBOL",
            validation_status=ReleaseState.REVIEW_REQUIRED,
            block_reason="; ".join(reasons) or None,
            evidence=SourceEvidence(page=c.page, extraction_method="NATIVE_TEXT",
                                    raw_value=c.raw, ink=c.ink, note=c.note)))

    # Hole rings, every page, at the scale that page is shown to be drawn at.
    holes = []
    scales = {}
    for i, pg in enumerate(doc):
        printed = printed_scale(read_title_block(pg)) or printed_scale(title)
        scale, how = settle_scale(printed, measured_scale(pg))
        scales[i + 1] = how
        if how.get("contradicted"):
            asm_note = (f"PRINTED_SCALE_CONTRADICTED: page {i + 1} prints "
                        f"{how['printed']} but {how['agreeing']} dimensions measure "
                        f"{how['measured']}")
            report.setdefault("scale_warnings", []).append(asm_note)
        for r in find_rings(pg, i + 1):
            holes.append({"page": r.page, "centre_pt": (round(r.cx, 1), round(r.cy, 1)),
                          "diameter_mm": r.diameter_mm(scale),
                          "scale": how.get("used"),
                          "strokes": r.segments})

    asm = Assembly(assembly_mark=number, quantity=1, parts=parts, welds=welds,
                   total_mass_kg=title_kg, total_mass_kg_computed=round(computed, 2))
    asm.validation_messages.extend(report.get("scale_warnings", []))
    if title_kg and weight.get("agrees") is False:
        asm.validation_messages.append(
            f"WEIGHT_DISAGREES: title block {title_kg:g} kg, stated sizes give "
            f"{computed:.1f} kg ({weight['difference_pct']:+.1f} %)"
            + (f"; no mass for {', '.join(unknown_mass)}" if unknown_mass else ""))
    for h in hardware:
        asm.validation_messages.append(
            f"BOUGHT_IN: item {h['item']}, {h['qty']} off {h['description']!r}"
            + (f" ({h['material_no']})" if h["material_no"] else ""))
    if holes:
        asm.validation_messages.append(
            f"HOLE_RINGS_NOT_ASSIGNED: {len(holes)} round holes drawn on the sheet; "
            "each belongs to the part drawing that details it and none is cut here")

    prov = Provenance(
        source_file=pdf.name, source_path=str(pdf),
        sha256=hashlib.sha256(data).hexdigest(), file_size=len(data),
        page_count=len(doc), page=list_page + 1, source_system="Voortman weldment (CIDEON)",
        producer=doc.metadata.get("producer"),
        drawing_title=tv("Description"), drawing_number=number,
        drawing_revision=tv("Version"), drawing_date=tv("Date"),
        drawn_by=tv("Drawn by"), sheet_format=tv("Papersize"),
        drawing_scale=tv("Scale"), language="en")
    sheet = DrawingSheet(sheet_id=tv("Document Id") or f"{number} sheet", provenance=prov, assemblies=[asm],
                         general_notes=[n for n in _notes(page)])
    project = FabricationProject(sheets=[sheet])
    own = {id(p): list(p.nc_block_reasons) for p in parts}
    grade_project(project)
    # Grading rebuilds each part's reasons from what it can prove; the
    # reader's own - the part is detailed elsewhere, its text was unread -
    # still stand, so they go back on.
    for p in parts:
        p.nc_block_reasons = sorted(set(p.nc_block_reasons) | set(own[id(p)]))

    report.update({
        "parts": len(parts),
        "bought_in": hardware,
        "parts_unread": [p.part_mark for p in parts if "PART_DESCRIPTION_UNREAD" in p.nc_block_reasons],
        "weight": weight,
        "welds": len(welds),
        "weld_length_mm": round(sum(c.total_mm or 0 for c in callouts), 1),
        "welds_without_length": sum(1 for c in callouts if c.length_mm is None),
        "full_joint_welds_by_throat": _full_joint(callouts),
        "hole_rings": holes,
        "printed_scale_by_page": scales,
    })
    return project, report


def _full_joint(callouts) -> dict[str, int]:
    """Joints welded full length, by throat: {"a6": 14}. Their metal length
    comes from the joint, so a price needs them counted even unmeasured."""
    out: dict[str, int] = {}
    for c in callouts:
        if c.length_mm is None:
            k = f"a{c.throat_mm:g}"
            out[k] = out.get(k, 0) + c.places
    return out


def _notes(page) -> list[str]:
    """The tolerance notes printed beside the title block."""
    text = page.get_text()
    return [ln.strip() for ln in text.splitlines()
            if re.search(r"tolerances according|Surface Roughness", ln, re.I)]


#: Gap between pieces on the viewing rack, mm.
RACK_GAP_MM = 100.0


def _lay_out(parts, number: str) -> None:
    """Each piece on a nominal rack so the parts list can be seen in 3D.

    The weldment's own views carry no chains to place a part with, so there is
    no erection position to write. Every instance is laid along X and stacked
    across Y, and says so - it is presentation, never a position.
    """
    y = 0.0
    for part in sorted(parts, key=lambda p: -(p.manufacturing_length_mm or 0)):
        step = (part.width_mm or (part.profile.depth_mm if part.profile else None) or 100.0)
        placements, notes = [], []
        for _n in range(part.quantity_per_assembly or 1):
            y += step + RACK_GAP_MM
            placements.append((0.0, y, 0.0))
            notes.append(f"nominal rack position for viewing - how {part.part_mark} "
                         f"fits is shown on weldment drawing {number}")
        part.instance_placements = placements
        part.instance_notes = notes
        part.placement_xyz = placements[0]
        part.placement_status = "LAID_OUT_FOR_VIEWING_NOT_ERECTION"
