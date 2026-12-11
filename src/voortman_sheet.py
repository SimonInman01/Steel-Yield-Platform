"""Read Voortman weldment drawings (Inventor style, metric).

A Voortman sheet carries a bill of material that reads upward from its
header row (No / Qty / Material / [Version] / Material description / Raw
material), a title block (Description, Material = drawing number, Document
Id, Version, Papersize, Sheet, Weight, Scale, Drawn by, Date) and a set of
views: plan, side, sections, often an isometric and, for big weldments,
several "Step" sheets.

The bill is read first with grid lines (the pdfplumber line strategy), and
where the drawing frame's own grid swallows the table into one cell - as it
does on every sheet seen so far - from the words under the header row.

Geometry: a weldment of rolled sections and plates laid out square to the
plan view (rails, cross members, end plates) is placed from the plan: every
drawn outline is matched to a bill part by its drawn size at the sheet's
scale, a member whose ends run in under another part is allowed its hidden
length, and positions are proved by the printed dimensions. Heights come
from a section, as drawn. A weldment the plan view does not account for is
read as a parts list and said to be so - its parts are not placed.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from .fabrication_schema import (
    Assembly, Conflict, Contour, DrawingSheet, FabricationProject, MaterialDef, Part,
    ProfileDef, Provenance, ReleaseState, SourceEvidence,
)

PT_PER_MM = 72 / 25.4

#: Wide-flange sections not in the EN catalogue file. HEM 160 is confirmed by
#: 012-6345 itself, which prints its section 180 x 166.
EXTRA_I = {
    "HEM160": {"d": 180, "bf": 166, "tw": 14, "tf": 23, "r": 15, "mass_per_m": 76.2},
}


# --------------------------------------------------------------------------
# Bill of material
# --------------------------------------------------------------------------

def _clean(c) -> str:
    return re.sub(r"\s+", " ", c or "").strip()


def bom_by_grid(pdf_path: str | Path, page_no: int = 0) -> list[dict]:
    """The bill from the table's own grid lines (pdfplumber). Voortman puts
    the header at the bottom and stacks the rows upward. Returns [] where
    the grid does not separate the cells."""
    try:
        import pdfplumber
    except ImportError:
        return []
    with pdfplumber.open(str(pdf_path)) as pdf:
        if page_no >= len(pdf.pages):
            return []
        page = pdf.pages[page_no]
        for table in page.extract_tables({"vertical_strategy": "lines", "horizontal_strategy": "lines",
                                          "snap_tolerance": 3, "join_tolerance": 3}):
            rows = [[_clean(c) for c in row] for row in table if row]
            hi = next((i for i, r in enumerate(rows)
                       if any(c.lower() == "material description" for c in r)), None)
            if hi is None:
                continue
            headers = [h or f"col{j}" for j, h in enumerate(rows[hi])]
            out = [dict(zip(headers, r)) for r in reversed(rows[:hi]) if any(r)]
            # a real row has a number and a quantity
            if out and all(re.fullmatch(r"\d+", r.get("No", "")) and re.fullmatch(r"\d+\*?", r.get("Qty", ""))
                           for r in out):
                return out
    return []


def bom_by_words(page) -> list[dict]:
    """The bill from the words under its header row, columns by x."""
    W = page.get_text("words")
    hdr = None
    for w in W:
        if w[4] == "description":
            row = sorted((v for v in W if abs(v[1] - w[1]) < 2), key=lambda v: v[0])
            names = [v[4] for v in row]
            if "No" in names and "Qty" in names:
                hdr = row
                break
    if not hdr:
        return []
    y = hdr[0][1]
    # column starts: No, Qty, Material, [Version], Material description, [Raw material]
    cols = []
    i = 0
    while i < len(hdr):
        t = hdr[i][4]
        if t == "Material" and i + 1 < len(hdr) and hdr[i + 1][4] == "description":
            cols.append(("Material description", hdr[i][0]))
            i += 2
            continue
        if t == "Raw" and i + 1 < len(hdr) and hdr[i + 1][4] == "material":
            cols.append(("Raw material", hdr[i][0]))
            i += 2
            continue
        cols.append((t, hdr[i][0]))
        i += 1
    x_lo, x_hi = hdr[0][0] - 8, hdr[-1][2] + 260
    lines = defaultdict(list)
    for w in W:
        if y - 1200 < w[1] < y - 1 and x_lo <= w[0] <= x_hi:
            lines[round(w[1])].append(w)
    out = []
    last_y = y
    for yy in sorted(lines, reverse=True):          # upward from the header
        ws = sorted(lines[yy], key=lambda v: v[0])
        # a row starts with its number (a starred one too) under "No"
        first = [v for v in ws if abs(v[0] - cols[0][1]) < 12]
        if not first or not re.fullmatch(r"\d+\*?", first[0][4]):
            if last_y - yy > 30:
                break                               # past the top of the bill
            continue
        ws = [v for v in ws if v[0] >= first[0][0] - 1]
        last_y = yy
        rec = {c: "" for c, _ in cols}
        for v in ws:
            name = max((c for c in cols if c[1] - 3 <= v[0]), key=lambda c: c[1], default=cols[0])[0]
            rec[name] = (rec[name] + " " + v[4]).strip()
        out.append(rec)
    return out


def extract_bom(pdf_path: str | Path, page) -> tuple[list[dict], str]:
    rows = bom_by_grid(pdf_path)
    if rows:
        return rows, "table grid"
    return bom_by_words(page), "words under the header row (the frame's grid swallows the table)"


# --------------------------------------------------------------------------
# Title block
# --------------------------------------------------------------------------

def title_block(page) -> dict:
    W = page.get_text("words")
    H = page.rect.height

    def below(label: str) -> str | None:
        hits = [w for w in W if w[4] == label and w[1] > H * 0.75]
        for h in hits:
            row = sorted((w for w in W if 3 < w[1] - h[1] < 20 and abs(w[0] - h[0]) < 40), key=lambda w: (w[1], w[0]))
            if row:
                yy = row[0][1]
                line = sorted((w for w in W if abs(w[1] - yy) < 2 and h[0] - 5 <= w[0] < h[0] + 320),
                              key=lambda w: w[0])
                cell = [line[0]]
                for w in line[1:]:
                    if w[0] - cell[-1][2] > 25:
                        break
                    cell.append(w)
                return " ".join(w[4] for w in cell)
        return None

    def right(label: str) -> str | None:
        hits = [w for w in W if w[4] == label and w[1] > H * 0.75]
        for h in hits:
            row = sorted((w for w in W if abs(w[1] - h[1]) < 2 and h[2] < w[0] < h[2] + 120), key=lambda w: w[0])
            if row:
                return " ".join(w[4] for w in row)
        return None

    f = {
        "description": below("Description:"),
        "drawing_number": below("Material:"),
        "document_id": below("Id:"),
        "version": below("Version:"),
        "paper": below("Papersize:"),
        "sheet": below("Sheet:"),
        "weight": right("Weight:"),
        "scale": right("Scale:"),
        "drawn_by": right("by:"),
        "date": right("Date:"),
        "colour": right("Colour:"),
        "treatment": right("Treatment:"),
    }
    # revision table rows: Number / Change nr. / Description / Drawn by + date
    t = page.get_text()
    f["tolerances"] = [ln.strip() for ln in t.splitlines()
                       if re.search(r"tolerances according|Roughness", ln)]
    return f


def scale_of(text: str | None) -> float | None:
    m = re.match(r"(\d+(?:[.,]\d+)?)\s*:\s*(\d+(?:[.,]\d+)?)", text or "")
    if not m:
        return None
    a, b = (float(x.replace(",", ".")) for x in m.groups())
    return PT_PER_MM * a / b


# --------------------------------------------------------------------------
# Parts from the bill
# --------------------------------------------------------------------------

def _num(s: str) -> float:
    return float(s.replace(",", "."))


def parse_part(desc: str) -> dict:
    d = desc.strip()
    m = re.match(r"(HEA|HEB|HEM|IPE)[- ]?profile\s+(\d+)\s+L=([\d.,]+)", d, re.I)
    if m:
        return {"kind": "I", "name": f"{m.group(1).upper()}{m.group(2)}", "L": _num(m.group(3))}
    m = re.match(r"Square tube\s+([\d.,]+)x([\d.,]+)x([\d.,]+)\s+L=([\d.,]+)", d, re.I)
    if m:
        a, b, t, L = (_num(x) for x in m.groups())
        return {"kind": "SHS", "h": a, "b": b, "t": t, "L": L}
    m = re.match(r"Rectangular tube\s+([\d.,]+)x([\d.,]+)x([\d.,]+)\s+L=([\d.,]+)", d, re.I)
    if m:
        a, b, t, L = (_num(x) for x in m.groups())
        return {"kind": "RHS", "h": a, "b": b, "t": t, "L": L}
    m = re.match(r"(?:Angle profile|Profile L)\s+([\d.,]+)\s*x\s*([\d.,]+)\s*x\s*([\d.,]+)\s+L=([\d.,]+)", d, re.I)
    if m:
        a, b, t, L = (_num(x) for x in m.groups())
        return {"kind": "L", "h": a, "b": b, "t": t, "L": L}
    m = re.match(r"Flat bar\s+([\d.,]+)x([\d.,]+)\s+L=([\d.,]+)", d, re.I)
    if m:
        w, t, L = (_num(x) for x in m.groups())
        return {"kind": "PLATE", "dims": sorted([t, w, L]), "flat_bar": True}
    m = re.match(r"Square bar\s+([\d.,]+)x([\d.,]+)\s+L=([\d.,]+)", d, re.I)
    if m:
        a, b, L = (_num(x) for x in m.groups())
        return {"kind": "PLATE", "dims": sorted([a, b, L]), "bar": True}
    m = re.match(r"Cutting plate\s+([\d.,]+)x([\d.,]+)x([\d.,]+)$", d, re.I)
    if m:
        return {"kind": "PLATE", "dims": sorted(_num(x) for x in m.groups())}
    m = re.match(r"Folded plate\s+([\dx.,]+)$", d, re.I)
    if m:
        return {"kind": "FOLDED", "dims": [_num(x) for x in m.group(1).split("x")]}
    m = re.match(r"Connection nut\s+(M\d+)x([\d.,]+)", d, re.I)
    if m:
        return {"kind": "NUT", "thread": m.group(1), "L": _num(m.group(2))}
    return {"kind": "UNKNOWN"}


def en_catalogue_text() -> str:
    return (Path(__file__).resolve().parent.parent / "catalogues" / "profiles" / "en_profiles.json").read_text()


def section_of(p: dict) -> dict | None:
    """(h, b, tw, tf) in mm, in the member's own frame: h up, b across."""
    if p["kind"] == "I":
        cat = EXTRA_I.get(p["name"])
        if cat is None:
            try:
                en = json.loads(en_catalogue_text())
                fam = re.match(r"[A-Z]+", p["name"]).group(0)
                size = p["name"][len(fam):]
                row = (en.get(fam) or {}).get(size) or (en.get(fam) or {}).get(p["name"])
                if row:
                    cat = {"d": row.get("h"), "bf": row.get("b"), "tw": row.get("tw"), "tf": row.get("tf"),
                           "r": row.get("r"), "mass_per_m": row.get("mass_per_m") or row.get("G")}
            except Exception:                              # noqa: BLE001
                cat = None
        return cat
    if p["kind"] in ("SHS", "RHS"):
        return {"d": p["h"], "bf": p["b"], "t": p["t"]}
    return None


