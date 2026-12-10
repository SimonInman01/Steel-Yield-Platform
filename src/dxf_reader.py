"""Read DXF (and DWG, through LibreDWG's dwg2dxf) into the shared model.

A DXF is one of two things, and is read as what it is:

* **Profiles** - cut parts drawn at full size, one or many to a file, as a
  plate cutter's nesting or a detailer's plate export gives them. Each
  closed outline that sits inside no other is a part; circles inside it are
  holes, obround loops are slots, other closed loops are cut-outs. Size,
  holes and outline are exact - they are the geometry itself. Thickness,
  grade, quantity and mark are taken from the text on the part or the file
  name; what is not stated is left blank and blocks release, for the
  operator to give.
* **Drawings** - sheets with dimensions and a title block. These are drawn
  onto a PDF page, text as real text, and read by the drawing reader like
  any other drawing (``render_pdf``).

DWG is not read directly: ``to_dxf`` converts it with ``dwg2dxf`` when that
is installed (LibreDWG, GPL, run as a separate program), and says how to get
it when it is not.
"""

from __future__ import annotations

import math
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

#: Layers that carry annotation, not cut geometry.
SKIP_LAYER = re.compile(r"(dim|text|anno|title|border|frame|center|centre|hidden|axis|"
                        r"hatch|mark|note|defpoints|viewport)", re.I)
UNITS_MM = {0: 1.0, 1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0}
TOL = 0.05                      # mm: endpoints closer than this join
DWG_HELP = ("DWG needs LibreDWG's dwg2dxf. Install it (see SETUP.md), or export "
            "the drawing from CAD as DXF or PDF and load that instead.")


class DxfError(ValueError):
    pass


# -- DWG -----------------------------------------------------------------------------

def dwg2dxf_path() -> str | None:
    found = shutil.which("dwg2dxf")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / "dwg2dxf"
    return str(local) if local.is_file() else None


def to_dxf(dwg: Path, out_dir: Path | None = None) -> Path:
    exe = dwg2dxf_path()
    if not exe:
        raise DxfError(DWG_HELP)
    out_dir = Path(out_dir or tempfile.mkdtemp(prefix="dwg2dxf_"))
    out_dir.mkdir(parents=True, exist_ok=True)
    dxf = out_dir / (dwg.stem + ".dxf")
    r = subprocess.run([exe, "-y", "-o", str(dxf), str(dwg)], capture_output=True,
                       text=True, timeout=300)
    if not dxf.is_file() or dxf.stat().st_size == 0:
        raise DxfError(f"dwg2dxf could not convert {dwg.name}: "
                       f"{(r.stderr or r.stdout).strip()[-300:]}")
    return dxf


def load(path: Path):
    """The DXF document, converting a DWG first; recovers damaged files."""
    import ezdxf
    from ezdxf import recover
    path = Path(path)
    if path.suffix.lower() == ".dwg":
        path = to_dxf(path)
    try:
        doc, auditor = recover.readfile(str(path))
    except (IOError, ezdxf.DXFStructureError) as exc:
        raise DxfError(f"{path.name} is not a readable DXF: {exc}") from None
    return doc


# -- geometry ------------------------------------------------------------------------

def _entities(layout, depth=0):
    """Every drawable entity, blocks exploded, in world coordinates."""
    for e in layout:
        t = e.dxftype()
        if t == "INSERT" and depth < 8:
            try:
                yield from _entities(e.virtual_entities(), depth + 1)
            except Exception:                                   # noqa: BLE001
                continue
        else:
            yield e


def _layer_skipped(e) -> bool:
    return bool(SKIP_LAYER.search(e.dxf.get("layer", "") or ""))


def _dashed(e, doc) -> bool:
    lt = (e.dxf.get("linetype", "") or "").upper()
    if lt in ("", "BYLAYER"):
        try:
            lt = doc.layers.get(e.dxf.layer).dxf.linetype.upper()
        except Exception:                                       # noqa: BLE001
            lt = ""
    return any(k in lt for k in ("DASH", "CENTER", "CENTRE", "HIDDEN", "DOT", "PHANTOM"))


