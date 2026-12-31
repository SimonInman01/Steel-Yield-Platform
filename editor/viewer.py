"""The review page: a part, the sheet it came from, and what needs deciding.

Corrections point at the part; identifications point at the ink. So the face
views and the drawing are shown together, and selecting a hole highlights both.

The first version of this page listed the reader's validation messages verbatim
and called that a worklist. It was not one. A message like

    PLATE_OUTLINE_IS_THE_GROSS_BLANK: no plate detail matched this designation

states a fact in the reader's own terms and asks nothing: it does not say what
is wrong with the part, what the alternatives are, or which one the reviewer is
being asked to pick. Every question here therefore carries what happened, what
it costs, and the options - each option concrete, each leading to a different
model, and the ones that teach a rule marked as such.
"""

from __future__ import annotations

import base64
import html
import json
from pathlib import Path

from .brand import Brand, load as load_brand
from .faces import to_svg
from .model_load import Sheet
from .resolve import as_dict, questions_for
from .viewer3d import CSS as _THREE_CSS
from .viewer3d import HTML as _THREE_HTML
from .viewer3d import JS as _THREE_JS

CROP_DPI = 240

#: The wide crop is for finding a detail, not reading its figures.
WIDE_DPI = 150


def crop(pdf_path: str, ink, pad: float = 90.0, dpi: int = CROP_DPI):
    """A PNG of the sheet around some ink, and the box it covers.

    A data URI, so the page is one file that works from anywhere with no
    server and no relative path to break.
    """
    import pymupdf
    page = pymupdf.open(pdf_path)[0]
    x0, y0, x1, y1 = ink
    box = pymupdf.Rect(max(x0 - pad, 0), max(y0 - pad, 0),
                       min(x1 + pad, page.rect.x1), min(y1 + pad, page.rect.y1))
    pix = page.get_pixmap(clip=box, dpi=dpi)
    return ("data:image/png;base64," +
            base64.b64encode(pix.tobytes("png")).decode(),
            (box.x0, box.y0, box.x1, box.y1))


def _safe_crop(pdf_path, ink, pad=90.0):
    if not (pdf_path and ink):
        return "", (0.0, 0.0, 1.0, 1.0)
    try:
        return crop(pdf_path, ink, pad, WIDE_DPI if pad > 200 else CROP_DPI)
    except Exception:
        return "", (0.0, 0.0, 1.0, 1.0)


def _material(part) -> dict:
    """The stated grade, confirmed against the standard at this thickness.

    A grade and a thickness are read separately and one changes what the
    other means - S355 is 355 N/mm2 at 10 mm and 315 at 90 - so they are
    confirmed together or not at all.
    """
    from src.materials import check, suggestions

    t = part.thickness_mm or part.web_thickness_mm
    v = check(part.grade, t)
    return {"stated": part.grade or "", "known": v.known,
            "summary": v.summary, "yield": v.yield_mpa,
            "impact": v.impact_c, "problems": v.problems,
            "thickness": t,
            "options": suggestions(part.grade)[:8]}


def _payload(part, pdf_path, details, siblings, sheet_id=""):
    holes = [h for h in part.holes if h.ink]
    ink = part.ink
    if holes:
        xs = [h.ink for h in holes]
        ink = (min(b[0] for b in xs), min(b[1] for b in xs),
               max(b[2] for b in xs), max(b[3] for b in xs))
    uri, box = _safe_crop(pdf_path, ink)

    questions = []
    wants_region = False
    for q in questions_for(part, details, siblings):
        d = as_dict(q)
        wants_region = wants_region or any(o["picks_region"] for o in d["options"])
        # An option that points at ink is shown, not described. "429 x 100 mm,
        # 2 holes" means nothing next to a picture of the thing.
        for o in d["options"]:
            o["crop"] = _safe_crop(pdf_path, o["ink"], pad=26.0)[0] if o["ink"] else ""
        questions.append(d)

    # A second, wider crop to point at - the tight one is framed on what was
    # read, and a reviewer showing the reader something it *missed* needs to
    # see around it. Only made where a question actually asks for a region:
    # generated for every part it took the page from 2 MB to 13 MB, almost all
    # of it pictures nobody would ever open.
    wide_uri, wide_box = (_safe_crop(pdf_path, ink, pad=300.0)
                          if wants_region else ("", [0.0, 0.0, 1.0, 1.0]))

    return {
        "mark": part.part_mark,
        "identity": part.identity,
        "own_mark": part.has_own_mark,
        "kind": part.kind,
        # The sheet number is the drawing, not an assembly. Presented as one it
        # tells a reader that every plate belongs to something called 00007662,
        # which is not a thing anybody builds.
        "assembly": (part.assembly_mark
                     if part.assembly_mark not in ("", sheet_id) else None),
        "parent": part.parent_mark,
        "designation": part.designation or "",
        # The thicknesses a fabricator reads off the view, said in words as
        # well as drawn on it.
        "grade": part.grade or "",
        "material": _material(part),
        "t": part.thickness_mm,
        "tw": part.web_thickness_mm,
        "tf": part.flange_thickness_mm,
        "type": part.part_type,
        "qty": part.quantity,
        "length": part.length_mm,
        "svg": to_svg(part),
        "crop": uri,
        "box": list(box),
        "wide": wide_uri,
        "widebox": list(wide_box),
        # What each hole is, not only how big: a slot listed as a 22 is a
        # 22 hole as far as anybody reading the table can tell.
        "holes": [
            {"id": h.feature_id, "d": h.diameter_mm, "x": h.x_mm, "y": h.y_mm,
             "kind": h.kind, "travel": h.slot_length_mm,
             "face": h.face, "status": h.coordinate_status, "raw": h.raw_value,
             "ink": list(h.ink) if h.ink else None}
            for h in part.holes
        ],
        "cuts": [
            {"id": c.cut_id, "end": c.end, "corner": c.corner,
             "kind": c.kind, "radius": c.radius_mm,
             "along": c.along_mm, "across": c.across_mm,
             # The reader's own word for the leg, shown as the reader said it.
             # The view it is drawn on is a layout decision; this is the fact.
             "leg": (c.face or "").replace("_", " ").lower(),
             "label": c.label, "raw": c.raw_value, "note": c.note,
             "ink": list(c.ink) if c.ink else None}
            for c in part.corner_cuts
        ],
        "bends": [
            {"id": b.bend_id, "at": b.at_mm, "angle": b.angle_deg,
             "along": b.along, "legs": list(b.leg_mm or []),
             "developed": b.developed_mm, "evidence": b.evidence}
            for b in getattr(part, "bends", None) or []
        ],
        "notches": [
            {"id": n.notch_id, "edge": n.edge, "start": n.start_mm,
             "length": n.length_mm, "depth": n.depth_mm, "radius": n.radius_mm,
             "label": n.label, "raw": n.raw_value, "note": n.note,
             "ink": list(n.ink) if n.ink else None}
            for n in part.notches
        ],
        "ends": [
            {"id": e.cut_id, "end": e.end, "angle": e.angle_deg,
             "x": e.x_at_centre, "source": e.source,
             "known": e.direction_read, "label": e.label,
             "raw": e.raw_value, "note": e.note,
             "ink": list(e.ink) if e.ink else None}
            for e in part.end_cuts
        ],
        "questions": questions,
    }


