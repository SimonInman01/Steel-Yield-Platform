"""The load plan, drawn as a trailer seen from above.

A manifest tells you what is on the trailer. A plan view tells you whether it
fits, which is the question being asked - and on this job the answer is not the
one the weight suggests. Every load here runs out of room across the bed at
under a fifth of its payload, because lattice tower steel is long and light. A
table of kilogrammes would have hidden that; a drawing of the bed cannot.

Bundles are placed in lanes running the length of the bed, which is how long
steel actually travels. The placement is nominal and says so: it sizes the
picture and shows what competes for room. It is not a lashing plan, and nothing
here decides restraint, axle loading or centre of gravity.
"""

from __future__ import annotations

import html
import json
from pathlib import Path

from src.trailer import Plan

def to_svg(load, plan: Plan, width_px: int = 1080, pad: int = 34) -> str:
    """One trailer from above, true to scale in both directions."""
    # The load's own placement, not a second one computed here. Drawn from a
    # different algorithm than the one that packed it, the picture and the
    # percentage disagree - and the picture is the one a person believes.
    placed, used_width = load.placement(plan.bed_length_mm)
    scale = (width_px - 2 * pad) / plan.bed_length_mm
    deep = max(plan.bed_width_mm, used_width)
    height = int(deep * scale) + 2 * pad + 20

    out = [f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {width_px} "
           f"{height}' width='100%' class='bed'>"]
    # the bed itself
    out.append(f"<rect class='deck' x='{pad}' y='{pad}' "
               f"width='{plan.bed_length_mm * scale:.1f}' "
               f"height='{plan.bed_width_mm * scale:.1f}'/>")
    out.append(f"<text class='bedlabel' x='{pad}' y='{pad - 9}'>"
               f"{plan.bed_length_mm / 1000:g} m x "
               f"{plan.bed_width_mm / 1000:g} m bed</text>")

    for item in placed:
        b, lane = item["b"], item["lane"]
        x = pad + item["x"] * scale
        y = pad + lane["y"] * scale
        w = b.length_mm * scale
        h = max(b.width_mm * scale, 3.0)
        over = lane["y"] + b.width_mm > plan.bed_width_mm
        out.append(
            f"<g class='bundle{' over' if over else ''}' "
            f"data-section='{html.escape(b.section)}'>"
            f"<rect x='{x:.1f}' y='{y:.1f}' width='{w:.1f}' height='{h:.1f}'/>"
            f"<title>{html.escape(b.section)} x{b.pieces}  "
            f"{b.length_mm:,.0f} mm  {b.kg:,.0f} kg</title></g>")
        if w > 58 and h > 9:
            out.append(f"<text class='blabel' x='{x + 5:.1f}' "
                       f"y='{y + h / 2 + 3.5:.1f}'>{html.escape(b.section)}"
                       f" &#215;{b.pieces}</text>")

    # a scale along the bottom, so a length can be read off
    base = pad + max(plan.bed_width_mm, used_width) * scale
    step = 2000.0
    x = 0.0
    while x <= plan.bed_length_mm + 1:
        px = pad + x * scale
        out.append(f"<line class='tick' x1='{px:.1f}' y1='{base:.1f}' "
                   f"x2='{px:.1f}' y2='{base + 5:.1f}'/>"
                   f"<text class='ticklabel' x='{px:.1f}' y='{base + 15:.1f}'>"
                   f"{x / 1000:g}m</text>")
        x += step
    out.append("</svg>")
    return "".join(out)