def _pts(path, scale) -> list[tuple[float, float]]:
    return [(round(v.x * scale, 4), round(v.y * scale, 4)) for v in path.flattening(0.05)]


def _area(pts) -> float:
    return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]))) / 2


def _close(a, b) -> bool:
    return abs(a[0] - b[0]) <= TOL and abs(a[1] - b[1]) <= TOL


def _inside(pt, poly) -> bool:
    x, y = pt
    hit = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def _chain(opens: list[dict]) -> tuple[list[dict], int]:
    """Join open pieces end to end into closed loops; returns loops and the
    number of pieces left over (drawing that does not close)."""
    loops, left, unclosed = [], list(opens), 0
    while left:
        cur = left.pop(0)
        pts, kinds = list(cur["pts"]), [cur["kind"]]
        grown = True
        while grown and not _close(pts[0], pts[-1]):
            grown = False
            for i, o in enumerate(left):
                p = o["pts"]
                if _close(pts[-1], p[0]):
                    pts += p[1:]
                elif _close(pts[-1], p[-1]):
                    pts += p[::-1][1:]
                elif _close(pts[0], p[-1]):
                    pts = p[:-1] + pts
                elif _close(pts[0], p[0]):
                    pts = p[::-1][:-1] + pts
                else:
                    continue
                kinds.append(o["kind"])
                left.pop(i)
                grown = True
                break
        if len(pts) > 3 and _close(pts[0], pts[-1]):
            loops.append({"pts": pts[:-1], "kinds": kinds})
        else:
            unclosed += 1            # an open run - a leader, a break line: not a cut
    return loops, unclosed


MAX_PART_MM = 50_000             # longer than any part: the units header is wrong


def shapes(doc, scale: float | None = None) -> tuple[list[dict], list[dict], list[dict]]:
    """Closed loops, circles and texts in model space, in mm.

    The units header is trusted unless it makes a part longer than any
    part can be (a drawing done in mm under a metres header, a common
    default); then the drawing is taken as mm, and ``doc.units_note`` says so."""
    if scale is None:
        scale = UNITS_MM.get(doc.header.get("$INSUNITS", 0), 1.0)
        loops, circles, texts = shapes(doc, scale)
        if scale > 1 and any(max(lp["box"][2] - lp["box"][0], lp["box"][3] - lp["box"][1])
                             > MAX_PART_MM for lp in loops):
            doc.units_note = (f"DXF_UNITS_HEADER_IGNORED: header says x{scale:g} mm per unit, "
                              "which makes parts impossibly large; read as mm")
            return shapes(doc, 1.0)
        return loops, circles, texts
    from ezdxf import path as ezpath
    loops, circles, texts, opens = [], [], [], []
    for e in _entities(doc.modelspace()):
        t = e.dxftype()
        if t in ("TEXT", "MTEXT", "ATTRIB"):
            try:
                s = e.plain_text() if t == "MTEXT" else e.dxf.text
                ins = e.dxf.insert
                texts.append({"text": str(s).strip(), "x": ins.x * scale, "y": ins.y * scale,
                              "h": float(e.dxf.get("char_height" if t == "MTEXT" else "height", 0) or 0) * scale})
            except Exception:                                   # noqa: BLE001
                pass
            continue
        if _layer_skipped(e) or _dashed(e, doc):
            continue
        if t == "CIRCLE":
            c = e.dxf.center
            circles.append({"x": c.x * scale, "y": c.y * scale,
                            "d": round(2 * e.dxf.radius * scale, 2)})
            continue
        if t not in ("LINE", "ARC", "LWPOLYLINE", "POLYLINE", "SPLINE", "ELLIPSE"):
            continue
        try:
            p = ezpath.make_path(e)
        except Exception:                                       # noqa: BLE001
            continue
        pts = _pts(p, scale)
        if len(pts) < 2:
            continue
        closed = (t in ("LWPOLYLINE", "POLYLINE") and e.is_closed) or \
            (len(pts) > 3 and _close(pts[0], pts[-1]))
        if t == "ELLIPSE" or (t == "SPLINE" and closed):
            closed = closed or _close(pts[0], pts[-1])
        if closed:
            if _close(pts[0], pts[-1]):
                pts = pts[:-1]
            if len(pts) >= 3:
                loops.append({"pts": pts, "kinds": [t]})
        else:
            opens.append({"pts": pts, "kind": t})
    chained, _ = _chain(opens)
    loops += chained
    for lp in loops:
        lp["area"] = _area(lp["pts"])
        xs, ys = [p[0] for p in lp["pts"]], [p[1] for p in lp["pts"]]
        lp["box"] = (min(xs), min(ys), max(xs), max(ys))
    return [lp for lp in loops if lp["area"] > 1.0], circles, texts