_CSS = """
:root{--bg:#f7f7f5;--ink:#1a1a18;--line:#c9c7c0;--pick:#c8102e;--soft:#6b6862;
--panel:#fff;--warn:#7a4f00;--warnbg:#fdf3e0;--ok:#1d6b3f;--okbg:#e8f4ec;
--teach:#1b4f8a;--teachbg:#e8f0f9}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){
--bg:#16171a;--ink:#e9e8e4;--line:#3a3c41;--pick:#ff6b80;--soft:#9a978f;
--panel:#1e2024;--warn:#e3b457;--warnbg:#2a2415;--ok:#6fd398;--okbg:#14261b;
--teach:#7db4ec;--teachbg:#141f2c}}
:root[data-theme="dark"]{--bg:#16171a;--ink:#e9e8e4;--line:#3a3c41;
--pick:#ff6b80;--soft:#9a978f;--panel:#1e2024;--warn:#e3b457;--warnbg:#2a2415;
--ok:#6fd398;--okbg:#14261b;--teach:#7db4ec;--teachbg:#141f2c}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font:14px/1.55 ui-sans-serif,-apple-system,"Segoe UI",system-ui,sans-serif}
/* The header carries three things and says which is which: who the product
   is, which document is open, and what is left to do. The counts that used
   to sit here - holes, clips, notches, ends - are facts about the sheet, not
   work, and they moved to where the work is. */
header{padding:9px 16px;border-bottom:1px solid var(--line);
display:flex;gap:18px;align-items:center;flex-wrap:wrap}
.brand{display:flex;gap:9px;align-items:center;min-width:0}
.brand img{height:22px;width:auto;display:block}
.brand .name{font:650 13px/1.2 inherit;white-space:nowrap}
.brand .what{color:var(--soft);font-size:11px;white-space:nowrap}
.doc{display:flex;gap:8px;align-items:baseline;min-width:0}
.doc b{font-size:14px;font-weight:650}
h1{font-size:15px;margin:0;font-weight:650}
.sub{color:var(--soft);font-size:12.5px}
.grow{flex:1 1 auto}
/* Progress, because "how much is left" is the question a reviewer actually
   has and counting badges in a list is not an answer to it. */
.prog{display:flex;gap:9px;align-items:center;font-size:12.5px}
.prog .bar{width:120px;height:6px;border-radius:3px;background:var(--line);
overflow:hidden}
.prog .bar i{display:block;height:100%;background:var(--ok)}
.prog.open .bar i{background:var(--warn)}
.iconbtn{border:1px solid var(--line);background:var(--panel);color:var(--ink);
border-radius:5px;padding:4px 9px;font:inherit;font-size:12.5px;cursor:pointer}
.iconbtn:hover{border-color:var(--pick)}
.iconbtn[aria-pressed="true"]{border-color:var(--pick);color:var(--pick);
font-weight:650}
/* Units sit in the open, not in settings: a fabricator changes them while
   reading, and burying a control that is used every minute is not tidying. */
.units{display:inline-flex;border:1px solid var(--line);border-radius:5px;
overflow:hidden}
.units button{border:0;background:var(--panel);color:var(--soft);
font:inherit;font-size:12px;padding:4px 10px;cursor:pointer}
.units button[aria-pressed="true"]{background:var(--pick);color:#fff;
font-weight:650}
/* Settings: everything that is set once and then forgotten. Off to one side,
   dismissed with Escape, and never in the way of the drawing. */
.scrim{position:fixed;inset:0;background:rgba(0,0,0,.28);z-index:40}
.scrim[hidden]{display:none}
.drawer{position:fixed;top:0;right:0;bottom:0;width:min(330px,92vw);
background:var(--panel);border-left:1px solid var(--line);z-index:41;
padding:16px;overflow:auto;box-shadow:-8px 0 24px rgba(0,0,0,.12)}
.drawer[hidden]{display:none}
.drawer h2{margin-top:18px}
.drawer h2:first-of-type{margin-top:8px}
.drawer .row{display:flex;justify-content:space-between;align-items:center;
gap:10px;padding:5px 0;font-size:13px}
.drawer .hint{color:var(--soft);font-size:11.5px;margin:2px 0 0}
.drawer .close{float:right}
/* The guide is onboarding. It is shown once, then it is in the way. */
.guide{position:relative}
.guide .dismiss{position:absolute;top:8px;right:10px}
.wrap{display:grid;grid-template-columns:235px minmax(0,1fr) minmax(0,400px)}
.navcol{display:flex;flex-direction:column;border-right:1px solid var(--line);
min-height:0;max-height:calc(100vh - 49px)}
.navfind{padding:8px 10px;border-bottom:1px solid var(--line);
display:flex;gap:8px;align-items:center}
.navfind input{flex:1 1 auto;min-width:0;padding:5px 8px;border-radius:5px;
border:1px solid var(--line);background:var(--panel);color:var(--ink);
font:inherit;font-size:12.5px}
.navfind input:focus{outline:2px solid var(--pick);outline-offset:-1px}
@media (max-width:980px){.wrap{grid-template-columns:1fr}
.navcol,nav,aside{max-height:none!important;border:0!important;
border-bottom:1px solid var(--line)!important}}
nav{overflow:auto;flex:1 1 auto;min-height:0}
nav button{display:block;width:100%;text-align:left;padding:7px 14px;border:0;
background:none;color:var(--ink);font:inherit;cursor:pointer;
border-bottom:1px solid var(--line)}
nav button:hover{background:var(--panel)}
nav button[aria-current="true"]{background:var(--panel);font-weight:650;
box-shadow:inset 3px 0 0 var(--pick)}
nav .mk{font-variant-numeric:tabular-nums}
.badge{display:inline-block;font-size:11px;border-radius:9px;padding:0 7px;
margin-top:3px}
.badge.ask{background:var(--warnbg);color:var(--warn)}
.badge.done{background:var(--okbg);color:var(--ok)}
main{padding:16px;overflow:auto;min-width:0}
aside{border-left:1px solid var(--line);padding:0;overflow:auto;
max-height:calc(100vh - 49px);min-width:0}
.pad{padding:16px}
.viewscroll{overflow-x:auto;overflow-y:hidden;background:var(--panel);
border:1px solid var(--line);border-radius:3px;max-width:100%}
svg.part{display:block}
.station{stroke:var(--soft);stroke-width:1}
.stationlabel{fill:var(--soft);font:10px ui-monospace,monospace;
text-anchor:middle}
.stamp{fill:var(--ink);font:600 12px ui-monospace,monospace}
.kind{display:inline-block;margin-left:7px;font:500 10.5px ui-sans-serif,
system-ui,sans-serif;text-transform:uppercase;letter-spacing:.05em;
color:var(--soft);vertical-align:middle}
h1 .kind{margin-left:9px}
.outline{fill:none;stroke:var(--ink);stroke-width:1.1}
.hole{fill:none;stroke:var(--ink);stroke-width:1.1;cursor:pointer}
.hole:hover{stroke:var(--pick);stroke-width:2}
.hole[data-on="1"]{fill:var(--pick);fill-opacity:.3;stroke:var(--pick);
stroke-width:2.4}
/* A clip is steel that goes away, so it is drawn as removed material rather
   than as another line on the part: hatched out, not outlined. At the corner
   of a rectangle an outline sits on top of the outline already there and
   reads as nothing. */
.cut{fill:var(--ink);fill-opacity:.17;stroke:var(--ink);stroke-width:1;
stroke-dasharray:4 2;cursor:pointer}
.cut:hover{fill-opacity:.3;stroke:var(--pick);stroke-width:1.8}
.cut[data-on="1"]{fill:var(--pick);fill-opacity:.42;stroke:var(--pick);
stroke-width:2.2;stroke-dasharray:none}
{_THREE_CSS}
/* A fold. Drawn as a chain line across the plate and never filled: no
   steel is removed at a bend, and shading it would read as a cut. */
.bend{fill:none;stroke:var(--pick);stroke-width:1.6;
      stroke-dasharray:14 3 3 3;cursor:pointer}
.bend:hover{stroke-width:2.6}
.bend[data-on="1"]{stroke-width:2.8}

/* A notch is steel taken out of an edge. Drawn solid-edged rather than
   dashed, because unlike a clip it is a square-sided pocket. */
.notch{fill:var(--ink);fill-opacity:.14;stroke:var(--ink);stroke-width:1.1;
cursor:pointer}
.notch:hover{fill-opacity:.28;stroke:var(--pick);stroke-width:1.8}
.notch[data-on="1"]{fill:var(--pick);fill-opacity:.4;stroke:var(--pick);
stroke-width:2.2}
/* A raked end: the wedge is what comes off, the heavier line is where the saw
   goes. Drawn apart from a corner clip because they are different features -
   one is dimensioned in two legs, the other is an angle. */
.endcut{cursor:pointer}
.endwedge{fill:var(--ink);fill-opacity:.1;stroke:none}
.endplane{stroke:var(--ink);stroke-width:1.6}
.endcut:hover .endwedge{fill-opacity:.24}
.endcut:hover .endplane{stroke:var(--pick);stroke-width:2.2}
.endcut[data-on="1"] .endwedge{fill:var(--pick);fill-opacity:.34}
.endcut[data-on="1"] .endplane{stroke:var(--pick);stroke-width:2.8}
.facelabel{fill:var(--soft);font:11px ui-monospace,monospace}
/* The material edge. Thin and dashed so it reads as "the steel ends here"
   rather than as another contour the part actually has. */
.thick{stroke:var(--soft);stroke-width:0.9;stroke-dasharray:6 3}
.thicklabel{fill:var(--soft);font:9.5px ui-monospace,monospace}
table{border-collapse:collapse;width:100%;font-size:13px;
font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:4px 8px 4px 0;border-bottom:1px solid var(--line)}
th{color:var(--soft);font-weight:600}
tr[data-id]{cursor:pointer}
tr.on td{color:var(--pick);font-weight:650}
.crop{width:100%;display:block;border:1px solid var(--line);border-radius:3px;
background:#fff}
.cropwrap{position:relative;margin:8px 0 4px}
.mark{position:absolute;border:2px solid var(--pick);border-radius:2px;
pointer-events:none;opacity:0;transition:opacity .1s}
.mark[data-on="1"]{opacity:1}
.picking .crop{cursor:crosshair}
.picking{outline:2px solid var(--pick);outline-offset:3px;border-radius:4px}
.sel{position:absolute;border:2px dashed var(--pick);
background:rgba(200,16,46,.12);pointer-events:none}
.pickbar{background:var(--warnbg);color:var(--warn);border-radius:4px;
padding:9px 12px;margin:8px 0;font-size:13px;display:flex;gap:10px;
align-items:center;flex-wrap:wrap}
.pickbar button{padding:5px 10px;border:1px solid var(--warn);border-radius:4px;
background:var(--bg);color:var(--ink);font:inherit;cursor:pointer}
.pickbar b{font-variant-numeric:tabular-nums}
.editbar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;
margin:9px 0 2px;font-size:12.5px;color:var(--soft)}
.editbar button{padding:5px 10px;border:1px solid var(--line);
border-radius:4px;background:var(--panel);color:var(--ink);font:inherit;
cursor:pointer}
.editbar button:hover{border-color:var(--pick)}
.editbar button[disabled]{opacity:.45;cursor:default}
.editbar .on{border-color:var(--pick);color:var(--pick);font-weight:650}
.hole[data-added="1"]{stroke-dasharray:3 2}
.none{color:var(--soft);font-size:12.5px}
/* A grade that does not check out is not a quiet footnote. */
.warnline{color:var(--warn);background:var(--warnbg);border-radius:4px;
padding:6px 9px;font-size:12.5px;margin:6px 0}
h2{font-size:11.5px;text-transform:uppercase;letter-spacing:.06em;
color:var(--soft);margin:18px 0 6px;font-weight:650}
h2:first-child{margin-top:0}
code{font:12px ui-monospace,monospace;color:var(--soft)}
.ask{border-top:3px solid var(--warn);background:var(--panel);
padding:14px 16px;border-bottom:1px solid var(--line)}
.ask h3{margin:0 0 8px;font-size:14.5px;font-weight:650}
.ask p{margin:0 0 8px;font-size:13px}
.ask .cost{color:var(--warn)}
.opts{display:flex;flex-direction:column;gap:7px;margin-top:11px}
.opt{display:flex;gap:10px;align-items:flex-start;text-align:left;width:100%;
padding:9px 11px;border:1px solid var(--line);border-radius:4px;
background:var(--bg);color:var(--ink);font:inherit;cursor:pointer}
.opt:hover{border-color:var(--pick)}
.opt img{width:66px;height:auto;border:1px solid var(--line);border-radius:2px;
background:#fff;flex:none}
.opt b{display:block;font-weight:650;font-size:13px}
.opt span{display:block;color:var(--soft);font-size:12px;margin-top:1px}
.tag{display:inline-block;font-size:10.5px;border-radius:8px;padding:0 6px;
margin-top:4px;background:var(--teachbg);color:var(--teach)}
.done{border-top-color:var(--ok);background:var(--okbg)}
.done .answer{color:var(--ok);font-weight:650;font-size:13px}
.help{background:var(--panel);border:1px solid var(--line);border-radius:4px;
padding:12px 14px;margin-bottom:14px;font-size:12.5px;color:var(--soft)}
.readonly{background:var(--warnbg);color:var(--warn);border:1px solid var(--warn);
border-radius:4px;padding:11px 14px;margin-bottom:14px;font-size:13px}
.readonly b{display:block;margin-bottom:3px}
.readonly code{display:inline-block;background:var(--bg);color:var(--ink);
padding:2px 6px;border-radius:3px;margin-top:5px}
.readonly button{margin-top:9px;padding:7px 12px;border:1px solid var(--warn);
border-radius:4px;background:var(--bg);color:var(--ink);font:inherit;
cursor:pointer}
.readonly button:hover{border-color:var(--pick)}
.readonly button[disabled]{opacity:.5;cursor:default}
.help b{color:var(--ink)}
.help ol{margin:6px 0 0;padding-left:18px}
details>summary{cursor:pointer;color:var(--soft);font-size:12px;
margin-top:8px}
"""