_CSS = """
:root{--bg:#f7f7f5;--ink:#1a1a18;--line:#c9c7c0;--pick:#c8102e;--soft:#6b6862;
--panel:#fff;--warn:#7a4f00;--warnbg:#fdf3e0;--ok:#1d6b3f;--okbg:#e8f4ec;
--fill:#dfe3e6}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){
--bg:#16171a;--ink:#e9e8e4;--line:#3a3c41;--pick:#ff6b80;--soft:#9a978f;
--panel:#1e2024;--warn:#e3b457;--warnbg:#2a2415;--ok:#6fd398;--okbg:#14261b;
--fill:#2b3037}}
:root[data-theme="dark"]{--bg:#16171a;--ink:#e9e8e4;--line:#3a3c41;
--pick:#ff6b80;--soft:#9a978f;--panel:#1e2024;--warn:#e3b457;--warnbg:#2a2415;
--ok:#6fd398;--okbg:#14261b;--fill:#2b3037}
*{box-sizing:border-box}
body{margin:0;padding:0 16px 40px;background:var(--bg);color:var(--ink);
font:14px/1.55 ui-sans-serif,-apple-system,"Segoe UI",system-ui,sans-serif}
.page{max-width:1160px;margin:0 auto}
header{padding:16px 0;border-bottom:1px solid var(--line);margin-bottom:16px}
h1{font-size:17px;margin:0 0 4px;font-weight:650}
.sub{color:var(--soft);font-size:12.5px}
h2{font-size:12px;text-transform:uppercase;letter-spacing:.06em;
color:var(--soft);margin:26px 0 8px;font-weight:650}
.note{background:var(--warnbg);color:var(--warn);border-radius:4px;
padding:11px 13px;margin:12px 0;font-size:13px}
.note b{display:block;margin-bottom:2px}
.assume{background:var(--panel);border:1px solid var(--line);border-radius:4px;
padding:12px 14px;margin:12px 0;font-size:12.5px;color:var(--soft)}
.assume b{color:var(--ink)}
.assume ul{margin:6px 0 0;padding-left:18px}
.load{background:var(--panel);border:1px solid var(--line);border-radius:5px;
padding:14px 16px;margin:14px 0}
.load h3{margin:0 0 2px;font-size:15px;font-weight:650}
.gauge{display:flex;gap:18px;flex-wrap:wrap;margin:8px 0 12px;
font-variant-numeric:tabular-nums;font-size:13px}
.gauge div{min-width:130px}
.gauge span{display:block;color:var(--soft);font-size:11px;
text-transform:uppercase;letter-spacing:.05em}
.gauge b{font-size:16px;font-weight:650}
.bar{height:7px;border-radius:4px;background:var(--fill);overflow:hidden;
margin-top:4px}
.bar i{display:block;height:100%;background:var(--ok)}
.bar i.tight{background:var(--warn)}
.bar i.full{background:var(--pick)}
svg.bed{background:var(--bg);border:1px solid var(--line);border-radius:3px;
display:block;margin:6px 0}
.deck{fill:none;stroke:var(--ink);stroke-width:1.4;stroke-dasharray:6 3}
.bundle rect{fill:var(--fill);stroke:var(--ink);stroke-width:1}
.bundle.over rect{stroke:var(--pick);stroke-width:2;fill:none}
.blabel{fill:var(--ink);font:10px ui-monospace,monospace;pointer-events:none}
.bedlabel{fill:var(--soft);font:11px ui-monospace,monospace}
.tick{stroke:var(--soft);stroke-width:1}
.ticklabel{fill:var(--soft);font:9.5px ui-monospace,monospace;
text-anchor:middle}
table{border-collapse:collapse;width:100%;font-size:13px;
font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:5px 10px 5px 0;border-bottom:1px solid var(--line)}
th{color:var(--soft);font-weight:600;font-size:11.5px;text-transform:uppercase;
letter-spacing:.04em}
td.n{text-align:right}
.flag{color:var(--warn);font-size:12px}
"""


