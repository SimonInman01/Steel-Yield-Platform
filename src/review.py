"""Build the review page for a job.

The engine proves what the drawing says and leaves the rest. What is left is
spatial almost every time - *these two plates* sum to 20 but the chain wants 19,
*this* title block says XXX - so a list of sentences makes a detailer hunt the
sheet for the thing being talked about. The sheet with the thing circled does
not.

So the page is pictorial: every question carries a crop of the drawing showing
the numbers it is about, found by searching the sheet for them rather than by
anybody re-typing them. Title-block unknowns are answered once for the whole job,
because they are true of the issue and not of one sheet; conflicts are answered
per sheet, under a crop of the sheet they came from.

It is built *from* the bundle and changes nothing in it. Run it or do not; the
engine neither knows nor cares, which is what keeps the review step optional.
Answers leave as a decisions file the next run reads with ``--decisions``.
"""

from __future__ import annotations

import base64
import html
import io
import json
import re
from dataclasses import dataclass
from pathlib import Path

import pymupdf

CROP_DPI = 110
CROP_PAD_PT = 90.0            # context around the numbers a question is about
THUMB_DPI = 11            # displayed at 150 px; anything more is weight, not detail


@dataclass
class Sheet:
    """One drawing's bundle, and the questions still open on it."""

    stem: str
    pdf: Path
    evidence: dict

    @property
    def title(self) -> str:
        prov = (self.evidence.get("provenance") or [{}])
        prov = prov[0] if isinstance(prov, list) else prov
        return prov.get("drawing_number") or self.stem

    @property
    def conflicts(self) -> list[dict]:
        return [q for q in (self.evidence.get("open_questions") or [])
                if q["subject"] == "CONFLICT"]

    @property
    def notation(self) -> list[dict]:
        """Words on this sheet nobody recognised. Answered once for the job,
        because an issuer's spelling is true of the issuer, not of one sheet."""
        return [q for q in (self.evidence.get("open_questions") or [])
                if q["subject"] == "NOTATION"]

    @property
    def title_block(self) -> list[dict]:
        return [q for q in (self.evidence.get("open_questions") or [])
                if q["subject"] == "TITLE_BLOCK"]


def load_job(out_dir: Path, pdf_dir: Path) -> list[Sheet]:
    """Every converted drawing in an output folder, with its source alongside."""
    sheets: list[Sheet] = []
    for sub in sorted(p for p in out_dir.iterdir() if p.is_dir()):
        found = list(sub.glob("*_Evidence_and_Validation.json"))
        if not found:
            continue
        pdf = pdf_dir / f"{sub.name}.pdf"
        if not pdf.is_file():
            continue
        sheets.append(Sheet(stem=sub.name, pdf=pdf,
                            evidence=json.loads(found[0].read_text(encoding="utf-8"))))
    return sheets


def _needles(question: dict) -> list[str]:
    """The figures a question is actually about.

    The candidate values first: a length conflict is an argument between 6099 and
    6118, and those two are what the reviewer has to look at. Scraping the
    description instead drags in every plate thickness it lists, the crop grows
    to the bounding box of all of them, and the "picture" becomes the whole sheet
    - which is what the reviewer was already looking at.
    """
    out: list[str] = []
    for opt in question.get("options") or []:
        v = opt.get("value")
        if v is None:
            continue
        txt = f"{v:g}" if isinstance(v, float) and v == int(v) else str(v)
        if txt not in out:
            out.append(txt)
    if out:
        return out[:4]
    # Longest first, so 6118 is searched for before 11 - and ties broken on the
    # text itself, because a set's iteration order is not stable between runs and
    # a crop that moves depending on the hash seed is not evidence of anything.
    found = re.findall(r"\d{2,6}(?:\.\d+)?", question.get("asks", ""))
    order = {v: i for i, v in enumerate(found)}
    seen = sorted(set(found), key=lambda v: (-len(v), order[v]))
    return seen[:3]