_JS = r"""
const D = window.__PARTS__, SHEET = window.__SHEET__, LIVE = window.__LIVE__;
let cur = 0, pick = null, given = {};
const $ = s => document.querySelector(s);
const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g,
  c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const key = (p, c) => p + '|' + c;

// -- what the reviewer has set ------------------------------------------
//
// Browser storage is per-viewer and can throw in a private window, so every
// read and write is guarded and the page renders correctly without it.
const PREFS = { units: 'mm', theme: 'auto', crop: true, empty: false,
                guide: false, seen: false };
function loadPrefs() {
  try {
    Object.assign(PREFS, JSON.parse(localStorage.getItem('review.prefs') || '{}'));
  } catch (e) { /* no storage: the defaults above are a working page */ }
}
function savePrefs() {
  try { localStorage.setItem('review.prefs', JSON.stringify(PREFS)); }
  catch (e) { /* nothing to do: the session still works, it just forgets */ }
}

// -- millimetres, or feet and inches ------------------------------------
//
// A fabricator reading an imperial sheet should not be converting in their
// head, and one reading a metric sheet should never see a fraction. The
// model is millimetres throughout; this is display only, so nothing that is
// measured, written or sent anywhere changes with it.
const SIXTEENTHS = 16;
function fmt(mm) {
  if (mm === null || mm === undefined || mm === '') return '—';
  const v = Number(mm);
  if (!isFinite(v)) return esc(mm);
  if (PREFS.units !== 'imperial') return String(Math.round(v * 100) / 100);
  const neg = v < 0 ? '-' : '';
  let total = Math.round(Math.abs(v) / 25.4 * SIXTEENTHS);
  const feet = Math.floor(total / (12 * SIXTEENTHS));
  total -= feet * 12 * SIXTEENTHS;
  const inches = Math.floor(total / SIXTEENTHS);
  let num = total - inches * SIXTEENTHS, den = SIXTEENTHS;
  while (num && num % 2 === 0) { num /= 2; den /= 2; }
  const frac = num ? inches + ' ' + num + '/' + den : String(inches);
  return neg + (feet ? feet + "'-" + frac + '"' : frac + '"');
}

// A section earns its heading by having something in it. A part with no
// notch does not need a line telling you so on every visit.
function section(el, title, rows, emptyText) {
  const show = rows || PREFS.empty;
  el.hidden = !show;
  el.innerHTML = show
    ? '<h2>' + title + '</h2>' + (rows || '<p class="none">' + emptyText + '</p>')
    : '';
}

function counts(p) {
  const total = p.questions.length;
  const done = p.questions.filter(q => given[key(p.mark, q.code)]).length;
  return { total, done, left: total - done };
}

function show(i) {
  if (i < 0 || i >= D.length || i === cur) return;
  cur = i; pick = null;
  nav(); draw();
  // The solid follows the part, and frames it. Without this the 3D view
  // stays looking at the whole rack while the flat views move on, and on a
  // sheet laid out over 37 metres the selected piece is a few pixels.
  if (typeof window.show3d === 'function') {
    try { window.show3d(D[i].mark); } catch (err) { /* no solid on this page */ }
  }
  const b = $('#nav button[data-i="' + i + '"]');
  if (b) b.scrollIntoView({ block: 'nearest' });
}

let filter = '';

function matches(p) {
  if (!filter) return true;
  // Mark, profile and assembly, because a reviewer looks for a part by
  // whichever of those they happen to have in front of them.
  return [p.identity, p.mark, p.designation, p.assembly, p.parent]
    .filter(Boolean).join(' ').toLowerCase().includes(filter);
}

function nav() {
  const shown = D.map((p, i) => [p, i]).filter(([p]) => matches(p));
  const count = $('#findcount');
  if (count) count.textContent = filter
    ? shown.length + ' of ' + D.length : '';
  if (!shown.length) {
    $('#nav').innerHTML =
      '<p class="none" style="padding:10px 14px">Nothing matches that.</p>';
    return;
  }
  $('#nav').innerHTML = shown.map(([p, i]) => {
    const c = counts(p);
    let badge = '';
    if (c.total && c.left) badge =
      '<div><span class="badge ask">' + c.left + ' to answer</span></div>';
    else if (c.total) badge = '<div><span class="badge done">answered</span></div>';
    const kind = p.kind;
    return '<button data-i="' + i + '" aria-current="' + (i === cur) + '">' +
      '<span class="mk">' + esc(p.identity) + '</span>' +
      '<span class="kind">' + kind + '</span>' +
      '<div class="sub">' + esc(p.designation) + ' &#215;' + p.qty + '</div>' +
      badge + '</button>';
  }).join('');
}

function askHTML(p, q) {
  const a = given[key(p.mark, q.code)];
  if (a) {
    const chosen = q.options.find(o => o.key === a.option);
    return '<div class="ask done"><h3>' + esc(q.heading) + '</h3>' +
      '<p class="answer">Answered: ' + esc(chosen ? chosen.label : a.option) +
      (a.value ? ' &#8212; ' + esc(a.value) : '') + '</p>' +
      '<button class="opt" data-undo="' + esc(q.code) + '"><div><b>Change this answer</b>' +
      '<span>The previous answer is kept in the record.</span></div></button></div>';
  }
  return '<div class="ask"><h3>' + esc(q.heading) + '</h3>' +
    '<p>' + esc(q.happened) + '</p>' +
    (q.costs ? '<p class="cost"><b>As it stands:</b> ' + esc(q.costs) + '</p>' : '') +
    '<div class="opts">' + q.options.map(o =>
      '<button class="opt" data-q="' + esc(q.code) + '" data-o="' + esc(o.key) +
      '" data-t="' + (o.teaches ? 1 : 0) + '"' +
      (o.picks_region ? ' data-pick="1"' : '') + '>' +
      (o.crop ? '<img src="' + o.crop + '" alt="">' : '') +
      '<div><b>' + esc(o.label) + '</b>' +
      (o.detail ? '<span>' + esc(o.detail) + '</span>' : '') +
      (o.teaches ? '<span class="tag">teaches a rule for every future sheet</span>' : '') +
      '</div></button>').join('') + '</div>' +
    '<details><summary>What the reader actually said</summary>' +
    '<p><code>' + esc(q.raw) + '</code></p></details></div>';
}

function draw() {
  const p = D[cur];
  $('#views').innerHTML = '<div class="viewscroll">' + p.svg + '</div>';
  $('#title').innerHTML = esc(p.identity) +
    '<span class="kind">' + esc(p.kind) + ' mark</span>';
  $('#meta').textContent =
    [p.assembly ? 'in assembly ' + p.assembly : null,
     p.own_mark ? null : 'no mark of its own on the sheet',
     p.designation,
     p.tw && p.tf ? 'web ' + fmt(p.tw) + ', flange ' + fmt(p.tf)
                  : (p.t ? fmt(p.t) + ' thick' : null),
     p.type.toLowerCase().replace(/_/g, ' '),
     '×' + p.qty,
     p.length ? p.length + ' mm' : null,
     p.parent ? 'inside ' + p.parent : null]
    .filter(Boolean).join('  ·  ');

  picking = null;
  drawCrop(false);

  $('#asks').innerHTML = p.questions.length
    ? p.questions.map(q => askHTML(p, q)).join('')
    : '<div class="pad"><p class="none">Nothing to decide on this part. ' +
      'Everything drawn on the sheet was read and placed.</p></div>';

  const m = p.material;
  section($('#sec-material'), 'Material and thickness',
    '<table><tbody>' +
      '<tr><td>grade</td><td>' + (m.stated ? esc(m.stated) :
        '<b>not stated on the sheet</b>') + '</td></tr>' +
      '<tr><td>thickness</td><td>' + (m.thickness ? fmt(m.thickness) :
        '<b>not read</b>') + '</td></tr>' +
      (m.yield ? '<tr><td>yield here</td><td>' + esc(m.yield) +
        ' N/mm&sup2;</td></tr>' : '') +
      (m.impact !== null && m.impact !== undefined
        ? '<tr><td>impact at</td><td>' + esc(m.impact) + ' &deg;C</td></tr>' : '') +
    '</tbody></table>' +
    '<p class="' + (m.known && !m.problems.length ? 'none' : 'warnline') + '">' +
      esc(m.summary) + '</p>' +
    '<div class="editbar"><button id="setmat">' +
      (m.stated ? 'Correct the grade' : 'State the grade') + '</button>' +
      '<button id="setthk">' +
      (m.thickness ? 'Correct the thickness' : 'State the thickness') +
      '</button></div>',
    'No material stated.');

  section($('#sec-holes'), 'Holes', p.holes.length &&
    '<table><thead><tr><th>id</th><th>&#216;</th><th>along</th>' +
      '<th>across</th><th>face</th></tr></thead><tbody>' +
      p.holes.map(h => '<tr data-id="' + h.id + '"><td>' + esc(h.id) +
        // A slot says it is one, with what it travels. Listed as a bare
        // diameter it reads as a round hole and the travel is invisible.
        '</td><td>' + (h.kind === 'SLOT' && h.travel
            ? fmt(h.d) + ' &times; ' + fmt(h.d + h.travel) + ' slot'
            : fmt(h.d)) +
        '</td><td>' + fmt(h.x) + '</td><td>' +
        fmt(h.y) + '</td><td>' + esc(h.face) + '</td></tr>').join('') +
      '</tbody></table>', 'No holes read on this part.');

  // Cuts get their own table rather than a line in the holes one: a clip is
  // dimensioned along and across from an end, not from a datum, so its two
  // numbers do not mean what the hole columns mean.
  section($('#sec-cuts'), 'Clipped corners', p.cuts.length &&
    '<table><thead><tr><th>end</th><th>edge</th><th>cut</th><th>size</th>' +
      '<th>leg</th></tr></thead><tbody>' +
      p.cuts.map(c => '<tr data-id="' + c.id + '"><td>' + esc(c.end.toLowerCase()) +
        '</td><td>' + esc(c.corner.toLowerCase()) + '</td><td>' +
        esc((c.kind || 'CHAMFER').toLowerCase()) + '</td><td>' +
        (c.kind === 'RADIUS' ? 'R' + fmt(c.radius)
                             : fmt(c.along) + ' &#215; ' + fmt(c.across)) +
        '</td><td>' + esc(c.leg || '—') +
        '</td></tr>').join('') + '</tbody></table>',
    'No clipped corners read on this part.');

  section($('#sec-bends'), 'Bends', p.bends.length &&
      '<table><tbody>' +
      p.bends.map(b => '<tr data-id="' + b.id + '"><td>' +
        b.angle + '° fold at ' + b.at + ' mm along the ' +
        String(b.along).toLowerCase() + '</td><td class="sub">legs ' +
        b.legs.join(' + ') + ' = ' + b.developed + ' mm developed</td></tr>')
        .join('') +
      '</tbody></table>', 'No fold read on this part.');

  section($('#sec-notches'), 'Notches', p.notches.length &&
    '<table><thead><tr><th>edge</th><th>at</th><th>length</th>' +
      '<th>depth</th></tr></thead><tbody>' +
      p.notches.map(n => '<tr data-id="' + n.id + '"><td>' +
        esc(n.edge.toLowerCase()) + '</td><td>' + fmt(n.start) + '</td><td>' +
        fmt(n.length) + '</td><td>' + fmt(n.depth) + '</td></tr>').join('') +
      '</tbody></table>', 'No notch read on this part.');

  section($('#sec-ends'), 'Raked ends', p.ends.length &&
    '<table><thead><tr><th>end</th><th>off square</th><th>on the axis</th>' +
      '<th>direction</th></tr></thead><tbody>' +
      p.ends.map(e => '<tr data-id="' + e.id + '"><td>' + esc(e.end.toLowerCase()) +
        '</td><td>' + esc(e.angle) + '&#176;</td><td>' + fmt(e.x) +
        '</td><td>' + (e.known ? esc(e.source.toLowerCase().replace(/_/g, ' '))
                               : '<b>not read</b>') +
        '</td></tr>').join('') + '</tbody></table>',
    'No raked or mitred end read on this part.');

  const sm = $('#setmat'), st = $('#setthk');
  if (sm) sm.onclick = () => {
    const v = window.prompt(
      'Steel grade for ' + p.mark + ' (EN 10025-2), e.g. ' +
      (p.material.options.join(', ') || 'S355J2') + ':',
      p.material.stated || 'S355J2');
    if (v && v.trim()) answer('MATERIAL', 'grade:' + v.trim(), false, null);
  };
  if (st) st.onclick = () => {
    const v = window.prompt(
      'Material thickness for ' + p.mark + ' in mm:',
      p.material.thickness || '');
    const t = parseFloat(v);
    if (!isNaN(t) && t > 0) answer('MATERIAL', 'thickness:' + t, false, null);
  };

  $('#ev').innerHTML = '';
  editbar();
  wire();
}

function select(id) {
  pick = (pick === id) ? null : id;
  document.querySelectorAll('[data-id]').forEach(e => {
    if (e.tagName === 'TR') e.classList.toggle('on', e.dataset.id === pick);
    else e.dataset.on = (e.dataset.id === pick) ? '1' : '0';
  });
  editbar();
  const h = D[cur].holes.find(x => x.id === pick);
  const k = D[cur].cuts.find(x => x.id === pick);
  const e = D[cur].ends.find(x => x.id === pick);
  const nh = D[cur].notches.find(x => x.id === pick);
  $('#ev').innerHTML = h
    ? '<h2>Read from</h2><p><code>' + esc(h.raw || '—') + '</code></p>' +
      '<p class="none">' + esc(h.status || '') + '</p>'
    : k
    ? '<h2>Read from</h2><p><code>' + esc(k.raw || '—') + '</code></p>' +
      '<p class="none">' + esc(k.note || '') + '</p>' +
      // The leg is what was read; the view it is drawn on is not. Saying so
      // here stops a reviewer taking the placement as a claim about the
      // section, which is the one thing the reader did not establish.
      (k.leg === 'second leg'
        ? '<p class="none">The sheet details this leg separately; which face ' +
          'of the section it is was not read, so it is drawn on the second ' +
          'view.</p>' : '')
    : nh
    ? '<h2>Read from</h2><p><code>' + esc(nh.raw || '—') + '</code></p>' +
      '<p class="none">' + esc(nh.note || '') + '</p>'
    : e
    ? '<h2>Read from</h2><p><code>' + esc(e.raw || '—') + '</code></p>' +
      '<p class="none">' + esc(e.note || '') + '</p>' +
      // The angle is corroborated; the direction is not read at all. Saying
      // which is which is the whole value of showing this here.
      (e.known ? '' :
        '<p class="none"><b>Which flange the long side is on was not read.</b> ' +
        'The angle is measured and agreed; the lean drawn here is the ' +
        'a convention of the model. Flip it if the sheet says otherwise.</p>')
    : '';

  // A 9 m member is wider than the pane, so a feature selected from the table
  // is usually off screen. Selecting it and leaving it there looks like
  // nothing happened. Any drawn feature, not only a hole - a clip is at an
  // end, which is the furthest off screen anything gets.
  if (pick) {
    const c = document.querySelector('.part [data-on="1"]');
    const box = document.querySelector('.viewscroll');
    if (c && box && box.scrollWidth > box.clientWidth) {
      box.scrollTo({ left: c.getBBox().x - box.clientWidth / 2,
                     behavior: 'smooth' });
    }
  }
}

// -- pointing at the drawing ---------------------------------------------
//
// A shortlist can only offer what the extractor found, and the whole reason
// 1558 is being asked about is that it found nothing. So the answer for that
// one is a place, not a choice: drag a box round the detail and the box is
// the answer, in PDF points, which is the same coordinate space every piece
// of evidence in the model already uses.

let picking = null;   // { code, teaches }
let adding = false;   // click a face to put a hole there

// -- correcting a part ---------------------------------------------------
//
// These are corrections, not identifications: they settle one hole on one
// part and teach nothing. Kept visibly apart from the question panel for
// exactly that reason - a fix and a rule must never look like the same act.

function editbar() {
  const p = D[cur];
  // What is selected decides what can be done to it. Offering "Move" on a
  // clipped corner sends a hole correction naming a cut, which finds no hole
  // and is quietly ignored - the reviewer sees a button, presses it, and
  // nothing happens anywhere.
  const cut = p.cuts.find(x => x.id === pick) || null;
  const end = p.ends.find(x => x.id === pick) || null;
  const has = pick !== null && !cut && !end;
  $('#editbar').className = 'editbar';
  $('#editbar').innerHTML = end
    ? '<span>Correct this end:</span>' +
      '<button id="ef">Flip which side is long</button>' +
      '<button id="ea">Angle is ' + esc(end.angle) + '&#176;</button>' +
      '<span class="none">' +
      (end.known ? 'the direction came from the detailer'
                 : 'the direction was never read - the sheet settles it') +
      '</span>'
    : cut
    ? '<span>Correct this clip:</span>' +
      '<button id="cr">Resize ' +
      (cut.kind === 'RADIUS' ? 'R' + esc(cut.radius)
                             : esc(cut.along) + ' &#215; ' + esc(cut.across)) +
      '</button>' +
      '<button id="cx">Not a clip &#8212; remove it</button>' +
      '<span class="none">the corner is square, or the figures are wrong</span>'
    : '<span>Correct this part:</span>' +
      '<button id="mv"' + (has ? '' : ' disabled') + '>' +
      (has ? 'Move ' + pick : 'Move a hole') + '</button>' +
      '<button id="rm"' + (has ? '' : ' disabled') + '>' +
      (has ? 'Remove ' + pick : 'Remove a hole') + '</button>' +
      '<button id="ad" class="' + (adding ? 'on' : '') + '">' +
      (adding ? 'Click a face to place it' : 'Add a hole') + '</button>' +
      (has ? '' : '<span class="none">select a hole first</span>');

  if (end) {
    $('#ef').onclick = () => {
      if (!window.confirm(
        'Say the long side of the ' + end.end.toLowerCase() + ' end of ' +
        p.mark + ' is on the other flange?')) return;
      answer('END:' + pick, 'flip:' + pick, false, null);
    };
    $('#ea').onclick = () => {
      const v = window.prompt(
        'The ' + end.end.toLowerCase() + ' end is raked, off square by (deg):',
        end.angle);
      if (!v) return;
      const a = parseFloat(v);
      if (isNaN(a) || a < 0 || a >= 90) return;
      answer('END:' + pick, 'rake:' + pick + '@' + a, false, null);
    };
    return;
  }

  if (cut) {
    $('#cr').onclick = () => {
      const v = window.prompt(
        'The clip at the ' + cut.end.toLowerCase() + ' ' +
        cut.corner.toLowerCase() + ' measures (along, across) in mm:',
        cut.along + ', ' + cut.across);
      if (!v) return;
      const [a, b] = v.split(',').map(t => parseFloat(t));
      if (isNaN(a) || isNaN(b) || a <= 0 || b <= 0) return;
      answer('CUT:' + pick, 'resize:' + pick + '@' + a + ',' + b, false, null);
    };
    $('#cx').onclick = () => {
      if (!window.confirm(
        'Say the ' + cut.end.toLowerCase() + ' ' + cut.corner.toLowerCase() +
        ' of ' + p.mark + ' is square, and this clip was misread?')) return;
      answer('CUT:' + pick, 'remove:' + pick, false, null);
    };
    return;
  }

  $('#mv').onclick = () => {
    const h = p.holes.find(x => x.id === pick);
    const v = window.prompt(
      'Move ' + pick + ' to (along, across) in mm:', h.x + ', ' + h.y);
    if (!v) return;
    const [x, y] = v.split(',').map(t => parseFloat(t));
    if (isNaN(x) || isNaN(y)) return;
    answer('HOLE', 'move:' + pick + '@' + x + ',' + y, false, null);
  };
  $('#rm').onclick = () => {
    if (!window.confirm('Remove ' + pick + ' from ' + p.mark + '?')) return;
    answer('HOLE', 'remove:' + pick, false, null);
  };
  $('#ad').onclick = () => { adding = !adding; editbar(); };
}

function addHoleAt(face, xmm, ymm) {
  const dia = window.prompt(
    'Diameter of the hole at ' + Math.round(xmm) + ', ' + Math.round(ymm) +
    ' on face ' + face + '?');
  if (!dia) return;
  const d = parseFloat(dia);
  if (isNaN(d)) return;
  adding = false;
  answer('HOLE', 'add:' + face + ',' + xmm.toFixed(1) + ',' +
         ymm.toFixed(1) + ',' + d, false, null);
}

function startPicking(code, teaches) {
  picking = { code, teaches };
  drawCrop(true);
  $('#crop').scrollIntoView({ behavior: 'smooth', block: 'center' });
}

function stopPicking() {
  picking = null;
  drawCrop(false);
}

function drawCrop(wide) {
  const p = D[cur];
  const src = wide ? p.wide : p.crop;
  const box = wide ? p.widebox : p.box;
  const head = $('#crophead');
  if (!src) {
    // Same rule as the feature sections: a heading over nothing is furniture.
    // The reason is still said, once, because "no ink was recorded for this
    // part" is a fact about the reading and not an empty space.
    if (head) head.hidden = true;
    $('#crop').innerHTML =
      '<p class="none">The sheet it came from is not shown: this part carries '
      + 'no ink coordinates, so there is nothing to crop around.</p>';
    return;
  }
  if (head) head.hidden = !PREFS.crop;
  const bar = wide
    ? '<div class="pickbar"><span>Drag a box round the detail.</span>' +
      '<b id="selsize"></b>' +
      '<button id="cancelpick">Cancel</button></div>'
    : '';
  $('#crop').innerHTML = bar +
    '<div class="cropwrap' + (wide ? ' picking' : '') + '" id="cw">' +
    '<img class="crop" src="' + src + '" alt="the part as drawn on the sheet" ' +
    'draggable="false">' +
    (wide ? '' : p.holes.filter(h => h.ink).map(h => {
      const k = h.ink;
      return '<i class="mark" data-id="' + h.id + '" style="left:' +
        (k[0]-box[0])/(box[2]-box[0])*100 + '%;top:' +
        (k[1]-box[1])/(box[3]-box[1])*100 + '%;width:' +
        (k[2]-k[0])/(box[2]-box[0])*100 + '%;height:' +
        (k[3]-k[1])/(box[3]-box[1])*100 + '%"></i>';
    }).join('')) + '</div>' +
    (wide ? '' : '<p class="none">Red boxes are the ink each hole was read from.</p>');

  if (wide) armPicker(box);
}

function armPicker(box) {
  const wrap = $('#cw'), img = wrap.querySelector('img');
  let sel = null, from = null;

  const toPdf = (px, py) => {
    const r = img.getBoundingClientRect();
    return [box[0] + (px - r.left) / r.width * (box[2] - box[0]),
            box[1] + (py - r.top) / r.height * (box[3] - box[1])];
  };

  wrap.onmousedown = e => {
    e.preventDefault();
    from = [e.clientX, e.clientY];
    sel = document.createElement('i');
    sel.className = 'sel';
    wrap.appendChild(sel);
  };
  wrap.onmousemove = e => {
    if (!from) return;
    const r = wrap.getBoundingClientRect();
    const x0 = Math.min(from[0], e.clientX) - r.left;
    const y0 = Math.min(from[1], e.clientY) - r.top;
    sel.style.left = x0 + 'px';
    sel.style.top = y0 + 'px';
    sel.style.width = Math.abs(e.clientX - from[0]) + 'px';
    sel.style.height = Math.abs(e.clientY - from[1]) + 'px';
    const a = toPdf(Math.min(from[0], e.clientX), Math.min(from[1], e.clientY));
    const b = toPdf(Math.max(from[0], e.clientX), Math.max(from[1], e.clientY));
    const el = $('#selsize');
    if (el) el.textContent =
      Math.round(b[0]-a[0]) + ' x ' + Math.round(b[1]-a[1]) + ' pt';
  };
  wrap.onmouseup = e => {
    if (!from) return;
    const a = toPdf(Math.min(from[0], e.clientX), Math.min(from[1], e.clientY));
    const b = toPdf(Math.max(from[0], e.clientX), Math.max(from[1], e.clientY));
    from = null;
    // A stray click is not a region. Without this the answer becomes a box of
    // nothing and the reader is told the detail is a point.
    if (b[0] - a[0] < 4 || b[1] - a[1] < 4) { sel.remove(); return; }
    const region = [a[0], a[1], b[0], b[1]].map(v => v.toFixed(1)).join(',');
    const what = picking;
    stopPicking();
    answer(what.code, 'point_at_detail', what.teaches, region);
  };
  const c = $('#cancelpick');
  if (c) c.onclick = stopPicking;
}

async function answer(code, option, teaches, value) {
  const p = D[cur];
  if (value === undefined) value = null;
  if (option === 'type_value' || option === 'type_mark' ||
      option === 'retype' || option === 'pick_diameter') {
    value = window.prompt('Type the value:');
    if (value === null) return;
  }
  given[key(p.mark, code)] = { option, value };
  nav(); draw(); tally();
  if (!LIVE) return;
  try {
    await fetch('/answer', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ part: p.mark, code, option, value, teaches })
    });
  } catch (e) {
    $('#saved').textContent = 'not saved — the review server is not running';
  }
}

function tally() {
  let total = 0, done = 0;
  D.forEach(p => { const c = counts(p); total += c.total; done += c.done; });
  // Progress, not a count. "24 clipped corners" is a fact about the sheet;
  // "3 parts still need a decision" is the work, and it is the only number
  // that should be competing for attention in a header.
  const parts = D.filter(p => counts(p).total).length;
  const settled = D.filter(p => { const c = counts(p); return c.total && c.done >= c.total; }).length;
  const left = parts - settled;
  const pc = parts ? Math.round(100 * settled / parts) : 100;
  const prog = $('#prog');
  if (prog) {
    prog.className = 'prog' + (left ? ' open' : '');
    prog.innerHTML = parts
      ? '<span>' + (left ? left + ' of ' + parts + ' parts need a decision'
                         : 'all ' + parts + ' decided') + '</span>' +
        '<span class="bar"><i style="width:' + pc + '%"></i></span>'
      : '<span class="sub">nothing outstanding</span>';
  }
  const ex = $('#export');
  if (ex) {
    ex.disabled = done === 0;
    ex.textContent = done
      ? 'Download the ' + done + ' answer' + (done > 1 ? 's' : '') + ' made here'
      : 'Download the answers made here';
  }
}

function wire() {
  document.querySelectorAll('.hole, .cut, .notch, .bend, tr[data-id]').forEach(
    e => e.onclick = ev => { ev.stopPropagation(); select(e.dataset.id); });

  // Placing a hole: the face view is true to scale in both directions, so a
  // click on it is a position in millimetres and not an approximation.
  //
  // Matched on the class and not on `rect`, because a face whose outline was
  // traced is drawn as a polygon. Selecting the tag meant that the moment a
  // plate got its real shape it stopped accepting a click, and the parts a
  // reviewer most wants to add a hole to are exactly the ones with a shape.
  document.querySelectorAll('g.face .outline').forEach(r => {
    r.onclick = ev => {
      if (!adding) return;
      const svg = r.ownerSVGElement;
      const pt = svg.createSVGPoint();
      pt.x = ev.clientX; pt.y = ev.clientY;
      const at = pt.matrixTransform(svg.getScreenCTM().inverse());
      const box = r.getBBox();
      const face = r.closest('g.face').dataset.face;
      const scale = parseFloat(svg.dataset.scale);
      addHoleAt(face, (at.x - box.x) / scale, (at.y - box.y) / scale);
    };
  });
  document.querySelectorAll('.opt[data-q]').forEach(e => e.onclick = () => {
    if (e.dataset.pick) startPicking(e.dataset.q, e.dataset.t === '1');
    else answer(e.dataset.q, e.dataset.o, e.dataset.t === '1');
  });
  document.querySelectorAll('.opt[data-undo]').forEach(e => e.onclick = () => {
    delete given[key(D[cur].mark, e.dataset.undo)]; nav(); draw(); tally();
  });
}

$('#nav').onclick = e => {
  const b = e.target.closest('button');
  if (!b) return;
  show(+b.dataset.i);
};

function exportable() {
  return Object.entries(given).map(([k, a]) => {
    const [part, code] = k.split('|');
    return { part, question: code, answered: a.option, value: a.value,
             teaches: false, author: 'reviewer' };
  });
}

if (!LIVE) {
  $('#ro').hidden = false;
  $('#export').onclick = () => {
    const blob = new Blob([JSON.stringify(exportable(), null, 1)],
                          { type: 'application/json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = SHEET + '.answers.json';
    a.click();
  };
}

(async () => {
  if (LIVE) {
    try {
      const prior = await (await fetch('/answers')).json();
      prior.forEach(a => { given[a.part + '|' + a.question] =
        { option: a.answered, value: a.value }; });
    } catch (e) { /* no server - the page still reviews, it just cannot save */ }
  }
  nav(); draw(); tally();
})();

// -- the chrome ---------------------------------------------------------
//
// Everything below is set once and then forgotten, which is exactly why it
// is not on the page beside the drawing.
function applyPrefs() {
  document.documentElement.setAttribute(
    'data-theme', PREFS.theme === 'auto' ? '' : PREFS.theme);
  $('#u-mm').setAttribute('aria-pressed', String(PREFS.units !== 'imperial'));
  $('#u-imp').setAttribute('aria-pressed', String(PREFS.units === 'imperial'));
  const crop = $('#crop'), ch = $('#crophead');
  if (crop) crop.hidden = !PREFS.crop;
  if (ch) ch.hidden = !PREFS.crop;
  const g = $('#guide');
  if (g) g.hidden = !(PREFS.guide || !PREFS.seen);
}

function openSettings(on) {
  $('#drawer').hidden = !on;
  $('#scrim').hidden = !on;
  $('#setbtn').setAttribute('aria-expanded', String(on));
  if (on) $('#setclose').focus();
  else $('#setbtn').focus();
}

function wireChrome() {
  loadPrefs();
  ['theme'].forEach(id => { const el = $('#' + id); if (el) el.value = PREFS.theme; });
  [['s-crop', 'crop'], ['s-empty', 'empty'], ['s-guide', 'guide']].forEach(
    ([id, k]) => { const el = $('#' + id); if (el) el.checked = !!PREFS[k]; });

  $('#u-mm').onclick = () => { PREFS.units = 'mm'; savePrefs(); applyPrefs(); draw(); };
  $('#u-imp').onclick = () => { PREFS.units = 'imperial'; savePrefs(); applyPrefs(); draw(); };
  $('#setbtn').onclick = () => openSettings($('#drawer').hidden);
  $('#setclose').onclick = () => openSettings(false);
  $('#scrim').onclick = () => openSettings(false);
  $('#theme').onchange = e => { PREFS.theme = e.target.value; savePrefs(); applyPrefs(); };
  [['s-crop', 'crop'], ['s-empty', 'empty'], ['s-guide', 'guide']].forEach(
    ([id, k]) => {
      $('#' + id).onchange = e => {
        PREFS[k] = e.target.checked; savePrefs(); applyPrefs(); draw();
      };
    });
  const find = $('#find');
  if (find) {
    find.oninput = () => { filter = find.value.trim().toLowerCase(); nav(); };
    // Escape clears the box rather than closing the drawer, when the box has
    // focus - otherwise a filtered list is cleared by a key that was aimed
    // at something else.
    find.onkeydown = e => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        find.value = ''; filter = ''; nav();
      }
    };
  }

  $('#guidebtn').onclick = () => {
    const g = $('#guide'); g.hidden = !g.hidden;
    if (!g.hidden) g.scrollIntoView({ block: 'nearest' });
  };
  $('#guidex').onclick = () => {
    PREFS.seen = true; PREFS.guide = false; savePrefs();
    $('#s-guide').checked = false; applyPrefs();
  };

  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && !$('#drawer').hidden) { openSettings(false); return; }
    if (e.target.matches('input, select, textarea')) return;
    // j/k and the arrows walk the part list, because a reviewer works
    // through it in order and reaching for the mouse each time is friction
    // that adds up over thirty parts.
    if (e.key === '/' && $('#find')) { $('#find').focus(); e.preventDefault(); return; }
    if (e.key === 'j' || e.key === 'ArrowDown') { show(Math.min(cur + 1, D.length - 1)); e.preventDefault(); }
    if (e.key === 'k' || e.key === 'ArrowUp') { show(Math.max(cur - 1, 0)); e.preventDefault(); }
  });
  applyPrefs();
}
wireChrome();
"""