def build(plan: Plan, title: str, weighed: dict) -> str:
    """The whole load plan as one page."""
    deck = plan.bed_length_mm * plan.bed_width_mm
    loads = []
    for l in plan.loads:
        wpc = l.kg / plan.payload_kg * 100
        # Across the bed, not area: bundles of different lengths sharing a
        # lane leave the space past the shortest unusable, so a trailer is
        # full across its width at two thirds of its area.
        used = l.width_used_mm(plan.bed_length_mm)
        dpc = used / plan.bed_width_mm * 100
        area = l.deck_used_mm2 / deck * 100
        binding = "width across the bed" if dpc >= wpc else "weight"
        cls = lambda v: "full" if v >= 99 else ("tight" if v >= 80 else "")
        rows = "".join(
            f"<tr><td>{html.escape(b.section)}</td>"
            f"<td class='n'>{b.pieces}</td>"
            f"<td class='n'>{b.length_mm:,.0f}</td>"
            f"<td class='n'>{b.kg:,.0f}</td>"
            f"<td>{html.escape(', '.join(sorted(set(b.marks))[:6]))}</td></tr>"
            for b in sorted(l.bundles, key=lambda b: -b.kg))
        loads.append(f"""
<div class="load">
  <h3>Load {l.number}</h3>
  <p class="sub">{l.pieces} pieces &#183; longest {l.longest_mm:,.0f} mm
     &#183; <b>{binding}</b> is what fills this trailer
     {'&#183; <span class="flag">carries a provisional mass</span>' if l.provisional else ''}</p>
  <div class="gauge">
    <div><span>weight</span><b>{l.kg:,.0f} kg</b>
      <div class="bar"><i class="{cls(wpc)}" style="width:{min(wpc,100):.0f}%"></i></div>
      <span>{wpc:.0f}% of {plan.payload_kg:,.0f} kg</span></div>
    <div><span>width used</span><b>{used:,.0f} mm</b>
      <div class="bar"><i class="{cls(dpc)}" style="width:{min(dpc,100):.0f}%"></i></div>
      <span>{dpc:.0f}% of {plan.bed_width_mm:,.0f} mm &#183; {area:.0f}% by area</span></div>
  </div>
  {to_svg(l, plan)}
  <table><thead><tr><th>section</th><th class="n">pieces</th>
    <th class="n">length mm</th><th class="n">kg</th><th>marks</th></tr></thead>
    <tbody>{rows}</tbody></table>
</div>""")

    warn = ""
    if plan.over_length:
        warn += ("<div class='note'><b>Will not fit on this trailer.</b>" +
                 "".join(f"<div>{html.escape(b.section)} &#215;{b.pieces} at "
                         f"{b.length_mm:,.0f} mm against a "
                         f"{plan.bed_length_mm:,.0f} mm bed</div>"
                         for b in plan.over_length) + "</div>")
    if plan.unweighed:
        warn += ("<div class='note'><b>Not weighed, so not loaded.</b>"
                 "These pieces have no mass in the catalogue and are missing "
                 "from every load below: "
                 + html.escape(", ".join(plan.unweighed)) + "</div>")
    if weighed.get("provisional"):
        marks = ", ".join(sorted({p.identity for p in weighed["provisional"]}))
        warn += (f"<div class='note'><b>A mass here is provisional.</b>"
                 f"{html.escape(marks)} uses a section that is not in "
                 f"EN 10056-1. The figure is a GOST 8509 value recalled and "
                 f"corroborated against the section formula, not read from a "
                 f"supplier's table - confirm it before anyone loads to it."
                 f"</div>")

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)} load plan</title>
<style>{_CSS}</style></head><body><div class="page">
<header>
  <h1>{html.escape(title)} &#183; trailer loads</h1>
  <p class="sub">{plan.total_kg:,.0f} kg over {len(plan.loads)} trailer(s)
     &#183; nominal plan, not a lashing calculation</p>
</header>
{warn}
<div class="assume">
  <b>What this assumes.</b> Every one of these is a default, not a fact about
  this job - change them and the plan changes.
  <ul>
    <li>Bed {plan.bed_length_mm/1000:g} m &#215; {plan.bed_width_mm/1000:g} m,
        payload {plan.payload_kg:,.0f} kg &#8212; a standard articulated flatbed</li>
    <li>Pieces within 250 mm of each other in length are bundled together</li>
    <li>Bundles lie along the bed in lanes; placement is nominal and sizes the
        picture rather than instructing a loader</li>
    <li>Plate weights come from the outline read off the drawing, so a mitred
        plate is weighed as cut and not as its blank</li>
  </ul>
  It does <b>not</b> decide restraint, axle loading or centre of gravity.
</div>
<h2>The loads</h2>
{''.join(loads)}
</div></body></html>"""


def write(plan: Plan, title: str, weighed: dict, out: str | Path) -> Path:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build(plan, title, weighed), encoding="utf-8")
    return out