def _slot(lp) -> dict | None:
    """An obround: two half-circle ends joined by straight sides."""
    pts = lp["pts"]
    x0, y0, x1, y1 = lp["box"]
    w, h = x1 - x0, y1 - y0
    if min(w, h) <= 0 or max(w, h) / min(w, h) < 1.05 or len(pts) < 8:
        return None
    d, L = min(w, h), max(w, h)
    ideal = (L - d) * d + math.pi * d * d / 4          # rectangle plus two half circles
    if abs(lp["area"] - ideal) / ideal > 0.03:
        return None
    return {"x": (x0 + x1) / 2, "y": (y0 + y1) / 2, "d": round(d, 2), "slot": round(L - d, 2),
            "angle": 0.0 if w >= h else 90.0}


def _circle_loop(lp) -> dict | None:
    """A closed loop that is a circle (drawn as two arcs or a polyline with bulges)."""
    x0, y0, x1, y1 = lp["box"]
    w, h = x1 - x0, y1 - y0
    if w <= 0 or abs(w - h) / w > 0.02 or len(lp["pts"]) < 8:
        return None
    if abs(lp["area"] - math.pi * w * w / 4) / (math.pi * w * w / 4) > 0.02:
        return None
    return {"x": (x0 + x1) / 2, "y": (y0 + y1) / 2, "d": round((w + h) / 2, 2)}


# -- what is written on a part ------------------------------------------------------------

THICK = [re.compile(r"\b(?:PL|PLT|FL|FLT|PLATE)\s*(\d+(?:\.\d+)?)\b", re.I),
         re.compile(r"\b[Tt]\s*=?\s*(\d+(?:\.\d+)?)\s*(?:mm)?\b"),
         re.compile(r"\b(?:THK|THICK(?:NESS)?)\s*[:=]?\s*(\d+(?:\.\d+)?)", re.I),
         re.compile(r"\b(\d+(?:\.\d+)?)\s*mm\s*(?:THK|THICK|PL|PLATE)\b", re.I)]
GRADE = re.compile(r"\b(S\s?(?:235|275|355|420|460)[A-Z0-9+]*|A36|A572(?:[- ]GR\.?\s?50)?|"
                   r"304L?|316L?|43A|50B|50C)\b", re.I)
QTY = [re.compile(r"\b(?:QTY|QUANTITY|NO\.?\s*OFF|PCS)\s*[:=.]?\s*(\d+)\b", re.I),
       re.compile(r"\b(\d+)\s*(?:OFF|PCS|PIECES|NO\.?)\b", re.I),
       re.compile(r"(?:^|[_\s-])[xX](\d+)(?:$|[_\s.-])")]
MARK = [re.compile(r"\b(?:MARK|PART|POS|ITEM|PIECE)\s*(?:NO\.?)?\s*[:=]?\s*([A-Z0-9][A-Z0-9/._-]*)", re.I)]


def _first(pats, texts):
    for pat in pats:
        for s in texts:
            m = pat.search(s)
            if m:
                return m.group(1)
    return None


def stated(texts: list[str], filename: str) -> dict:
    all_text = texts + [filename.replace("_", " ")]
    t = _first(THICK, all_text)
    g = GRADE.search(" ".join(all_text))
    q = _first(QTY, texts) or _first(QTY[2:], [filename])
    m = _first(MARK, texts)
    return {"thickness": float(t) if t else None,
            "grade": re.sub(r"\s", "", g.group(1)).upper() if g else None,
            "qty": int(q) if q else None, "mark": m}