def _solid_for(sheet: Sheet) -> dict:
    """The tessellated model, or an honest reason there is none.

    Never raises. A review page with no 3D in it is still a review page, and
    a traceback out of the geometry kernel in the middle of one is not.
    """
    from .viewer3d import EMPTY

    path = getattr(sheet, "ifc_path", None)
    if not path:
        return dict(EMPTY, why="this page was built without a model file")
    try:
        from .mesh import build as build_mesh
        from .mesh import nominal

        got = build_mesh(path)
        # Parts the writer would not place have no solid, and on an assembly
        # drawing that can be every one of them - K323 writes sixteen pieces
        # and none can be seen. They are laid on a rack for the view only,
        # flagged so the page says so, and never written to the model.
        placed = {i["id"] for i in got.get("instances") or []}
        missing = [p for p in sheet.parts if p.part_mark not in placed]
        if missing:
            start = (got.get("bbox") or [0, 0, 0, 0, 0, 0])[4] + 400.0
            rack = nominal(missing, start_at=start if got.get("instances") else 0.0)
            if rack:
                got["meshes"].update(rack["meshes"])
                got["instances"].extend(rack["instances"])
                bb, rb = got.get("bbox"), rack["bbox"]
                if got.get("instances") and bb and any(bb):
                    got["bbox"] = [min(bb[i], rb[i]) for i in range(3)] +                                   [max(bb[i], rb[i]) for i in range(3, 6)]
                else:
                    got["bbox"] = rb
                got["nominal"] = len(rack["instances"])
                got["why"] = (got.get("why", "") +
                              f"; {len(rack['instances'])} piece(s) laid on a "
                              f"nominal rack because the drawing never placed "
                              f"them - for viewing only, not an erection "
                              f"position")
        return got
    except Exception as exc:                                # noqa: BLE001
        return dict(EMPTY, why=f"the solid could not be built: {exc}")