# --------------------------------------------------------------------------
# Ink: outlines and dimensions
# --------------------------------------------------------------------------

@dataclass
class Rect:
    x0: float
    y0: float
    x1: float
    y1: float
    open_ends: set = field(default_factory=set)     # sides that run in under other steel

    @property
    def w(self):
        return self.x1 - self.x0

    @property
    def h(self):
        return self.y1 - self.y0


def outline_segments(page, box):
    """Visible steel: the heaviest solid pen on the sheet, outside the bill
    and title block (``box``: their top-left corner)."""
    pens = Counter()
    segs = []
    for d in page.get_drawings():
        if d["rect"].x0 > box[0] and d["rect"].y0 > box[1]:
            continue
        w = round(d.get("width") or 0, 2)
        dashed = bool((d.get("dashes") or "").strip("[] 0").strip())
        for it in d["items"]:
            if it[0] == "l":
                a, b = it[1], it[2]
                segs.append((w, dashed, a.x, a.y, b.x, b.y))
                pens[w] += 1
    heavy = max((w for w, n in pens.items() if n > 20), default=None)
    return [s for s in segs if s[0] == heavy and not s[1]], segs


def rectangles(segs, tol: float = 0.4) -> list[Rect]:
    """Axis-aligned rectangles whose two long sides are drawn, closed by drawn
    or shared edges. Short sides may be another part's edge (a member running
    in under a rail shows only between the rail's edges)."""
    H = defaultdict(list)
    V = defaultdict(list)
    for _, _, x0, y0, x1, y1 in segs:
        if abs(y0 - y1) < 0.1 and abs(x0 - x1) > 1:
            H[round(y0, 1)].append((min(x0, x1), max(x0, x1)))
        elif abs(x0 - x1) < 0.1 and abs(y0 - y1) > 1:
            V[round(x0, 1)].append((min(y0, y1), max(y0, y1)))

    def covered(spans, a, b):
        tot = 0.0
        for s, e in spans:
            lo, hi = max(s, a), min(e, b)
            if hi > lo:
                tot += hi - lo
        return tot >= 0.9 * (b - a)

    def line_at(table, pos, a, b):
        return [k for k in table if abs(k - pos) <= tol and covered(table[k], a, b)]

    out = []
    xs = sorted(V)
    for i, xa in enumerate(xs):
        for xb in xs[i + 1:]:
            if xb - xa < 2:
                continue
            for ya, yb in [(a, b) for (a, b) in V[xa]]:
                if not any(abs(s - ya) < tol and abs(e - yb) < tol for s, e in V[xb]) and not covered(V[xb], ya, yb):
                    continue
                top = line_at(H, ya, xa, xb)
                bot = line_at(H, yb, xa, xb)
                if top and bot:
                    out.append(Rect(xa, ya, xb, yb))
    # horizontal-long rectangles from horizontal sides with vertical ends
    ys = sorted(H)
    for i, ya in enumerate(ys):
        for yb in ys[i + 1:]:
            if yb - ya < 2 or yb - ya > 400:
                continue
            for xa, xb in H[ya]:
                if not covered(H[yb], xa, xb):
                    continue
                l = line_at(V, xa, ya, yb)
                r = line_at(V, xb, ya, yb)
                if l and r:
                    out.append(Rect(xa, ya, xb, yb))
    uniq = []
    for r in out:
        if not any(abs(r.x0 - u.x0) < 0.5 and abs(r.x1 - u.x1) < 0.5 and abs(r.y0 - u.y0) < 0.5
                   and abs(r.y1 - u.y1) < 0.5 for u in uniq):
            uniq.append(r)
    return uniq


