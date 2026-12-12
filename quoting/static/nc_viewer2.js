/* SteelYield NC viewer: one DSTV NC1 part, drawn to check by eye before it is released.

   SYNC.mount(el, part) fills el with
   - the section at true scale, with its root (or corner) radii and the faces named on it;
   - each face as a strip along the bar, with where the flanges and the web sit on that face and the radius zones
     beside them, the cut outline (AK), cut-outs (IK) and holes (BO);
   - holes that land on a flange, the web or in a radius zone flagged, since a drill cannot sit there;
   - zoom (wheel), pan (drag), Fit / Start / Finish / 1:1, kept in step across every face, and the x, y under the
     pointer read out in mm.
   Reads the contours with ncGeometry() from nc_viewer.js, which must load first. part is the /api/quotes/../nc/.. view:
   mark, name, code (DSTV item 7: I, U, L, M, RO, B...), grade, qty, length, h, b, tw, tf, r, angles, raw (the NC text). */
const SYNC = (() => {
  const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
  const f1 = v => (Math.round(+v * 10) / 10).toLocaleString(undefined, {maximumFractionDigits: 1});
  const FACE = {v: "Web, front (v)", h: "Web, back (h)", o: "Top flange (o)", u: "Bottom flange (u)"};
  const CSS = `.sync{--s-ink:var(--ink,#1a1a1a);--s-navy:#173A5E;--s-fill:#e6edf4;--s-band:#c9d4df;--s-rad:#f2e3c4;--s-bad:#C62828;--s-mut:var(--muted,#5a6373);--s-line:var(--line,#d9dde3);font-size:13px}
  .sync .chips{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 10px}.sync .chip2{background:#eef1f5;border-radius:999px;padding:3px 10px;font-size:12px}.sync .chip2 b{font-weight:700}
  .sync .chip2.bad{background:#fbe6e6;color:var(--s-bad)}
  .sync .top{display:grid;grid-template-columns:220px 1fr;gap:16px;align-items:start}
  .sync .sec{border:1px solid var(--s-line);border-radius:8px;padding:8px;background:#fff}.sync .sec svg{display:block;margin:auto}
  .sync .bar{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:0 0 6px}.sync .bar button{border:1px solid var(--s-line);background:#fff;border-radius:6px;padding:4px 10px;font:inherit;font-size:12px;cursor:pointer;color:var(--s-navy)}
  .sync .bar button:hover{background:#eef1f5}.sync .bar .rd{margin-left:auto;font-variant-numeric:tabular-nums;color:var(--s-mut);font-size:12px;min-width:170px;text-align:right}
  .sync .face{border:1px solid var(--s-line);border-radius:8px;background:#fff;margin:0 0 8px;overflow:hidden}
  .sync .face .ft{display:flex;justify-content:space-between;gap:8px;padding:5px 10px;border-bottom:1px solid var(--s-line);background:#f7f9fb;font-size:12px}
  .sync .face svg{display:block;width:100%;cursor:grab;touch-action:none;user-select:none}.sync .face svg.drag{cursor:grabbing}
  .sync .key{display:flex;flex-wrap:wrap;gap:12px;font-size:11.5px;color:var(--s-mut);margin:2px 0 8px}.sync .key i{display:inline-block;width:14px;height:10px;border:1px solid #9aa7b4;margin-right:4px;vertical-align:-1px}
  .sync table.ht{border-collapse:collapse;font-size:12px;width:100%}.sync table.ht td,.sync table.ht th{padding:3px 8px;border-bottom:1px solid var(--s-line);text-align:left;font-variant-numeric:tabular-nums}
  .sync table.ht tr.bad td{color:var(--s-bad)}`;

  /* The DSTV shape code, from item 7 or, where the reader left it out, from the section's name. */
  const shape = p => { const c = String(p.code || "").toUpperCase(); if (c) return c;
    const n = String(p.name || "").toUpperCase().replace(/\s+/g, "");
    if (/^(W|S|M|HP|UB|UC|UBP|HE[ABM]?|IPE|IPN|HD|HL|WB|WC|UKB|UKC)\d/.test(n)) return "I";
    if (/^(C|MC|PFC|UPN|UPE|U|TFC)\d/.test(n)) return "U";
    if (/^(L|RSA|EA|UA|LE|LU)\d/.test(n)) return "L";
    if (/^(HSS|SHS|RHS|CF?RHS|CF?SHS)\d/.test(n) && n.split(/X|\*/).length > 2) return "M";
    if (/^(HSS|CHS|PIPE|CF?CHS|TUBE|ROR)\d?/.test(n)) return "RO";
    if (/^(PL|FL|FLT|PLATE)\d/.test(n)) return "B";
    return ""; };
  /* -- the section, at true scale, with its radii ------------------------------------------------------------- */
  const arc = (cx, cy, r, a0, a1, n = 8) => Array.from({length: n + 1}, (_, i) => { const a = (a0 + (a1 - a0) * i / n) * Math.PI / 180; return [cx + r * Math.cos(a), cy + r * Math.sin(a)]; });
  const rrect = (x0, y0, x1, y1, r) => r <= 0 ? [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
    : [...arc(x1 - r, y0 + r, r, -90, 0), ...arc(x1 - r, y1 - r, r, 0, 90), ...arc(x0 + r, y1 - r, r, 90, 180), ...arc(x0 + r, y0 + r, r, 180, 270)];
  function section(p) {
    const c = shape(p), h = +p.h || 0, b = +p.b || 0, tw = +p.tw || 0, tf = +p.tf || 0, t = tw || tf;
    const r = Math.max(0, Math.min(+p.r || 0, (h - 2 * tf) / 2 - 0.1, b / 2));
    if (!h || !b) return null;
    let rings = [], tags = [];
    if (c === "I" && tw && tf) {
      rings = [[[-b / 2, 0], [b / 2, 0], [b / 2, tf], ...arc(tw / 2 + r, tf + r, r, -90, -180), ...arc(tw / 2 + r, h - tf - r, r, 180, 90),
        [b / 2, h - tf], [b / 2, h], [-b / 2, h], [-b / 2, h - tf], ...arc(-tw / 2 - r, h - tf - r, r, 90, 0), ...arc(-tw / 2 - r, tf + r, r, 0, -90), [-b / 2, tf]]];
      tags = [["o", 0, h, 0, -1], ["u", 0, 0, 0, 1], ["v", tw / 2, h / 2, 1, 0], ["h", -tw / 2, h / 2, -1, 0]];
    } else if (c === "U" && tw && tf) {
      rings = [[[0, 0], [b, 0], [b, tf], ...arc(tw + r, tf + r, r, -90, -180), ...arc(tw + r, h - tf - r, r, 180, 90), [b, h - tf], [b, h], [0, h]]];
      tags = [["o", b / 2, h, 0, -1], ["u", b / 2, 0, 0, 1], ["v", 0, h / 2, -1, 0], ["h", tw, h / 2, 1, 0]];
    } else if (c === "L" && t) {
      const rl = Math.min(+p.r || 0, h - t, b - t);
      rings = [[[0, 0], [b, 0], [b, t], ...arc(t + rl, t + rl, rl, -90, -180), [t, h], [0, h]]];
      tags = [["v", 0, h / 2, -1, 0], ["u", b / 2, 0, 0, 1]];
    } else if (c === "M" && t) {
      const ro = +p.r || 2 * t;
      rings = [rrect(-b / 2, 0, b / 2, h, Math.min(ro, b / 2, h / 2)), rrect(-b / 2 + t, t, b / 2 - t, h - t, Math.max(0, Math.min(ro, b / 2, h / 2) - t))];
      tags = [["o", 0, h, 0, -1], ["u", 0, 0, 0, 1], ["v", b / 2, h / 2, 1, 0], ["h", -b / 2, h / 2, -1, 0]];
    } else if (c === "RO") {
      rings = [arc(0, h / 2, h / 2, 0, 360, 48)]; if (t) rings.push(arc(0, h / 2, h / 2 - t, 0, 360, 48));
    } else {
      rings = [[[-b / 2, 0], [b / 2, 0], [b / 2, h], [-b / 2, h]]]; tags = [["v", b / 2, h / 2, 1, 0]];
    }
    const xs = rings.flat().map(q => q[0]), x0 = Math.min(...xs), x1 = Math.max(...xs), box = 170, pad = 22;
    const k = Math.min((box - 2 * pad) / (x1 - x0), (box - 2 * pad) / h), ox = (box - (x1 - x0) * k) / 2 - x0 * k, oy = (box + h * k) / 2;
    const P = ([x, y]) => `${(ox + x * k).toFixed(2)},${(oy - y * k).toFixed(2)}`;
    const d = rings.map(rg => "M" + rg.map(P).join("L") + "Z").join("");
    const lab = tags.map(([f, x, y, dx, dy]) => { const [sx, sy] = P([x, y]).split(",").map(Number);
      return `<text x="${sx + dx * 13}" y="${sy + dy * 13 + 4}" text-anchor="middle" font-size="12" font-weight="700" fill="#173A5E">${f}</text>`; }).join("");
    const dims = [["h", h], ["b", b], ["tw", tw], ["tf", tf], ["r", +p.r || 0]].filter(([, v]) => v).map(([n, v]) => `${n} ${f1(v)}`).join(" · ");
    return `<svg viewBox="0 0 ${box} ${box}" width="${box}" height="${box}" role="img" aria-label="Section ${esc(p.name)}, ${esc(dims)}">
      <path d="${d}" fill="#e6edf4" stroke="#173A5E" stroke-width="1.5" fill-rule="evenodd" stroke-linejoin="round"/>${lab}</svg>
      <div style="text-align:center;font-size:12px;margin-top:4px"><b>${esc(p.name || "")}</b><div style="color:var(--s-mut)">${esc(dims)} mm</div></div>`;
  }

  /* -- where the flanges, the web and the radii sit on each face (y across the face, from its lower edge) ------- */
  function bands(p, f, W) {
    const c = shape(p), tw = +p.tw || 0, tf = +p.tf || 0, r = +p.r || 0, t = tw || tf, out = [];
    const add = (y0, y1, k, t) => { if (y1 > y0) out.push({y0, y1, k, t}); };
    if ((c === "I" || c === "U") && (f === "v" || f === "h") && tf) {
      add(0, tf, "flange", "flange"); add(W - tf, W, "flange", "flange");
      if (r) { add(tf, tf + r, "radius", `r ${f1(r)}`); add(W - tf - r, W - tf, "radius", `r ${f1(r)}`); }
    } else if (c === "I" && (f === "o" || f === "u") && tw) {
      const m = W / 2; add(m - tw / 2, m + tw / 2, "web", "web");
      if (r) { add(m - tw / 2 - r, m - tw / 2, "radius", ""); add(m + tw / 2, m + tw / 2 + r, "radius", `r ${f1(r)}`); }
    } else if (c === "U" && (f === "o" || f === "u") && tw) {
      add(0, tw, "web", "web"); if (r) add(tw, tw + r, "radius", `r ${f1(r)}`);
    } else if (c === "L" && t) {
      add(0, t, "web", "other leg"); if (r) add(t, t + r, "radius", `r ${f1(r)}`);
    } else if (c === "M" && t) {
      const ro = r || 2 * t; add(0, ro, "radius", "corner r"); add(W - ro, W, "radius", "corner r");
    }
    return out;
  }
  const WHERE = {flange: "on the flange", web: "on the web", radius: "in the root radius"};
  const holeZone = (b, bs) => { const hit = bs.find(z => b.y + b.d / 2 > z.y0 + 0.01 && b.y - b.d / 2 < z.y1 - 0.01); return hit ? WHERE[hit.k] : ""; };

  /* -- the viewer ---------------------------------------------------------------------------------------------- */
  function mount(el, p) {
    if (!document.getElementById("sync-css")) { const st = document.createElement("style"); st.id = "sync-css"; st.textContent = CSS; document.head.appendChild(st); }
    const g = p.raw ? ncGeometry(p.raw) : {ak: [], ik: [], bo: []};
    const akMaxX = g.ak.length ? Math.max(...g.ak.flatMap(a => a.pts.map(q => q[0]))) : 0;
    const L = +p.length || akMaxX || 0, ang = (a, b) => `${f1(+a || 0)}° / ${f1(+b || 0)}°`;
    const c = shape(p), plate = c === "B";
    const faceW = f => f === "v" || f === "h" ? (+p.faceH || +p.h || 0) : (+p.b || 0);
    const faces = ["v", "o", "u", "h"].filter(f => f === "v" || g.ak.some(a => a.face === f) || g.bo.some(b => b.face === f) || g.ik.some(a => a.face === f)
      || (!plate && (c === "I" || c === "U" || c === "M") && (f === "o" || f === "u")));
    const model = faces.map(f => {
      const ring = g.ak.find(a => a.face === f);
      const W = Math.max(ring ? Math.max(...ring.pts.map(q => q[1])) : 0, faceW(f), 10);
      const a1 = f === "v" ? (p.plane === "flange" ? 0 : p.tiltS) : (f === "o" || f === "u" ? p.flS : 0);
      const a2 = f === "v" ? (p.plane === "flange" ? 0 : p.tiltE) : (f === "o" || f === "u" ? p.flE : 0);
      let rings = g.ak.filter(a => a.face === f).map(a => a.pts), synth = false;
      if (!rings.length && (+a1 || +a2)) {        // no contour but cut angles in the header: the outline they give
        const t1 = Math.tan((+a1 || 0) * Math.PI / 180), t2 = Math.tan((+a2 || 0) * Math.PI / 180);
        const sS = y => t1 >= 0 ? y * t1 : (y - W) * t1, sE = y => t2 >= 0 ? (W - y) * t2 : -y * t2;
        rings = [[[sS(0), 0], [L - sE(0), 0], [L - sE(W), W], [sS(W), W]]]; synth = true;
      }
      if (!rings.length) rings = [[[0, 0], [L, 0], [L, W], [0, W]]];
      const bs = plate ? [] : bands(p, f, W);
      const holes = g.bo.filter(b => b.face === f).map(b => ({...b, zone: holeZone(b, bs)}));
      return {f, W, a1, a2, rings, inner: g.ik.filter(a => a.face === f).map(a => a.pts), holes, bs, synth};
    });
    const maxW = Math.max(...model.map(m => m.W));
    const bad = model.flatMap(m => m.holes.filter(h => h.zone).map(h => ({...h, f: m.f})));
    const all = model.flatMap(m => m.holes.map(h => ({...h, f: m.f})));
    const chip = (k, v, cls = "") => v === "" || v == null ? "" : `<span class="chip2 ${cls}">${esc(k)} <b>${esc(v)}</b></span>`;

    el.innerHTML = `<div class="sync">
      <div class="chips">${chip("Mark", p.mark)}${chip("Profile", [p.name, p.code].filter(Boolean).join(" · "))}${chip("Grade", p.grade)}${chip("Qty", p.qty)}
        ${chip("Length", L ? f1(L) + " mm" : "")}${chip("Web cut", ang(p.plane === "flange" ? 0 : p.tiltS, p.plane === "flange" ? 0 : p.tiltE))}${chip("Flange cut", ang(p.flS, p.flE))}
        ${chip("Holes", all.length)}${bad.length ? chip("Holes to check", bad.length, "bad") : ""}</div>
      <div class="top"><div class="sec">${section(p) || `<div style="color:var(--s-mut);font-size:12px">No section sizes.</div>`}</div>
      <div>${p.raw ? `<div class="bar" role="toolbar" aria-label="View">
          <button type="button" data-z="fit">Fit</button><button type="button" data-z="start">Start end</button><button type="button" data-z="finish">Finish end</button>
          <button type="button" data-z="true">1:1</button><button type="button" data-z="in" aria-label="Zoom in">+</button><button type="button" data-z="out" aria-label="Zoom out">−</button>
          <span class="rd" aria-live="off">Wheel to zoom, drag to pan</span></div>
        <div class="key"><span><i style="background:#e6edf4;border-color:#173A5E"></i>part</span><span><i style="background:#c9d4df"></i>flange / web behind the face</span>
          <span><i style="background:#f2e3c4"></i>root / corner radius</span><span><i style="border-radius:50%;border-color:#C62828"></i>hole to check</span></div>
        ${model.map((m, i) => `<div class="face"><div class="ft"><b>${FACE[m.f]}</b><span>${f1(m.W)} mm across · start ${f1(+m.a1 || 0)}° · end ${f1(+m.a2 || 0)}°${m.holes.length ? ` · ${m.holes.length} hole${m.holes.length > 1 ? "s" : ""}` : ""}${m.synth ? " · outline from the header angles" : ""}</span></div>
          <svg data-face="${i}" role="img" aria-label="${esc(FACE[m.f])}: outline, ${m.holes.length} holes"></svg></div>`).join("")}`
        : `<p style="color:var(--s-mut)">The NC text is not loaded for this piece, so only the section is shown.</p>`}</div></div>
      ${all.length ? `<details ${bad.length ? "open" : ""} style="margin-top:6px"><summary>${all.length} hole${all.length > 1 ? "s" : ""}${bad.length ? `, <b style="color:var(--s-bad)">${bad.length} to check</b>` : ""}</summary>
        <table class="ht"><thead><tr><th>Face</th><th>x mm</th><th>y mm</th><th>Ø mm</th><th>Check</th></tr></thead><tbody>
        ${all.slice(0, 300).map(h => `<tr class="${h.zone ? "bad" : ""}"><td>${h.f}</td><td>${f1(h.x)}</td><td>${f1(h.y)}</td><td>${f1(h.d)}</td><td>${h.zone ? esc(h.zone) : ""}</td></tr>`).join("")}</tbody></table>
        ${all.length > 300 ? `<small>first 300 shown</small>` : ""}</details>` : ""}</div>`;
    if (!p.raw || !L) return;

    /* one x range for every face, so they zoom and pan together */
    const svgs = [...el.querySelectorAll("svg[data-face]")], rd = el.querySelector(".rd");
    const PL = 44, PR = 78, PT = 20, PB = 24, ROW = 150;
    let x0 = -L * 0.01, x1 = L * 1.01;
    const plotH = m => Math.max(60, Math.round(ROW * m.W / maxW));
    const width = () => Math.max(320, (svgs[0] && svgs[0].clientWidth) || el.clientWidth || 900);
    const step = span => { const raw = span / 10, e = Math.pow(10, Math.floor(Math.log10(raw))); return [1, 2, 5, 10].map(k => k * e).find(s => s >= raw); };
    function draw() {
      const Wpx = width(), sx = (Wpx - PL - PR) / (x1 - x0);
      svgs.forEach(svg => {
        const m = model[svg.dataset.face], ph = plotH(m), Hpx = PT + ph + PB, sy = ph / m.W;
        const X = x => PL + (x - x0) * sx, Y = y => PT + ph - y * sy, pts = r => r.map(q => `${X(q[0]).toFixed(1)},${Y(q[1]).toFixed(1)}`).join(" ");
        const id = `sc${Math.random().toString(36).slice(2, 8)}`, st = step(x1 - x0);
        let s = `<defs><clipPath id="${id}"><rect x="${PL}" y="${PT - 14}" width="${Wpx - PL - PR}" height="${ph + 28}"/></clipPath>
          <pattern id="${id}h" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="6" height="6" fill="#c9d4df"/><line x1="0" y1="0" x2="0" y2="6" stroke="#9aa7b4" stroke-width="1.5"/></pattern></defs>`;
        s += `<g clip-path="url(#${id})">`;
        s += `<rect x="${X(0)}" y="${Y(m.W)}" width="${L * sx}" height="${m.W * sy}" fill="none" stroke="#9aa7b4" stroke-dasharray="5 4"/>`;
        m.rings.forEach((r, k) => { s += `<polygon points="${pts(r)}" fill="${k ? "#fff" : "#e6edf4"}" stroke="#173A5E" stroke-width="1.5" stroke-linejoin="round"/>`; });
        m.bs.forEach(z => { s += `<rect x="${X(0)}" y="${Y(z.y1)}" width="${L * sx}" height="${(z.y1 - z.y0) * sy}" fill="${z.k === "radius" ? "#f2e3c4" : `url(#${id}h)`}" opacity=".75"><title>${esc(z.k === "radius" ? `radius zone, y ${f1(z.y0)}–${f1(z.y1)} mm` : `${z.t} behind this face, y ${f1(z.y0)}–${f1(z.y1)} mm`)}</title></rect>`;
          [z.y0, z.y1].forEach(y => { s += `<line x1="${X(0)}" x2="${X(L)}" y1="${Y(y)}" y2="${Y(y)}" stroke="#7d8a99" stroke-width=".8" stroke-dasharray="${z.k === "radius" ? "3 3" : "none"}"/>`; }); });
        m.inner.forEach(r => { s += `<polygon points="${pts(r)}" fill="#fff" stroke="#173A5E" stroke-dasharray="4 3"/>`; });
        const vis = m.holes.filter(h => h.x + h.d / 2 >= x0 && h.x - h.d / 2 <= x1);
        vis.forEach(h => { const cx = X(h.x), cy = Y(h.y), rx = Math.max(1.5, h.d / 2 * sx), ry = Math.max(1.5, h.d / 2 * sy), col = h.zone ? "#C62828" : "#173A5E";
          s += `<g><title>Ø${f1(h.d)} at x ${f1(h.x)}, y ${f1(h.y)} mm${h.zone ? ` - ${h.zone}` : ""}</title><ellipse cx="${cx}" cy="${cy}" rx="${rx}" ry="${ry}" fill="#fff" stroke="${col}" stroke-width="${h.zone ? 2 : 1.4}"/>`
            + (rx > 4 ? `<path d="M${cx - rx * .6} ${cy}h${rx * 1.2}M${cx} ${cy - ry * .6}v${ry * 1.2}" stroke="${col}" stroke-width=".8"/>` : "") + `</g>`; });
        if (vis.length && vis.length <= 40) { const xsSeen = [...new Set(vis.map(h => Math.round(h.x * 10) / 10))];
          xsSeen.forEach(x => { s += `<text x="${X(x)}" y="${PT - 5}" text-anchor="middle" font-size="10" fill="#5a6373">${f1(x)}</text>`; }); }
        s += `</g>`;
        // what each band is, in the right margin, from the top down; one that would overlap the last is left to its tooltip
        let lastY = -99;
        [...m.bs].filter(z => z.t).sort((a, b) => b.y1 - a.y1).forEach(z => { const ty = Y((z.y0 + z.y1) / 2) + 3;
          if (ty - lastY < 11) return; lastY = ty;
          s += `<text x="${Wpx - PR + 6}" y="${ty}" font-size="10" fill="#5a6373">${esc(z.k === "radius" ? z.t : `${z.t} ${f1(z.y1 - z.y0)}`)}</text>`; });
        s += `<text x="${PL - 4}" y="${Y(0) + 3}" text-anchor="end" font-size="10" fill="#5a6373">0</text><text x="${PL - 4}" y="${Y(m.W) + 3}" text-anchor="end" font-size="10" fill="#5a6373">${f1(m.W)}</text>`;
        const t0 = Math.ceil(x0 / st) * st;
        for (let x = t0; x <= x1; x += st) { const px = X(x); if (px < PL - 1 || px > Wpx - PR + 1) continue;
          s += `<line x1="${px}" x2="${px}" y1="${Hpx - PB + 2}" y2="${Hpx - PB + 7}" stroke="#9aa7b4"/><text x="${px}" y="${Hpx - 5}" text-anchor="middle" font-size="10" fill="#5a6373">${f1(x)}</text>`; }
        s += `<line x1="${PL}" x2="${Wpx - PR}" y1="${Hpx - PB + 2}" y2="${Hpx - PB + 2}" stroke="#c3ccd6"/>`;
        s += `<line class="cx" x1="0" x2="0" y1="${PT - 10}" y2="${Hpx - PB}" stroke="#173A5E" stroke-width=".7" stroke-dasharray="2 3" visibility="hidden"/>`;
        svg.setAttribute("viewBox", `0 0 ${Wpx} ${Hpx}`); svg.setAttribute("height", Hpx); svg.innerHTML = s;
      });
    }
    const clamp = () => { const span = Math.min(Math.max(x1 - x0, 5), L * 1.5), mid = Math.min(Math.max((x0 + x1) / 2, 0), L); x0 = mid - span / 2; x1 = mid + span / 2; };
    const zoomAt = (fx, k) => { const xm = x0 + (x1 - x0) * fx; x0 = xm - (xm - x0) * k; x1 = xm + (x1 - xm) * k; clamp(); draw(); };
    const frac = (e, svg) => { const r = svg.getBoundingClientRect(), Wpx = width(); return Math.min(1, Math.max(0, ((e.clientX - r.left) * Wpx / r.width - PL) / (Wpx - PL - PR))); };
    el.querySelector(".bar")?.addEventListener("click", e => {
      const z = e.target.closest("[data-z]"); if (!z) return; const span = x1 - x0, near = Math.min(L, Math.max(maxW * 3, 400));
      ({fit: () => { x0 = -L * 0.01; x1 = L * 1.01; }, start: () => { x0 = -near * 0.03; x1 = near; }, finish: () => { x0 = L - near; x1 = L + near * 0.03; },
        true: () => { const m = model[0], sy = plotH(m) / m.W, sp = (width() - PL - PR) / sy, mid = (x0 + x1) / 2; x0 = mid - sp / 2; x1 = mid + sp / 2; },
        in: () => { x0 += span * 0.2; x1 -= span * 0.2; }, out: () => { x0 -= span * 0.3; x1 += span * 0.3; }})[z.dataset.z]();
      clamp(); draw();
    });
    svgs.forEach(svg => {
      const m = model[svg.dataset.face];
      svg.addEventListener("wheel", e => { e.preventDefault(); zoomAt(frac(e, svg), e.deltaY > 0 ? 1.2 : 1 / 1.2); }, {passive: false});
      let drag = null;
      svg.addEventListener("pointerdown", e => { drag = {x: e.clientX, x0, x1}; svg.setPointerCapture(e.pointerId); svg.classList.add("drag"); });
      svg.addEventListener("pointerup", () => { drag = null; svg.classList.remove("drag"); });
      svg.addEventListener("pointermove", e => {
        const r = svg.getBoundingClientRect(), Wpx = width(), k = Wpx / r.width, sx = (Wpx - PL - PR) / (x1 - x0);
        if (drag) { const dx = (e.clientX - drag.x) * k / sx; x0 = drag.x0 - dx; x1 = drag.x1 - dx; clamp(); draw(); return; }
        const px = (e.clientX - r.left) * k, py = (e.clientY - r.top) * k, ph = plotH(m), x = x0 + (px - PL) / sx, y = (PT + ph - py) * m.W / ph;
        svgs.forEach(o => { const l = o.querySelector(".cx"); if (l) { l.setAttribute("x1", px); l.setAttribute("x2", px); l.setAttribute("visibility", px >= PL ? "visible" : "hidden"); } });
        rd.textContent = px >= PL && x >= 0 && x <= L ? `${m.f}: x ${f1(x)} · y ${y >= 0 && y <= m.W ? f1(y) : "–"} mm` : "";
      });
      svg.addEventListener("pointerleave", () => { svgs.forEach(o => { const l = o.querySelector(".cx"); if (l) l.setAttribute("visibility", "hidden"); }); });
    });
    if (p.raw && L > 0) draw();
    if (window.ResizeObserver) { let w = width(); new ResizeObserver(() => { if (width() !== w) { w = width(); draw(); } }).observe(el); }
  }
  return {mount, section, bands, shape};
})();