def build(sheet: Sheet, pdf_path: str | None = None, live: bool = False,
          brand: Brand | None = None) -> str:
    """One page showing every part, with the open questions put as questions.

    Parts needing a decision come first: the reader already knows which those
    are, so a reviewer should never have to hunt for them.
    """
    solid = _solid_for(sheet)
    order = sorted(sheet.parts,
                   key=lambda p: (not p.open_questions, p.assembly_mark,
                                  p.part_mark))
    parts = [_payload(p, pdf_path, sheet.plate_details, sheet.parts,
                      sheet.sheet_id) for p in order]
    asking = sum(len(p["questions"]) for p in parts)
    holes = sum(len(p.holes) for p in order)
    cuts = sum(len(p.corner_cuts) for p in order)
    ends = sum(len(p.end_cuts) for p in order)
    notches = sum(len(p.notches) for p in order)
    bends = sum(len(getattr(p, "bends", None) or []) for p in order)
    saved = ("Answers are saved as you make them."
             if live else
             "Read-only — start the review server to save answers.")

    # Whose product this is. Nothing below hard-codes a name, so a deployment
    # can ship it as their own by dropping a rules/brand.json beside it.
    brand = brand or load_brand()
    product = html.escape(brand.product)
    descriptor = html.escape(brand.descriptor)
    sheet_id = html.escape(sheet.sheet_id)
    company = html.escape(brand.company) if brand.company else ""
    logo = (f'<img src="{html.escape(brand.logo_data_uri)}" alt="">'
            if brand.logo_data_uri else "")

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{sheet_id} &#183; {product}</title>
<meta name="generator" content="{product}{' - ' + company if company else ''}">
<style>{_CSS}{brand.css}</style></head><body>
<header>
  <div class="brand">{logo}<div>
    <div class="name">{product}</div>
    <div class="what">{company or descriptor}</div>
  </div></div>
  <div class="doc"><b>{sheet_id}</b>
    <span class="sub">{len(order)} parts</span></div>
  <div class="grow"></div>
  <div class="prog" id="prog"></div>
  <div class="units" role="group" aria-label="Units">
    <button id="u-mm" aria-pressed="true">mm</button>
    <button id="u-imp" aria-pressed="false">ft&#8201;in</button>
  </div>
  <button class="iconbtn" id="guidebtn" title="Show the guide">?</button>
  <button class="iconbtn" id="setbtn" aria-expanded="false">Settings</button>
  <span class="sub" id="saved">{saved}</span>
