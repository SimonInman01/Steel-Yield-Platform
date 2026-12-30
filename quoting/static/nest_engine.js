/* Linear Nest engine, from the bevel nest app (LinearNest v4.2.4, src/nest.js), unchanged.
   Copied by tools/copy_nest_engine.sh: edit it there, not here. NC_GROUP is from its src/names.js. */
const NC_GROUP = { I:'I / H section', U:'Channel', RO:'Circular hollow', L:'Angle', T:'Tee', M:'Rectangular / square hollow', RU:'Round bar', B:'Flat bar' };
// ---- Linear (1D) nesting with bevel/clamp geometry (Saw_Clamp_Filler_Gap_Method.md) ----
const NC_GROUP_ = NC_GROUP;

// ---------------------------------------------------------------------------------------------------------------------
// MODEL
//   One bar is a sequence of parts cut front to back:  [clear cut][part][gap][part]...[part][final kerf][tail].
//   All distances are mm and measured along the bar from its lead end. Angles are degrees, signed "top further along"
//   (positive = the top edge of the cut is further along the bar than the bottom). A part has a start end and an end end;
//   when a part is turned end-for-end (flip) the two ends swap places and keep their sign.
//   A cut angle is in ONE plane per part: the web plane (tiltS/tiltE) or, for flange-mitred parts, the flange plane
//   (plane === 'flange', the angle is then across the flange width b instead of the web depth).
//   Geometry (gap between two parts, clamp clearance, minimum piece) follows Saw_Clamp_Filler_Gap_Method.md.
// DEFAULTS: every setting the engine reads. The UI keeps machine/supply in the browser and merges them over these.
//   machine  : saw and clamp geometry (kerf, clear cut, clamp distance, angle limits, rollers)
//   supply   : stockist standard lengths per family, mill range, premium lengths, remnant rules, price
//   rules (all off by default except flip_parts):
//     block_mode   nest on longest-point lengths, ignore bevels and snipes (false = bevel basis)
//     flip_parts   allow a part to be turned end-for-end
//     pair_mitres  angled ends within pair_tol degrees share one cut; partner parts are placed next to each other
//     mix_planes   nest flange-plane cuts together with web-plane cuts; a bar never mixes the two planes
//     tack_small / run_min / group_small   parts shorter than run_min travel stitch-joined to a neighbour (a "run"
//                  of at least run_min); group_small clusters the small parts on as few bars as possible
//     square_front the first part on a bar starts with a square cut (no trim cut before the bevel)
//     long_pos     the longest part on a bar sits at the 'front', 'back' or 'either' end
//     phase_mode   'off' | 'strict' (never mix phases on a bar) | 'prefer' (phase-pure except each phase's emptiest bar)
//     no_drill_m   hollow (M) parts with holes in the bottom face are not nested (no drilling capacity)
// ---------------------------------------------------------------------------------------------------------------------
const DEFAULTS = () => ({
  machine: { feed: 'L2R', measuring: 'gripper_truck', cut_width: 3, clear_cut: 45, clamp_distance: 80, max_cw: 45, max_ccw: 60,
    min_angle: 0, max_clamp_open: 1270, roller_dia: 56, clamp_width: 220, clamp_axis: 200, roller_y: 'unknown', wheel_to_blade: 0,
    xlimit_form: 'explicit', min_piece_override: null },
  supply: { mode: 'stock',                       // 'stock' = stockist standard lengths, 'mill' = order to length
    stock: { hollow: [7500, 15300], angle: [6000, 12000], flat: [6000, 12000], open: [6000, 8500, 12200, 15300, 18500], bar: [6000, 12000] },
    mill: { min: 6000, max: 18000, step: 100 },
    premium: [{ profile: '*', length: 15500, supplier: 'Ranham', premium_gbp_t: 35, on: true }],   // {profile:'*'|pattern, length, supplier, premium_gbp_t, on}
    remnant_min: 2000,                           // setup: drop >= this is a reusable remnant (all catalogue items)
    remnant_by_code: { I: 2000, L: 500, U: 2000, M: 2000, RU: 2000, T: 2000, B: 500 },   // per NC section type
    rack: [], rack_live: false,                  // remnant rack = input stock PLACEHOLDER, not used by the nest
    remnant_rules: [] },                         // per-profile overrides {profile:'pattern*', min}                         // drop >= this is a reusable remnant, else scrap
  price: { base_gbp_t: 900, placeholder: true },
  combine_grades: false, force_square: false, pair_mitres: false, pair_tol: 0.25, mix_planes: false, phase_mode: 'off', long_pos: 'off', tack_small: false, group_small: false, run_min: 1500, square_front: false, no_drill_m: false, block_mode: false, flip_parts: true, seed: 1, effort: 1,
  split_halves: false, split_len_tol: 1, split_ang_tol: 0.1,   // 2:1 haunch / split-tee nesting (access code HN_ON_DD)
});
// Catalogue section group -> stock-length family used to pick the standard bar lengths.
const FAMILY = g => /hollow/i.test(g) ? 'hollow' : g === 'Angle' ? 'angle' : g === 'Flat bar' ? 'flat' : /bar/i.test(g) ? 'bar' : 'open';
const rad = d => d * Math.PI / 180;
const GRADE_Y = g => { const m = /(\d{2,3})(?!.*\d)/.exec(g || ''); return m ? +m[1] : 0; };