# -- profiles -> parts ----------------------------------------------------------------------

def kind(doc) -> str:
    """"DRAWING" for a sheet with dimensions or a title block, else "PROFILES"."""
    msp = doc.modelspace()
    dims = len(msp.query("DIMENSION"))
    texts = len(msp.query("TEXT MTEXT"))
    paper = sum(len(lay) for lay in doc.layouts if lay.name != "Model" and len(lay) > 1)
    if dims >= 3 or texts > 40 or paper > 20:
        return "DRAWING"
    return "PROFILES"


def classify(path: Path) -> str:
    """"DRAWING" or "PROFILES" for a DXF/DWG file."""
    return kind(load(path))


def profiles(doc, filename: str) -> list[dict]:
    """One NC1-shaped record per part drawn (see nc1_reader.parse)."""
    loops, circles, texts = shapes(doc)
    loops.sort(key=lambda lp: -lp["area"])
    outers = []
    for lp in loops:
        if not any(_inside(lp["pts"][0], o["pts"]) for o in outers):
            outers.append(lp)
    file_stated = stated([t["text"] for t in texts], filename)
    out = []
    for n, o in enumerate(outers, 1):
        x0, y0, x1, y1 = o["box"]
        inner_loops = [lp for lp in loops if lp is not o and _inside(lp["pts"][0], o["pts"])
                       and not any(lp is not q and q is not o and _inside(lp["pts"][0], q["pts"])
                                   for q in loops if q["area"] > lp["area"])]
        holes, cutouts = [], []
        for c in circles:
            if _inside((c["x"], c["y"]), o["pts"]):
                holes.append({**c, "slot": None, "angle": 0.0})
        for lp in inner_loops:
            s = _slot(lp)
            c = None if s else _circle_loop(lp)
            if s:
                holes.append(s)
            elif c:
                holes.append({**c, "slot": None, "angle": 0.0})
            else:
                cutouts.append(lp)
        own = [t["text"] for t in texts
               if x0 - 5 <= t["x"] <= x1 + 5 and y0 - 5 <= t["y"] <= y1 + 5]
        st = stated(own, filename) if own else {}
        st = {k: st.get(k) or (file_stated[k] if len(outers) == 1 or k != "mark" else None)
              for k in ("thickness", "grade", "qty", "mark")}
        mark = st["mark"] or (Path(filename).stem if len(outers) == 1
                              else f"{Path(filename).stem}-{n}")
        L, W = x1 - x0, y1 - y0
        shift = lambda p: (round(p[0] - x0, 2), round(p[1] - y0, 2))  # noqa: E731
        out.append({
            "file": filename, "order": None, "drawing": Path(filename).stem, "phase": None,
            "piece": mark, "grade": st["grade"] or "", "qty": st["qty"] or 1,
            "qty_stated": st["qty"] is not None,
            "profile": f"PL{st['thickness']:g}" if st["thickness"] else "PL?",
            "code": "B", "length": round(L, 2), "height": round(W, 2),
            "flange_width": st["thickness"], "flange_t": None, "web_t": None,
            "weight": None, "paint": None,
            "holes": [{"face": "v", "x": round(h["x"] - x0, 2), "y": round(h["y"] - y0, 2),
                       "d": h["d"], "depth": st["thickness"], "slot": h["slot"],
                       "slot_angle": h["angle"]} for h in holes],
            "outer": [{"face": "v", "points": [shift(p) for p in o["pts"]]}],
            "inner": [{"face": "v", "points": [shift(p) for p in c["pts"]]} for c in cutouts],
            "marks": own,
        })
    return out