def _tightest(hits, page_rect):
    """The cluster of hits worth showing, when they are scattered over the sheet.

    The same figure can appear in the schedule, in a dimension and in a note. A
    box round all of them is the whole drawing, so the hits are grouped and the
    fullest group wins.
    """
    if len(hits) < 2:
        return hits
    span = pymupdf.Rect(hits[0])
    for r in hits[1:]:
        span |= r
    if span.width < page_rect.width * 0.45 and span.height < page_rect.height * 0.45:
        return hits
    near = page_rect.height * 0.12
    groups: list[list] = []
    for r in sorted(hits, key=lambda r: (r.y0, r.x0)):
        for g in groups:
            if any(abs(r.y0 - h.y0) <= near and abs(r.x0 - h.x0) <= near * 2 for h in g):
                g.append(r)
                break
        else:
            groups.append([r])
    return max(groups, key=len)


def _png(pix, fmt: str = "png") -> str:
    """A picture small enough to live inside the page.

    Sixty sheets go in one file, so a thumbnail rendered at print resolution and
    shown at 150 px is most of a megabyte of nothing. Crops stay PNG - they are
    the evidence, and line art wants sharp edges.
    """
    data = pix.tobytes(fmt, jpg_quality=72) if fmt == "jpeg" else pix.tobytes(fmt)
    mime = "jpeg" if fmt == "jpeg" else "png"
    return f"data:image/{mime};base64," + base64.b64encode(data).decode()


def _crop_around(page, needles: list[str], marks: list[str] | None = None) -> str | None:
    """A picture of the part of the sheet a question is about.

    The numbers are searched for on the page rather than positioned from
    anything stored, so the crop can only ever show what the sheet actually
    carries. Nothing is found, nothing is drawn - a made-up location would be
    worse than no picture.
    """
    hits = []
    for n in needles:
        hits.extend(page.search_for(n))
        if len(hits) >= 12:
            break
    if not hits:
        return None
    hits = _tightest(hits, page.rect)
    x0 = min(r.x0 for r in hits) - CROP_PAD_PT
    y0 = min(r.y0 for r in hits) - CROP_PAD_PT
    x1 = max(r.x1 for r in hits) + CROP_PAD_PT
    y1 = max(r.y1 for r in hits) + CROP_PAD_PT
    clip = pymupdf.Rect(x0, y0, x1, y1) & page.rect
    if clip.is_empty or clip.width < 10 or clip.height < 10:
        return None
    shape = page.new_shape()
    for r in hits:
        shape.draw_rect(r + (-3, -3, 3, 3))
    shape.finish(color=(0.85, 0.1, 0.1), width=1.6)
    shape.commit(overlay=True)
    return _png(page.get_pixmap(dpi=CROP_DPI, clip=clip))


def _sheet_pictures(sheet: Sheet) -> dict:
    """Thumbnail plus one crop per open question, drawn once per sheet."""
    out = {"thumb": None, "crops": {}, "title_block": None}
    with pymupdf.open(sheet.pdf) as doc:
        page = doc[0]
        out["thumb"] = _png(page.get_pixmap(dpi=THUMB_DPI), "jpeg")
        for q in sheet.conflicts:
            page = pymupdf.open(sheet.pdf)[0]        # fresh: crops draw on it
            out["crops"][q["key"]] = _crop_around(page, _needles(q))
        for q in sheet.title_block:
            says = q.get("sheet_says")
            if says and str(says) not in ("None", "UNKNOWN"):
                page = pymupdf.open(sheet.pdf)[0]
                out["title_block"] = out["title_block"] or _crop_around(page, [str(says)])
    return out