// Shortest piece the saw can cut: clamp-to-blade distance + kerf (gripper truck) or wheel-to-blade (measuring wheels); can be overridden.
function minPiece(m) {
  if (m.min_piece_override != null && m.min_piece_override !== '') return +m.min_piece_override;
  return m.measuring === 'measuring_wheels' ? m.wheel_to_blade : (m.clamp_distance + m.cut_width);
}
// Lowest Y of the two horizontal-clamp rollers when the saw is turned by b (radians, + = toward the truck). The clamp turns
// with the saw, so the heights follow the angle and the clamp axis position; they are not fixed numbers. Same order as the
// X positions in xLimit: [x1's roller, x2's roller]. The roller that swings furthest toward the truck is the lower one.
function rollerHeights(b, m) {
  const r = m.roller_dia / 2, c1 = m.clamp_width / 2 - r, c2 = m.clamp_axis + r;
  return [c2 * Math.cos(b) + c1 * Math.sin(b) - r, c2 * Math.cos(b) - c1 * Math.sin(b) - r];
}
// Highest a roller can ever be at this clamp position, at any saw angle. A typed-in height above it cannot be right.
const rollerReach = m => { const r = m.roller_dia / 2; return Math.hypot(m.clamp_width / 2 - r, m.clamp_axis + r) - r; };
const rollerYKnown = m => Array.isArray(m.roller_y) && m.roller_y.length === 2 && m.roller_y.every(y => typeof y === 'number' && y >= 0 && y <= rollerReach(m));
// Horizontal-clamp X-limit (method s3): how far an angled cut must stay from the clamp so the rollers do not collide.
// betaMachine = angle as the machine sees it (sign flips with feed direction), w = width the blade crosses.
// Roller heights unknown, or typed in but impossible => the larger of the two clearances is used (safe side). Known heights
// can only let a section pass under a roller when the calculated height at this angle allows it too. Every roller the
// section reaches counts, and the larger clearance wins.
function xLimit(betaMachine, w, m) {
  const sgn = m.feed === 'R2L' ? -1 : 1, b = rad(betaMachine * sgn), r = m.roller_dia / 2, c1 = m.clamp_width / 2 - r, c2 = m.clamp_axis + r, d = m.roller_dia;
  const x1 = m.xlimit_form === 'geometric' ? c2 * Math.sin(b) - c1 * Math.cos(b) - 2 * r : c2 * Math.sin(b) + r - c1 * Math.cos(b) - d;
  const x2 = m.xlimit_form === 'geometric' ? c2 * Math.sin(b) + c1 * Math.cos(b) : c2 * Math.sin(b) + r + c1 * Math.cos(b) - d;
  if (!rollerYKnown(m)) return Math.max(0, x1, x2);
  const [h1, h2] = rollerHeights(b, m), lo = Math.min(...m.roller_y), hi = Math.max(...m.roller_y);
  const y1 = Math.min(h1, h1 <= h2 ? lo : hi), y2 = Math.min(h2, h1 <= h2 ? hi : lo);
  return Math.max(0, w > y1 ? x1 : 0, w > y2 ? x2 : 0);
}
const machAngle = (drawn, m) => m.feed === 'R2L' ? -drawn : drawn;
// Which end of a placed part leads (meets the previous cut) and which trails, taking the end-for-end flip into account.
const ends = e => ({ lead: e.flip ? e.p.tiltE : e.p.tiltS, trail: e.flip ? e.p.tiltS : e.p.tiltE });
const wOf = p => p.plane === 'flange' ? (p.b || p.h || 0) : (p.faceH || p.h || 0);   // width the blade crosses: web depth, or flange width for a flange-plane cut
const angled = t => Math.abs(t) > 0.01;
const needAt = (t, w, m) => angled(t) ? Math.max(m.clamp_distance, xLimit(machAngle(t, m), w, m)) : 0;

// Space needed between the trailing end of part a and the leading end of part b.
//   equal angles (within pair_tol)  -> one shared cut: just a kerf (plus a tiny residual wedge inside the tolerance)
//   different angles                -> two kerfs + the wedge width x (tan(trail) - tan(lead))
//   either way the clamp needs clearance: never less than max(clamp distance, X-limit) for an angled end.
// Returns {gap, reason, shared}; 'shared' marks a mitre pair so the report can count them.
function gapBetween(a, b, m) {   // a trail -> b lead
  const tt = ends(a).trail, tl = ends(b).lead, w = Math.max(wOf(a.p), wOf(b.p));
  let geo, reason;
  const ptol = m.pair_tol > 0.01 ? m.pair_tol : 0.01, dt = Math.abs(tt - tl);
  if (dt < 0.01) { geo = m.cut_width; reason = angled(tt) ? 'shared angled cut' : 'shared square cut'; }
  else if (angled(tt) && angled(tl) && dt <= ptol) { geo = m.cut_width + w * Math.tan(rad(dt)); reason = 'paired mitre (within ' + dt.toFixed(2) + '°)'; }
  else { geo = 2 * m.cut_width + w * Math.abs(Math.tan(rad(tt)) - Math.tan(rad(tl))); reason = 'angle wedge + kerf'; }
  const need = Math.max(needAt(tt, w, m), needAt(tl, w, m));
  const shared = angled(tt) && angled(tl) && dt <= ptol;
  return need > geo ? { gap: need, reason: shared ? 'clamp clearance (shared mitre)' : 'clamp clearance', shared } : { gap: geo, reason, shared };
}
// Lays out one bar: clear cut (plus the wedge of an angled first end), parts, gaps, final kerf and, on gripper-truck
// machines, the clearance behind an angled trailing end. 'used' = material consumed, 'req' = bar length needed.
function layout(seq, m) {      // -> {items, used, req}
  const items = []; let x = 0;
  if (!seq.length) return { items, used: 0, req: 0 };
  const f = seq[0], lw = wOf(f.p), lt = ends(f).lead;
  x = m.clear_cut + (angled(lt) ? lw * Math.abs(Math.tan(rad(lt))) : 0);
  items.push({ type: 'clear', s: 0, e: x });
  seq.forEach((e, i) => {
    if (i) { const g = gapBetween(seq[i - 1], e, m); items.push({ type: 'gap', s: x, e: x + g.gap, reason: g.reason, shared: g.shared }); x += g.gap; }
    items.push({ type: 'part', s: x, e: x + e.p.length, ent: e }); x += e.p.length;
  });
  items.push({ type: 'final', s: x, e: x + m.cut_width }); x += m.cut_width;
  const l = seq[seq.length - 1], tt = ends(l).trail;
  const tail = (m.measuring === 'gripper_truck') ? needAt(tt, wOf(l.p), m) : 0;
  return { items, used: x, req: x + tail };
}