def find_breaks(segs) -> list[float]:
    """A break: a gap at the same page x in three or more outline lines."""
    rows = defaultdict(list)
    for _, _, x0, y0, x1, y1 in segs:
        if abs(y0 - y1) < 0.1 and abs(x1 - x0) > 20:
            rows[round(y0, 1)].append((min(x0, x1), max(x0, x1)))
    gaps = []
    for y, spans in rows.items():
        spans.sort()
        for (a0, a1), (b0, b1) in zip(spans, spans[1:]):
            if 1.0 < b0 - a1 < 15:
                gaps.append((a1 + b0) / 2)
    out = []
    for g in sorted(gaps):
        if sum(1 for h in gaps if abs(h - g) < 3) >= 3 and not any(abs(g - o) < 3 for o in out):
            out.append(g)
    return out


def join_across(segs, breaks):
    """Outline lines joined across the breaks, so a broken member is one
    rectangle."""
    if not breaks:
        return segs
    rows = defaultdict(list)
    rest = []
    for g in segs:
        w, d, x0, y0, x1, y1 = g
        if abs(y0 - y1) < 0.1 and abs(x1 - x0) > 1:
            rows[round(y0, 1)].append((min(x0, x1), max(x0, x1), w, d))
        else:
            rest.append(g)
    out = list(rest)
    for y, spans in rows.items():
        spans.sort()
        cur = list(spans[0])
        for a0, a1, w, d in spans[1:]:
            gap = a0 - cur[1]
            if 0 < gap < 15 and any(cur[1] - 1 <= b <= a0 + 1 for b in breaks):
                cur[1] = max(cur[1], a1)
            else:
                out.append((cur[2], cur[3], cur[0], y, cur[1], y))
                cur = [a0, a1, w, d]
        out.append((cur[2], cur[3], cur[0], y, cur[1], y))
    return out