def read_profiles(source: Path) -> tuple[object, dict]:
    """DXF/DWG profile files (a file or a folder) as one project."""
    from . import nc1_reader
    from .fabrication_schema import Assembly, DrawingSheet, FabricationProject

    source = Path(source)
    paths = sorted(p for p in source.rglob("*") if p.suffix.lower() in (".dxf", ".dwg")) \
        if source.is_dir() else [source]
    if not paths:
        raise DxfError(f"no DXF or DWG files in {source}")
    parts, failed, drawings, seen = [], [], [], {}
    for p in paths:
        try:
            doc = load(p)
            if kind(doc) == "DRAWING":
                drawings.append(p.name)
                continue
            recs = profiles(doc, p.name)
            if not recs:
                failed.append({"file": p.name, "error": "no closed outline drawn"})
        except DxfError as exc:
            failed.append({"file": p.name, "error": str(exc)})
            continue
        for d in recs:
            part = nc1_reader.to_part(d)
            _mark_dxf(part, d)
            if getattr(doc, "units_note", None):
                part.validation_messages.append(doc.units_note)
            if part.part_mark in seen:
                part.validation_messages.append(
                    f"DUPLICATE_MARK: {part.part_mark} also in {seen[part.part_mark]}")
                part.part_mark = f"{part.part_mark}~{Path(d['file']).stem}"
            seen[part.part_mark] = d["file"]
            parts.append(part)
    if not parts:
        raise DxfError("; ".join(f"{f['file']}: {f['error']}" for f in failed)
                       or "no parts drawn")
    order = source.stem if source.is_dir() else Path(paths[0]).stem
    nc1_reader._rack(parts)
    for part in parts:
        part.assembly_mark = order
    asm = Assembly(assembly_mark=order, quantity=1, parts=parts)
    asm.validation_messages.append(
        "DXF_PROFILES_HAVE_NO_ASSEMBLIES: parts are loose; welds are not in the format")
    for f in failed:
        asm.validation_messages.append(f"DXF_UNREADABLE: {f['file']} {f['error']}")
    prov = nc1_reader._provenance(paths, order)
    prov.source_system, prov.drawing_status = "DXF", "DXF_PROFILES"
    project = FabricationProject(sheets=[DrawingSheet(sheet_id=order, provenance=prov,
                                                      assemblies=[asm])],
                                 project_number=order)
    from .nc_release import grade_project
    grade_project(project)
    for part in parts:                       # grading rebuilds the reasons: add ours back
        part.nc_block_reasons += [m.split(":")[0] for m in part.validation_messages
                                  if m.startswith(("PLATE_THICKNESS_NOT_IN_DXF",))]
    report = {"source": "DXF", "files": len(paths), "parts": len(parts), "failed": failed,
              "drawings_not_profiles": drawings,
              "pieces": sum(p.quantity_per_assembly or 0 for p in parts),
              "holes": sum(len(p.features.holes) * (p.quantity_per_assembly or 1) for p in parts),
              "no_thickness": sorted(p.part_mark for p in parts if not p.thickness_mm)}
    return project, report


def _mark_dxf(part, d) -> None:
    for c in part.features.contours:
        c.status = "DXF_PROFILE_GEOMETRY"
        c.evidence.note = "drawn outline in DXF"
    for h in part.features.holes:
        h.coordinate_status = "DXF_PROFILE_GEOMETRY"
    part.evidence.note = "read from DXF profile"
    part.profile.evidence.note = "plate thickness from text on the part or file name"
    if not d["flange_width"]:
        part.profile.resolved = False
        part.profile.block_reason = "PLATE_THICKNESS_NOT_IN_DXF"
        part.validation_messages.append(
            "PLATE_THICKNESS_NOT_IN_DXF: no thickness on the part or in the file name; "
            "give it in the bill")
    if not d["qty_stated"]:
        part.validation_messages.append("DXF_QUANTITY_NOT_STATED: taken as 1")
    if not d["grade"]:
        part.validation_messages.append("MATERIAL_GRADE_NOT_STATED: not in the DXF")


# -- drawings -> PDF -------------------------------------------------------------------------

def _sheet_layout(doc):
    """The paper-space sheet with the most on it; model space if none."""
    papers = [lay for lay in doc.layouts if lay.name != "Model" and len(lay) > 1]
    return max(papers, key=len) if papers else doc.modelspace()