// ---- packing ----
let OPT = { sqFront: false, planes: false, phase: false, longPos: 'off', groupSmall: false, runMin: 1500 };
const isSmall = e => e.p.length < OPT.runMin;
const barHasSmall = seq => seq.some(isSmall);
function adjSmall(seq, pos) { return (pos > 0 && isSmall(seq[pos - 1])) || (pos < seq.length - 1 && isSmall(seq[pos + 1])); }
// the batch a part belongs to: phase and lot (mapped from NC header items in Setup); falls back to the project when neither is set
const lotOf = e => String((e.p.phase || e.p.lot) ? (e.p.phase || '') + '|' + (e.p.lot || '') : (e.p.order || '-'));
function phaseOK(seq) { const k = lotOf(seq[0]); return seq.every(e => lotOf(e) === k); }
// long part front / back: the longest piece on the bar must sit at the front, the back, or either end
function longOK(seq) { const n = seq.length; if (n < 2) return true; let mx = 0; for (const e of seq) mx = Math.max(mx, e.p.length);
  const f = seq[0].p.length >= mx - 1e-6, b = seq[n - 1].p.length >= mx - 1e-6;
  return OPT.longPos === 'front' ? f : OPT.longPos === 'back' ? b : (f || b); }
const planeOf = e => e.p.plane === 'flange' && (angled(e.p.tiltS) || angled(e.p.tiltE)) ? 'flange' : (angled(e.p.tiltS) || angled(e.p.tiltE)) ? 'web' : 'square';
// a bar may hold web-plane cuts or flange-plane cuts, never both; square parts fit on either
function planeOK(seq) { let pl = null; for (const e of seq) { const q = planeOf(e); if (q === 'square') continue; if (pl && q !== pl) return false; pl = q; } return true; }
// Stitch / tack runs: pieces shorter than runMin must travel joined (stitch cuts, broken at the bench) so every run through the line is >= runMin.
function tackPlan(seq, runMin) {
  const runs = seq.map((e, i) => ({ a: i, b: i, len: e.p.length }));
  const small = r => r.len < runMin;
  while (runs.length > 1) {
    const k = runs.findIndex(small); if (k < 0) break;
    const L = k > 0 ? runs[k - 1] : null, R = k < runs.length - 1 ? runs[k + 1] : null;
    const fit = x => x && x.len + runs[k].len >= runMin;
    let pick;
    if (fit(L) && fit(R)) pick = L.len <= R.len ? -1 : 1; else if (fit(L)) pick = -1; else if (fit(R)) pick = 1; else pick = !L ? 1 : !R ? -1 : (L.len >= R.len ? -1 : 1);
    const j = k + pick, lo = Math.min(j, k), hi = Math.max(j, k);
    runs.splice(lo, 2, { a: runs[lo].a, b: runs[hi].b, len: runs[lo].len + runs[hi].len });
  }
  const tack = seq.map(() => false); runs.forEach(r => { for (let i = r.a + 1; i <= r.b; i++) tack[i] = true; });
  return { tack, runs, short: runs.filter(small) };
}
function rng(seed) { let s = seed >>> 0 || 1; return () => (s = (s * 1664525 + 1013904223) >>> 0) / 4294967296; }
// Best place to put one part into one bar: tries both orientations (if flipping is allowed) and every position (only the two
// ends on crowded bars), keeps the shortest required length that fits the cap, and rejects positions that break a rule:
//   planes (web vs flange), phases, long-part position, and (when 'strict') an angled first end if square_front is on.
function bestInsert(bar, e0, m, cap, flipOK, strict) {
  let best = null; const n = bar.seq.length;
  const full = n <= 9;
  for (const flip of (flipOK ? [false, true] : [false])) {
    const e = { p: e0.p, flip, id: e0.id };
    const positions = full ? Array.from({ length: n + 1 }, (_, i) => i) : [0, n];
    for (const pos of positions) {
      const seq = bar.seq.slice(0, pos).concat([e], bar.seq.slice(pos)); if (OPT.planes && !planeOK(seq)) continue; if (OPT.phase && !phaseOK(seq)) continue; if (OPT.longPos !== 'off' && !longOK(seq)) continue; if (strict && OPT.sqFront && angled(ends(seq[0]).lead)) continue; const lay = layout(seq, m);
      const key = lay.req + (OPT.groupSmall && isSmall(e) && barHasSmall(bar.seq) && !adjSmall(seq, pos) ? 400 : 0);
      if (lay.req <= cap + 1e-6 && (!best || key < best.key)) best = { seq, lay, key };
    }
  }
  return best;
}
// First-fit-decreasing: each part goes to the bar where it fits tightest; a new bar is opened only when nothing fits.
// With group_small, a small part is pulled towards bars that already carry small parts (clustering beats tightness).
function placeAll(bars, list, m, cap, flipOK) {
  for (const e0 of list) {
    let best = null, bb = null;
    for (const bar of bars) { const r = bestInsert(bar, e0, m, cap, flipOK, true); if (!r) continue; r.score = cap - r.lay.req - (OPT.groupSmall && isSmall(e0) && barHasSmall(bar.seq) ? 2000 : 0); if (!best || r.score < best.score) { best = r; bb = bar; } }
    if (best) { bb.seq = best.seq; bb.lay = best.lay; }
    else { const r = bestInsert({ seq: [] }, e0, m, cap, flipOK, true) || bestInsert({ seq: [] }, e0, m, cap, flipOK, false); if (!r) return false; bars.push({ seq: r.seq, lay: r.lay }); }
  }
  return true;
}
// Cuts every bar down to the shortest available length that holds it, and returns the total cost (mass x rate) and length.
function shrink(bars, kgm, set) {
  let cost = 0, len = 0;
  for (const b of bars) { b.L = set.pick(b.lay.req); cost += b.L * kgm / 1e6 * set.rate(b.L); len += b.L; }
  return { cost, len };
}
// Optimiser: repeatedly removes 2-4 random bars, re-places their parts, and keeps the result if it is cheaper (or equal with fewer bars).
// Deterministic for a given seed. effort scales the number of iterations.
function ruinRecreate(bars, kgm, set, cap, m, flipOK, iters, rand) {
  let cur = bars.map(b => ({ seq: b.seq, lay: b.lay })); let sc = shrink(cur, kgm, set), best = cur, bs = sc;
  for (let it = 0; it < iters && cur.length > 1; it++) {
    const k = Math.min(cur.length, 2 + Math.floor(rand() * 3));
    const idx = new Set(); while (idx.size < k) idx.add(Math.floor(rand() * cur.length));
    const trial = cur.filter((_, i) => !idx.has(i)).map(b => ({ seq: b.seq, lay: b.lay }));
    const rem = cur.filter((_, i) => idx.has(i)).flatMap(b => b.seq.map(e => ({ p: e.p, id: e.id })));
    rem.sort((a, b) => (rand() < 0.3 ? rand() - 0.5 : b.p.length - a.p.length));
    if (!placeAll(trial, rem, m, cap, flipOK)) continue;
    const ts = shrink(trial, kgm, set);
    if (ts.cost < sc.cost - 1e-9 || (Math.abs(ts.cost - sc.cost) < 1e-9 && trial.length < cur.length)) {
      cur = trial; sc = ts; if (sc.cost < bs.cost - 1e-9) { best = cur.map(b => ({ ...b })); bs = sc; }
    }
  }
  return best;
}
// a "length set": discrete (stock) or stepped (mill)
// A "length set": discrete stockist lengths, or stepped mill lengths. Provides the rate per length (premium lengths cost extra) and pick().
function makeSet(lengths, prem, mill, base) {
  const rate = L => base + (prem[L] || 0);
  if (mill) { const { min, max, step } = mill; return { max, min, rate, label: 'mill ' + min + '-' + max, pick: r => Math.min(max, Math.max(min, Math.ceil(r / step) * step)), cands: [...new Set([max, Math.round(max * 0.75 / step) * step, Math.round(max * 0.5 / step) * step])] }; }
  const ls = [...new Set(lengths)].sort((a, b) => a - b);
  return { max: ls[ls.length - 1], min: ls[0], rate, label: ls.join('/'), lengths: ls, pick: r => ls.find(l => l >= r - 1e-6) || ls[ls.length - 1], cands: ls.slice().reverse() };
}
// Nests one profile+grade group: expands quantities, optionally orders mitre partners next to each other, then tries each
// candidate bar-length cap and keeps the cheapest, followed by the optimiser. phase_mode 'prefer' = strict first, then the
// emptiest bar of each phase is re-packed across phases if that is cheaper.
function nestGroup(parts, kgm, set, cfg) {
  const m = cfg.machine, flipOK = cfg.flip_parts, rand = rng(cfg.seed); OPT = { sqFront: !!cfg.square_front, planes: !!cfg.mix_planes, phase: false, longPos: cfg.long_pos || 'off', groupSmall: !!(cfg.tack_small && cfg.group_small), runMin: cfg.run_min || 1500 };
  const exp = []; parts.forEach(p => { for (let i = 0; i < p.qty; i++) exp.push({ p, id: p.mark + '#' + (i + 1) }); });
  exp.sort((a, b) => b.p.length - a.p.length);
  if (cfg.pair_mitres) {   // put pieces that can share a mitre cut next to each other so the packer sees them together
    const tol = Math.max(0.01, m.pair_tol || 0), used = new Set(), out = [];
    const tl = e => [e.p.tiltS, e.p.tiltE].filter(angled);
    const match = (a, b) => tl(a).some(x => tl(b).some(y => Math.abs(x - y) <= tol));
    for (const a of exp) {
      if (used.has(a)) continue; used.add(a); out.push(a); let cur = a;
      if (!tl(a).length) continue;
      for (let g = 0; g < 4; g++) { const b = exp.find(x => !used.has(x) && match(cur, x)); if (!b) break; used.add(b); out.push(b); cur = b; }
    }
    exp.length = 0; out.forEach(e => exp.push(e));
  }
  const solve = strictPhase => {
    OPT.phase = strictPhase; let best = null;
    for (const cap of set.cands) {
      const bars = []; if (!placeAll(bars, exp, m, cap, flipOK)) continue;
      const sc = shrink(bars, kgm, set);
      if (!best || sc.cost < best.sc.cost) best = { bars, sc, cap };
    }
    if (!best) return null;
    const iters = Math.round(Math.min(300, 3000 / Math.max(1, best.bars.length)) * cfg.effort);
    const bars = iters > 0 ? ruinRecreate(best.bars, kgm, set, best.cap, m, flipOK, iters, rand) : best.bars;
    const sc = shrink(bars, kgm, set);
    return { bars, cost: sc.cost, ordered_m: sc.len, cap: best.cap };
  };
  const pm = cfg.phase_mode || 'off';
  if (pm === 'off') { const r = solve(false); OPT.phase = false; return r; }
  const strict = solve(true);
  if (pm === 'strict' || !strict) { OPT.phase = false; return strict; }
  // prefer: every phase keeps its own bars, except each phase's emptiest bar, whose pieces may be re-packed across phases
  // when that saves material. Accepted only if it is cheaper than the pure phase-by-phase result.
  const util = b => b.seq.reduce((x, e) => x + e.p.length, 0) / b.L, worst = new Map();
  strict.bars.forEach(b => { const k = lotOf(b.seq[0]); if (!worst.has(k) || util(b) < util(worst.get(k))) worst.set(k, b); });
  const pull = new Set([...worst.values()].filter(b => util(b) < 0.85));
  let out = strict;
  if (pull.size > 1) {
    OPT.phase = false;
    const keep = strict.bars.filter(b => !pull.has(b)).map(b => ({ seq: b.seq, lay: b.lay }));
    const pool = [...pull].flatMap(b => b.seq.map(e => ({ p: e.p, id: e.id }))).sort((a, b) => b.p.length - a.p.length);
    if (placeAll(keep, pool, m, strict.cap, flipOK)) { const sc = shrink(keep, kgm, set); if (sc.cost < strict.cost - 1e-9) out = { bars: keep, cost: sc.cost, ordered_m: sc.len, cap: strict.cap }; }
  }
  OPT.phase = false; return out;
}