def build(out_dir: Path, pdf_dir: Path, target: Path,
          job_name: str | None = None) -> Path:
    """Write the review page for a converted job."""
    sheets = load_job(Path(out_dir), Path(pdf_dir))
    if not sheets:
        raise ValueError(f"no converted drawings with a source PDF under {out_dir}")

    job_questions: dict[str, dict] = {}
    for s in sheets:
        for q in [*s.title_block, *s.notation]:
            job_questions.setdefault(q["key"], {**q, "sheets": []})
            job_questions[q["key"]]["sheets"].append(s.stem)

    pictures = {s.stem: _sheet_pictures(s) for s in sheets}
    tb_crop = next((p["title_block"] for p in pictures.values() if p["title_block"]), None)

    payload = {
        "job": job_name or Path(out_dir).name,
        "built_from": str(Path(out_dir).resolve()),
        "job_questions": [
            {"key": k, "asks": v["asks"], "sheet_says": v.get("sheet_says"),
             "subject": v.get("subject", "TITLE_BLOCK"),
             "options": v.get("options") or [],
             "sheets": len(v["sheets"])}
            for k, v in sorted(job_questions.items())
        ],
        "sheets": [
            {
                "stem": s.stem,
                "title": s.title,
                "thumb": pictures[s.stem]["thumb"],
                "blockers": len(s.evidence.get("blockers") or []),
                "conflicts": [
                    {"key": q["key"], "asks": q["asks"],
                     "options": q.get("options") or [],
                     "crop": pictures[s.stem]["crops"].get(q["key"])}
                    for q in s.conflicts
                ],
            }
            for s in sheets
        ],
        "title_block_crop": tb_crop,
    }
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_PAGE.replace("__DATA__", json.dumps(payload)), encoding="utf-8")
    return target


