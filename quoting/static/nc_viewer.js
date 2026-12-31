/* NC viewer, from the bevel nest app (LinearNest v4.2.4, src/viewer.js), unchanged.
   Copied by tools/copy_nest_engine.sh: edit it there, not here. */
// ---- NC viewer: draws one NC part as SVG pictures so a BOM line can be checked by eye ----
// ncGeometry(raw)      reads the AK / IK contours and BO holes out of the NC text
// ncViewHTML(p, opts)  returns the HTML for the viewer: part data, the face pictures (full length plus a true-scale close-up
//                      of each end, where bevels, copes and snipes show) and the hole list.
// Faces: v = web (front), o = top flange, u = bottom flange, h = back. Coordinates are DSTV face coordinates: x along the
// bar from the start end, y up the face from its lower edge. The grey dashed box is the stock the part is cut from.
const NCV_BLOCKS = new Set(['ST', 'AK', 'IK', 'BO', 'SI', 'SC', 'PU', 'KO', 'KA', 'TO', 'UE', 'PR', 'KN', 'EN']);
function ncGeometry(raw) {
  const L = String(raw || '').split(/\r?\n/), out = { ak: [], ik: [], bo: [] }, num = s => (s.match(/-?\d*\.?\d+/g) || []).map(Number);
  for (let k = 0; k < L.length; k++) {
    const t = L[k].trim();
    if (t === 'AK' || t === 'IK') {
      const pts = []; let face = '';
      for (let j = k + 1; j < L.length && !NCV_BLOCKS.has(L[j].trim()); j++) {
        let s = L[j].trim(); if (!s) continue;
        if (!pts.length) { const m = s.match(/^([a-z])\s/i); if (m) { face = m[1].toLowerCase(); s = s.slice(1); } }
        const n = num(s); if (n.length >= 2) pts.push([n[0], n[1]]);
      }
      if (pts.length > 1 && face) out[t === 'AK' ? 'ak' : 'ik'].push({ face, pts });
    } else if (t === 'BO') {
      for (let j = k + 1; j < L.length && !NCV_BLOCKS.has(L[j].trim()); j++) {
        const s = L[j].trim(); if (!s) continue; const m = s.match(/^([a-z])\s/i); if (!m) continue;
        const n = num(s.slice(1)); if (n.length >= 3) out.bo.push({ face: m[1].toLowerCase(), x: n[0], y: n[1], d: n[2] });
      }
    }
  }
  return out;
}
const ncvEsc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const NCV_FACE = { v: 'Web face (v)', o: 'Top flange face (o)', u: 'Bottom flange face (u)', h: 'Back face (h)' };
// one face drawn between x0 and x1 (mm along the bar). pxW wide; pxH fixed (stretched in y) when stretch is true, else true scale.
function ncvFace(face, g, W, L, x0, x1, pxW, pxH, stretch) {
  const vw = x1 - x0, pad = Math.max(2, W * 0.04), vh = W + 2 * pad;
  const rings = g.ak.filter(a => a.face === face), inner = g.ik.filter(a => a.face === face), holes = g.bo.filter(b => b.face === face);
  const pts = r => r.pts.map(q => q[0].toFixed(2) + ',' + q[1].toFixed(2)).join(' ');
  const h = stretch ? pxH : Math.round(pxW * vh / vw);
  let s = `<svg viewBox="${x0} ${-pad} ${vw} ${vh}" width="${pxW}" height="${h}" preserveAspectRatio="${stretch ? 'none' : 'xMidYMid meet'}" style="background:var(--ncv-bg);border:1px solid var(--ncv-line);border-radius:4px;display:block">`;
  s += `<g transform="translate(0 ${W}) scale(1 -1)">`;
  s += `<rect x="0" y="0" width="${L}" height="${W}" fill="none" stroke="var(--ncv-mut)" stroke-dasharray="6 4" vector-effect="non-scaling-stroke"/>`;
  if (rings.length) rings.forEach((r, i) => { s += `<polygon points="${pts(r)}" fill="${i ? 'var(--ncv-bg)' : 'var(--ncv-fill)'}" stroke="var(--ncv-ink)" stroke-width="1.4" vector-effect="non-scaling-stroke" stroke-linejoin="round"/>`; });
  else s += `<rect x="0" y="0" width="${L}" height="${W}" fill="var(--ncv-fill)" stroke="var(--ncv-ink)" stroke-width="1.4" vector-effect="non-scaling-stroke"/>`;
  inner.forEach(r => { s += `<polygon points="${pts(r)}" fill="var(--ncv-bg)" stroke="var(--ncv-acc)" stroke-dasharray="4 3" vector-effect="non-scaling-stroke"/>`; });
  holes.forEach(b => { if (b.x + b.d / 2 >= x0 && b.x - b.d / 2 <= x1) s += `<ellipse cx="${b.x}" cy="${b.y}" rx="${b.d / 2}" ry="${b.d / 2}" fill="var(--ncv-bg)" stroke="var(--ncv-acc)" stroke-width="1.4" vector-effect="non-scaling-stroke"/>`; });
  return s + '</g></svg>';
}
function ncViewHTML(p, o = {}) {
  const row = (k, v) => v === '' || v == null ? '' : `<tr><td class="k">${ncvEsc(k)}</td><td>${ncvEsc(v)}</td></tr>`;
  const ang = (a, b) => `${(+a || 0).toFixed(1)}&deg; / ${(+b || 0).toFixed(1)}&deg;`;
  const L = p.length || 0, web = p.plane !== 'flange';
  let html = `<div class="ncv-top"><div class="ncv-shape">${o.shape || ''}</div><table class="ncv-info">`
    + row('Piece mark', p.mark) + row('File', p.file) + row('Project / phase', [p.order, p.phase].filter(Boolean).join(' / ')) + (p.lot ? row('Batch / group', p.lot) : '')
    + row('Profile (item 7)', p.name + ' · ' + p.code) + row('Grade / qty', p.grade + ' · ' + p.qty) + row('Length', L.toFixed(1) + ' mm')
    + row('h × b × tw × tf', [p.h, p.b, p.tw, p.tf].map(x => +x || 0).join(' × ') + (p.r ? ' · r ' + p.r : '')) + row('kg/m', p.kgm)
    + `<tr><td class="k">Web angles (start / end)</td><td>${ang(p.bevelS != null && web ? p.bevelS : p.tiltS, p.bevelE != null && web ? p.bevelE : p.tiltE)} <small>${ncvEsc(p.tiltSrc || '')}</small></td></tr>`
    + `<tr><td class="k">Flange angles (start / end)</td><td>${ang(p.flS, p.flE)}</td></tr>`
    + (o.feats ? `<tr><td class="k">Features</td><td>${o.feats}</td></tr>` : '') + `</table></div>`;
  if (!p.raw) return html + '<p class="ncv-note">The NC text is not loaded for this piece (the nest was reopened from the archive). Load the NC files again to see the contours and holes.</p>';
  const g = ncGeometry(p.raw);
  const facesSeen = ['v', 'o', 'u', 'h'].filter(f => f === 'v' || g.ak.some(a => a.face === f) || g.bo.some(b => b.face === f) || g.ik.some(a => a.face === f));
  for (const f of facesSeen) {
    const ring = g.ak.find(a => a.face === f), wDim = f === 'v' || f === 'h' ? (p.faceH || p.h || 0) : (p.b || 0);
    let W = ring ? Math.max(...ring.pts.map(q => q[1])) : wDim; W = Math.max(W, wDim, 10);
    const a1 = f === 'v' ? (web ? p.tiltS : 0) : (f === 'o' || f === 'u' ? p.flS : 0), a2 = f === 'v' ? (web ? p.tiltE : 0) : (f === 'o' || f === 'u' ? p.flE : 0);
    let synth = null;   // no AK contour but a cut angle in the header: draw the outline the angles give
    if (!ring && (+a1 || +a2)) { const t1 = Math.tan((+a1 || 0) * Math.PI / 180), t2 = Math.tan((+a2 || 0) * Math.PI / 180), sS = y => t1 >= 0 ? y * t1 : (y - W) * t1, sE = y => t2 >= 0 ? (W - y) * t2 : -y * t2;
      synth = { face: f, pts: [[sS(0), 0], [L - sE(0), 0], [L - sE(W), W], [sS(W), W]] }; g.ak.push(synth); }
    const nh = g.bo.filter(b => b.face === f).length, dev = f === 'v' && (p.devS || p.devE) ? ' · cope / snipe on the end' : '';
    html += `<div class="ncv-face"><div class="ncv-t"><b>${NCV_FACE[f]}</b> &mdash; start ${(+a1 || 0).toFixed(1)}&deg; &middot; end ${(+a2 || 0).toFixed(1)}&deg;${nh ? ' &middot; ' + nh + ' hole' + (nh > 1 ? 's' : '') : ''}${ring ? '' : synth ? ' &middot; outline from the header angles (no AK contour)' : ' &middot; plain rectangle (no AK contour)'}${dev}</div>`;
    html += ncvFace(f, g, W, L, 0, L, 560, 70, true) + '<div class="ncv-sm">full length (height stretched)</div>';
    const win = Math.min(450, L), sc = Math.min(270 / win, 200 / (W * 1.08)), pw = Math.round(win * sc);
    html += `<div class="ncv-ends"><div>${ncvFace(f, g, W, L, 0, win, pw, 0, false)}<div class="ncv-sm">start end, true scale (${Math.round(win)} mm)</div></div><div>${ncvFace(f, g, W, L, L - win, L, pw, 0, false)}<div class="ncv-sm">finish end, true scale</div></div></div></div>`;
  }
  if (g.bo.length) html += `<details><summary>${g.bo.length} hole(s) &mdash; face, x, y, diameter</summary><table class="ncv-info">${g.bo.slice(0, 80).map(b => `<tr><td class="k">${b.face}</td><td>x ${b.x} &middot; y ${b.y} &middot; &oslash;${b.d}</td></tr>`).join('')}</table>${g.bo.length > 80 ? '<small>first 80 shown</small>' : ''}</details>`;
  return html;
}
// styles for the viewer, shared by the floating panel and the separate window
const NCV_CSS = ':root{--ncv-bg:#fff;--ncv-ink:#1c2430;--ncv-mut:#8a96a6;--ncv-line:#d7dde6;--ncv-fill:#cfe0f5;--ncv-acc:#d9531e;--ncv-card:#f5f7fa}@media(prefers-color-scheme:dark){:root{--ncv-bg:#161b22;--ncv-ink:#e6ebf2;--ncv-mut:#7d8896;--ncv-line:#2c3542;--ncv-fill:#2c4a72;--ncv-acc:#ff8a5c;--ncv-card:#1d242d}}'
  + '.ncv-top{display:flex;gap:10px;align-items:flex-start;margin-bottom:8px}.ncv-shape{flex:none}.ncv-info{border-collapse:collapse;font-size:12px}.ncv-info td{padding:1px 8px 1px 0;vertical-align:top}.ncv-info td.k{color:var(--ncv-mut);white-space:nowrap}'
  + '.ncv-face{margin:10px 0}.ncv-t{font-size:12px;margin-bottom:3px}.ncv-sm{font-size:10.5px;color:var(--ncv-mut);margin:2px 0 4px}.ncv-ends{display:flex;gap:10px;flex-wrap:wrap}.ncv-note{font-size:12px;color:var(--ncv-mut)}details{font-size:12px}';