// ---- part prep, exceptions, grouping, reporting ----
// Turns parsed NC parts into nestable groups (profile x grade) and a list of exceptions.
// A part is an EXCEPTION (reported, not nested) when: shorter than the minimum piece, an angle is beyond the saw's CW/CCW limit,
// wider than the clamp opening, no mass per metre, a flange-plane angle while planes are not mixed, a compound bevel (web and
// flange angle together), or an M section with bottom-face holes while no_drill_m is on. Plates are skipped and counted.
function prepare(ncParts, cat, cfg, opts = {}) {
  const m = cfg.machine, groups = new Map(), exceptions = [], skipped = { plate: 0 };
  const split = cfg.split_halves ? splitHalves(ncParts, cat, cfg, opts) : null;
  if (split) ncParts = split.parts;
  const mp = minPiece(m);
  for (const p0 of ncParts) {
    if (p0.code === 'SO' || (p0.code === 'B' && !p0.flat)) { skipped.plate += p0.qty; continue; }
    const p = { ...p0 };
    const hit = cat.lookup(p.name, opts) || cat.byDims(p.code, p.h, p.b, p.tw, p.tf);
    let name = hit ? hit.row[1] : p.name; p.matched = hit ? hit.how : 'unmatched';
    p.group = hit ? hit.row[2] : (NC_GROUP_[p.code] || p.code);
    if (p.flat) { p.group = 'Flat bar'; name = 'FL ' + p.h + 'x' + p.tf; p.matched = 'derived from NC'; }
    p.catName = name; p.alias = hit ? cat.regionAlias(hit.row, opts.region || 'UK', opts.order || []) : p.name; p.kgm = p.kgm || (hit && hit.row[7]) || (p.code === 'RU' ? Math.PI / 4 * p.h * p.h * 0.00785 : 0);
    p.block = p.length; p.bevelS = p.tiltS; p.bevelE = p.tiltE;    // block = longest point to longest point
    p.plane = 'web';
    const sq = cfg.force_square || cfg.block_mode;
    if (sq) { p.tiltS = 0; p.tiltE = 0; }
    if (cfg.mix_planes && !sq) {   // web-plane and flange-plane cuts nested in one batch (never mixed on a bar)
      const wa = angled(p.tiltS) || angled(p.tiltE), fa = p.flangeAngle > 0.05;
      if (fa && !wa) { p.plane = 'flange'; p.tiltS = p.flS || 0; p.tiltE = p.flE || 0; p.bevelS = p.tiltS; p.bevelE = p.tiltE; p.flangeWas = p.flangeAngle; p.flangeAngle = 0; }
    }
    p.plane = p.plane === 'flange' ? 'flange' : (angled(p.tiltS) || angled(p.tiltE) ? 'web' : 'square');
    const why = [];
    for (const [nm, t] of [['start', p.tiltS], ['end', p.tiltE]]) if (angled(t)) {
      const mv = machAngle(t, m);
      if (mv > 0 && mv > m.max_cw) why.push(`${nm} angle ${t.toFixed(1)}° > max CW ${m.max_cw}°`);
      if (mv < 0 && -mv > m.max_ccw) why.push(`${nm} angle ${t.toFixed(1)}° > max CCW ${m.max_ccw}°`);
      if (Math.abs(mv) < m.min_angle) why.push(`${nm} angle below min ${m.min_angle}°`);
    }
    if (p.flangeAngle > 0.05 && !sq) why.push(`${(angled(p.bevelS) || angled(p.bevelE)) ? 'compound bevel: web ' + Math.max(Math.abs(p.bevelS || 0), Math.abs(p.bevelE || 0)).toFixed(1) + '° + ' : ''}flange-plane angle ${p.flangeAngle.toFixed(1)}° (${p.flSrc === 'contour' ? 'from AK flange contour' : 'header'}; nest on flange plane)`);
    if (Math.max(wOf(p), p.plane === 'flange' ? (p.h || 0) : 0) > m.max_clamp_open) why.push(`width ${wOf(p)} > clamp opening ${m.max_clamp_open}`);
    if (p.length < mp) why.push(`short part ${p.length} < min piece ${mp.toFixed(0)}`);
    if (!p.kgm) why.push('no mass/m');
    if (cfg.no_drill_m && p.code === 'M' && p.holesU > 0) why.push(`${p.holesU} hole(s) in the bottom face - no drilling capacity`);
    if (why.length) { exceptions.push({ p, why: why.join('; ') }); continue; }
    const gk = cfg.combine_grades ? '*' : p.grade, key = name + ' | ' + gk;
    let g = groups.get(key);
    if (!g) groups.set(key, g = { key, profile: name, grade: gk, group: p.group, family: FAMILY(p.group), kgm: p.kgm, parts: [], grades: new Set(), matched: p.matched, alias: p.alias, ncName: p.name });
    g.parts.push(p); g.grades.add(p.grade);
  }
  for (const g of groups.values()) if (cfg.combine_grades) { g.grade = [...g.grades].sort((a, b) => GRADE_Y(b) - GRADE_Y(a))[0]; g.key = g.profile + ' | ' + g.grade; }
  return { groups: [...groups.values()], exceptions, skipped, split: split ? split.stats : null };
}