@dataclass
class Figure:
    text: str
    value: float
    tol: str | None
    bbox: tuple
    vertical: bool
    reference: bool          # (in brackets): for information, not a fabrication figure
    count: int | None        # "(2x)"


def figures(page, box) -> list[Figure]:
    """Numbers on the drawing. A bracketed (reference) figure has its
    brackets drawn as two small arcs, not set as text."""
    # the brackets: chains of tiny strokes (or curves) just beyond each end
    bits = []
    for d in page.get_drawings():
        r = d["rect"]
        if (r.x0 > box[0] and r.y0 > box[1]) or max(r.width, r.height) > 4:
            continue
        bits.append(((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2))

    def bracketed(bb, vertical):
        x0, y0, x1, y1 = bb
        if vertical:       # reads upward: one bracket above, one below
            lo = [b for b in bits if x0 - 1 <= b[0] <= x1 + 1 and y0 - 5 <= b[1] < y0 + 0.5]
            hi = [b for b in bits if x0 - 1 <= b[0] <= x1 + 1 and y1 - 0.5 < b[1] <= y1 + 5]
        else:
            lo = [b for b in bits if y0 - 1 <= b[1] <= y1 + 1 and x0 - 5 <= b[0] < x0 + 0.5]
            hi = [b for b in bits if y0 - 1 <= b[1] <= y1 + 1 and x1 - 0.5 < b[0] <= x1 + 5]
        return len(lo) >= 3 and len(hi) >= 3
    out = []
    for b in page.get_text("rawdict")["blocks"]:
        for ln in b.get("lines", []):
            t = "".join(c["c"] for s in ln["spans"] for c in s["chars"]).strip()
            if not t or (ln["bbox"][0] > box[0] and ln["bbox"][1] > box[1]):
                continue
            m = re.fullmatch(r"(\()?(\d+(?:[.,]\d+)?)(\))?\s*(±\s*\d+(?:[.,]\d+)?)?\s*(?:\((\d+)x\))?", t)
            if not m:
                continue
            dx, dy = ln["dir"]
            vert = abs(dx) < 0.1
            out.append(Figure(t, _num(m.group(2)), m.group(4), tuple(ln["bbox"]),
                              vertical=vert, reference=bool(m.group(1)) or bracketed(ln["bbox"], vert),
                              count=int(m.group(5)) if m.group(5) else None))
    return out


# --------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------

def read(pdf: str | Path, page_no: int = 0) -> dict:
    pdf = Path(pdf)
    doc = pymupdf.open(pdf)
    page = doc[page_no]
    rows, how = extract_bom(pdf, page)
    if not rows:
        raise ValueError("no bill of material (No / Qty / Material description) on this sheet")
    tb = title_block(page)
    parts = []
    for r in rows:
        desc = r.get("Material description", "")
        p = parse_part(desc)
        qty = re.match(r"\d+", r.get("Qty", "") or "1")
        parts.append({"no": int(re.match(r"\d+", r["No"]).group(0)), "no_note": "*" if "*" in r["No"] else "", "qty": int(qty.group(0)) if qty else 1,
                      "qty_note": "*" if "*" in (r.get("Qty") or "") else "",
                      "material": r.get("Material"), "version": r.get("Version"),
                      "description": desc, "raw": r.get("Raw material") or "", **p})
    words = page.get_text("words")
    head = [w for w in words if w[4] == "description"]
    bom_top = min((w[1] for w in head), default=page.rect.height) - 16 * (len(rows) + 1)
    no = [w for w in words if w[4] == "No" and head and abs(w[1] - head[0][1]) < 2]
    bom_x = (no[0][0] - 12) if no else page.rect.width * 0.6
    return {"pdf": pdf, "page": page, "title": {"fields": tb, "revisions": [], "shop_notes": []},
            "bom": {"rows": rows, "read_by": how}, "parts": parts, "bom_top": bom_top,
            "box": (bom_x, bom_top),
            "scale": scale_of(tb.get("scale")), "pages": doc.page_count}


def solve(sheet: dict) -> dict:
    """Place what the plan view accounts for."""
    page = sheet["page"]
    s = sheet["scale"]
    parts = sheet["parts"]
    report = {"notes": [f"bill read from {sheet['bom']['read_by']}"], "refused": [], "placed": [],
              "unplaced": [], "checks": [], "scale": None}
    if not s:
        report["refused"].append("SCALE: the title block gives no scale")
        report["unplaced"] = [p["no"] for p in parts]
        return report
    report["scale"] = {"pt_per_mm": s, "ratio": sheet["title"]["fields"].get("scale")}
    heavy, allsegs = outline_segments(page, sheet["box"])
    breaks = find_breaks(heavy)
    if breaks:
        report["notes"].append(f"{len(breaks)} view break(s) at page x " + ", ".join(f"{b:.1f}" for b in breaks))
    rects = rectangles(join_across(heavy, breaks))
    figs = figures(page, sheet["box"])

    # What each part looks like from above, lying as a weldment of this kind
    # lies: members along their length, plates on edge.
    want = []
    for p in parts:
        if p["kind"] in ("I", "SHS", "RHS"):
            sec = section_of(p)
            if not sec:
                continue
            want.append((p, (p["L"], sec["bf"]), "member"))
        elif p["kind"] == "PLATE" and not p.get("bar") and not p.get("flat_bar"):
            t, w, L = p["dims"]
            want.append((p, (t, w), "plate"))

    def length_x(r: Rect) -> float:
        """A rectangle's length along the page's x, with any break inside it
        restored from the printed stations."""
        inside = [b for b in breaks if r.x0 < b < r.x1]
        if not inside or not stations:
            return r.w / s
        a, b = station_at(r.x0), station_at(r.x1)
        return (b - a) if (a is not None and b is not None) else r.w / s

    def match(r: Rect, size, open_ok: bool):
        a, b = sorted((length_x(r), r.h / s))
        lo, hi = sorted(size)
        if abs(a - lo) < 1.0 and abs(b - hi) < 1.0:
            return "exact"
        if open_ok and abs(a - lo) < 1.0 and b < hi:
            return "hidden"
        return None

    # Printed stations: upright figures standing on vertical extension lines
    # below or above the views; "0" is the datum.
    thin_v = [g for g in allsegs if abs(g[2] - g[4]) < 0.1 and abs(g[3] - g[5]) > 8 and g[0] < max(g2[0] for g2 in heavy)]
    stations = []
    for f in figs:
        if not f.vertical or f.reference:
            continue
        # the figure stands centred under (or over) the end of its extension line
        cx = (f.bbox[0] + f.bbox[2]) / 2
        ext = [g[2] for g in thin_v if f.bbox[0] - 1 <= g[2] <= f.bbox[2] + 1
               and (0 <= f.bbox[1] - max(g[3], g[5]) < 8 or 0 <= min(g[3], g[5]) - f.bbox[3] < 8)]
        if ext:
            stations.append((min(ext, key=lambda x: abs(x - cx)), f.value, f.text))
    stations = sorted(set(stations))

    def piece(px):
        return sum(1 for b in breaks if px > b)

    def station_at(px):
        near = [st for st in stations if piece(st[0]) == piece(px)]
        if not near:
            return None
        sx, v, _ = min(near, key=lambda st: abs(st[0] - px))
        return v + (px - sx) / s

    used = []
    found = defaultdict(list)
    # exact first (the parts that frame the view), then members with hidden ends
    for mode in ("exact", "hidden"):
        for p, size, role in want:
            for r in rects:
                if any(r is u for u in used):
                    continue
                # one piece of steel is one rectangle: not one that overlaps a part already found
                if any(min(r.x1, u.x1) - max(r.x0, u.x0) > 1 and min(r.y1, u.y1) - max(r.y0, u.y0) > 1
                       for u in used):
                    continue
                m = match(r, size, mode == "hidden")
                if m != mode:
                    continue
                if mode == "hidden":
                    # its short drawn ends must lie on the edges of parts already placed
                    long_vertical = r.h > r.w
                    ends = [(r.y0, r.y1)] if long_vertical else [(r.x0, r.x1)]
                    edges = [(u.y0, u.y1) if long_vertical else (u.x0, u.x1) for u in used]
                    flat = [e for pair in edges for e in pair]
                    if not all(any(abs(e - f) < 0.5 for f in flat) for e in ends[0]):
                        continue
                found[p["no"]].append((r, m))
                used.append(r)

    # Keep the view with most of the bill in it: one cluster of rectangles.
    placed_rects = [r for v in found.values() for r, _ in v]
    if not placed_rects:
        report["unplaced"] = [p["no"] for p in parts]
        report["refused"].append("ASSEMBLY_GEOMETRY_NOT_READ: no view lays the parts out square "
                                 "to the page; parts are listed, not placed")
        return report

    def touching(a: Rect, b: Rect) -> bool:
        return not (a.x1 < b.x0 - 1 or b.x1 < a.x0 - 1 or a.y1 < b.y0 - 1 or b.y1 < a.y0 - 1)
    clusters = []
    for r in placed_rects:
        joined = [c for c in clusters if any(touching(r, q) for q in c)]
        new = [r] + [q for c in joined for q in c]
        clusters = [c for c in clusters if c not in joined] + [new]
    view = max(clusters, key=len)
    for no in list(found):
        found[no] = [(r, m) for r, m in found[no] if any(r is q for q in view)]

    # Datum and stations, read from printed figures in the view's x span.
    vx0 = min(r.x0 for r in view)
    vy0 = min(r.y0 for r in view)
    zero = [st for st in stations if st[1] == 0]
    datum_px = zero[0][0] if zero else vx0
    report["notes"].append(f"datum: the 0 at page x {datum_px:.1f}" if zero
                           else "datum: the view's left edge (no 0 printed)")
    if not zero:
        stations.append((datum_px, 0.0, "view edge"))

    def station(px):
        v = station_at(px)
        return v if v is not None else (px - datum_px) / s

    # Heights from a section: the tallest part sits on z=0; others as drawn
    # inside it, measured from its bottom.
    sec = section_heights(page, sheet, heavy, s, parts)
    report["section"] = sec

    for p, size, role in want:
        insts = found.get(p["no"], [])
        if len(insts) != p["qty"]:
            report["refused"].append(f"PLACEMENT: part {p['no']} ({p['description']}) is {p['qty']} off "
                                     f"in the bill and found {len(insts)} times in the plan view")
        for r, m in insts:
            x0, x1 = station(r.x0), station(r.x1)
            y0, y1 = (r.y0 - vy0) / s, (r.y1 - vy0) / s
            proofs = []
            for px in (r.x0, r.x1):
                hit = [st for st in stations if abs(st[0] - px) < 0.8 and st[2] != "view edge"]
                if hit:
                    proofs.append(f"{hit[0][2]} at x {station(px):.1f}")
            report["placed"].append({"no": p["no"], "role": role, "x": (round(x0, 1), round(x1, 1)),
                                     "y": (round(y0, 1), round(y1, 1)), "match": m, "proved_by": proofs,
                                     "page": (r.x0, r.y0, r.x1, r.y1)})
    # The figures printed in brackets are references - overall sizes, member
    # lengths. Each must be a length the assembled model actually has.
    if report["placed"]:
        X = [v for pl in report["placed"] for v in pl["x"]]
        Y = [v for pl in report["placed"] for v in pl["y"]]
        have = {"overall length": max(X) - min(X), "overall width": max(Y) - min(Y)}
        for p in parts:
            if p.get("L"):
                have[f"item {p['no']} length"] = p["L"]
            sec_ = section_of(p) or {}
            for k_, lab in (("d", "depth"), ("bf", "width")):
                if sec_.get(k_):
                    have.setdefault(f"item {p['no']} section {lab}", sec_[k_])
            for i_, dim in enumerate(p.get("dims") or []):
                have.setdefault(f"item {p['no']} size {dim:g}", dim)
        for f in figs:
            # a balloon's item number is ringed too: not a dimension
            if not f.reference or (f.value < 10 and f.value == int(f.value)):
                continue
            hit = [k for k, v in have.items() if abs(v - f.value) <= 1.0]
            report["checks"].append({"what": f"reference ({f.value:g})", "printed": f.value,
                                     "found": hit[0] if hit else None, "ok": bool(hit)})
    report["unplaced"] = [p["no"] for p in parts if not found.get(p["no"]) and p["kind"] != "NUT"]
    if report["unplaced"]:
        # Part of a weldment placed is not a weldment: a model with one plate
        # of five in it says less than the parts list does. Keep what was
        # found as evidence and place nothing.
        report["partial"] = report["placed"]
        report["placed"] = []
        report["checks"] = []
        report["refused"].append(
            "ASSEMBLY_GEOMETRY_NOT_READ: the plan view accounts for "
            f"{len(parts) - len(report['unplaced'])} of {len(parts)} bill items; "
            "parts are listed, not placed")
        report["unplaced"] = [p["no"] for p in parts]
    return report


def section_heights(page, sheet, heavy, s, parts) -> dict:
    """In a SECTION view, the tallest outline is the main member, z 0 at its
    underside; a part drawn inside it is measured from that underside."""
    words = page.get_text("words")
    lab = [w for w in words if w[4] == "SECTION"]
    if not lab:
        return {}
    lx, ly = lab[0][0], lab[0][1]
    near = [g for g in heavy if ly - 160 < min(g[3], g[5]) < ly and abs((g[2] + g[4]) / 2 - lx) < 420]
    hs = [g for g in near if abs(g[3] - g[5]) < 0.1]
    if not hs:
        return {}
    ys = sorted({round(g[3], 1) for g in hs})
    bottom, top = max(ys), min(ys)
    levels = sorted({round((bottom - y) / s, 1) for y in ys})
    return {"underside_page_y": bottom, "height_mm": round((bottom - top) / s, 1), "levels_mm": levels}


# --------------------------------------------------------------------------
# Model
# --------------------------------------------------------------------------

def to_project(sheet: dict, report: dict) -> FabricationProject:
    pdf: Path = sheet["pdf"]
    data = pdf.read_bytes()
    f = sheet["title"]["fields"]
    prov = Provenance(
        source_file=pdf.name, source_path=str(pdf), sha256=hashlib.sha256(data).hexdigest(),
        file_size=len(data), page_count=sheet["pages"], source_system="Autodesk Inventor",
        producer="Voortman Steel Group", drawing_title=f.get("description"),
        drawing_number=f.get("drawing_number"), drawing_revision=f.get("version"),
        drawing_status="UNKNOWN", drawing_date=f.get("date"), project_name=f.get("description"),
        project_number=f.get("document_id"), drawn_by=f.get("drawn_by"),
        sheet_format=f.get("paper"), drawing_scale=f.get("scale"), language="en", units="mm")
    placed = defaultdict(list)
    for pl in report.get("placed", []):
        placed[pl["no"]].append(pl)
    sec = report.get("section") or {}
    levels = sec.get("levels_mm") or []
    parts = []
    for p in sheet["parts"]:
        grade = (p["raw"].split(",")[-1].strip() if p["raw"] else "") or "UNRESOLVED"
        mat = MaterialDef(grade=grade, raw_text=p["raw"], standard="EN 10025",
                          resolved=bool(re.match(r"S\d{3}", grade)),
                          evidence=SourceEvidence(extraction_method="SCHEDULE_TABLE", raw_value=p["raw"]))
        mark = p["material"] or f"item{p['no']}"
        common = dict(part_mark=mark, assembly_mark=f.get("drawing_number") or pdf.stem,
                      material=mat, quantity_per_assembly=p["qty"], quantity_in_project=p["qty"],
                      evidence=SourceEvidence(extraction_method="SCHEDULE_TABLE", raw_value=p["description"]))
        insts = placed.get(p["no"], [])
        if p["kind"] in ("I", "SHS", "RHS"):
            sec_ = section_of(p) or {}
            fam = {"I": re.match(r"[A-Z]+", p.get("name", "HE")).group(0), "SHS": "SHS", "RHS": "RHS"}[p["kind"]]
            prof = ProfileDef(designation=p.get("name") or p["description"].split(" L=")[0], raw_text=p["description"],
                              family=fam, ifc_profile_class=("IfcIShapeProfileDef" if p["kind"] == "I"
                                                             else "IfcRectangleHollowProfileDef"),
                              dstv_code="I" if p["kind"] == "I" else "M", resolved=bool(sec_),
                              depth_mm=sec_.get("d"), width_mm=sec_.get("bf"),
                              web_thickness_mm=sec_.get("tw"), flange_thickness_mm=sec_.get("tf"),
                              thickness_mm=sec_.get("t"), fillet_radius_mm=sec_.get("r"),
                              mass_per_m=sec_.get("mass_per_m"),
                              evidence=SourceEvidence(extraction_method="SCHEDULE_TABLE", raw_value=p["description"]))
            part = Part(part_type="MAIN_MEMBER" if p["kind"] == "I" else "SECONDARY_MEMBER",
                        ifc_class="IfcBeam" if p["kind"] == "I" else "IfcMember", profile=prof,
                        manufacturing_length_mm=p["L"], **common)
            locs, frames = [], []
            h = sec_.get("d") or 0
            for pl in insts:
                (x0, x1), (y0, y1) = pl["x"], pl["y"]
                along_x = (x1 - x0) >= (y1 - y0)
                if pl["match"] == "hidden":
                    # the hidden length is shared equally into the parts it runs under
                    extra = (p["L"] - ((x1 - x0) if along_x else (y1 - y0))) / 2
                    if along_x:
                        x0 -= extra
                    else:
                        y0 -= extra
                z0 = 0.0
                if h and sec.get("height_mm") and abs(h - sec["height_mm"]) > 1:
                    # sits inside the main member: on the level the section shows
                    z0 = next((lv for lv in levels if 0 < lv < sec["height_mm"] and
                               any(abs(lv + h - lv2) < 1.0 for lv2 in levels)), 0.0)
                cy = (y0 + y1) / 2 if along_x else y0
                cx = x0 if along_x else (x0 + x1) / 2
                locs.append((round(cx, 2), round(-cy, 2), round(z0 + h / 2, 2)))
                frames.append(((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)) if along_x else
                              ((0.0, -1.0, 0.0), (1.0, 0.0, 0.0)))
            if locs:
                part.instance_placements = locs
                part.instance_axes = frames
                part.placement_status = ("VALIDATED" if all(pl["proved_by"] for pl in insts)
                                         else "DRAWN_ONLY")
        elif p["kind"] == "PLATE":
            t, w, L = p["dims"]
            prof = ProfileDef(designation=p["description"].split(" ", 2)[-1], raw_text=p["description"],
                              family="PL", ifc_profile_class="IfcRectangleProfileDef", dstv_code="B",
                              resolved=True, thickness_mm=t, width_mm=w, depth_mm=t,
                              evidence=SourceEvidence(extraction_method="SCHEDULE_TABLE", raw_value=p["description"]))
            part = Part(part_type="PLATE", ifc_class="IfcPlate", profile=prof, thickness_mm=t, width_mm=w,
                        manufacturing_length_mm=L, **common)
            # its outline at the bill's size: a cutting plate is cut to it
            part.features.contours = [Contour(contour_id=f"{mark}-OUTER",
                                              points=[(0.0, 0.0), (L, 0.0), (L, w), (0.0, w)],
                                              is_outer=True, closed=True, simple=True,
                                              status="FROM_BILL_SIZE_FEATURES_NOT_READ")]
            locs, frames = [], []
            for pl in insts:
                (x0, x1), (y0, y1) = pl["x"], pl["y"]
                # on edge: thickness along x or y, its length (the third size) up
                tv = (1.0, 0.0, 0.0) if (x1 - x0) < (y1 - y0) else (0.0, -1.0, 0.0)
                wv = (0.0, -1.0, 0.0) if tv[0] else (1.0, 0.0, 0.0)
                cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                loc = (cx - tv[0] * t / 2, -cy - tv[1] * t / 2, L / 2)
                locs.append(tuple(round(v, 2) for v in loc))
                frames.append((tv, wv))
            if locs:
                part.instance_placements = locs
                part.instance_axes = frames
                part.placement_status = "DRAWN_ONLY"
        elif p["kind"] == "L":
            # an angle: the first leg stands up, the second runs across
            prof = ProfileDef(designation=f"L{_fmt(p['h'])}x{_fmt(p['b'])}x{_fmt(p['t'])}", raw_text=p["description"],
                              family="L", ifc_profile_class="IfcLShapeProfileDef", dstv_code="L", resolved=True,
                              depth_mm=p["h"], width_mm=p["b"], thickness_mm=p["t"],
                              evidence=SourceEvidence(extraction_method="SCHEDULE_TABLE", raw_value=p["description"]))
            part = Part(part_type="SECONDARY_MEMBER", ifc_class="IfcMember", profile=prof,
                        manufacturing_length_mm=p["L"], **common)
        elif p["kind"] == "FOLDED":
            # The bill gives a folded plate's sizes and its thickness, never its
            # bends. Drawn as one 90 degree bend - the longest figure its length,
            # the two next its legs - and said to be so: it is a picture of the
            # part's size, not of its shape, and nothing is cut from it.
            *sizes, t = p["dims"]
            sizes = sorted(sizes, reverse=True)
            L, legs = sizes[0], (sizes[1:] + [t * 4, t * 4])[:2]
            prof = ProfileDef(designation=p["description"].split(" ", 2)[-1] + " (one bend assumed)",
                              raw_text=p["description"], family="L", ifc_profile_class="IfcLShapeProfileDef",
                              dstv_code="B", resolved=True, depth_mm=legs[0], width_mm=legs[1], thickness_mm=t,
                              evidence=SourceEvidence(extraction_method="SCHEDULE_TABLE", raw_value=p["description"]))
            part = Part(part_type="SECONDARY_MEMBER", ifc_class="IfcPlate", profile=prof, thickness_mm=t,
                        manufacturing_length_mm=L, **common)
            part.validation_messages.append(
                "FOLD_SHAPE_NOT_READ: the bill gives the folded plate's sizes only; it is drawn with one "
                "90 degree bend to show its size, and its bends must be taken from the drawing")
            part.nc_block_reasons = sorted(set(part.nc_block_reasons) | {"FOLD_SHAPE_NOT_READ"})
        elif p["kind"] == "NUT":
            af = NUT_AF.get(p["thread"], 10.0)
            prof = ProfileDef(designation=f"{p['thread']}x{_fmt(p['L'])} nut", raw_text=p["description"],
                              family="NUT", ifc_profile_class="IfcRectangleProfileDef", dstv_code="",
                              resolved=True, depth_mm=af, width_mm=af,
                              evidence=SourceEvidence(extraction_method="SCHEDULE_TABLE", raw_value=p["description"]))
            part = Part(part_type="UNKNOWN", ifc_class="IfcDiscreteAccessory", profile=prof,
                        manufacturing_length_mm=p["L"], **common)
        else:
            prof = ProfileDef(designation=p["description"], raw_text=p["description"], family="UNKNOWN",
                              resolved=False,
                              evidence=SourceEvidence(extraction_method="SCHEDULE_TABLE", raw_value=p["description"]))
            part = Part(part_type="UNKNOWN", ifc_class="IfcBuildingElementProxy", profile=prof, **common)
        if not insts:
            part.placement_status = "NOT_PLACED"
        parts.append(part)
    _lay_out(parts)
    weight = re.match(r"([\d.,]+)", f.get("weight") or "")
    asm = Assembly(assembly_mark=f.get("drawing_number") or pdf.stem, quantity=1,
                   total_mass_kg=_num(weight.group(1)) if weight else None, parts=parts)
    ds = DrawingSheet(sheet_id=f.get("drawing_number") or pdf.stem, provenance=prov, assemblies=[asm],
                      general_notes=f.get("tolerances") or [],
                      scale_pt_per_mm=sheet["scale"], scale_evidence=["TITLE_BLOCK"])
    project = FabricationProject(project_name=f.get("description"), project_number=f.get("document_id"),
                                 sheets=[ds])
    for i, r in enumerate(report["refused"], 1):
        key = r.split(":", 1)[0]
        project.conflicts.append(Conflict(conflict_id=f"{asm.assembly_mark}-{key}-{i}",
                                          semantic_key=f"{asm.assembly_mark}.{key.lower()}", description=r))
    return project


#: Width across flats of a hex nut, ISO 4032, for drawing a connection nut.
NUT_AF = {"M5": 8.0, "M6": 10.0, "M8": 13.0, "M10": 16.0, "M12": 18.0, "M16": 24.0,
          "M20": 30.0, "M24": 36.0}

LAID_OUT = "LAID OUT BESIDE THE OTHER PARTS - WHERE IT GOES ON THE ASSEMBLY WAS NOT READ"


def _fmt(v) -> str:
    return f"{v:g}" if isinstance(v, (int, float)) else str(v)


def _lay_out(parts: list) -> None:
    """Show the parts of an assembly whose layout was not read, side by side.

    A weldment whose views could not all be matched to its bill used to come
    out as an IFC with no solids, which reads as a failed import. Each piece is
    now drawn at its true size, lying along X in a row clear of the others, and
    every instance says it was laid out, not placed. Nothing about where it goes
    is claimed, so nothing is released: the assembly's own refusal stays.
    """
    if any(p.placement_status not in ("NOT_PLACED",) for p in parts):
        return
    y = 0.0
    gap = 100.0
    for part in parts:
        n = max(1, int(part.quantity_per_assembly or 1))
        locs, frames = [], []
        for _ in range(n):
            if part.part_type == "PLATE" and part.thickness_mm:
                w = part.width_mm or 0.0
                L = part.manufacturing_length_mm or 0.0
                locs.append((round(L / 2, 2), round(y + w / 2, 2), 0.0))
                frames.append(((0.0, 0.0, 1.0), (0.0, 1.0, 0.0)))
                y += w + gap
            elif part.profile and part.profile.resolved and part.manufacturing_length_mm:
                w = part.profile.width_mm or part.profile.depth_mm or 0.0
                h = part.profile.depth_mm or 0.0
                locs.append((0.0, round(y + w / 2, 2), round(h / 2, 2)))
                frames.append(((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)))
                y += w + gap
        if locs:
            part.instance_placements = locs
            part.instance_axes = frames
            part.instance_notes = [LAID_OUT] * len(locs)
            part.placement_status = "LAID_OUT"


def bundle(pdf: str | Path, page_no: int = 0):
    sheet = read(pdf, page_no)
    report = solve(sheet)
    project = to_project(sheet, report)
    from .nc_release import grade_project
    grade_project(project)
    return project, report, sheet