#: Tekla prints a sheet's PDF at 2.832 x paper size (an A3 sheet is a 3370 pt
#: page); the drawing reader's thresholds were set on those, so a sheet from
#: DWG is put on the page at the same size.
PAPER_SCALE = 3370.39 / (420 * 72 / 25.4)


def render_pdf(source: Path, out_pdf: Path, layout_name: str | None = None) -> Path:
    """Draw a DXF/DWG sheet onto a PDF page: geometry as vectors, text as text.

    ezdxf draws the sheet, viewports and all; its text, which it would draw
    as glyph outlines, is taken instead and written as real text at the same
    place, size and angle, so a drawing reader can read it. A paper-space
    sheet is drawn at 1:1 (mm on paper = mm on the page)."""
    import pymupdf as fitz
    from ezdxf.addons.drawing import Frontend, RenderContext, layout, pymupdf as dpdf
    from ezdxf.addons.drawing.config import BackgroundPolicy, ColorPolicy, Configuration
    from ezdxf.math import Matrix44, Vec2

    doc = load(source)
    lay = doc.layouts.get(layout_name) if layout_name else _sheet_layout(doc)
    backend = dpdf.PyMuPdfBackend()
    cfg = Configuration(color_policy=ColorPolicy.BLACK,
                        background_policy=BackgroundPolicy.WHITE)
    front = Frontend(RenderContext(doc), backend, config=cfg)
    pipe = front.pipeline
    texts: list[tuple[str, Vec2, Vec2, float]] = []

    def capture(text, transform, properties, cap_height, dxftype="TEXT"):
        if text and text.strip():
            m = Matrix44(transform)
            portal = pipe.clipping_portal
            for stage in portal._stages[::-1] if portal.is_active else []:
                if stage.transform:
                    m = m @ stage.transform
            at = Vec2(m.transform((0, 0, 0)))
            ok = portal.clip_point(Vec2(transform.transform((0, 0, 0)))) \
                if portal.is_active else at
            if ok is not None:
                along = Vec2(m.transform_direction((1, 0, 0)))
                up = Vec2(m.transform_direction((0, cap_height, 0)))
                texts.append((text, at, along, up.magnitude))
        # Not drawn as outlines: it goes on the page as text below.

    pipe.draw_text = capture
    # Wipeouts are white masks behind text; in black ink they would hide it.
    front.draw_layout(lay, finalize=True, filter_func=lambda e: e.dxftype() != "WIPEOUT")

    paper = lay.name != "Model"
    settings = layout.Settings(scale=PAPER_SCALE if paper else 0.0, fit_page=not paper)
    page = layout.Page(0, 0, layout.Units.mm) if paper else \
        layout.Page(1189, 841, layout.Units.mm, margins=layout.Margins.all(10))   # A0
    placed: list = []
    keep = layout.Layout.get_placement_matrix

    def spy(self, *a, **k):
        m = keep(self, *a, **k)
        placed.append(m)
        return m
    layout.Layout.get_placement_matrix = spy
    try:
        render = backend.get_replay(page, settings=settings)
    finally:
        layout.Layout.get_placement_matrix = keep
    pdf = fitz.open(stream=render.get_pdf_bytes(), filetype="pdf")
    pg = pdf[0]
    m = placed[-1]
    for text, at, along, cap in texts:
        p = Vec2(m.transform((at.x, at.y, 0)))
        d = Vec2(m.transform_direction((along.x, along.y, 0)))
        size = Vec2(m.transform_direction((0, cap, 0))).magnitude / 0.72   # cap -> em
        if size < 0.5 or not d.magnitude:
            continue
        angle = -math.degrees(math.atan2(d.y, d.x))       # page y runs down
        for k, line in enumerate(str(text).split("\n")):
            q = fitz.Point(p.x, p.y) + fitz.Point(0, k * size * 1.2) * fitz.Matrix(-angle)
            try:
                pg.insert_text(q, line, fontsize=size, fontname="helv",
                               morph=(q, fitz.Matrix(-angle)) if abs(angle) > 0.01 else None)
            except Exception:                               # noqa: BLE001
                continue
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    pdf.save(out_pdf)
    return out_pdf