</header>
<div class="scrim" id="scrim" hidden></div>
<aside class="drawer" id="drawer" hidden aria-label="Settings">
  <button class="iconbtn close" id="setclose">Close</button>
  <h2>Appearance</h2>
  <div class="row"><label for="theme">Theme</label>
    <select id="theme"><option value="auto">Match system</option>
      <option value="light">Light</option><option value="dark">Dark</option>
    </select></div>
  <h2>Show</h2>
  <div class="row"><label for="s-crop">The sheet it came from</label>
    <input type="checkbox" id="s-crop" checked></div>
  <p class="hint">The crop of the drawing under each part.</p>
  <div class="row"><label for="s-empty">Sections with nothing in them</label>
    <input type="checkbox" id="s-empty"></div>
  <p class="hint">Off by default: a part with no notch does not need a
     heading saying so.</p>
  <div class="row"><label for="s-guide">The guide, every time</label>
    <input type="checkbox" id="s-guide"></div>
  <h2>This copy</h2>
  <div id="aboutbox"></div>
</aside>
<div class="wrap">
  <div class="navcol">
    <div class="navfind">
      <input id="find" type="search" placeholder="Find a part or profile"
             autocomplete="off" aria-label="Find a part">
      <span class="sub" id="findcount"></span>
    </div>
    <nav id="nav"></nav>
  </div>
  <main>
    <div class="readonly" id="ro" hidden>
      <b>This copy cannot save your answers.</b>
      It is a file, not the tool. You can still read it and try answers out,
      but nothing is recorded. To answer for real, run:
      <code>py tools/review.py &lt;model.ifc&gt;</code>
      <div><button id="export" disabled>Download the answers made here</button></div>
    </div>
    <div class="help guide" id="guide" hidden>
      <button class="iconbtn dismiss" id="guidex">Got it</button>
      <b>What you are looking at.</b> Each part is drawn flat, one view per
      face, exactly as an NC file describes it &#8212; then the piece of the
      drawing it was read from, underneath.
      <ol>
        <li>The list on the left is every part. Ones needing a decision are
            first and say how many.</li>
        <li>Click a hole, on the drawing or in the table, and it lights up in
            all three places with the printed text it came from.</li>
        <li>Clipped corners are shaded at the end they are cut from. Click one
            to see which end and edge it bites into, and what it was read
            from.</li>
        <li>A raked end is drawn with the wedge that comes off and the line the
            saw follows. Its angle is read and corroborated; which flange the
            long side is on is not, so check it against the sheet.</li>
        <li>The panel on the right asks what the reader could not settle.
            Pick an option &#8212; some fix this part, some teach a rule that
            applies to every sheet this issuer sends.</li>
      </ol>
    </div>
    <h1 id="title"></h1>
    <p class="sub" id="meta"></p>
    <div id="views"></div>
{_THREE_HTML}
    <div id="editbar"></div>
    <h2 id="crophead">As drawn on the sheet</h2>
    <div id="crop"></div>
  </main>
  <aside>
    <div id="asks"></div>
    <div class="pad">
      <section id="sec-material"></section>
      <section id="sec-holes"></section>
      <section id="sec-cuts"></section>
      <section id="sec-notches"></section>
      <section id="sec-bends"></section>
      <section id="sec-ends"></section>
      <div id="ev"></div>
    </div>
  </aside>
</div>
<script>
window.__PARTS__ = {json.dumps(parts)};
window.__SHEET__ = {json.dumps(sheet.sheet_id)};
window.__LIVE__ = {json.dumps(bool(live))};
window.__MESH__ = {json.dumps(solid, separators=(",", ":"))};
</script>
<script>{_JS}</script>
<script>{_THREE_JS}</script>
</body></html>"""


def write(sheet: Sheet, out: str | Path, pdf_path: str | None = None,
          live: bool = False) -> Path:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build(sheet, pdf_path, live), encoding="utf-8")
    return out