// ---- 2:1 split nesting: haunches and split tees (switched on with the access code HN_ON_DD, off with HN_OFF_DD) ----
// A HALF is an NC part of type T named after an I/H or channel section that the catalogue knows (e.g. T-type "UB406*178*60").
// Real tees (TEE, WT ...) are not halves. Two halves come from one piece of the parent: a haunch is drawn as a parallelogram
// (both ends skewed the same way, the diagonal split is a stitch inside the NC), a split tee is the square case of the same thing.
//   H1 pairing key   parent section + grade (unless grades are combined) + phase/lot (when phases are kept apart)
//   H2 a pair        lengths within split_len_tol mm and skew magnitudes within split_ang_tol deg; the hand (sign) of the
//                    skew is ignored, so mirror halves under different marks pair. Same-mark halves pair first (handling).
//   H3 an odd half   still takes a whole piece of the parent; the other half of that piece is off-cut (reported).
//   H4 the piece     nested as ONE part of the parent section: length = the longer half, web depth = the parent's, both ends
//                    cut at the skew. Equal ends mean neighbouring pieces share one cut (gapBetween), exactly like a mitre pair.
//   H5 skew          the larger web-plane end angle of the half (NC header, else contour). Flange-plane angles of a half
//                    describe the split diagonal, not a bar-end cut, so they are not carried onto the piece.
//   H6 hand          every piece gets the same sign (CW when the saw allows it, else CCW) so neighbours always share a cut.
//                    The parent bar is a plain section with no features, so it can be loaded either way up.
//   H7 exports       a piece has no single NC file: the BA export refuses its bar and butt nesting never splices it.
function splitHalves(ncParts, cat, cfg, opts = {}) {
  const m = cfg.machine, lenTol = cfg.split_len_tol != null ? +cfg.split_len_tol : 1, angTol = cfg.split_ang_tol != null ? +cfg.split_ang_tol : 0.1;
  const out = [], halves = [], stats = { halves: 0, pieces: 0, pairs: 0, odd: 0, haunch: 0, tee: 0, noParent: [] };
  for (const p of ncParts) {
    const nm = p.code === 'T' ? parseName(p.name) : null;
    if (!nm || !['I', 'CH'].includes(nm.cls)) { out.push(p); continue; }
    const hit = cat.lookup(p.name, opts);
    if (!hit || !['I / H section', 'Channel'].includes(hit.row[2])) { stats.noParent.push(p.mark + ' (' + p.name + ')'); out.push(p); continue; }
    const sk = [p.tiltS || 0, p.tiltE || 0].sort((a, b) => Math.abs(b) - Math.abs(a))[0];
    halves.push({ p, row: hit.row, skew: Math.abs(sk) < 0.05 ? 0 : Math.abs(sk) });
    stats.halves += p.qty;
  }
  const sameLot = cfg.phase_mode && cfg.phase_mode !== 'off';
  const buckets = new Map();
  for (const h of halves) {
    const k = h.row[0] + '|' + (cfg.combine_grades ? '*' : h.p.grade) + '|' + (sameLot ? String(h.p.phase || '') + '|' + String(h.p.lot || '') : '');
    if (!buckets.has(k)) buckets.set(k, []); buckets.get(k).push(h);
  }
  const sign = s => { if (!s) return 0; const ok = v => { const mv = machAngle(v, m); return mv > 0 ? mv <= m.max_cw : -mv <= m.max_ccw; }; return ok(s) ? s : ok(-s) ? -s : s; };
  const pieces = new Map();   // composition -> synthetic part (qty counts identical compositions)
  const add = (a, b) => {
    const row = a.row, L = Math.max(a.p.length, b ? b.p.length : 0), sk = sign(Math.max(a.skew, b ? b.skew : 0));
    const marks = b ? [a.p.mark, b.p.mark] : [a.p.mark];
    const key = row[0] + '|' + marks.join('+') + '|' + L.toFixed(1) + '|' + sk.toFixed(2);
    stats.pieces++; if (b) stats.pairs++; else stats.odd++; if (sk) stats.haunch++; else stats.tee++;
    const ex = pieces.get(key); if (ex) { ex.qty++; return; }
    const q = Object.assign({}, a.p, {
      mark: b ? marks.join('+') : a.p.mark + '+(spare)', qty: 1, code: row[2] === 'Channel' ? 'U' : 'I', length: L,
      h: row[3], b: row[4], tw: row[5], tf: row[6], kgm: row[7], faceH: row[3],
      tiltS: sk, tiltE: sk, srcS: sk ? 'haunch' : 'square', srcE: sk ? 'haunch' : 'square', tiltSrc: sk ? 'haunch skew' : 'square',
      flS: 0, flE: 0, flAK: null, flangeAngle: 0, flSrc: 'square', devS: null, devE: null,
      holes: (a.p.holes || 0) + (b ? b.p.holes || 0 : 0), holesU: (a.p.holesU || 0) + (b ? b.p.holesU || 0 : 0),
      file: 'split piece ' + (b ? a.p.file + ' + ' + b.p.file : a.p.file),
      split: { kind: sk ? 'haunch' : 'tee', skew: sk, parent: row[1], halves: b ? [a.p, b.p] : [a.p], odd: !b } });
    pieces.set(key, q); out.push(q);
  };
  for (const list of buckets.values()) {
    // H2: same mark first - floor(qty/2) pairs, at most one half of each mark left over
    const loose = [];
    for (const h of list) { const n = h.p.qty; for (let i = 0; i + 1 < n; i += 2) add(h, h); if (n % 2) loose.push(h); }
    // then mirror halves: nearest length and skew, within tolerance
    loose.sort((x, y) => x.skew - y.skew || x.p.length - y.p.length);
    const used = new Set();
    for (let i = 0; i < loose.length; i++) {
      if (used.has(i)) continue; used.add(i); let best = -1, bd = Infinity;
      for (let j = i + 1; j < loose.length; j++) {
        if (used.has(j)) continue; const dl = Math.abs(loose[i].p.length - loose[j].p.length), da = Math.abs(loose[i].skew - loose[j].skew);
        if (dl <= lenTol + 1e-9 && da <= angTol + 1e-9 && dl + da * 100 < bd) { bd = dl + da * 100; best = j; }
      }
      if (best >= 0) { used.add(best); add(loose[i], loose[best]); } else add(loose[i], null);
    }
  }
  return { parts: out, stats };
}
const wild = pat => new RegExp('^' + String(pat || '*').split('*').map(s => s.replace(/[.+?^${}()|[\]\\]/g, '\\$&')).join('.*') + '$', 'i');
// Minimum off-cut length that counts as a reusable remnant: profile override > section-type value > global minimum.
function remnantMin(g, cfg) {
  for (const r of cfg.supply.remnant_rules || []) if (r.min !== '' && r.min != null && (wild(r.profile).test(g.profile) || wild(r.profile).test(g.key))) return +r.min;
  const t = (cfg.supply.remnant_by_code || {})[g.parts[0] && g.parts[0].code];
  if (t != null && t !== '') return +t;
  return cfg.supply.remnant_min;
}
// Premium (special) bar lengths that apply to this group, with the extra price per tonne.
function premiumFor(g, cfg) {
  const out = {};
  for (const r of cfg.supply.premium) if (r.on !== false && r.length) {
    const pat = wild(r.profile);
    if (pat.test(g.profile) || pat.test(g.key) || pat.test(g.alias || '')) out[+r.length] = { prem: +r.premium_gbp_t || 0, supplier: r.supplier };
  }
  return out;
}
// Statistics for one nested group. Invariant (tested): ordered_kg = net_kg + cut_kg + scrap_kg + remnant_kg.
//   net = parts, cut = kerf/clear-cut/wedge/clamp gaps, scrap = off-cut below the remnant minimum, remnant = reusable off-cut.
// Also fills the per-bar report (b.rep), tack runs, planes, phases and the counts shown on the results page.
function summarise(g, res, set, cfg) {
  const m = cfg.machine, kgm = g.kgm; let mixedLots = 0, smallBars = 0; let barsWeb = 0, barsFlange = 0, barsSq = 0; let tackJoins = 0, tackPieces = 0, runShort = [], sqFrontMiss = 0; let net = 0, cut = 0, scrap = 0, rem = 0, ord = 0, cost = 0, bevPcs = 0, bevMm = 0, mitreShared = 0; const remnants = [], lens = {};
  for (const b of res.bars) {
    const L = b.L; ord += L; lens[L] = (lens[L] || 0) + 1; cost += L * kgm / 1e6 * set.rate(L);
    const lay = layout(b.seq, m), pl = b.seq.reduce((s, e) => s + e.p.length, 0); net += pl;
    for (const it of lay.items) if (it.type === 'gap' && it.shared) mitreShared++;
    for (const it of lay.items) if (it.type === 'gap') bevMm += Math.max(0, it.e - it.s - m.cut_width);   // wedge / clamp gap beyond one kerf
    bevMm += Math.max(0, lay.items[0].e - m.clear_cut);                                                  // angled lead cut beyond the clear cut
    for (const e of b.seq) if (Math.abs(e.p.bevelS || 0) > 0.01 || Math.abs(e.p.bevelE || 0) > 0.01) bevPcs++;
    cut += lay.used - pl; const drop = L - lay.used, rmin = remnantMin(g, cfg), isRem = drop >= rmin;
    if (isRem) { rem += drop; remnants.push(Math.round(drop)); } else scrap += drop;
    // per-bar report: initial length, parts, waste (cut loss + scrap drop), remnant (reusable), waste % of bar
    const remLen = isRem ? drop : 0, wasteLen = L - pl - remLen;
    b.drop = drop; b.used = lay.used; b.items = lay.items; if (b.seq.some(e => e.p.length < (cfg.run_min || 1500))) smallBars++; b.phases = [...new Set(b.seq.map(lotOf))]; if (b.phases.length > 1) mixedLots++;
    { const pls = new Set(b.seq.map(planeOf).filter(x => x !== 'square')); b.plane = pls.size ? [...pls][0] : 'square'; if (b.plane === 'web') barsWeb++; else if (b.plane === 'flange') barsFlange++; else barsSq++; }
    if (cfg.square_front && angled(ends(b.seq[0]).lead)) sqFrontMiss++;
    if (cfg.tack_small) {
      const tp = tackPlan(b.seq, cfg.run_min || 1500); let gi = 0;
      for (const it of lay.items) if (it.type === 'gap') { gi++; if (tp.tack[gi]) { it.tack = true; it.reason += ' + stitch (tacked)'; tackJoins++; } }
      b.runs = tp.runs.map(r => ({ from: r.a, to: r.b, len: Math.round(r.len) })); b.seq.forEach((e, i) => { if (e.p.length < (cfg.run_min || 1500)) tackPieces++; });
      for (const r of tp.short) runShort.push(Math.round(r.len));
    }
    b.rep = { bar_mm: L, parts_mm: pl, pieces: b.seq.length, waste_mm: wasteLen, remnant_mm: remLen, waste_pct: wasteLen / L * 100, remnant_pct: remLen / L * 100, parts_pct: pl / L * 100 };
  }
  const kg = x => x * kgm / 1000;
  return { bars: res.bars.length, pieces: res.bars.reduce((s, b) => s + b.seq.length, 0), ordered_kg: kg(ord), net_kg: kg(net), cut_kg: kg(cut), scrap_kg: kg(scrap), remnant_kg: kg(rem),
    waste_kg: kg(cut + scrap), waste_pct: ord ? (cut + scrap) / ord * 100 : 0, yield_pct: ord ? net / ord * 100 : 0, bevel_pcs: bevPcs, mixed_lot_bars: mixedLots, small_bars: smallBars, bars_web: barsWeb, bars_flange: barsFlange, bars_square: barsSq, tack_joins: tackJoins, tack_pieces: tackPieces, run_short: runShort, sq_front_miss: sqFrontMiss, mitre_shared: mitreShared, bevel_loss_mm: bevMm, bevel_loss_kg: kg(bevMm), remnants, remnant_min: remnantMin(g, cfg), lengths: lens, cost_gbp: cost, label: set.label };
}
// Nests one group against the standard lengths, and again with premium lengths when defined, so the saving can be offered.
function nestOne(g, cfg) {
    const mill = cfg.supply.mode === 'mill' ? cfg.supply.mill : null;
    const std = cfg.supply.stock[g.family] || cfg.supply.stock.open;
    const lim = Math.max(...(mill ? [mill.max] : std));
    const tooLong = g.parts.filter(p => p.length + cfg.machine.clear_cut + cfg.machine.cut_width > lim);
    if (tooLong.length) g = { ...g, parts: g.parts.filter(p => !tooLong.includes(p)) };
    const maxPart = g.parts.length ? Math.max(...g.parts.map(p => p.length)) : 0;
    const prem = mill ? {} : premiumFor(g, cfg), premRate = {}; for (const L in prem) premRate[L] = prem[L].prem;
    const base = cfg.price.base_gbp_t, sets = { std: makeSet(std, {}, mill, base) };
    if (Object.keys(prem).length) sets.prem = makeSet([...std, ...Object.keys(prem).map(Number)], premRate, null, base);
    const r = { g, tooLong, scen: {}, premLengths: Object.keys(prem).map(Number) };
    if (!g.parts.length) { r.fail = 'all parts longer than the longest bar'; return r; }
    for (const k in sets) { const res = nestGroup(g.parts, g.kgm, sets[k], cfg); if (res) r.scen[k] = { res, sum: summarise(g, res, sets[k], cfg), set: sets[k] }; }
    if (!r.scen.std) r.fail = `part length ${maxPart} exceeds longest available bar ${sets.std.max}`;
    else if (r.scen.prem && r.scen.prem.sum.cost_gbp < r.scen.std.sum.cost_gbp - 0.5)
      r.premiumSaving = { gbp: r.scen.std.sum.cost_gbp - r.scen.prem.sum.cost_gbp, kg: r.scen.std.sum.waste_kg - r.scen.prem.sum.waste_kg };
    return r;
}
// Nests every group in turn.
function nestAll(prep, cfg, onProgress) {
  const out = []; let i = 0;
  for (const g of prep.groups) { out.push(nestOne(g, cfg)); if (onProgress) onProgress(++i, prep.groups.length); }
  return out;
}