_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Fabrication review</title>
<style>
  :root{
    --bg:#f6f6f4; --panel:#fff; --ink:#1c1c1a; --muted:#6a6a64;
    --line:#dedbd4; --accent:#8a3324; --ok:#2f6b4f; --warn:#8a6d939;
  }
  @media (prefers-color-scheme:dark){:root:not([data-theme="light"]){
    --bg:#16161a; --panel:#1f1f24; --ink:#eceae4; --muted:#9a978e;
    --line:#32323a; --accent:#e0714f; --ok:#6fbf95;
  }}
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--ink);
       font:15px/1.5 ui-sans-serif,-apple-system,Segoe UI,Roboto,sans-serif}
  .wrap{max-width:1100px;margin:0 auto;padding:24px 16px 96px}
  h1{font-size:22px;margin:0 0 4px} h2{font-size:17px;margin:32px 0 10px}
  .sub{color:var(--muted);font-size:13px;margin-bottom:20px}
  .card{background:var(--panel);border:1px solid var(--line);border-radius:10px;
        padding:16px;margin-bottom:14px}
  .q{font-weight:600;margin-bottom:6px}
  .asks{color:var(--muted);font-size:13px;margin-bottom:12px}
  img.crop{max-width:100%;border:1px solid var(--line);border-radius:6px;
           background:#fff;display:block;margin:0 0 12px}
  .nocrop{color:var(--muted);font-size:12px;font-style:italic;margin-bottom:12px}
  label{display:block;font-size:12px;color:var(--muted);margin:8px 0 3px}
  input,select,textarea{width:100%;padding:8px 10px;border:1px solid var(--line);
    border-radius:6px;background:var(--bg);color:var(--ink);font:inherit}
  .row{display:flex;gap:12px;flex-wrap:wrap}.row>*{flex:1 1 200px}
  .sheet{display:flex;gap:14px;align-items:flex-start}
  .sheet img.thumb{width:150px;border:1px solid var(--line);border-radius:6px;background:#fff}
  .pill{display:inline-block;font-size:11px;padding:2px 8px;border-radius:99px;
        border:1px solid var(--line);color:var(--muted);margin-left:6px}
  .done{color:var(--ok);font-weight:600}
  .bar{position:fixed;left:0;right:0;bottom:0;background:var(--panel);
       border-top:1px solid var(--line);padding:12px 16px;display:flex;gap:12px;
       align-items:center;justify-content:center}
  button{background:var(--accent);color:#fff;border:0;border-radius:8px;
         padding:10px 18px;font:inherit;font-weight:600;cursor:pointer}
  button.ghost{background:transparent;color:var(--ink);border:1px solid var(--line)}
  .count{color:var(--muted);font-size:13px}
  @media(max-width:620px){.sheet{flex-direction:column}.sheet img.thumb{width:100%}}
</style></head><body><div class="wrap">
<h1 id="job"></h1>
<div class="sub" id="sub"></div>
<div id="body"></div>
</div>
<div class="bar">
  <span class="count" id="count"></span>
  <input id="who" placeholder="your name" style="max-width:190px">
  <button id="save">Save decisions.json</button>
  <button class="ghost" id="clear">Clear</button>
</div>
<script>
const DATA = __DATA__;
const answers = {};
const esc = s => String(s ?? "");

function field(id, label, opts, placeholder){
  const wrap = document.createElement("div");
  const l = document.createElement("label"); l.textContent = label; wrap.appendChild(l);
  let el;
  if (opts && opts.length){
    el = document.createElement("select");
    el.appendChild(new Option("— not answered —", ""));
    opts.forEach(o => el.appendChild(new Option(o.label, o.value)));
  } else {
    el = document.createElement("input");
    el.placeholder = placeholder || "";
  }
  el.addEventListener("input", () => { setAnswer(id, el.value); });
  wrap.appendChild(el);
  return wrap;
}

function setAnswer(id, value){
  if (value === "" || value == null) delete answers[id]; else answers[id] = value;
  render_count();
}

function why(id){
  const wrap = document.createElement("div");
  const l = document.createElement("label"); l.textContent = "why (kept with the answer)";
  const el = document.createElement("input");
  el.addEventListener("input", () => { answers[id + "::why"] = el.value; });
  wrap.append(l, el);
  return wrap;
}

function render(){
  document.getElementById("job").textContent = "Review — " + DATA.job;
  document.getElementById("sub").textContent =
    DATA.sheets.length + " drawings · built from " + DATA.built_from;
  const body = document.getElementById("body");

  if (DATA.job_questions.length){
    const h = document.createElement("h2");
    h.textContent = "Answer once for the whole job";
    body.appendChild(h);
    const card = document.createElement("div"); card.className = "card";
    if (DATA.title_block_crop){
      const img = document.createElement("img");
      img.className = "crop"; img.src = DATA.title_block_crop;
      img.alt = "the title block, with what the sheet says marked";
      card.appendChild(img);
    }
    const row = document.createElement("div"); row.className = "row";
    DATA.job_questions.forEach(q => {
      const id = (q.subject || "TITLE_BLOCK") + "|" + q.key + "|*";
      const says = q.sheet_says == null ? "nothing" : "\\u201c" + q.sheet_says + "\\u201d";
      const opts = (q.options || [])
        .filter(o => o.value !== null && o.value !== undefined)
        .map(o => ({label: String(o.value), value: String(o.value)}));
      const label = q.subject === "NOTATION"
        ? "“" + (q.sheet_says || q.key.split(":").pop()) +
          "” — what does this column hold? (" + q.sheets + " sheets)"
        : q.key.replace(/_/g, " ") + " — sheet says " + says +
          " (" + q.sheets + " sheets)";
      row.appendChild(field(id, label, opts));
    });
    card.appendChild(row);
    card.appendChild(why("TITLE_BLOCK|all|*"));
    body.appendChild(card);
  }

  const h2 = document.createElement("h2");
  h2.textContent = "Sheet by sheet";
  body.appendChild(h2);

  DATA.sheets.forEach(s => {
    const card = document.createElement("div"); card.className = "card";
    const head = document.createElement("div"); head.className = "sheet";
    const img = document.createElement("img");
    img.className = "thumb"; img.src = s.thumb; img.alt = s.title;
    const info = document.createElement("div");
    const t = document.createElement("div"); t.className = "q";
    t.textContent = s.title;
    const pill = document.createElement("span"); pill.className = "pill";
    pill.textContent = s.conflicts.length
      ? s.conflicts.length + " to answer" : "nothing open";
    t.appendChild(pill);
    info.appendChild(t);
    if (!s.conflicts.length){
      const d = document.createElement("div");
      d.className = "asks done"; d.textContent = "No conflict left on this sheet.";
      info.appendChild(d);
    }
    s.conflicts.forEach(c => {
      const q = document.createElement("div");
      const lab = document.createElement("div"); lab.className = "q";
      lab.textContent = c.key; q.appendChild(lab);
      const asks = document.createElement("div");
      asks.className = "asks"; asks.textContent = c.asks; q.appendChild(asks);
      if (c.crop){
        const ci = document.createElement("img");
        ci.className = "crop"; ci.src = c.crop;
        ci.alt = "the sheet, with the figures this asks about marked";
        q.appendChild(ci);
      } else {
        const n = document.createElement("div");
        n.className = "nocrop";
        n.textContent = "No picture: the figures could not be found on the sheet.";
        q.appendChild(n);
      }
      const opts = (c.options || [])
        .filter(o => o.value !== null && o.value !== undefined)
        .map(o => ({label: o.value + "  (" + (o.authority || "?") + ")",
                    value: String(o.value)}));
      q.appendChild(field("CONFLICT|" + c.key + "|" + s.stem,
                          "which value governs", opts, "or type a value"));
      q.appendChild(why("CONFLICT|" + c.key + "|" + s.stem));
      info.appendChild(q);
    });
    head.append(img, info);
    card.appendChild(head);
    body.appendChild(card);
  });
  render_count();
}

function render_count(){
  const n = Object.keys(answers).filter(k => !k.endsWith("::why")).length;
  const open = DATA.job_questions.length +
               DATA.sheets.reduce((a, s) => a + s.conflicts.length, 0);
  document.getElementById("count").textContent = n + " of " + open + " answered";
}

document.getElementById("clear").addEventListener("click", () => {
  for (const k in answers) delete answers[k];
  document.querySelectorAll("input,select").forEach(e => { if (e.id !== "who") e.value = ""; });
  render_count();
});

document.getElementById("save").addEventListener("click", () => {
  const who = document.getElementById("who").value.trim();
  if (!who){ alert("Put your name in first — a decision nobody signed is worse than none."); return; }
  const now = new Date().toISOString().replace(/\\.\\d+Z$/, "+00:00");
  const out = [];
  let n = 0;
  for (const key in answers){
    if (key.endsWith("::why")) continue;
    const [subject, k, scope] = key.split("|");
    out.push({
      id: "d-" + String(++n).padStart(4, "0"),
      subject, key: k, value: answers[key],
      answered_by: who, answered_utc: now, scope,
      because: answers[key + "::why"] || answers["TITLE_BLOCK|all|*"] || null,
      asserted_over: null
    });
  }
  if (!out.length){ alert("Nothing answered yet."); return; }
  const blob = new Blob([JSON.stringify(
    {schema: "fabrication-decisions/1", written_utc: now, decisions: out},
    null, 2)], {type: "application/json"});
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "decisions.json";
  a.click();
  URL.revokeObjectURL(a.href);
});

render();
</script></body></html>
"""


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(
        description="Build the pictorial review page for a converted job.")
    ap.add_argument("out_dir", type=Path, help="A batch output folder.")
    ap.add_argument("--pdfs", type=Path, required=True,
                    help="Folder holding the source drawings.")
    ap.add_argument("--to", type=Path, default=None,
                    help="Where to write the page (default: <out_dir>/review.html).")
    ap.add_argument("--job", default=None, help="Name for the job.")
    args = ap.parse_args(argv)

    target = args.to or (args.out_dir / "review.html")
    written = build(args.out_dir, args.pdfs, target, job_name=args.job)
    sheets = load_job(Path(args.out_dir), Path(args.pdfs))
    open_q = sum(len(s.conflicts) for s in sheets)
    job_q = len({q["key"] for s in sheets for q in s.title_block})
    print(f"Sheets          : {len(sheets)}")
    print(f"Job questions   : {job_q}  (answered once for all of them)")
    print(f"Sheet conflicts : {open_q}")
    print(f"Review page     : {written}")
    print(f"Size            : {written.stat().st_size / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
