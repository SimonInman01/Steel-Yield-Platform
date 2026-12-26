/* Steel Yield: sales orders, nesting, settings, help and units.
   Loaded by index.html; uses its helpers ($, esc, api, post, money, day, say, operator). */
"use strict";
const SY2 = (() => {
  let S = {units: {system: "ISO", denominator: 16}, sales_statuses: ["Open", "Awaiting approval", "Won", "Closed"],
           order_statuses: ["Open", "In production", "Complete", "Closed"], live_order_statuses: ["Open", "In production"],
           nesting: {kerf_mm: 3, trim_mm: 10, min_offcut_mm: 500}, bill_columns: [], material_items: ["steel", "bought_in"]};
  const FIXED_SALES = ["Open", "Awaiting approval", "Won", "Closed"];

  /* -- units ------------------------------------------------------------------------- */
  const imperial = () => S.units.system === "imperial";
  function gcd(a, b) { return b ? gcd(b, a % b) : a; }
  function len(mm, unit = true) {
    if (mm === null || mm === undefined || mm === "" || isNaN(Number(mm))) return "–";
    mm = Number(mm);
    if (!imperial()) return Math.round(mm * 10) / 10 + (unit ? " mm" : "");
    const den = Number(S.units.denominator) || 16, neg = mm < 0;
    let n = Math.round(Math.abs(mm) / 25.4 * den);
    const ft = Math.floor(n / (12 * den)); n -= ft * 12 * den;
    const inch = Math.floor(n / den), f = n % den, g = gcd(f, den);
    const frac = f ? ` ${f / g}/${den / g}` : "";
    return (neg ? "-" : "") + (ft ? `${ft}'-` : "") + `${inch}${frac}"`;
  }
  /* Read a length typed in the current units; always returns mm (or NaN). */
  function parseLen(s) {
    s = String(s ?? "").trim().toLowerCase();
    if (!s) return NaN;
    if (/mm$/.test(s)) return Number(s.replace(/mm$/, "").trim());
    if (!imperial() && !/['"]/.test(s)) return Number(s);
    const m = s.match(/^(?:(\d+(?:\.\d+)?)\s*'\s*-?\s*)?(?:(\d+(?:\.\d+)?)?\s*(?:(\d+)\s*\/\s*(\d+))?)\s*"?$/);
    if (!m) return NaN;
    const ft = Number(m[1] || 0), inch = Number(m[2] || 0), fr = m[3] ? Number(m[3]) / Number(m[4]) : 0;
    if (!m[1] && !m[2] && !m[3]) return NaN;
    return Math.round((ft * 12 + inch + fr) * 25.4 * 100) / 100;
  }
  const kg = v => v === null || v === undefined || v === "" ? "–" :
    imperial() ? `${(Number(v) * 2.20462).toLocaleString(undefined, {maximumFractionDigits: 1})} lb`
               : `${Number(v).toLocaleString(undefined, {maximumFractionDigits: 2})} kg`;
  const lenUnit = () => imperial() ? `ft-in, to 1/${S.units.denominator}"` : "mm";
  const lenInput = mm => mm === null || mm === undefined || mm === "" ? "" : imperial() ? len(mm, false) : String(Math.round(mm * 100) / 100);

  /* -- shared bits ------------------------------------------------------------------- */
  const css = document.createElement("style");
  css.textContent = `
  .topnav{display:flex;gap:4px;margin-left:24px;flex-wrap:wrap;flex:1;align-items:center}
  .topnav .navend{margin-left:auto;display:flex;gap:4px;align-items:center}
  .topnav button{background:none;border:0;color:#dbe4ee;font:inherit;font-size:14px;padding:8px 12px;border-radius:8px;cursor:pointer}
  .topnav button[aria-current="page"]{background:rgba(255,255,255,.12);color:#fff;box-shadow:inset 0 -2px 0 var(--accent-dark)}
  .topnav .who{display:inline-flex;align-items:center;gap:7px}
  .topnav .who svg{width:16px;height:16px}
  .topnav button:hover{color:#fff}
  .tabs{display:flex;gap:2px;flex-wrap:wrap;border-bottom:1px solid var(--line);margin:-4px 0 14px}
  .tabs button{background:none;border:0;border-bottom:3px solid transparent;padding:9px 12px;font:inherit;font-size:14px;cursor:pointer;color:var(--muted,#5b6775)}
  .tabs button[aria-selected="true"]{border-color:var(--accent);color:inherit;font-weight:600}
  [hidden]{display:none!important}
  table.grid{width:100%;border-collapse:collapse;font-size:13px}
  table.grid th,table.grid td{padding:6px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:middle}
  table.grid th{font-size:12px;color:var(--muted,#5b6775);font-weight:600;background:#f7f9fb;position:sticky;top:0}
  table.grid td.n,table.grid th.n{text-align:right}
  table.grid input[type=number],table.grid input[type=text],table.grid select{padding:4px 6px;font:inherit;font-size:13px;border:1px solid var(--line);border-radius:6px;width:100%}
  .filters{display:flex;flex-wrap:wrap;gap:10px;align-items:flex-end;margin-bottom:12px}
  .filters label{font-size:12px;display:block;margin:0 0 3px}
  .filters input,.filters select{padding:7px 8px;border:1px solid var(--line);border-radius:8px;font:inherit}
  .lchip{display:inline-block;font-size:12px;border-radius:999px;padding:2px 8px;margin:1px;background:#eef2f6}
  .lchip.off{text-decoration:line-through;opacity:.6}
  .bulk{display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding:10px;background:#fff7e8;border:1px solid #f1d9a8;border-radius:8px;margin-bottom:10px}
  .bulk input,.bulk select{padding:6px 8px;border:1px solid var(--line);border-radius:6px;font:inherit;width:110px}
  .split{display:flex;height:14px;border-radius:7px;overflow:hidden;background:#eef2f6;margin:6px 0}
  .split .m{background:var(--brand2)}.split .p{background:var(--accent)}
  .barviz{display:flex;height:26px;border:1px solid #2b3a4d;border-radius:3px;overflow:hidden;margin:4px 0 2px;background:repeating-linear-gradient(45deg,#f4f6f8,#f4f6f8 4px,#e3e8ee 4px,#e3e8ee 8px)}
  .barviz .seg{background:#cfdbe8;border-right:2px solid #2b3a4d;font-size:11px;display:flex;align-items:center;justify-content:center;overflow:hidden;white-space:nowrap;padding:0 2px}
  .barviz .seg.sh{border-right:2px dashed #c0392b}
  .barviz .trim{background:#9aa7b4}
  .help h3{margin:16px 0 4px}.help p,.help li{font-size:14px;line-height:1.5}
  aside{display:none!important}
  body[data-view="quotes"] .card{max-width:none}
  .app{grid-template-columns:1fr!important;grid-template-rows:minmax(0,1fr)!important}
  @media print{aside,header.top,.noprint{display:none!important}.app{display:block}}`;
  document.head.appendChild(css);

  let view = "quotes";
  function nav(to) {
    view = to; document.body.dataset.view = to;
    document.querySelectorAll(".topnav button").forEach(b => b.setAttribute("aria-current", b.dataset.view === to ? "page" : "false"));
  }
  function header() {
    const top = document.querySelector("header.top");
    top.insertAdjacentHTML("beforeend", `<nav class="topnav" aria-label="Sections">
      ${[["quotes", "Quotes"], ["orders", "Sales orders"], ["nesting", "Nesting"], ["stock", "Stock"], ["settings", "Settings"]]
        .map(([k, v]) => `<button type="button" data-view="${k}" aria-current="${k === "quotes" ? "page" : "false"}">${v}</button>`).join("")}
      <span class="navend"><button type="button" data-view="help" aria-current="false">Help</button>
      ${AUTH.user() ? `<button type="button" class="who" data-view="account" aria-current="false" title="Your account: password, two-factor, sign out"><svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="5.5" r="3" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M2.5 14.5c.8-3 3-4.3 5.5-4.3s4.7 1.3 5.5 4.3" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>${esc(AUTH.user().name)}</button>` : ""}</span></nav>`);
    document.addEventListener("click", e => {
      const t = e.target.closest("[data-tab]"); if (t && t.closest("#main")) settings(t.dataset.tab); });
    top.querySelector(".topnav").addEventListener("click", e => {
      const b = e.target.closest("button[data-view]"); if (!b) return;
      ({quotes: () => quotesPage(),
        orders: () => orders(), nesting: () => nesting(), stock: () => stockPage(), settings: () => settings("customers"),
        help: () => help(), account: () => AUTH.account()})[b.dataset.view]();
    });
  }
  async function load() {
    S = await api("/api/settings");
    // Inside Steel Yield the stock is the main Inventory and nesting is its Nesting page; this app keeps the orders and what to buy.
    const n = document.querySelector('.topnav [data-view="nesting"]'), k = document.querySelector('.topnav [data-view="stock"]');
    if (n) n.hidden = !!S.joined;
    if (k) k.textContent = S.joined ? "To buy" : "Stock";
    return S;
  }
  const page = (file, text) => `<a class="btn link" href="/${file}" target="_top">${text}</a>`;

  /* -- quotes: a full-page search, the way Quotes opens ---------------------------------- */
  const qf = {text: "", customer: "", month: "", work: "", sales: ""};
  async function quotesPage() {
    nav("quotes"); stopPoll(); current = null;
    await load();
    quotes = await api("/api/quotes");
    const months = [...new Set(quotes.map(q => (q.date_quoted || q.created || "").slice(0, 7)).filter(Boolean))].sort().reverse();
    const custs = [...new Set(quotes.map(q => q.customer).filter(Boolean))].sort((a, b) => a.localeCompare(b));
    const mname = m => new Date(m + "-01T12:00").toLocaleDateString(undefined, {month: "long", year: "numeric"});
    const selS = "padding:8px;border:1px solid var(--line);border-radius:8px;font:inherit;width:100%";
    const opt = (v, t, cur) => `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(t)}</option>`;
    $("#main").innerHTML = `<div class="card" style="max-width:none">
      <div class="row" style="justify-content:space-between;flex-wrap:wrap"><h1 style="margin:0">Quotes</h1>
        <button class="btn primary" type="button" id="qp-new">+ New quote</button></div>
      <form id="qp-f" role="search" style="display:grid;grid-template-columns:minmax(200px,2fr) repeat(4,minmax(140px,1fr));gap:10px;margin-top:14px" onsubmit="return false">
        <div><label for="qp-text">Find</label><input type="search" id="qp-text" placeholder="Quote, customer, sales order or file" value="${esc(qf.text)}"></div>
        <div><label for="qp-cust">Customer</label><select id="qp-cust" style="${selS}">${opt("", "Any customer", qf.customer)}${custs.map(c => opt(c, c, qf.customer)).join("")}</select></div>
        <div><label for="qp-month">Month</label><select id="qp-month" style="${selS}">${opt("", "Any month", qf.month)}${months.map(m => opt(m, mname(m), qf.month)).join("")}</select></div>
        <div><label for="qp-work">Quote status</label><select id="qp-work" style="${selS}">${opt("", "Any", qf.work)}${Object.entries(STATUS).map(([k, v]) => opt(k, v, qf.work)).join("")}</select></div>
        <div><label for="qp-sales">Sales status</label><select id="qp-sales" style="${selS}">${opt("", "Any", qf.sales)}${(S.sales_statuses || []).map(s => opt(s, s, qf.sales)).join("")}</select></div>
      </form></div>
      <div class="card" style="max-width:none" id="qp-res"></div>`;
    const show = () => {
      Object.assign(qf, {text: $("#qp-text").value.trim(), customer: $("#qp-cust").value, month: $("#qp-month").value, work: $("#qp-work").value, sales: $("#qp-sales").value});
      const t = qf.text.toLowerCase();
      const hit = quotes.filter(q => (!t || [q.number, q.customer, q.so_number, q.reference, ...(q.files || []).map(f => f.name || f)].join(" ").toLowerCase().includes(t))
        && (!qf.customer || q.customer === qf.customer) && (!qf.month || (q.date_quoted || q.created || "").startsWith(qf.month))
        && (!qf.work || q.status === qf.work) && (!qf.sales || (q.sales_status || "Open") === qf.sales));
      const tot = {};
      hit.forEach(q => { if (q.total != null) tot[q.currency || "GBP"] = (tot[q.currency || "GBP"] || 0) + Number(q.total); });
      $("#qp-res").innerHTML = `<div class="muted" role="status" style="margin-bottom:8px">${hit.length} of ${quotes.length} quote${quotes.length === 1 ? "" : "s"}${Object.keys(tot).length ? " · " + Object.entries(tot).map(([c, v]) => money(v, c)).join(" + ") : ""}</div>
        ${hit.length ? `<div style="overflow:auto"><table class="grid" style="min-width:760px"><thead><tr><th>Quote</th><th>Customer</th><th>Date</th><th>Quote status</th><th>Sales status</th><th>Sales order</th><th class="n">Total</th></tr></thead><tbody>
          ${hit.map(q => `<tr><td><button class="btn link" type="button" data-qopen="${esc(q.number)}"><b>${esc(q.number)}</b></button></td><td>${esc(q.customer)}</td>
            <td>${esc(day(q.date_quoted || q.created))}</td><td><span class="chip ${esc(q.status)}">${esc(STATUS[q.status] || q.status)}</span></td>
            <td>${esc(q.sales_status || "Open")}</td><td>${esc(q.so_number || "")}</td><td class="n">${q.total != null ? esc(money(q.total, q.currency)) : ""}</td></tr>`).join("")}</tbody></table></div>`
          : `<div class="muted">${quotes.length ? "No quote matches." : "No quotes yet. Make one with + New quote."}</div>`}`;
    };
    show();
    $("#qp-f").addEventListener("input", show); $("#qp-f").addEventListener("change", show);
    $("#qp-res").addEventListener("click", e => { const b = e.target.closest("[data-qopen]"); if (b) open(b.dataset.qopen); });
    $("#qp-new").addEventListener("click", showNew);
    $("#qp-text").focus();
  }
  // Every quote page starts with a way back to the search.
  const backToQuotes = () => `<div class="noprint" style="margin:-8px 0 10px"><button class="btn link" type="button" onclick="SY2.quotesPage()">← All quotes</button></div>`;

  /* -- quote review: sales status and the split ----------------------------------------- */
  function salesCard(q, r) {
    const sp = r.split || {}, st = q.sales_status || "Open";
    const m = sp.material_percent_of_cost, p = sp.processing_percent_of_cost;
    return `<div class="card">
      <div class="row" style="justify-content:space-between;align-items:flex-start;gap:20px;flex-wrap:wrap">
        <div style="min-width:260px">
          <h2>Sales status</h2>
          <div class="row"><label class="sr" for="s-status">Sales status</label>
            <select id="s-status" style="padding:8px;border:1px solid var(--line);border-radius:8px;font:inherit">
              ${S.sales_statuses.map(s => `<option ${s === st ? "selected" : ""}>${esc(s)}</option>`).join("")}</select>
            <button class="btn" type="button" id="s-save">Set status</button></div>
          ${q.so_number ? "" : `<label style="display:block;margin-top:6px;font-size:13px"><input type="checkbox" id="s-res" checked> Reserve material from stock when the order is raised</label>`}
          <div class="muted" style="font-size:13px;margin-top:6px">${q.so_number ? `Sales order <b>${esc(q.so_number)}</b> · <button class="btn link" type="button" id="s-so">open in Sales orders</button>` : "Marking it Won raises a sales order."}</div>
          <div class="err" id="s-err" role="alert"></div>
        </div>
        <div style="flex:1;min-width:260px">
          <h2>Material and processing</h2>
          ${m == null ? `<div class="muted">Price the quote to see the split.</div>` : `
          <div class="split" role="img" aria-label="Material ${m}% of cost, processing ${p}%"><div class="m" style="width:${m}%"></div><div class="p" style="width:${p}%"></div></div>
          <table class="grid"><thead><tr><th></th><th class="n">Cost</th><th class="n">% of cost</th><th class="n">Sell</th></tr></thead><tbody>
            <tr><td><span class="lchip" style="background:#4a6a8a;color:#fff">Material</span> <span class="muted" style="font-size:12px">${esc((sp.material_items || []).join(", ").replace(/_/g, " "))}</span></td><td class="n">${esc(money(sp.material_cost, r.currency))}</td><td class="n">${esc(m)}%</td><td class="n">${esc(money(sp.material_sell, r.currency))}</td></tr>
            <tr><td><span class="lchip" style="background:#e8a33d">Processing</span> <span class="muted" style="font-size:12px">everything else</span></td><td class="n">${esc(money(sp.processing_cost, r.currency))}</td><td class="n">${esc(p)}%</td><td class="n">${esc(money(sp.processing_sell, r.currency))}</td></tr>
          </tbody></table>
          <div class="muted" style="font-size:12px;margin-top:4px">${sp.steel_lines_from_catalogue ? `${esc(sp.steel_lines_from_catalogue)} steel line(s) priced from the catalogue.` : `Steel priced from the rates file: <button class="btn link" type="button" id="s-cat">price it from the catalogue</button>.`}</div>`}
        </div></div></div>`;
  }
  function wireSales(q) {
    const b = $("#s-save"); if (!b) return;
    b.addEventListener("click", async () => {
      $("#s-err").textContent = "";
      const status = $("#s-status").value;
      if (!operator()) { $("#s-err").textContent = "Enter your name on a quote first, so the change is recorded against it."; return; }
      const had = q.so_number, res = $("#s-res") && $("#s-res").checked;
      try { current = await post(`/api/quotes/${q.number}/status`, {status, operator: operator()});
        let note = "";
        if (!had && current.so_number && res) {
          try { const m = await reserveOrder(current.so_number); const n = (m.pieces || []).length, b = (m.buy || []).reduce((a, x) => a + (x.status === "To order" ? x.qty : 0), 0);
            note = `; material reserved: ${n} piece${n === 1 ? "" : "s"} from stock, ${b} bar${b === 1 ? "" : "s"} to buy`; }
          catch (err) { note = `; material not reserved (${err.message}) - reserve it under Sales orders`; } }
        say(`Status: ${status}${current.so_number ? `, sales order ${current.so_number}` : ""}${note}.`); render(); loadList(); }
      catch (err) { $("#s-err").textContent = err.message; }
    });
    const so = $("#s-so"); if (so) so.addEventListener("click", () => orders({son: q.so_number}));
    const cat = $("#s-cat"); if (cat) cat.addEventListener("click", () => settings("catalogue"));
  }

  /* -- sales orders --------------------------------------------------------------------- */
  let oFilter = {customer: "", month: "", son: "", status: ""}, sent = "";
  async function sendToNesting(what) {
    try { const g = await post("/api/nest/send", what);
      sent = `<b>${esc(g.name)}</b> sent to Nesting: ${g.pieces} piece${g.pieces === 1 ? "" : "s"}. ${page("nesting.html", "Open Nesting")}`;
      say(`${g.name} sent to Nesting.`); await orders(); }
    catch (err) { $("#oerr").textContent = err.message; }
  }
  async function orders(pre) {
    nav("orders"); stopPoll(); current = null; renderList();
    if (pre) oFilter = {...oFilter, ...pre};
    const [custs, batches, msum] = await Promise.all([api("/api/customers"), api("/api/batches"), api("/api/stock/summary")]);
    const told = sent; sent = "";
    const qs = new URLSearchParams(Object.entries(oFilter).filter(([, v]) => v)).toString();
    const list = await api("/api/orders" + (qs ? "?" + qs : ""));
    $("#main").innerHTML = `<div class="card" style="max-width:none">
      <div class="row" style="justify-content:space-between"><h1>Sales orders</h1><span class="muted">${list.length} shown</span></div>
      ${told ? `<div class="note ok" role="status">${told}</div>` : ""}
      <form class="filters" id="ofilter">
        <div><label for="of-c">Customer</label><select id="of-c"><option value="">All customers</option>${custs.map(c => `<option value="${c.id}" ${String(c.id) === String(oFilter.customer) ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select></div>
        <div><label for="of-m">Month</label><input type="month" id="of-m" value="${esc(oFilter.month)}"></div>
        <div><label for="of-s">SO or quote no.</label><input type="text" id="of-s" value="${esc(oFilter.son)}" placeholder="SO00001" style="width:120px"></div>
        <div><label for="of-st">Status</label><select id="of-st"><option value="">Any status</option>${S.order_statuses.map(s => `<option ${s === oFilter.status ? "selected" : ""}>${esc(s)}</option>`).join("")}</select></div>
        <button class="btn" type="submit">Filter</button><button class="btn link" type="button" id="of-clear">Clear</button>
      </form>
      ${list.length ? `<div class="bulk noprint" id="obulk" hidden><span id="ocount"></span>
          <input type="text" id="bname" placeholder="Batch name" aria-label="Batch name" style="width:180px">
          <button class="btn" type="button" id="omake">Make production batch</button>
          <button class="btn primary" type="button" id="onest">Nest selected</button></div>
      <div style="overflow:auto"><table class="grid" style="min-width:760px"><thead><tr><th><input type="checkbox" id="oall" aria-label="Select all"></th><th>SO</th><th>Quote</th><th>Customer</th><th>Raised</th><th>Status</th><th>Batch</th><th class="n">Steel</th><th class="n">Pieces</th><th class="n">Value</th><th>Material</th></tr></thead><tbody>
      ${list.map(o => `<tr><td><input type="checkbox" class="osel" value="${esc(o.son)}" aria-label="Select ${esc(o.son)}" ${S.live_order_statuses.includes(o.status) ? "" : "disabled"}></td>
        <td><b>${esc(o.son)}</b></td><td><button class="btn link" type="button" data-q="${esc(o.quote)}">${esc(o.quote)}</button></td><td>${esc(o.customer)}</td><td>${esc(day(o.created))}</td>
        <td><select data-st="${esc(o.son)}" aria-label="Status of ${esc(o.son)}">${S.order_statuses.map(s => `<option ${s === o.status ? "selected" : ""}>${esc(s)}</option>`).join("")}</select></td>
        <td>${o.batch ? `${esc(o.batch)} <button class="btn link" type="button" data-rel="${esc(o.son)}" aria-label="Take ${esc(o.son)} out of its batch">×</button>` : ""}</td>
        <td class="n">${o.steel_t != null ? esc(imperial() ? (o.steel_t * 1.10231).toFixed(3) + " sh tn" : o.steel_t + " t") : ""}</td><td class="n">${esc(o.pieces ?? "")}</td><td class="n">${o.total != null ? esc(money(o.total, o.currency)) : ""}</td>
        <td style="white-space:nowrap">${(() => { const ms = msum[o.son]; const live = S.live_order_statuses.includes(o.status);
          if (ms && ms.cut_at) return `Cut ${esc(day(ms.cut_at))} <button class="btn link" type="button" data-om="${esc(o.son)}">View</button>`;
          const txt = ms && ms.reserved_at ? `${ms.reserved} reserved${ms.to_buy ? `, ${ms.to_buy} to buy` : ""}${ms.ordered ? `, ${ms.ordered} on order` : ""}` : ms && ms.reserved ? `${ms.reserved} reserved` : `<span class="muted">not reserved</span>`;
          return `${txt}${ms && ms.nesting ? ", in Nesting" : ""} ${live || (ms && ms.reserved_at) ? `<button class="btn link" type="button" data-om="${esc(o.son)}">${ms && ms.reserved_at ? "View" : "Reserve"}</button>` : ""}`; })()}</td></tr>`).join("")}
      </tbody></table></div>` : `<div class="muted">No sales orders${qs ? " match" : " yet. A quote marked Won becomes one"}.</div>`}
      <div class="err" id="oerr" role="alert"></div></div>
      <div id="omat"></div>
      <div class="card" style="max-width:none"><h2>Production batches</h2>
      ${batches.length ? `<table class="grid"><thead><tr><th>Batch</th><th>Made</th><th>Orders</th><th>Status</th><th></th></tr></thead><tbody>
        ${batches.map(b => `<tr><td><b>${esc(b.name)}</b></td><td>${esc(day(b.created))}</td><td>${esc(b.orders.join(", ") || "–")}</td><td>${b.cut_at ? `Cut ${esc(day(b.cut_at))}` : esc(b.status)}</td>
        <td>${b.orders.length && !(S.joined && b.cut_at) ? `<button class="btn" type="button" data-nb="${b.id}">Nest batch</button>` : ""}</td></tr>`).join("")}</tbody></table>`
      : `<div class="muted">Select live orders above and make a batch to nest them together.</div>`}</div>`;
    const f = $("#ofilter");
    f.addEventListener("submit", e => { e.preventDefault();
      oFilter = {customer: $("#of-c").value, month: $("#of-m").value, son: $("#of-s").value.trim(), status: $("#of-st").value}; orders(); });
    $("#of-clear").addEventListener("click", () => { oFilter = {customer: "", month: "", son: "", status: ""}; orders(); });
    const sel = () => [...document.querySelectorAll(".osel:checked")].map(c => c.value);
    const upd = () => { const n = sel().length, bar = $("#obulk"); if (bar) { bar.hidden = !n; $("#ocount").textContent = `${n} selected`; } };
    document.querySelectorAll(".osel").forEach(c => c.addEventListener("change", upd));
    const all = $("#oall"); if (all) all.addEventListener("change", () => { document.querySelectorAll(".osel:not(:disabled)").forEach(c => c.checked = all.checked); upd(); });
    document.querySelectorAll("[data-q]").forEach(b => b.addEventListener("click", () => { nav("quotes"); open(b.dataset.q); }));
    document.querySelectorAll("[data-st]").forEach(s => s.addEventListener("change", async () => {
      try { await post(`/api/orders/${s.dataset.st}`, {status: s.value}); say(`${s.dataset.st}: ${s.value}.`); orders(); }
      catch (err) { $("#oerr").textContent = err.message; } }));
    document.querySelectorAll("[data-rel]").forEach(b => b.addEventListener("click", async () => {
      await post("/api/batches/release", {son: b.dataset.rel}); orders(); }));
    const mk = $("#omake"); if (mk) mk.addEventListener("click", async () => {
      try { const b = await post("/api/batches", {name: $("#bname").value, orders: sel()}); say(`Batch ${b.name} made.`); orders(); }
      catch (err) { $("#oerr").textContent = err.message; } });
    const ns = $("#onest"); if (ns) ns.addEventListener("click", () => S.joined ? sendToNesting({orders: sel()}) : nesting({orders: sel()}));
    document.querySelectorAll("[data-nb]").forEach(b => b.addEventListener("click", () => S.joined ? sendToNesting({batch: Number(b.dataset.nb)}) : nesting({batch: Number(b.dataset.nb)})));
    document.querySelectorAll("[data-om]").forEach(b => b.addEventListener("click", async () => {
      if (b.textContent === "Reserve") { b.disabled = true; b.textContent = "Reserving…";
        try { await reserveOrder(b.dataset.om); say(`${b.dataset.om}: material reserved.`); await orders(); }
        catch (err) { $("#oerr").textContent = err.message; return; } }
      showOrderMaterial(b.dataset.om); }));
  }

  /* -- nesting: the bevel nest engine (nest_engine.js) on live jobs ----------------------- */
  let lastNest = null;
  // The engine's settings: its own defaults, with what was saved under Settings, Nesting over them.
  function nestCfg() {
    const d = DEFAULTS(), s = S.nest_engine || {};
    const cfg = {...d, ...s, machine: {...d.machine, ...(s.machine || {})},
      supply: {...d.supply, ...(s.supply || {}), mill: {...d.supply.mill, ...((s.supply || {}).mill || {})},
               remnant_by_code: {...d.supply.remnant_by_code, ...((s.supply || {}).remnant_by_code || {})}},
      price: {...d.price}};
    if (cfg.pair_mitres || cfg.mix_planes) cfg.block_mode = false;   // as the bevel nest app does
    return cfg;
  }
  // No catalogue lookup inside the engine: Steel Yield's parts are already named and weighed.
  const NOCAT = {lookup: () => null, byDims: () => null, regionAlias: () => ""};
  async function nesting(src) {
    nav("nesting"); stopPoll(); current = null; renderList();
    await load();
    const live = S.live_order_statuses;
    const [ordersAll, batches] = await Promise.all([api("/api/orders"), api("/api/batches")]);
    const liveOrders = ordersAll.filter(o => live.includes(o.status));
    const pick = src || {}, cfg = nestCfg(), m = cfg.machine;
    const on = [cfg.combine_grades && "grades combined", cfg.flip_parts && "parts turned end-for-end", cfg.pair_mitres && "mitres paired",
      cfg.force_square && "unsawable angles as square", cfg.mix_planes && "web and flange planes", cfg.phase_mode !== "off" && `orders kept apart (${cfg.phase_mode})`,
      cfg.long_pos !== "off" && `longest part at the ${cfg.long_pos}`, cfg.tack_small && `small parts tacked into ${len(cfg.run_min)} runs`,
      cfg.square_front && "square front cut", cfg.block_mode && "block (longest-point) basis"].filter(Boolean);
    $("#main").innerHTML = `<div class="card" style="max-width:none">
      <h1>Nesting</h1>
      <p class="muted" style="margin-top:-4px">Live jobs only (${esc(live.join(" or "))}), nested by section and grade on the bevel nest engine.
        Stock lengths, premiums and price come from the catalogue${cfg.supply.mode === "mill" ? "; supplied <b>to length from the mill</b>" : ""}.</p>
      <p class="muted" style="font-size:13px">Saw: kerf ${esc(len(m.cut_width))}, clear cut ${esc(len(m.clear_cut))}, clamp ${esc(len(m.clamp_distance))}, max ${esc(m.max_cw)}° CW / ${esc(m.max_ccw)}° CCW, ${esc(m.feed)}.
        ${on.length ? "Rules: " + esc(on.join(", ")) + "." : ""} Effort ${esc(cfg.effort)}. <button class="btn link" type="button" id="nset">Change in Settings, Nesting</button></p>
      <form id="nform" class="noprint">
        <fieldset style="border:0;padding:0;margin:0"><legend class="sr">Nest by</legend>
        <div class="row" style="gap:18px;margin-bottom:8px">
          <label><input type="radio" name="nby" value="orders" ${pick.batch == null ? "checked" : ""}> Sales orders</label>
          <label><input type="radio" name="nby" value="batch" ${pick.batch != null ? "checked" : ""}> Production batch</label></div></fieldset>
        <div id="nby-orders" ${pick.batch != null ? "hidden" : ""}>
          ${liveOrders.length ? `<div style="max-height:220px;overflow:auto;border:1px solid var(--line);border-radius:8px;padding:6px 10px">
            ${liveOrders.map(o => `<label style="display:block;padding:3px 0"><input type="checkbox" class="nord" value="${esc(o.son)}" ${(pick.orders || []).includes(o.son) ? "checked" : ""}>
              <b>${esc(o.son)}</b> · ${esc(o.customer)} · ${esc(o.quote)} · ${esc(o.status)}${o.batch ? ` · in ${esc(o.batch)}` : ""}</label>`).join("")}</div>`
          : `<div class="note warn">No live sales orders. Mark a quote Won to raise one.</div>`}</div>
        <div id="nby-batch" ${pick.batch == null ? "hidden" : ""}>
          <select id="nbatch" style="padding:8px;border:1px solid var(--line);border-radius:8px;font:inherit">${batches.map(b => `<option value="${b.id}" ${b.id === pick.batch ? "selected" : ""}>${esc(b.name)} (${b.orders.length} orders)</option>`).join("") || "<option value=''>No batches yet</option>"}</select></div>
        <div class="row" style="margin-top:12px"><button class="btn primary" type="submit">Nest</button><span class="err" id="nerr" role="alert"></span></div>
      </form></div><div id="nres"></div>`;
    $("#nset").addEventListener("click", () => settings("nesting"));
    document.querySelectorAll("[name=nby]").forEach(r => r.addEventListener("change", () => {
      const byBatch = document.querySelector("[name=nby]:checked").value === "batch";
      $("#nby-orders").hidden = byBatch; $("#nby-batch").hidden = !byBatch; }));
    $("#nform").addEventListener("submit", async e => {
      e.preventDefault(); $("#nerr").textContent = "";
      const byBatch = document.querySelector("[name=nby]:checked").value === "batch";
      const body = byBatch ? {batch: $("#nbatch").value} : {orders: [...document.querySelectorAll(".nord:checked")].map(c => c.value)};
      if (!byBatch && !body.orders.length) { $("#nerr").textContent = "Tick the orders to nest."; return; }
      if (byBatch && !body.batch) { $("#nerr").textContent = "Make a batch under Sales orders first."; return; }
      $("#nres").innerHTML = `<div class="card row"><div class="spinner" aria-hidden="true"></div> Nesting…</div>`;
      try { if (byBatch) { await nestBatch(Number(body.batch)); say("Batch nested."); return; }
        const got = await post("/api/nest/parts", body); await new Promise(r => setTimeout(r, 30)); lastNest = runNest(got, nestCfg()); showNest(lastNest); say("Nested."); }
      catch (err) { $("#nres").innerHTML = ""; $("#nerr").textContent = err.message; }
    });
    if (pick.orders && pick.orders.length || pick.batch != null) $("#nform").requestSubmit();
  }
  // Prepare with the engine, then nest each section and grade on the catalogue's lengths and prices.
  function runNest(got, cfg) {
    const prep = prepare(got.parts, NOCAT, cfg, {});
    const groups = [], missing = [];
    for (const g of prep.groups) {
      const st = (got.stock || {})[`${g.ncName || g.profile}|${g.parts[0].grade}`] || (got.stock || {})[`${g.profile}|${g.grade}`];
      const lens = st ? st.lengths.map(l => l.length_mm) : [];
      if (cfg.supply.mode !== "mill" && (!st || !lens.length)) { missing.push({g, why: st ? "no available stock lengths in the catalogue" : "not in the catalogue"}); continue; }
      const c = JSON.parse(JSON.stringify(cfg));
      // Lengths with no premium are the standard set; lengths carrying a premium are offered as the engine
      // offers premium lengths: nested both ways, and shown where they save money. Only premium lengths held: use them.
      const std = st ? st.lengths.filter(l => !l.premium_per_t).map(l => l.length_mm) : [];
      const std2 = std.length ? std : lens.length ? lens : [c.supply.mill.max];
      c.supply.stock = {[g.family]: std2, open: std2};
      c.supply.premium = st && std.length ? st.lengths.filter(l => l.premium_per_t).map(l => ({profile: "*", length: l.length_mm, supplier: "catalogue", premium_gbp_t: l.premium_per_t, on: true})) : [];
      c.price.base_gbp_t = st && st.base_per_t != null ? st.base_per_t : 0;
      const r = nestOne(g, c); r.stock = st; r.cfg = c;
      groups.push(r);
    }
    return {orders: got.orders, skipped: got.skipped, exceptions: prep.exceptions, groups, missing, cfg};
  }
  function showNest(res) {
    const ccy = (typeof fx !== "undefined" && fx.base) || "GBP";
    const nested = res.groups.filter(r => r.scen && r.scen.std);
    const tot = nested.reduce((a, r) => { const s = r.scen.std.sum; a.bars += s.bars; a.kg += s.ordered_kg; a.net += s.net_kg; a.cost += s.cost_gbp; a.rem += s.remnant_kg; return a; }, {bars: 0, kg: 0, net: 0, cost: 0, rem: 0});
    const colour = it => it.type === "part" ? "#cfdbe8" : it.type === "gap" ? (it.shared ? "#f6c6c0" : "#e3e8ee") : "#9aa7b4";
    $("#nres").innerHTML = `<div class="card" style="max-width:none">
      <div class="row" style="justify-content:space-between;flex-wrap:wrap"><div><h2 style="margin:0">Cut list for ${esc(res.orders.join(", "))}</h2>
        <div class="muted">${nested.length} section${nested.length === 1 ? "" : "s"} · ${tot.bars} bar${tot.bars === 1 ? "" : "s"} · ${esc(kg(tot.kg))} ordered · yield ${tot.kg ? (100 * tot.net / tot.kg).toFixed(1) : "–"}% · remnant ${esc(kg(tot.rem))}${tot.cost ? ` · steel ${esc(money(tot.cost, ccy))}` : ""}</div></div>
        <div class="row noprint"><button class="btn" type="button" id="ncsv">Download cut list (CSV)</button><button class="btn" type="button" onclick="window.print()">Print</button></div></div></div>
      ${res.missing.length ? `<div class="card" style="max-width:none"><div class="note warn"><b>Not nested, the catalogue cannot supply them:</b> ${res.missing.map(x => `${esc(x.g.profile)} ${esc(x.g.grade)} (${esc(x.why)})`).join(", ")}. <button class="btn link" type="button" data-gocat>Add them in Settings, Catalogue</button>.</div></div>` : ""}
      ${res.groups.map(r => {
        const g = r.g, sc = r.scen && r.scen.std, s = sc && sc.sum;
        return `<div class="card" style="max-width:none">
        <div class="row" style="justify-content:space-between;flex-wrap:wrap"><h2 style="margin:0">${esc(g.profile)} <span class="muted" style="font-weight:400">${esc(g.grade || "any grade")}</span></h2>
          ${s ? `<div class="muted">${s.pieces} piece${s.pieces === 1 ? "" : "s"} · ${s.bars} bar${s.bars === 1 ? "" : "s"} · yield ${s.yield_pct.toFixed(1)}% · waste ${s.waste_pct.toFixed(1)}%${s.mitre_shared ? ` · ${s.mitre_shared} shared mitre cut${s.mitre_shared === 1 ? "" : "s"}` : ""}${s.bevel_pcs ? ` · ${s.bevel_pcs} bevelled` : ""}${s.cost_gbp ? ` · ${esc(money(s.cost_gbp, ccy))}` : ""}</div>` : ""}</div>
        ${r.fail ? `<div class="note warn">${esc(r.fail)}</div>` : ""}
        ${r.premiumSaving ? `<div class="note ok">Premium lengths would save ${esc(money(r.premiumSaving.gbp, ccy))} and ${esc(kg(r.premiumSaving.kg))} of waste: ${esc(Object.keys(r.scen.prem.sum.lengths).map(l => len(+l)).join(", "))}.</div>` : ""}
        ${s ? `<div style="margin:6px 0"><b>Buy:</b> ${Object.entries(s.lengths).map(([L, n]) => `<span class="lchip">${n} × ${esc(len(+L))}</span>`).join(" ")}
          <span class="muted" style="font-size:12px"> · ordered ${esc(kg(s.ordered_kg))}, parts ${esc(kg(s.net_kg))}, cut loss ${esc(kg(s.cut_kg))}, scrap ${esc(kg(s.scrap_kg))}, remnant ${esc(kg(s.remnant_kg))} (from ${esc(len(s.remnant_min))})</span></div>` : ""}
        ${s ? sc.res.bars.map((b, i) => `<div style="margin-top:10px">
          <div class="row" style="justify-content:space-between;font-size:13px"><span><b>Bar ${i + 1}</b> · ${esc(len(b.L))} · ${b.seq.length} piece${b.seq.length === 1 ? "" : "s"}${b.plane && b.plane !== "square" ? ` · ${esc(b.plane)} cuts` : ""}</span>
            <span class="muted">parts ${b.rep.parts_pct.toFixed(1)}% · ${b.rep.remnant_mm ? `remnant ${esc(len(b.rep.remnant_mm))}` : `scrap ${esc(len(b.drop))}`}</span></div>
          <div class="barviz" role="img" aria-label="Bar ${i + 1}: ${esc(b.seq.map(e => e.p.mark).join(", "))}" style="background:#fff">
            ${b.items.map(it => `<div class="seg" style="width:${Math.max(0, 100 * (it.e - it.s) / b.L)}%;background:${colour(it)};border-right:${it.type === "gap" && it.shared ? "2px dashed #c0392b" : "1px solid #2b3a4d"}" title="${esc(it.type === "part" ? `${it.ent.p.mark} ${len(it.ent.p.length)}${it.ent.flip ? " (turned)" : ""}` : `${it.type}${it.reason ? ": " + it.reason : ""} ${len(it.e - it.s)}`)}">${it.type === "part" ? esc(it.ent.p.mark) : ""}</div>`).join("")}
            <div class="seg" style="flex:1;background:${b.rep.remnant_mm ? "#dfeedd" : "repeating-linear-gradient(45deg,#f4f6f8,#f4f6f8 4px,#e3e8ee 4px,#e3e8ee 8px)"}"></div></div>
          <div style="overflow:auto"><table class="grid" style="font-size:12px;min-width:640px"><thead><tr><th>#</th><th>Mark</th><th>Order</th><th class="n">Length</th><th class="n">From</th><th>Ends (lead / trail)</th><th>Cut before it</th></tr></thead><tbody>
            ${(() => { let n = 0; return b.items.map((it, k) => { if (it.type !== "part") return ""; const e = it.ent, gap = b.items[k - 1];
              const lead = e.flip ? e.p.tiltE : e.p.tiltS, trail = e.flip ? e.p.tiltS : e.p.tiltE, deg = t => Math.abs(t) > 0.01 ? `${(+t).toFixed(2)}°` : "square";
              return `<tr><td>${++n}</td><td><b>${esc(e.p.mark)}</b></td><td>${esc(e.p.order)}</td><td class="n">${esc(len(e.p.length))}</td><td class="n">${esc(len(it.s))}</td>
                <td>${deg(lead)} / ${deg(trail)}${e.flip ? " <span class='muted'>(turned)</span>" : ""}${e.p.plane === "flange" ? " <span class='muted'>flange plane</span>" : ""}</td>
                <td>${gap.type === "clear" ? `clear cut ${esc(len(gap.e - gap.s))}` : `${esc(gap.reason || "")} ${esc(len(gap.e - gap.s))}`}</td></tr>`; }).join(""); })()}</tbody></table></div></div>`).join("") : ""}
        ${r.tooLong && r.tooLong.length ? `<div class="note warn"><b>Longer than the longest bar:</b> ${r.tooLong.map(p => `${esc(p.mark)} ${esc(len(p.length))}`).join(", ")}</div>` : ""}
      </div>`; }).join("")}
      ${res.exceptions.length ? `<div class="card" style="max-width:none"><h2>Exceptions, not nested</h2><table class="grid"><thead><tr><th>Mark</th><th>Section</th><th>Order</th><th>Why</th></tr></thead><tbody>
        ${res.exceptions.map(x => `<tr><td>${esc(x.p.mark)}</td><td>${esc(x.p.name)}</td><td>${esc(x.p.order)}</td><td>${esc(x.why)}</td></tr>`).join("")}</tbody></table></div>` : ""}
      ${res.skipped.length ? `<div class="card" style="max-width:none"><h2>Not nested in lengths</h2><div class="muted">${res.skipped.length} line(s): ${esc([...new Set(res.skipped.map(s => `${s.mark} (${s.why.split(":")[0]})`))].slice(0, 20).join(", "))}${res.skipped.length > 20 ? " …" : ""}.</div></div>` : ""}`;
    document.querySelectorAll("[data-gocat]").forEach(b => b.addEventListener("click", () => settings("catalogue")));
    $("#ncsv").addEventListener("click", () => {
      const rows = [["section", "grade", "bar", "stock", "position", "mark", "order", "length", "from", "lead end deg", "trail end deg", "turned", "cut before", "bar remnant", "bar scrap"]];
      res.groups.forEach(r => { const sc = r.scen && r.scen.std; if (!sc) return; sc.res.bars.forEach((b, i) => { let n = 0; b.items.forEach((it, k) => { if (it.type !== "part") return; const e = it.ent, gap = b.items[k - 1];
        rows.push([r.g.profile, r.g.grade, i + 1, len(b.L, false), ++n, e.p.mark, e.p.order, len(e.p.length, false), len(it.s, false),
          (e.flip ? e.p.tiltE : e.p.tiltS) || 0, (e.flip ? e.p.tiltS : e.p.tiltE) || 0, e.flip ? "yes" : "", gap.type === "clear" ? "clear cut" : gap.reason, len(b.rep.remnant_mm, false), len(b.drop - b.rep.remnant_mm, false)]); }); }); });
      const blob = new Blob(["﻿" + rows.map(r => r.map(v => `"${String(v).replace(/"/g, '""')}"`).join(";")).join("\r\n")], {type: "text/csv"});
      const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = `Cut list ${res.orders.join(" ")}.csv`; a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    });
  }

  /* -- material at quote stage: flat rate, or the quote's own nest ------------------------ */
  const autoNested = new Set();
  function materialCard(q, r) {
    const m = r.material || {mode: (S.material_pricing || {}).mode || "flat"};
    const fixed = q.status === "APPROVED" || q.status === "SENT";
    const pct = (S.material_pricing || {}).remnant_charge_percent ?? 100;
    const dis = fixed ? "disabled" : "";
    return `<div class="card" style="max-width:none" id="matcard">
      <div class="row" style="justify-content:space-between;flex-wrap:wrap"><h2 style="margin:0">Material</h2>
        ${m.mode === "nested" && !fixed ? `<button class="btn" type="button" id="matrenest">Nest again</button>` : ""}</div>
      <fieldset style="border:0;padding:0;margin:8px 0 0"><legend class="sr">Price the material</legend>
        <label style="display:block;margin:4px 0"><input type="radio" name="matmode" value="flat" ${m.mode !== "nested" ? "checked" : ""} ${dis}> <b>Flat rate</b>
          <span class="muted" style="font-size:13px">· each part's own weight at the catalogue rate for the shortest stock length it fits</span></label>
        <label style="display:block;margin:4px 0"><input type="radio" name="matmode" value="nested" ${m.mode === "nested" ? "checked" : ""} ${dis}> <b>Nested</b>
          <span class="muted" style="font-size:13px">· the bars the nest buys: parts with their cut loss and scrap, and the remnant off-cuts at ${esc(pct)}% of their value</span></label>
      </fieldset>
      ${fixed ? `<p class="muted" style="font-size:13px">The quote is ${esc(q.status.toLowerCase())}; its material is fixed.</p>` : ""}
      <div class="err" id="materr" role="alert"></div>
      ${m.mode === "nested" ? `<div id="matnest" style="margin-top:8px"><div class="row"><div class="spinner" aria-hidden="true"></div> Loading the nest…</div></div>` : ""}
    </div>`;
  }
  async function setMaterial(q, mode, withNest) {
    $("#materr").textContent = "";
    const box = $("#matnest"); if (box) box.innerHTML = `<div class="row"><div class="spinner" aria-hidden="true"></div> Nesting…</div>`;
    try {
      let nest = null;
      if (withNest) { const got = await api(`/api/quotes/${q.number}/nest`); await new Promise(r => setTimeout(r, 30)); nest = await makeQuoteNest(q, got); }
      current = await post(`/api/quotes/${q.number}/material`, {operator: operator() || q.operator, mode, nest});
      render(); loadList();
      say(`Material ${mode === "nested" ? "from the nest" : "at a flat rate"}: quote now ${money(current.result.total, current.result.currency)}.`);
    } catch (err) { const e = $("#materr"); if (e) e.textContent = err.message; if (box) box.innerHTML = ""; }
  }
  function wireMaterial(q) {
    const card = $("#matcard"); if (!card) return;
    const r = q.result || {}, m = r.material || {}, fixed = q.status === "APPROVED" || q.status === "SENT";
    card.querySelectorAll("[name=matmode]").forEach(x => x.addEventListener("change", () => setMaterial(q, x.value, x.value === "nested")));
    const again = $("#matrenest"); if (again) again.addEventListener("click", () => setMaterial(q, "nested", true));
    if (m.mode !== "nested") return;
    api(`/api/quotes/${q.number}/nest`).then(got => {
      const tag = `${q.number}|${got.fingerprint}`;
      if (!fixed && (!got.nest || got.stale) && !autoNested.has(tag)) { autoNested.add(tag); return setMaterial(q, "nested", true); }
      showQuoteNest(q, r, got);
    }).catch(err => { $("#materr").textContent = err.message; const b = $("#matnest"); if (b) b.innerHTML = ""; });
  }
  // One bar of the engine's result, in the form a nest is kept in.
  function viewOf(b) {
    return b.items.map(it => ({t: it.type, s: it.s, e: it.e, k: it.type === "part" ? it.ent.p.key : null, flip: it.type === "part" && !!it.ent.flip,
      lead: it.type === "part" ? (it.ent.flip ? it.ent.p.tiltE : it.ent.p.tiltS) : 0, trail: it.type === "part" ? (it.ent.flip ? it.ent.p.tiltS : it.ent.p.tiltE) : 0,
      shared: !!it.shared, why: it.reason || ""}));
  }
  const barOut = (b, h) => ({L: b.L, stock_id: h ? h.id : null, kind: h ? h.kind : "buy", remnant_mm: b.rep.remnant_mm, pieces: b.seq.map(e => e.p.key), view: viewOf(b)});
  async function makeQuoteNest(q, got) {
    const res = runNest(got, nestCfg());
    const groups = res.groups.filter(x => x.scen && x.scen.std).map(x => ({
      profile: x.g.profile, grade: x.g.grade || (x.g.parts[0] || {}).grade || "", remnant_min: x.scen.std.sum.remnant_min,
      bars: x.scen.std.res.bars.map(b => { const o = barOut(b, null); delete o.stock_id; delete o.kind; return o; })}));
    const miss = res.missing.map(x => `${x.g.profile} ${x.g.grade || ""} (${x.why})`).concat(res.exceptions.map(x => `${x.p.mark}: ${x.why}`));
    return {fingerprint: got.fingerprint, groups, notes: miss};
  }
  // Nest on what is held first - free remnants, then bars in stock, shortest first, each piece once -
  // and then on the catalogue's stock lengths: those are the bars to buy.
  function nestHeld(got, cfg) {
    const prep = prepare(got.parts, NOCAT, cfg, {});
    const groups = [], notes = prep.exceptions.map(x => `${x.p.mark}: ${x.why}`), used = new Set();
    for (const g of prep.groups) {
      const grade = g.grade || (g.parts[0] || {}).grade || "";
      const st = (got.stock || {})[`${g.ncName || g.profile}|${(g.parts[0] || {}).grade}`] || (got.stock || {})[`${g.profile}|${grade}`];
      const out = {profile: g.profile, grade, remnant_min: null, bars: []};
      const one = (parts, lengths, mill) => { const c = JSON.parse(JSON.stringify(cfg)); if (!mill) c.supply.mode = "stock";
        c.supply.stock = {[g.family]: lengths, open: lengths}; c.supply.premium = []; c.price.base_gbp_t = st && st.base_per_t != null ? st.base_per_t : 0;
        return nestOne({...g, parts}, c); };
      let left = g.parts.map(p => ({...p}));
      for (const h of ((st && st.held) || []).filter(h => !used.has(h.id))) {
        const now = left.filter(p => p.qty > 0); if (!now.length) break;
        const r = one(now, [h.L], false), sc = r.scen && r.scen.std; if (!sc) continue;
        const best = sc.res.bars.reduce((a, b) => !a || b.rep.parts_pct > a.rep.parts_pct ? b : a, null);
        if (!best || !best.seq.length) continue;
        used.add(h.id); out.remnant_min = sc.sum.remnant_min; out.bars.push(barOut(best, h));
        for (const e of best.seq) { const p = left.find(x => x.key === e.p.key && x.qty > 0); if (p) p.qty--; }
      }
      left = left.filter(p => p.qty > 0);
      if (left.length) {
        const lens = st ? st.lengths.map(l => l.length_mm) : [], std = st ? st.lengths.filter(l => !l.premium_per_t).map(l => l.length_mm) : [];
        if (cfg.supply.mode !== "mill" && !lens.length) notes.push(`${g.profile} ${grade}: ${left.reduce((a, p) => a + p.qty, 0)} piece(s) not nested, ${st ? "no stock lengths in the catalogue" : "not in the catalogue"}`);
        else { const r = one(left, std.length ? std : lens.length ? lens : [cfg.supply.mill.max], cfg.supply.mode === "mill"), sc = r.scen && r.scen.std;
          if (sc) { sc.res.bars.forEach(b => out.bars.push(barOut(b, null))); out.remnant_min = sc.sum.remnant_min; }
          if (r.fail) notes.push(`${g.profile}: ${r.fail}`);
          if (r.tooLong && r.tooLong.length) notes.push(`${g.profile}: longer than any bar - ${r.tooLong.map(p => p.mark).join(", ")}`); }
      }
      if (out.bars.length) groups.push(out);
    }
    return {groups, notes};
  }
  // A kept nest drawn: each section, its bars with the pieces on them, their end cuts and features, and the remnants.
  function nestGroups(n, parts) {
    const deg = t => Math.abs(t) > 0.01 ? `${(+t).toFixed(1)}°` : "square";
    const T = {bars: 0, ord: 0, net: 0, rem: 0, remN: 0, held: 0, buy: 0};
    const src = b => b.kind === "remnant" ? `<span class="fchip" style="background:#e6f0fa">stock remnant #${b.stock_id}</span>` : b.kind === "bar" ? `<span class="fchip" style="background:#e6f0fa">stock bar #${b.stock_id}</span>` : b.kind === "buy" ? `<span class="fchip" style="background:#fdf0dc">to buy</span>` : "";
    const html = n.groups.map(g => {
      const kgm = (parts[(g.bars[0].pieces || [])[0]] || {}).kgm || 0, lens = {}, fromStock = [];
      let ord = 0, net = 0, rem = 0, remN = 0;
      g.bars.forEach(b => { if (b.stock_id) fromStock.push(b); else lens[b.L] = (lens[b.L] || 0) + 1; ord += b.L; rem += b.remnant_mm; if (b.remnant_mm) remN++; b.pieces.forEach(k => net += (parts[k] || {}).length || 0); });
      const k = mm => mm / 1000 * kgm;
      T.bars += g.bars.length; T.ord += k(ord); T.net += k(net); T.rem += k(rem); T.remN += remN; T.held += fromStock.length; T.buy += g.bars.length - fromStock.length;
      return `<div style="border-top:1px solid var(--line);margin-top:12px;padding-top:10px">
        <div class="row" style="justify-content:space-between;flex-wrap:wrap"><h3 style="margin:0">${esc(g.profile)} <span class="muted" style="font-weight:400">${esc(g.grade || "any grade")}</span></h3>
          <span class="muted">${g.bars.length} bar${g.bars.length === 1 ? "" : "s"} · yield ${ord ? (100 * net / ord).toFixed(1) : "–"}% · ${remN ? `${remN} remnant${remN === 1 ? "" : "s"} left, ${esc(kg(k(rem)))}` : "no remnants left"}</span></div>
        <div style="margin:6px 0">${fromStock.length ? `<b>From stock:</b> ${fromStock.map(b => `<span class="lchip">#${b.stock_id} ${esc(b.kind)} ${esc(len(b.L))}</span>`).join(" ")} ` : ""}
          ${Object.keys(lens).length ? `<b>Buy:</b> ${Object.entries(lens).map(([L, c]) => `<span class="lchip">${c} × ${esc(len(+L))}</span>`).join(" ")}` : ""}
          <span class="muted" style="font-size:12px"> · ${esc(kg(k(ord)))} of bar, parts ${esc(kg(k(net)))}${g.remnant_min ? ` · an off-cut from ${esc(len(g.remnant_min))} is kept as a remnant` : ""}</span></div>
        ${g.bars.map((b, i) => `<div style="margin-top:10px">
          <div class="row" style="justify-content:space-between;font-size:13px"><span><b>Bar ${i + 1}</b> · ${esc(len(b.L))} · ${b.pieces.length} piece${b.pieces.length === 1 ? "" : "s"} ${src(b)}</span>
            <span>${b.remnant_mm ? `<span class="fchip" style="background:#dfeedd">remnant ${esc(len(b.remnant_mm))} · ${esc(kg(k(b.remnant_mm)))}</span>` : `<span class="muted">scrap ${esc(len(b.scrap_mm))}</span>`}</span></div>
          <div class="barviz" role="img" aria-label="Bar ${i + 1}: ${esc(b.pieces.map(x => (parts[x] || {}).mark).join(", "))}${b.remnant_mm ? `, remnant ${esc(len(b.remnant_mm))}` : ""}" style="background:#fff">
            ${b.view.map(it => `<div class="seg" style="width:${Math.max(0, 100 * (it.e - it.s) / b.L)}%;background:${it.t === "part" ? "#cfdbe8" : it.t === "gap" ? (it.shared ? "#f6c6c0" : "#e3e8ee") : "#9aa7b4"};border-right:1px solid #2b3a4d"
              title="${esc(it.t === "part" ? `${(parts[it.k] || {}).mark} ${len((parts[it.k] || {}).length)}` : `${it.t}${it.why ? ": " + it.why : ""} ${len(it.e - it.s)}`)}">${it.t === "part" ? esc((parts[it.k] || {}).mark || "") : ""}</div>`).join("")}
            ${b.scrap_mm ? `<div class="seg" style="width:${100 * b.scrap_mm / b.L}%;background:repeating-linear-gradient(45deg,#f4f6f8,#f4f6f8 4px,#e3e8ee 4px,#e3e8ee 8px)" title="scrap ${esc(len(b.scrap_mm))}"></div>` : ""}
            ${b.remnant_mm ? `<div class="seg" style="flex:1;background:#b9dcb4;font-size:11px" title="remnant ${esc(len(b.remnant_mm))}">remnant</div>` : `<div class="seg" style="flex:1"></div>`}</div>
          <div style="overflow:auto"><table class="grid" style="font-size:12px;min-width:680px"><thead><tr><th>#</th><th>Mark</th><th>Order / drawing</th><th class="n">Length</th><th class="n">From</th><th>Ends (lead / trail)</th><th>Features</th></tr></thead><tbody>
            ${b.view.filter(it => it.t === "part").map((it, j) => { const p = parts[it.k] || {};
              return `<tr><td>${j + 1}</td><td><b>${esc(p.mark || "")}</b></td><td>${esc([p.order !== p.quote ? p.order : "", p.drawing].filter(Boolean).join(" · "))}</td><td class="n">${esc(len(p.length))}</td><td class="n">${esc(len(it.s))}</td>
                <td>${deg(it.lead)} / ${deg(it.trail)}${it.flip ? " <span class='muted'>(turned)</span>" : ""}</td>
                <td>${(p.features || []).length ? p.features.map(f => `<span class="fchip">${esc(f)}</span>`).join(" ") : `<span class="muted">plain cut</span>`}</td></tr>`; }).join("")}
          </tbody></table></div></div>`).join("")}
      </div>`; }).join("");
    return {html, T};
  }
  function showQuoteNest(q, r, got) {
    const box = $("#matnest"); if (!box) return;
    const n = got.nest;
    if (!n) { box.innerHTML = `<div class="note warn">Not nested yet.</div>`; return; }
    const parts = Object.fromEntries(got.parts.map(p => [p.key, p]));
    const cur = r.currency, remItem = (r.items || []).find(i => i.item === "remnant");
    const nested = new Set(n.groups.flatMap(g => g.bars.flatMap(b => b.pieces)));
    const flat = got.parts.filter(p => !nested.has(p.key));
    const {html, T} = nestGroups(n, parts);
    box.innerHTML = `<div class="note ok" style="margin:0">Nested ${esc(new Date(n.made_at).toLocaleString(undefined, {dateStyle: "short", timeStyle: "short"}))}: ${T.bars} bar${T.bars === 1 ? "" : "s"} · ordered ${esc(kg(T.ord))} · parts ${esc(kg(T.net))} · yield ${T.ord ? (100 * T.net / T.ord).toFixed(1) : "–"}%
        · <b>${T.remN} remnant off-cut${T.remN === 1 ? "" : "s"}, ${esc(kg(T.rem))}${remItem ? `, ${esc(money(remItem.cost, cur))} on the quote (${esc(r.material.remnant_percent)}% of value)` : ""}</b></div>
      ${flat.length || (n.notes || []).length ? `<div class="note warn"><b>At the flat rate, not in the nest:</b> ${esc([...new Set(flat.map(p => `${p.mark} ${p.name}`))].slice(0, 20).join(", "))}${(n.notes || []).length ? `<br>${esc(n.notes.join("; "))}` : ""}</div>` : ""}
      ${got.skipped.length ? `<p class="muted" style="font-size:13px">Plates and parts with no length stay at the flat rate: ${esc([...new Set(got.skipped.map(s => s.mark))].slice(0, 20).join(", "))}${got.skipped.length > 20 ? " …" : ""}.</p>` : ""}
      ${html}`;
  }

  /* -- sales orders: material reserved from stock ---------------------------------------- */
  async function reserveOrder(son) {
    const got = await api(`/api/orders/${son}/material`);
    await new Promise(r => setTimeout(r, 30));
    const nest = nestHeld(got, nestCfg());
    return post(`/api/orders/${son}/reserve`, {nest});
  }
  function materialHTML(m, parts, what) {
    const n = m.nest;
    if (!n) return `<div class="note warn" style="margin:0">No material reserved for ${esc(what)}.</div>`;
    const {html, T} = nestGroups(n, parts);
    const buy = (m.buy || []);
    return `<div class="note ok" style="margin:0">Nested ${esc(new Date(n.made_at).toLocaleString(undefined, {dateStyle: "short", timeStyle: "short"}))}: ${T.bars} bar${T.bars === 1 ? "" : "s"} ·
        <b>${T.held} from stock</b>, <b>${T.buy} to buy</b> · parts ${esc(kg(T.net))} of ${esc(kg(T.ord))} · ${T.remN} remnant${T.remN === 1 ? "" : "s"} will be left, ${esc(kg(T.rem))}</div>
      ${(n.notes || []).length ? `<div class="note warn">${esc(n.notes.join("; "))}</div>` : ""}
      ${buy.length ? `<h3 style="margin:12px 0 4px">To buy</h3><table class="grid" style="font-size:13px"><thead><tr><th>Section</th><th>Grade</th><th class="n">Length</th><th class="n">Qty</th><th>Status</th><th>Ref</th></tr></thead><tbody>
        ${buy.map(b => `<tr><td>${esc(b.designation)}</td><td>${esc(b.grade)}</td><td class="n">${esc(len(b.length_mm))}</td><td class="n">${b.qty}</td><td>${esc(b.status)}</td><td>${esc(b.ref)}</td></tr>`).join("")}</tbody></table>` : ""}
      ${html}`;
  }
  async function showOrderMaterial(son) {
    const box = $("#omat"); if (!box) return;
    box.innerHTML = `<div class="card row" style="max-width:none"><div class="spinner" aria-hidden="true"></div> Loading ${esc(son)}…</div>`;
    try {
      const got = await api(`/api/orders/${son}/material`);
      const parts = Object.fromEntries(got.parts.map(p => [p.key, p]));
      const cut = got.material.cut_at, some = got.material.pieces_cut, short = got.material.short, odd = got.material.unknown || [];
      box.innerHTML = `<div class="card" style="max-width:none"><div class="row" style="justify-content:space-between;flex-wrap:wrap"><h2 style="margin:0">Material for ${esc(son)}</h2>
          <div class="row" ${cut ? "hidden" : ""}><button class="btn primary" type="button" id="om-res" ${some ? "hidden" : ""}>${got.material.nest ? "Reserve again" : "Reserve material"}</button>
          ${got.material.nest ? `<button class="btn" type="button" id="om-rel">Release material</button>` : ""}</div></div>
        <p class="muted" style="font-size:13px" ${cut || some ? "hidden" : ""}>Nested on free remnants first, then bars in stock, then the catalogue's lengths. Reserving again releases what ${esc(son)} holds and nests it afresh.</p>
        <div class="err" id="om-err" role="alert"></div>
        ${cut ? `<div class="note ok">Cut ${esc(day(cut))}.</div>` : ""}
        ${some && !cut ? `<div class="note ok">${some} piece${some === 1 ? "" : "s"} cut so far. What is left is nested on the Nesting page.</div>` : ""}
        ${short ? `<div class="note warn">${short} bar${short === 1 ? " is" : "s are"} no longer reserved: Inventory changed since. Reserve again.</div>` : ""}
        ${odd.length && !cut && !some ? `<div class="note warn">Not used, because these section names in Inventory are not recognised: ${esc(odd.join(", "))}.</div>` : ""}
        ${materialHTML(got.material, parts, son)}</div>`;
      $("#om-res").addEventListener("click", async () => { try { $("#om-res").disabled = true; await reserveOrder(son); say(`${son}: material reserved.`); await orders(); showOrderMaterial(son); }
        catch (err) { $("#om-err").textContent = err.message; $("#om-res").disabled = false; } });
      const rel = $("#om-rel"); if (rel) rel.addEventListener("click", async () => { if (!confirm(`Release the material reserved for ${son}?`)) return;
        await post(`/api/orders/${son}/release`); say(`${son}: material released.`); await orders(); showOrderMaterial(son); });
      box.scrollIntoView({behavior: "smooth", block: "start"});
    } catch (err) { box.innerHTML = `<div class="card"><div class="err">${esc(err.message)}</div></div>`; }
  }

  /* -- production batch: nested on its orders' reserved pieces, then cut ------------------- */
  async function nestBatch(bid) {
    const out = $("#nres");
    out.innerHTML = `<div class="card row"><div class="spinner" aria-hidden="true"></div> Nesting the batch…</div>`;
    let got = await api(`/api/batches/${bid}/material`);
    if (!got.material.cut_at) {
      await new Promise(r => setTimeout(r, 30));
      const nest = nestHeld(got, nestCfg());
      await post(`/api/batches/${bid}/nest`, {nest});
      got = await api(`/api/batches/${bid}/material`);
    }
    showBatch(bid, got);
  }
  function showBatch(bid, got) {
    const m = got.material, parts = Object.fromEntries(got.parts.map(p => [p.key, p]));
    const {html, T} = nestGroups(m.nest || {groups: []}, parts);
    $("#nres").innerHTML = `<div class="card" style="max-width:none">
      <div class="row" style="justify-content:space-between;flex-wrap:wrap"><div><h2 style="margin:0">${esc(m.name)} · ${esc(got.orders.join(", "))}</h2>
        <div class="muted">${T.bars} bar${T.bars === 1 ? "" : "s"} · ${T.held} from stock (reserved and free) · ${T.buy} to buy · parts ${esc(kg(T.net))} of ${esc(kg(T.ord))} · ${T.remN} remnant${T.remN === 1 ? "" : "s"}, ${esc(kg(T.rem))}</div></div>
        <div class="row noprint">${m.cut_at ? `<span class="chip">Cut ${esc(day(m.cut_at))}</span>` : `<button class="btn primary" type="button" id="bcut">Mark batch cut</button>`}<button class="btn" type="button" onclick="window.print()">Print</button></div></div>
      ${m.cut_at ? "" : `<p class="muted" style="font-size:13px">The batch's orders are nested together on the pieces reserved to them and on free stock. Marking it cut uses the stock pieces on these bars, puts every other piece reserved to these orders back as free, and books each remnant left into stock.</p>`}
      <div class="err" id="berr" role="alert"></div>
      ${(m.nest && m.nest.notes || []).length ? `<div class="note warn">${esc(m.nest.notes.join("; "))}</div>` : ""}
      ${html}</div>`;
    const c = $("#bcut"); if (c) c.addEventListener("click", async () => {
      if (!confirm(`Mark ${m.name} cut? Stock moves: ${T.held} piece(s) used, ${T.remN} remnant(s) booked in.`)) return;
      try { const r = await post(`/api/batches/${bid}/cut`); say(`${m.name} cut: ${r.used} stock piece(s) used, ${r.remnants_added} remnant(s) into stock.`);
        showBatch(bid, {...got, material: r}); }
      catch (err) { $("#berr").textContent = err.message; } });
  }

  /* -- stock: bars and remnants held, and what to buy ------------------------------------- */
  let sf = {q: "", kind: "", status: "free"};
  async function buyPage() {
    const buy = await api("/api/stock/buy");
    $("#main").innerHTML = `<div class="card" style="max-width:none"><div class="row" style="justify-content:space-between"><h1>To buy</h1>${page("inventory.html", "Open Inventory")}</div>
      <p class="muted" style="margin-top:-4px">Bars that sales orders need and Inventory could not supply. Received bars go into Inventory, reserved to their order.</p>
      ${buy.length ? `<div style="overflow:auto"><table class="grid" style="min-width:720px;font-size:13px"><thead><tr><th>Order</th><th>Section</th><th>Grade</th><th class="n">Length</th><th class="n">Qty</th><th>Status</th><th>Ref</th><th></th></tr></thead><tbody>
        ${buy.map(b => `<tr><td>${esc(b.son || "stock")}</td><td><b>${esc(b.designation)}</b></td><td>${esc(b.grade)}</td><td class="n">${esc(len(b.length_mm))}</td><td class="n">${b.qty}</td><td>${esc(b.status)}</td><td>${esc(b.ref)}</td>
          <td style="white-space:nowrap">${b.status === "To order" ? `<button class="btn link" type="button" data-ord="${b.id}">Ordered</button> ` : ""}${b.status !== "Received" ? `<button class="btn link" type="button" data-rcv="${b.id}">Received</button>` : ""}</td></tr>`).join("")}
      </tbody></table></div>` : `<div class="muted">Nothing to buy.</div>`}
      <div class="err" id="serr" role="alert"></div></div>
      <dialog id="rcv" style="border:1px solid var(--line);border-radius:10px;padding:18px;width:360px;max-width:90vw"><form method="dialog" id="rcvf">
        <h2 style="margin-top:0" id="rcvt"></h2>
        <label for="rcv-heat">Heat number</label><input type="text" id="rcv-heat" autocomplete="off" style="width:100%">
        <label for="rcv-loc" style="margin-top:8px;display:block">Location</label><input type="text" id="rcv-loc" autocomplete="off" style="width:100%">
        <p class="muted" style="font-size:13px">One heat number for all of them. Leave it blank if the certificate has not come yet.</p>
        <div class="err" id="rcve" role="alert"></div>
        <div class="row"><button class="btn primary" type="submit">Book in</button><button class="btn" type="button" id="rcvx">Cancel</button></div></form></dialog>`;
    document.querySelectorAll("[data-ord]").forEach(b => b.addEventListener("click", async () => { const ref = prompt("Purchase order or supplier ref?"); if (ref == null) return;
      try { await post(`/api/stock/buy/${b.dataset.ord}`, {status: "Ordered", ref}); say("Marked ordered."); stockPage(); } catch (err) { $("#serr").textContent = err.message; } }));
    const dlg = $("#rcv"); let line = null;
    document.querySelectorAll("[data-rcv]").forEach(b => b.addEventListener("click", () => {
      line = buy.find(x => String(x.id) === b.dataset.rcv); $("#rcve").textContent = "";
      $("#rcvt").textContent = `Received: ${line.qty} × ${line.designation} ${line.grade}, ${len(line.length_mm)}`; dlg.showModal(); }));
    $("#rcvx").addEventListener("click", () => dlg.close());
    $("#rcvf").addEventListener("submit", async e => { e.preventDefault(); const go = e.submitter; if (go) go.disabled = true;
      try { await post(`/api/stock/buy/${line.id}`, {status: "Received", ref: line.ref, heat: $("#rcv-heat").value, location: $("#rcv-loc").value}); dlg.close(); say("Received into Inventory."); stockPage(); }
      catch (err) { $("#rcve").textContent = err.message; if (go) go.disabled = false; } });
  }
  async function stockPage() {
    nav("stock"); stopPoll(); current = null; renderList(); await load();
    if (S.joined) return buyPage();
    const qs = new URLSearchParams(Object.entries(sf).filter(([, v]) => v)).toString();
    const [items, buy, cat] = await Promise.all([api("/api/stock" + (qs ? "?" + qs : "")), api("/api/stock/buy"), api("/api/catalogue")]);
    const lines = cat.items || cat;
    const tot = items.reduce((a, it) => { a.n++; a.kg += it.kg || 0; return a; }, {n: 0, kg: 0});
    const sel = (id, label, v, opts) => `<div><label for="${id}">${label}</label><select id="${id}">${opts.map(([k, t]) => `<option value="${esc(k)}" ${k === v ? "selected" : ""}>${esc(t)}</option>`).join("")}</select></div>`;
    $("#main").innerHTML = `<div class="card" style="max-width:none"><div class="row" style="justify-content:space-between"><h1>Stock</h1><span class="muted">${tot.n} piece${tot.n === 1 ? "" : "s"} shown · ${esc(kg(tot.kg))}</span></div>
      <p class="muted" style="margin-top:-4px">Bars booked in from deliveries and remnants kept from cut batches. Sales orders reserve from what is free; a cut batch uses its pieces and books its remnants in.</p>
      <details ${lines.length ? "" : "open"}><summary><b>Book in a delivery</b></summary>
        ${lines.length ? `<form id="bkform" class="filters" style="margin-top:8px">
          <div><label for="bk-item">Section and grade</label><select id="bk-item">${lines.map(it => `<option value="${it.id}">${esc(it.name || it.designation)} ${esc(it.grade || "any grade")}</option>`).join("")}</select></div>
          <div><label for="bk-len">Length (${esc(lenUnit())})</label><input type="text" id="bk-len" style="width:110px"></div>
          <div><label for="bk-qty">Quantity</label><input type="number" id="bk-qty" min="1" max="500" value="1" style="width:80px"></div>
          ${sel("bk-kind", "Piece", "bar", [["bar", "Bar"], ["remnant", "Remnant"]])}
          <div><label for="bk-loc">Rack</label><input type="text" id="bk-loc" style="width:110px"></div>
          <div><label for="bk-src">Delivery ref</label><input type="text" id="bk-src" style="width:140px"></div>
          <div><label for="bk-cost">Value per tonne</label><input type="number" id="bk-cost" step="any" placeholder="catalogue price" style="width:130px"></div>
          <button class="btn primary" type="submit">Book in</button></form><div class="err" id="bkerr" role="alert"></div>`
        : `<div class="note warn">Add sections to the catalogue first: stock is held by catalogue section and grade. <button class="btn link" type="button" data-tab="catalogue">Settings, Catalogue</button></div>`}
      </details>
      <form class="filters" id="sfilter" style="margin-top:12px">
        <div><label for="sf-q">Find</label><input type="search" id="sf-q" value="${esc(sf.q)}" placeholder="Section, grade, rack or ref"></div>
        ${sel("sf-k", "Piece", sf.kind, [["", "Bars and remnants"], ["bar", "Bars"], ["remnant", "Remnants"]])}
        ${sel("sf-s", "Status", sf.status, [["", "Any"], ["free", "Free"], ["reserved", "Reserved"], ["used", "Used"], ["scrapped", "Scrapped"]])}
        <button class="btn" type="submit">Filter</button></form>
      ${items.length ? `<div style="overflow:auto"><table class="grid" style="min-width:820px;font-size:13px"><thead><tr><th>#</th><th>Section</th><th>Grade</th><th>Piece</th><th class="n">Length</th><th class="n">Weight</th><th>Status</th><th>Rack</th><th>From</th><th>Booked</th><th></th></tr></thead><tbody>
        ${items.map(it => `<tr><td>${it.id}</td><td><b>${esc(it.designation)}</b></td><td>${esc(it.grade)}</td><td>${esc(it.kind)}</td><td class="n">${esc(len(it.length_mm))}</td><td class="n">${esc(kg(it.kg))}</td>
          <td>${esc(it.status)}${it.son ? ` · <button class="btn link" type="button" data-som="${esc(it.son)}">${esc(it.son)}</button>` : ""}</td><td>${esc(it.location)}</td><td style="font-size:12px">${esc(it.source)}</td><td>${esc(day(it.received))}</td>
          <td style="white-space:nowrap">${["free", "reserved"].includes(it.status) ? `<button class="btn link" type="button" data-mv="${it.id}">Move</button> <button class="btn link" type="button" data-scrap="${it.id}">Scrap</button>` : it.status === "scrapped" ? `<button class="btn link" type="button" data-free="${it.id}">Back to free</button>` : ""}
            ${it.status === "free" ? `<button class="btn link" type="button" data-rm="${it.id}">Remove</button>` : ""}</td></tr>`).join("")}
      </tbody></table></div>` : `<div class="muted">No pieces${qs ? " match" : " held yet"}.</div>`}
      <div class="err" id="serr" role="alert"></div></div>
      <div class="card" style="max-width:none"><h2>To buy</h2>
      ${buy.length ? `<div style="overflow:auto"><table class="grid" style="min-width:720px;font-size:13px"><thead><tr><th>Order</th><th>Section</th><th>Grade</th><th class="n">Length</th><th class="n">Qty</th><th>Status</th><th>Ref</th><th></th></tr></thead><tbody>
        ${buy.map(b => `<tr><td>${esc(b.son || "stock")}</td><td><b>${esc(b.designation)}</b></td><td>${esc(b.grade)}</td><td class="n">${esc(len(b.length_mm))}</td><td class="n">${b.qty}</td><td>${esc(b.status)}</td><td>${esc(b.ref)}</td>
          <td style="white-space:nowrap">${b.status === "To order" ? `<button class="btn link" type="button" data-ord="${b.id}">Ordered</button> ` : ""}${b.status !== "Received" ? `<button class="btn link" type="button" data-rcv="${b.id}">Received</button>` : ""}</td></tr>`).join("")}
      </tbody></table></div><p class="muted" style="font-size:13px">Bars received go into stock reserved to their order.</p>` : `<div class="muted">Nothing to buy. Reserving material on a sales order lists the bars stock cannot supply.</div>`}</div>`;
    $("#sfilter").addEventListener("submit", e => { e.preventDefault(); sf = {q: $("#sf-q").value.trim(), kind: $("#sf-k").value, status: $("#sf-s").value}; stockPage(); });
    const bk = $("#bkform"); if (bk) bk.addEventListener("submit", async e => { e.preventDefault(); $("#bkerr").textContent = "";
      const it = lines.find(x => String(x.id) === $("#bk-item").value), L = parseLen($("#bk-len").value);
      if (isNaN(L) || L <= 0) { $("#bkerr").textContent = "Enter the length."; return; }
      try { const got = await post("/api/stock", {designation: it.designation, grade: it.grade, length_mm: L, qty: $("#bk-qty").value, kind: $("#bk-kind").value,
          location: $("#bk-loc").value, source: $("#bk-src").value, cost_per_t: $("#bk-cost").value});
        say(`${got.length} piece${got.length === 1 ? "" : "s"} booked in.`); sf.status = "free"; stockPage(); }
      catch (err) { $("#bkerr").textContent = err.message; } });
    const act = async (fn, msg) => { try { await fn(); if (msg) say(msg); stockPage(); } catch (err) { $("#serr").textContent = err.message; } };
    document.querySelectorAll("[data-mv]").forEach(b => b.addEventListener("click", () => { const v = prompt("Move to which rack?"); if (v != null) act(() => post(`/api/stock/${b.dataset.mv}`, {location: v}), "Moved."); }));
    document.querySelectorAll("[data-scrap]").forEach(b => b.addEventListener("click", () => { if (confirm(`Scrap piece #${b.dataset.scrap}? A reserved piece is taken from its order.`)) act(() => post(`/api/stock/${b.dataset.scrap}`, {status: "scrapped"}), "Scrapped."); }));
    document.querySelectorAll("[data-free]").forEach(b => b.addEventListener("click", () => act(() => post(`/api/stock/${b.dataset.free}`, {status: "free"}), "Back in stock.")));
    document.querySelectorAll("[data-rm]").forEach(b => b.addEventListener("click", () => { if (confirm(`Remove piece #${b.dataset.rm}? Use this for a piece booked in by mistake.`)) act(() => post(`/api/stock/${b.dataset.rm}/remove`), "Removed."); }));
    document.querySelectorAll("[data-ord]").forEach(b => b.addEventListener("click", () => { const ref = prompt("Purchase order or supplier ref?"); if (ref != null) act(() => post(`/api/stock/buy/${b.dataset.ord}`, {status: "Ordered", ref}), "Marked ordered."); }));
    document.querySelectorAll("[data-rcv]").forEach(b => b.addEventListener("click", () => { const loc = prompt("Received. Which rack are they in?", ""); if (loc != null) act(() => post(`/api/stock/buy/${b.dataset.rcv}`, {status: "Received", location: loc}), "Received into stock."); }));
    document.querySelectorAll("[data-som]").forEach(b => b.addEventListener("click", () => orders({son: b.dataset.som}).then(() => showOrderMaterial(b.dataset.som))));
  }

  /* -- settings ------------------------------------------------------------------------- */
  const TABS = [["company", "Company & logo"], ["customers", "Customers"], ["catalogue", "Catalogue"], ["rates", "Rates"], ["bill", "Bill of works"], ["statuses", "Statuses"],
                ["nesting", "Nesting"], ["units", "Units"], ["currencies", "Currencies"], ["users", "Users"]];
  function tabbar(at) {
    return `<div class="card noprint" style="max-width:none;padding-bottom:0"><h1>Settings</h1><div class="tabs" role="tablist">
      ${TABS.map(([k, v]) => `<button type="button" role="tab" data-tab="${k}" aria-selected="${k === at}">${v}</button>`).join("")}</div></div>`;
  }
  async function settings(tab) {
    nav("settings"); stopPoll(); current = null; renderList();
    await load();
    if (tab === "company") return showBrand();
    if (tab === "currencies") return showFx();
    $("#main").innerHTML = tabbar(tab) + `<div id="setbody"></div>`;
    if (tab === "users") return (AUTH.user() || {}).role === "admin" ? AUTH.usersTab($("#setbody")) : ($("#setbody").innerHTML = `<div class="card"><p class="muted">Only an admin manages users.</p></div>`);
    await ({customers, catalogue, rates: ratesTab, bill: billTab, statuses, nesting: nestTab, units: unitsTab})[tab]();
  }
  const saveSetting = (key, value) => post("/api/settings", {key, value}).then(s => { S = s; return s; });

  /* customers */
  async function customers(editId) {
    const list = await api("/api/customers");
    const body = $("#setbody");
    if (editId !== undefined) return customerForm(editId === null ? null : list.find(c => c.id === editId));
    body.innerHTML = `<div class="card" style="max-width:none">
      <div class="row" style="justify-content:space-between"><h2 style="margin:0">Customers</h2><button class="btn primary" type="button" id="cnew">+ New customer</button></div>
      <div class="filters" style="margin-top:10px"><div><label for="cq">Find</label><input type="search" id="cq" placeholder="Name, contact or email"></div>
        <div><label for="cs">Status</label><select id="cs"><option value="">Open and closed</option><option>Open</option><option>Closed</option></select></div></div>
      <table class="grid"><thead><tr><th>Name</th><th>Contact</th><th>Email / phone</th><th>Delivery locations</th><th>Status</th><th class="n">Quotes</th><th class="n">Orders</th></tr></thead><tbody id="ctb"></tbody></table></div>`;
    const draw = () => {
      const f = $("#cq").value.trim().toLowerCase(), st = $("#cs").value;
      const shown = list.filter(c => (!st || c.status === st) && (!f || `${c.name} ${c.contact} ${c.email}`.toLowerCase().includes(f)));
      $("#ctb").innerHTML = shown.map(c => `<tr><td><button class="btn link" type="button" data-c="${c.id}"><b>${esc(c.name)}</b></button></td><td>${esc(c.contact)}</td>
        <td>${esc(c.email)}${c.email && c.phone ? "<br>" : ""}${esc(c.phone)}</td><td>${esc(c.locations.map(l => l.label).join(", ") || "–")}</td>
        <td><span class="chip ${c.status === "Open" ? "APPROVED" : "DRAFT"}">${esc(c.status)}</span></td><td class="n">${c.quotes}</td><td class="n">${c.orders}</td></tr>`).join("")
        || `<tr><td colspan="7" class="muted">${list.length ? "No match." : "No customers yet. They are added as you quote them, or here."}</td></tr>`;
      document.querySelectorAll("[data-c]").forEach(b => b.addEventListener("click", () => customers(Number(b.dataset.c))));
    };
    $("#cq").addEventListener("input", draw); $("#cs").addEventListener("change", draw); draw();
    $("#cnew").addEventListener("click", () => customers(null));
  }
  async function customerForm(c) {
    c = c || {name: "", contact: "", email: "", phone: "", address: "", status: "Open", notes: "", locations: []};
    const locs = (c.locations || []).map(l => ({...l}));
    const v = k => esc(c[k] || "");
    let qs = [], os = [];
    if (c.id) [qs, os] = await Promise.all([api(`/api/search/quotes?customer=${c.id}`), api(`/api/orders?customer=${c.id}`)]);
    $("#setbody").innerHTML = `<div class="card" style="max-width:820px">
      <button class="btn link" type="button" id="cback">&larr; All customers</button>
      <h2>${c.id ? esc(c.name) : "New customer"}</h2>
      <form id="cform" novalidate>
        <div class="grid2"><div><label for="c-name">Name</label><input type="text" id="c-name" value="${v("name")}" required autocomplete="organization"></div>
          <div><label for="c-status">Status</label><select id="c-status" style="padding:8px;border:1px solid var(--line);border-radius:8px;font:inherit;width:100%"><option ${c.status === "Open" ? "selected" : ""}>Open</option><option ${c.status === "Closed" ? "selected" : ""}>Closed</option></select></div>
          <div><label for="c-contact">Contact</label><input type="text" id="c-contact" value="${v("contact")}" autocomplete="name"></div>
          <div><label for="c-email">Email</label><input type="email" id="c-email" value="${v("email")}" autocomplete="email"></div>
          <div><label for="c-phone">Phone</label><input type="text" id="c-phone" value="${v("phone")}" autocomplete="tel"></div></div>
        <label for="c-address">Address</label><textarea id="c-address" rows="3" autocomplete="street-address">${v("address")}</textarea>
        <h3 style="margin:16px 0 6px">Delivery locations</h3>
        <table class="grid"><thead><tr><th>Label</th><th>Address</th><th>Site contact</th><th></th></tr></thead><tbody id="ltb"></tbody></table>
        <button class="btn" type="button" id="ladd" style="margin-top:6px">+ Add delivery location</button>
        <label for="c-notes" style="margin-top:12px">Notes</label><textarea id="c-notes" rows="2">${v("notes")}</textarea>
        <div class="err" id="cerr" role="alert"></div>
        <div class="row" style="margin-top:14px"><button class="btn primary" type="submit">Save customer</button><span class="why" id="cok" role="status"></span></div>
      </form></div>
      ${c.id ? `<div class="card" style="max-width:820px"><h2>Quotes and orders</h2>
        ${qs.length ? `<table class="grid"><thead><tr><th>Quote</th><th>Date</th><th>Status</th><th>SO</th><th class="n">Value</th></tr></thead><tbody>
          ${qs.map(q => `<tr><td><button class="btn link" type="button" data-q="${esc(q.number)}">${esc(q.number)}</button></td><td>${esc(day(q.created))}</td><td>${esc(q.sales_status)}</td><td>${esc(q.so_number || "")}</td><td class="n">${q.total != null ? esc(money(q.total, q.currency)) : ""}</td></tr>`).join("")}</tbody></table>`
          : `<div class="muted">No quotes yet.</div>`}
        <div class="muted" style="margin-top:6px">${os.length} sales order${os.length === 1 ? "" : "s"}.</div></div>` : ""}`;
    const drawL = () => {
      $("#ltb").innerHTML = locs.map((l, i) => `<tr><td><input type="text" data-l="${i}" data-k="label" value="${esc(l.label || "")}" aria-label="Location label" placeholder="Site"></td>
        <td><input type="text" data-l="${i}" data-k="address" value="${esc(l.address || "")}" aria-label="Location address"></td>
        <td><input type="text" data-l="${i}" data-k="contact" value="${esc(l.contact || "")}" aria-label="Site contact"></td>
        <td><button class="btn link" type="button" data-lrm="${i}" aria-label="Remove location">Remove</button></td></tr>`).join("") || `<tr><td colspan="4" class="muted">None yet.</td></tr>`;
      document.querySelectorAll("[data-l]").forEach(inp => inp.addEventListener("input", () => { locs[inp.dataset.l][inp.dataset.k] = inp.value; }));
      document.querySelectorAll("[data-lrm]").forEach(b => b.addEventListener("click", () => { locs.splice(Number(b.dataset.lrm), 1); drawL(); }));
    };
    drawL();
    $("#ladd").addEventListener("click", () => { locs.push({label: "", address: "", contact: ""}); drawL(); });
    $("#cback").addEventListener("click", () => customers());
    document.querySelectorAll("[data-q]").forEach(b => b.addEventListener("click", () => { nav("quotes"); open(b.dataset.q); }));
    $("#cform").addEventListener("submit", async e => {
      e.preventDefault(); $("#cerr").textContent = "";
      const body = {id: c.id, name: $("#c-name").value, status: $("#c-status").value, contact: $("#c-contact").value,
        email: $("#c-email").value, phone: $("#c-phone").value, address: $("#c-address").value, notes: $("#c-notes").value, locations: locs};
      if (!body.name.trim()) { $("#cerr").textContent = "Enter the customer's name."; $("#c-name").focus(); return; }
      try { const saved = await post("/api/customers", body); say(`Saved ${saved.name}.`); customers(saved.id); }
      catch (err) { $("#cerr").textContent = err.message; }
    });
  }

  /* catalogue */
  let catSel = new Set();
  let MASTER = null;
  const norm = x => String(x || "").replace(/\s+/g, "").toUpperCase();
  // The master catalogue card: the user's region, and the master files loaded.
  function masterCard(M) {
    const sec = M.sections, gr = M.grades;
    return `<div class="card" style="max-width:none"><h2 style="margin-top:0">Master catalogue and region</h2>
      <p class="muted" style="font-size:13px;margin-top:0">The catalogue follows the master catalogue: each line is a master section in a global grade, shown by your region's names.
        A drawing that names a section or grade the way another region does still finds its line.</p>
      <div class="row" style="gap:16px;flex-wrap:wrap;align-items:flex-end">
        <div><label for="m-reg">Your region</label><select id="m-reg" style="padding:8px;border:1px solid var(--line);border-radius:8px;font:inherit;min-width:240px">
          ${M.region ? "" : `<option value="">Choose your region…</option>`}${Object.entries(M.regions).sort((x, y) => x[1].localeCompare(y[1])).map(([k, v]) => `<option value="${esc(k)}" ${k === M.region ? "selected" : ""}>${esc(v)} (${esc(k)})</option>`).join("")}</select></div>
        <div class="muted" style="font-size:13px">${sec ? `<b>${Number(sec.count).toLocaleString()}</b> sections, ${Number(sec.aliases).toLocaleString()} regional names, loaded ${esc(day(sec.loaded))}` : "No master catalogue loaded."}<br>
          ${gr ? `<b>${gr.count}</b> grades, loaded ${esc(day(gr.loaded))}` : "No grade catalogue loaded."}</div>
        <div class="row" style="flex-wrap:wrap"><button class="btn" type="button" id="m-secb">${sec ? "Reload" : "Load"} master catalogue (.xlsx)…</button><input type="file" id="m-secf" accept=".xlsx" hidden>
          <button class="btn" type="button" id="m-grb">${gr ? "Reload" : "Load"} grade catalogue (.csv)…</button><input type="file" id="m-grf" accept=".csv,text/csv" hidden></div></div>
      ${!M.region ? `<div class="note warn" style="margin-top:10px">Choose your region, so sections and grades are shown by the names you use.</div>` : ""}
      <div class="err" id="m-err" role="alert"></div><div class="why" id="m-ok" role="status"></div></div>`;
  }
  function wireMaster() {
    $("#m-reg").addEventListener("change", async () => {
      if (!$("#m-reg").value) return;
      try { await saveSetting("region", $("#m-reg").value); say("Region saved."); catalogue(); } catch (err) { $("#m-err").textContent = err.message; } });
    for (const [b, f, path, what] of [["#m-secb", "#m-secf", "/api/master/sections", "master catalogue"], ["#m-grb", "#m-grf", "/api/master/grades", "grade catalogue"]]) {
      $(b).addEventListener("click", () => $(f).click());
      $(f).addEventListener("change", async () => {
        const file = $(f).files[0]; if (!file) return; $(f).value = ""; $("#m-err").textContent = "";
        $("#m-ok").textContent = `Loading the ${what}…`;
        try { const r = await api(path, {method: "POST", body: file}); say(`${what} loaded.`); await catalogue();
          $("#m-ok").textContent = `Loaded the ${what}${r.relinked ? `; ${r.relinked} catalogue line(s) tied to the master` : ""}.`; }
        catch (err) { $("#m-ok").textContent = ""; $("#m-err").textContent = err.message; }
      });
    }
  }
  async function catalogue(openId) {
    const [items, M] = await Promise.all([api("/api/catalogue"), api("/api/master")]);
    MASTER = M;
    catSel = new Set([...catSel].filter(id => items.some(i => i.id === id)));
    $("#setbody").innerHTML = masterCard(M) + `<div class="card" style="max-width:none">
      <div class="row" style="justify-content:space-between;flex-wrap:wrap"><h2 style="margin:0">Catalogue</h2>
        <div class="row" style="flex-wrap:wrap"><button class="btn" type="button" id="kseed">Add sections used in quotes</button><button class="btn" type="button" id="kadd">+ Add item</button>
          <a class="btn link" href="/catalogue.csv" download>Export CSV</a><button class="btn link" type="button" id="kimp">Import CSV…</button><input type="file" id="kfile" accept=".csv,text/csv" hidden></div></div>
      <p class="muted" style="font-size:13px">Prices are cost, per tonne unless set per metre, in the rates file's currency; the quote adds its markup. Each section and grade carries the stock lengths you hold and any premium on a length (in the same basis). A part is priced at the base price plus the premium of the shortest stock length it can be cut from; nesting uses the lengths marked available. Lengths in ${esc(lenUnit())}.</p>
      <div class="filters"><div><label for="kq">Find</label><input type="search" id="kq" placeholder="UB310, 300PLUS …"></div></div>
      <div class="bulk" id="kbulk" hidden><b id="kcount"></b>
        <select id="kact" aria-label="Change to make">
          <option value="set_price">Set price to</option><option value="adjust_percent">Change price by %</option><option value="set_basis">Price per</option>
          <option value="add_length">Add stock length</option><option value="remove_length">Remove stock length</option>
          <option value="unavailable">Mark length not available</option><option value="available">Mark length available</option></select>
        <input type="text" id="kval" aria-label="Value"><select id="kbasis" aria-label="Basis" hidden><option value="tonne">tonne</option><option value="metre">metre</option></select>
        <input type="number" id="kprem" step="0.01" min="0" placeholder="premium" aria-label="Premium" hidden>
        <button class="btn primary" type="button" id="kgo">Apply to selected</button><button class="btn link" type="button" id="kdel">Delete selected</button><span class="err" id="kerr" role="alert"></span></div>
      <div class="err" id="kmsg" role="alert"></div>
      <div style="max-height:62vh;overflow:auto"><table class="grid" style="min-width:760px"><thead><tr><th><input type="checkbox" id="kall" aria-label="Select all"></th><th>Section</th><th>Grade</th><th>Per</th><th class="n">Price</th><th class="n">kg/m</th><th>Stock lengths (premium)</th><th></th></tr></thead><tbody id="ktb"></tbody></table></div></div>
      <div id="kedit"></div>`;
    wireMaster();
    const draw = () => {
      const f = $("#kq").value.trim().toUpperCase();
      const shown = items.filter(i => !f || `${i.name} ${i.designation} ${i.grade} ${i.grade_id} ${i.family}`.toUpperCase().includes(f));
      $("#ktb").innerHTML = shown.map(i => `<tr>
        <td><input type="checkbox" class="ksel" value="${i.id}" ${catSel.has(i.id) ? "checked" : ""} aria-label="Select ${esc(i.designation)} ${esc(i.grade)}"></td>
        <td><b>${esc(i.name)}</b>${i.section ? (norm(i.name) !== norm(i.section) ? ` <span class="muted" style="font-size:12px">master ${esc(i.section)}</span>` : "") : (M.loaded ? ` <span class="lchip off" title="Not found in the master catalogue">not in master</span>` : "")}</td>
        <td>${esc(i.grade || "any")}${i.grade_id ? `<div class="muted" style="font-size:11px">${esc(i.grade_id)}</div>` : ""}</td>
        <td><select data-basis="${i.id}" aria-label="Price per, ${esc(i.designation)}"><option value="tonne" ${i.basis === "tonne" ? "selected" : ""}>tonne</option><option value="metre" ${i.basis === "metre" ? "selected" : ""}>metre</option></select></td>
        <td class="n"><input type="number" step="0.01" min="0" data-price="${i.id}" value="${i.price ?? ""}" placeholder="not set" aria-label="Price, ${esc(i.designation)} ${esc(i.grade)}" style="width:100px;text-align:right"></td>
        <td class="n">${i.kg_per_m ?? "–"}</td>
        <td>${i.lengths.map(L => `<span class="lchip ${L.available ? "" : "off"}">${esc(len(L.length_mm))}${L.premium ? ` +${esc(L.premium)}` : ""}</span>`).join("") || `<span class="muted">none</span>`}</td>
        <td><button class="btn link" type="button" data-kedit="${i.id}">Edit</button></td></tr>`).join("")
        || `<tr><td colspan="8" class="muted">${items.length ? "No match." : "Empty. Add the sections your quotes use, or import a CSV."}</td></tr>`;
      document.querySelectorAll(".ksel").forEach(c => c.addEventListener("change", () => { c.checked ? catSel.add(Number(c.value)) : catSel.delete(Number(c.value)); bulkBar(); }));
      document.querySelectorAll("[data-price]").forEach(inp => inp.addEventListener("change", () => saveItem(Number(inp.dataset.price), {price: inp.value})));
      document.querySelectorAll("[data-basis]").forEach(s => s.addEventListener("change", () => saveItem(Number(s.dataset.basis), {basis: s.value})));
      document.querySelectorAll("[data-kedit]").forEach(b => b.addEventListener("click", () => itemEditor(items.find(i => i.id === Number(b.dataset.kedit)))));
    };
    const bulkBar = () => { $("#kbulk").hidden = !catSel.size; $("#kcount").textContent = `${catSel.size} selected`; };
    async function saveItem(id, change) {
      const it = items.find(i => i.id === id);
      try { const s = await post("/api/catalogue", {id, designation: it.designation, grade: it.grade, family: it.family, basis: it.basis,
          price: it.price, kg_per_m: it.kg_per_m, notes: it.notes, ...change}); Object.assign(it, s); say(`${s.designation} saved.`); }
      catch (err) { $("#kmsg").textContent = err.message; }
    }
    const act = () => { const a = $("#kact").value; $("#kbasis").hidden = a !== "set_basis"; $("#kval").hidden = a === "set_basis"; $("#kprem").hidden = a !== "add_length";
      $("#kval").placeholder = {set_price: "price", adjust_percent: "+5 or -3", add_length: lenUnit(), remove_length: lenUnit(), available: lenUnit(), unavailable: lenUnit()}[a] || ""; };
    $("#kact").addEventListener("change", act); act();
    $("#kq").addEventListener("input", draw); draw(); bulkBar();
    $("#kall").addEventListener("change", () => { document.querySelectorAll(".ksel").forEach(c => { c.checked = $("#kall").checked; c.checked ? catSel.add(Number(c.value)) : catSel.delete(Number(c.value)); }); bulkBar(); });
    $("#kgo").addEventListener("click", async () => {
      $("#kerr").textContent = "";
      const a = $("#kact").value; let value = a === "set_basis" ? $("#kbasis").value : $("#kval").value.trim();
      if (["add_length", "remove_length", "available", "unavailable"].includes(a)) { value = parseLen(value); if (!(value > 0)) { $("#kerr").textContent = `Enter a length in ${lenUnit()}.`; return; } }
      try { const r = await post("/api/catalogue/bulk", {ids: [...catSel], action: a, value, premium: $("#kprem").value}); say(`${r.changed} line(s) changed.`); catalogue(); }
      catch (err) { $("#kerr").textContent = err.message; }
    });
    $("#kdel").addEventListener("click", async () => {
      if (!confirm(`Delete ${catSel.size} catalogue line(s)? Quotes already priced keep their prices.`)) return;
      await post("/api/catalogue/remove", {ids: [...catSel]}); catSel.clear(); catalogue(); });
    $("#kseed").addEventListener("click", async () => { const r = await post("/api/catalogue/seed"); $("#kmsg").textContent = "";
      say(r.added ? `${r.added} section(s) added with no price yet; set their prices.` : "Every section used is already in the catalogue."); catalogue(); });
    $("#kadd").addEventListener("click", () => itemEditor(null));
    $("#kimp").addEventListener("click", () => $("#kfile").click());
    $("#kfile").addEventListener("change", async () => {
      const f = $("#kfile").files[0]; if (!f) return;
      const text = await f.text(); $("#kfile").value = "";
      try { importReview(f.name, text, await post("/api/catalogue/import/preview", {csv: text})); }
      catch (err) { $("#kmsg").textContent = err.message; }
    });
    if (openId) itemEditor(items.find(i => i.id === openId));
  }
  /* What an import would do, for the user to choose from before it is saved. */
  function importReview(name, text, p) {
    const LBL = {add: "New", change: "Changed", same: "Same", remove: "Not in file"};
    const fmt = v => !v ? "" : `${v.price ?? "no price"}/${v.basis === "metre" ? "m" : "t"}${v.kg_per_m ? ` · ${v.kg_per_m} kg/m` : ""} · ${
      (v.lengths || []).map(L => len(L.length_mm) + (L.premium ? ` +${L.premium}` : "") + (L.available ? "" : " (n/a)")).join(", ") || "no lengths"}`;
    const rows = p.rows.filter(r => r.action !== "same");
    const c = p.count;
    $("#kedit").innerHTML = `<div class="card" style="max-width:none" id="kimpcard"><h2>Import ${esc(name)}</h2>
      <p style="margin:0 0 8px">${c.add} new · ${c.change} changed · ${c.same} the same · ${c.remove} in the catalogue but not in the file.
        Nothing is saved until you apply. New and changed lines are ticked; tick a line that is not in the file to delete it.</p>
      ${p.errors.length ? `<div class="note warn"><b>${p.errors.length} line(s) of the file could not be read and are left out:</b><br>${p.errors.map(esc).join("<br>")}</div>` : ""}
      ${rows.length ? `<div class="row" style="margin-bottom:6px;flex-wrap:wrap">
          <span class="muted">Tick:</span>
          ${["add", "change", "remove"].filter(a => c[a]).map(a => `<button class="btn link" type="button" data-kall="${a}">all ${LBL[a].toLowerCase()}</button><button class="btn link" type="button" data-knone="${a}">no ${LBL[a].toLowerCase()}</button>`).join("")}</div>
        <div style="max-height:55vh;overflow:auto"><table class="grid" style="min-width:760px"><thead><tr><th></th><th>What</th><th>Section</th><th>Grade</th><th>Now</th><th>From the file</th></tr></thead><tbody>
        ${rows.map((r, i) => `<tr><td><input type="checkbox" class="kimp" data-i="${i}" ${r.action === "remove" ? "" : "checked"} aria-label="${LBL[r.action]}: ${esc(r.designation)} ${esc(r.grade)}"></td>
          <td><span class="lchip" style="background:${r.action === "add" ? "#e3f1e6" : r.action === "remove" ? "#fbe4e1" : "#fff1d6"}">${LBL[r.action]}</span>${r.changes.length ? ` <span class="muted" style="font-size:12px">${esc(r.changes.join(", ").replace("kg_per_m", "mass"))}</span>` : ""}</td>
          <td><b>${esc(r.designation)}</b></td><td>${esc(r.grade || "any")}</td>
          <td class="muted">${esc(fmt(r.old))}</td><td>${r.action === "remove" ? `<span class="muted">${"–"}</span>` : esc(fmt(r.new))}</td></tr>`).join("")}</tbody></table></div>`
      : `<div class="note ok">The file matches the catalogue; there is nothing to change.</div>`}
      <div class="err" id="kierr" role="alert"></div>
      <div class="row" style="margin-top:10px">${rows.length ? `<button class="btn primary" type="button" id="kiapply">Apply ticked lines</button>` : ""}<button class="btn link" type="button" id="kicancel">${rows.length ? "Cancel" : "Close"}</button></div></div>`;
    $("#kimpcard").scrollIntoView({behavior: "smooth", block: "start"});
    const boxes = () => [...document.querySelectorAll(".kimp")];
    const tick = (a, on) => boxes().forEach(b => { if (rows[b.dataset.i].action === a) b.checked = on; });
    document.querySelectorAll("[data-kall]").forEach(b => b.addEventListener("click", () => tick(b.dataset.kall, true)));
    document.querySelectorAll("[data-knone]").forEach(b => b.addEventListener("click", () => tick(b.dataset.knone, false)));
    $("#kicancel").addEventListener("click", () => { $("#kedit").innerHTML = ""; });
    const ap = $("#kiapply"); if (ap) ap.addEventListener("click", async () => {
      const on = boxes().filter(b => b.checked).map(b => rows[b.dataset.i]);
      const accept = on.filter(r => r.action !== "remove").map(r => r.key), remove = on.filter(r => r.action === "remove").map(r => r.id);
      if (!accept.length && !remove.length) { $("#kierr").textContent = "Tick the lines to apply."; return; }
      if (remove.length && !confirm(`Delete ${remove.length} catalogue line(s) that are not in the file? Quotes already priced keep their prices.`)) return;
      try { const r = await post("/api/catalogue/import/apply", {csv: text, accept, remove});
        catalogue(); say(`Import applied: ${r.added} added, ${r.changed} changed, ${r.removed} removed.`);
        setTimeout(() => { const m = $("#kmsg"); if (m) m.style.color = "inherit", m.textContent = `Import applied: ${r.added} added, ${r.changed} changed, ${r.removed} removed.`; }, 300); }
      catch (err) { $("#kierr").textContent = err.message; }
    });
  }

  function itemEditor(it) {
    it = it || {designation: "", grade: "", basis: "tonne", price: null, kg_per_m: null, notes: "", lengths: [{length_mm: 6000, premium: 0, available: 1}, {length_mm: 12000, premium: 0, available: 1}]};
    const L = it.lengths.map(x => ({...x}));
    $("#kedit").innerHTML = `<div class="card" style="max-width:760px" id="keditcard"><h2>${it.id ? `Edit ${esc(it.designation)} ${esc(it.grade)}` : "Add catalogue item"}</h2>
      <form id="kform" novalidate><div class="grid2">
        <div style="position:relative"><label for="k-d">Section${MASTER && MASTER.loaded ? ` <span class="muted" style="font-weight:400">(search the master by any name)</span>` : ""}</label>
          <input type="text" id="k-d" value="${esc(it.name || it.designation)}" placeholder="UB310*40" autocomplete="off" role="combobox" aria-expanded="false" aria-controls="k-dl">
          <div id="k-dl" role="listbox" hidden style="position:absolute;z-index:5;left:0;right:0;max-height:260px;overflow:auto;background:var(--panel,#fff);border:1px solid var(--line);border-radius:8px;box-shadow:0 6px 18px rgba(0,0,0,.12)"></div>
          <div class="muted" id="k-dm" style="font-size:12px;margin-top:3px"></div></div>
        <div><label for="k-g">Grade <span class="muted" style="font-weight:400">(blank: any grade)</span></label>
          ${MASTER && MASTER.grades ? `<select id="k-g" style="padding:8px;border:1px solid var(--line);border-radius:8px;font:inherit;width:100%"></select>` : `<input type="text" id="k-g" value="${esc(it.grade)}" placeholder="300PLUS">`}</div>
        <div><label for="k-b">Price per</label><select id="k-b" style="padding:8px;border:1px solid var(--line);border-radius:8px;font:inherit;width:100%"><option value="tonne" ${it.basis === "tonne" ? "selected" : ""}>tonne</option><option value="metre" ${it.basis === "metre" ? "selected" : ""}>metre</option></select></div>
        <div><label for="k-p">Price</label><input type="number" id="k-p" step="0.01" min="0" value="${it.price ?? ""}"></div>
        <div><label for="k-k">Mass, kg/m</label><input type="number" id="k-k" step="0.01" min="0" value="${it.kg_per_m ?? ""}"></div></div>
        <h3 style="margin:14px 0 6px">Stock lengths</h3>
        <table class="grid"><thead><tr><th>Length (${esc(lenUnit())})</th><th>Premium per ${esc(it.basis)}</th><th>Available</th><th></th></tr></thead><tbody id="kltb"></tbody></table>
        <button class="btn" type="button" id="kladd" style="margin-top:6px">+ Add length</button>
        <label for="k-n" style="margin-top:10px">Notes</label><input type="text" id="k-n" value="${esc(it.notes || "")}">
        <div class="err" id="kferr" role="alert"></div>
        <div class="row" style="margin-top:12px"><button class="btn primary" type="submit">Save</button><button class="btn link" type="button" id="kcancel">Cancel</button></div></form></div>`;
    const drawL = () => {
      $("#kltb").innerHTML = L.map((x, i) => `<tr><td><input type="text" data-kl="${i}" value="${esc(lenInput(x.length_mm))}" aria-label="Stock length"></td>
        <td><input type="number" step="0.01" min="0" data-kp="${i}" value="${x.premium || 0}" aria-label="Premium"></td>
        <td><input type="checkbox" data-ka="${i}" ${x.available ? "checked" : ""} aria-label="Available"></td>
        <td><button class="btn link" type="button" data-klrm="${i}">Remove</button></td></tr>`).join("") || `<tr><td colspan="4" class="muted">None.</td></tr>`;
      document.querySelectorAll("[data-kl]").forEach(i => i.addEventListener("change", () => { L[i.dataset.kl].length_mm = parseLen(i.value); }));
      document.querySelectorAll("[data-kp]").forEach(i => i.addEventListener("change", () => { L[i.dataset.kp].premium = i.value; }));
      document.querySelectorAll("[data-ka]").forEach(i => i.addEventListener("change", () => { L[i.dataset.ka].available = i.checked; }));
      document.querySelectorAll("[data-klrm]").forEach(b => b.addEventListener("click", () => { L.splice(Number(b.dataset.klrm), 1); drawL(); }));
    };
    drawL();
    if (MASTER && MASTER.loaded) {   // section search on the master, the region's names first
      const dl = $("#k-dl"), di = $("#k-d"); let t = null;
      const showSec = m => { $("#k-dm").textContent = m ? `${MASTER.types[m.type] || m.type} · master ${m.name}${m.kg_per_m ? ` · ${m.kg_per_m} kg/m from its sizes` : ""}${m.in_region ? "" : " · not named in your region"}` : ""; };
      const close = () => { dl.hidden = true; di.setAttribute("aria-expanded", "false"); };
      di.addEventListener("input", () => { clearTimeout(t); t = setTimeout(async () => {
        const q = di.value.trim(); if (q.length < 2) { close(); return; }
        const hits = await api(`/api/master/sections?q=${encodeURIComponent(q)}`);
        dl.innerHTML = hits.length ? hits.map((m, k) => `<button type="button" role="option" data-k="${k}" style="display:block;width:100%;text-align:left;border:0;background:none;padding:6px 10px;font:inherit;cursor:pointer">
          <b>${esc(m.alias)}</b> <span class="muted" style="font-size:12px">${esc(MASTER.types[m.type] || m.type)}${m.alias !== m.name ? ` · master ${esc(m.name)}` : ""}${m.kg_per_m ? ` · ${m.kg_per_m} kg/m` : ""}${m.in_region ? "" : " · other region"}</span></button>`).join("")
          : `<div class="muted" style="padding:6px 10px">No section by that name in the master.</div>`;
        dl.hidden = false; di.setAttribute("aria-expanded", "true");
        dl.querySelectorAll("[data-k]").forEach(b => b.addEventListener("click", () => { const m = hits[b.dataset.k]; di.value = m.alias; showSec(m);
          if (!$("#k-k").value && m.kg_per_m) $("#k-k").placeholder = `${m.kg_per_m} (master)`; close(); di.focus(); }));
      }, 180); });
      di.addEventListener("keydown", e => { if (e.key === "Escape") close(); });
      di.addEventListener("blur", () => setTimeout(close, 200));
      if (it.section) api(`/api/master/sections?q=${encodeURIComponent(it.section)}`).then(h => showSec(h.find(m => m.name === it.section)));
    }
    if (MASTER && MASTER.grades) api("/api/master/grades").then(gs => {
      const cur = (it.grade || "").toUpperCase(), have = gs.some(g => g.name.toUpperCase() === cur);
      $("#k-g").innerHTML = `<option value="">Any grade</option>${cur && !have ? `<option selected>${esc(it.grade)}</option>` : ""}${gs.map(g =>
        `<option value="${esc(g.name)}" ${g.name.toUpperCase() === cur ? "selected" : ""}>${esc(g.name)} · ${esc(g.standard || g.region)}${g.yield_mpa ? ` · ${g.yield_mpa} MPa` : ""}</option>`).join("")}`; });
    $("#keditcard").scrollIntoView({behavior: "smooth", block: "start"});
    $("#kladd").addEventListener("click", () => { L.push({length_mm: "", premium: 0, available: 1}); drawL(); });
    $("#kcancel").addEventListener("click", () => { $("#kedit").innerHTML = ""; });
    $("#kform").addEventListener("submit", async e => {
      e.preventDefault(); $("#kferr").textContent = "";
      if (L.some(x => !(Number(x.length_mm) > 0))) { $("#kferr").textContent = `Each stock length must be a length in ${lenUnit()}.`; return; }
      try { await post("/api/catalogue", {id: it.id, designation: $("#k-d").value, grade: $("#k-g").value, basis: $("#k-b").value,
          price: $("#k-p").value, kg_per_m: $("#k-k").value, notes: $("#k-n").value, lengths: L}); say("Saved."); catalogue(); }
      catch (err) { $("#kferr").textContent = err.message; }
    });
  }

  /* rates: what each activity costs, and how that cost is built */
  const MODEL_TXT = {
    "machine/flat": "Flat rate per unit",
    "machine/rate_plus_labour": "Rate per unit + labour",
    "machine/machine_hour": "Machine overhead & direct cost (per hour) + operator + optional rate per unit",
    "manual/flat": "Flat rate per unit",
    "manual/rate_plus_overhead": "Rate per unit + overhead & direct cost"};
  const ruleKind = it => ["rate", "rates", "bands", "formula"].find(k => k in it) || "none";
  const numOrNull = v => v === "" || v == null ? null : Number(v);
  async function ratesTab() {
    const R = await api("/api/rates");
    const D = JSON.parse(JSON.stringify(R.data)), res = D.resources;
    const ccy = D.currency || "GBP";
    const hr = (t, r) => { if (t === "labour") return Number(r && typeof r === "object" ? r.rate_per_hour : r) || 0;
      const y = (Number(r.overhead_per_year) || 0) + (Number(r.direct_cost_per_year) || 0), h = Number(r.hours_per_year) || 0, u = Number(r.utilisation_percent || 100) || 0;
      return h && u ? y / (h * u / 100) : NaN; };
    const SEL = new Set(), AF = {q: "", measure: "", kind: ""};   // ticked activities, the activity filters
    let G = {}, flash = "";                                          // each lookup grid's rows and filters
    const r2 = x => Math.round(x * 100) / 100;
    const opt = (tbl, sel) => Object.keys(res[tbl] || {}).map(k => `<option ${k === sel ? "selected" : ""}>${esc(k)}</option>`).join("");
    const draw = () => {
      const items = Object.entries(D.items || {});
      [...SEL].forEach(n => { if (!(n in (D.items || {}))) SEL.delete(n); });
      G = {};
      $("#setbody").innerHTML = `<div class="card" style="max-width:none">
        <div class="row" style="justify-content:space-between;flex-wrap:wrap"><h2 style="margin:0">Rates</h2><span class="muted" style="font-size:12px">${esc(R.file)}</span></div>
        <p class="muted" style="font-size:13px">What each activity costs. Rates are cost; each quote adds its markup. Price quotes again after a change to use the new rates.</p>
        ${R.problems.length ? `<div class="note warn"><b>The rates file has problems:</b><br>${R.problems.map(esc).join("<br>")}</div>` : ""}
        <div class="row" style="gap:16px;flex-wrap:wrap"><div><label for="r-ccy">Currency</label><input type="text" id="r-ccy" value="${esc(ccy)}" style="width:90px"></div>
          <div><label for="r-mk">Default markup %</label><input type="number" id="r-mk" step="0.1" value="${esc(D.markup_percent ?? "")}" style="width:110px"></div></div>

        <h3 style="margin:18px 0 4px">Labour</h3><p class="muted" style="font-size:13px;margin:0 0 6px">Cost per hour of each kind of operator or fitter.</p>
        <table class="grid" style="max-width:520px"><thead><tr><th>Name</th><th class="n">${esc(ccy)} per hour</th><th></th></tr></thead><tbody>
          ${Object.entries(res.labour).map(([k, r]) => `<tr><td>${esc(k)}</td><td class="n"><input type="number" step="0.01" min="0" data-res="labour" data-k="${esc(k)}" data-f="rate_per_hour" value="${esc(typeof r === "object" ? r.rate_per_hour : r)}" style="width:110px;text-align:right"></td><td><button class="btn link" type="button" data-rm="labour" data-k="${esc(k)}">Remove</button></td></tr>`).join("") || `<tr><td colspan="3" class="muted">None yet.</td></tr>`}
        </tbody></table>
        <form class="row" data-add="labour" style="margin-top:6px"><input type="text" placeholder="e.g. operator, fitter, welder" aria-label="New labour name" style="width:220px"><button class="btn" type="submit">+ Add labour</button></form>

        <h3 style="margin:18px 0 4px">Machines</h3><p class="muted" style="font-size:13px;margin:0 0 6px">A machine's hourly cost is its yearly overhead (depreciation or lease, space, service) plus direct cost (power, consumables) over the hours it is productive.</p>
        <div style="overflow:auto"><table class="grid" style="min-width:760px"><thead><tr><th>Machine</th><th class="n">Overhead / year</th><th class="n">Direct cost / year</th><th class="n">Hours / year</th><th class="n">Utilisation %</th><th class="n">= ${esc(ccy)} / hour</th><th></th></tr></thead><tbody>
          ${Object.entries(res.machines).map(([k, r]) => `<tr><td><b>${esc(k)}</b></td>${["overhead_per_year", "direct_cost_per_year", "hours_per_year", "utilisation_percent"].map(f => `<td class="n"><input type="number" step="any" min="0" data-res="machines" data-k="${esc(k)}" data-f="${f}" value="${esc(r[f] ?? "")}" style="width:110px;text-align:right" aria-label="${esc(k)} ${f.replace(/_/g, " ")}"></td>`).join("")}
            <td class="n"><b data-hr="machines/${esc(k)}">${isNaN(hr("machines", r)) ? "–" : hr("machines", r).toFixed(2)}</b></td><td><button class="btn link" type="button" data-rm="machines" data-k="${esc(k)}">Remove</button></td></tr>`).join("") || `<tr><td colspan="7" class="muted">None yet.</td></tr>`}
        </tbody></table></div>
        <form class="row" data-add="machines" style="margin-top:6px"><input type="text" placeholder="e.g. drill line, saw, plasma table" aria-label="New machine name" style="width:220px"><button class="btn" type="submit">+ Add machine</button></form>

        <h3 style="margin:18px 0 4px">Shop overheads</h3><p class="muted" style="font-size:13px;margin:0 0 6px">For manual work: the shop's yearly overhead and direct cost, recovered over its working hours.</p>
        <div style="overflow:auto"><table class="grid" style="min-width:640px"><thead><tr><th>Overhead</th><th class="n">Overhead / year</th><th class="n">Direct cost / year</th><th class="n">Hours / year</th><th class="n">= ${esc(ccy)} / hour</th><th></th></tr></thead><tbody>
          ${Object.entries(res.overheads).map(([k, r]) => `<tr><td><b>${esc(k)}</b></td>${["overhead_per_year", "direct_cost_per_year", "hours_per_year"].map(f => `<td class="n"><input type="number" step="any" min="0" data-res="overheads" data-k="${esc(k)}" data-f="${f}" value="${esc(r[f] ?? "")}" style="width:110px;text-align:right" aria-label="${esc(k)} ${f.replace(/_/g, " ")}"></td>`).join("")}
            <td class="n"><b data-hr="overheads/${esc(k)}">${isNaN(hr("overheads", r)) ? "–" : hr("overheads", r).toFixed(2)}</b></td><td><button class="btn link" type="button" data-rm="overheads" data-k="${esc(k)}">Remove</button></td></tr>`).join("") || `<tr><td colspan="6" class="muted">None yet.</td></tr>`}
        </tbody></table></div>
        <form class="row" data-add="overheads" style="margin-top:6px"><input type="text" placeholder="e.g. fabrication shop, paint shop" aria-label="New overhead name" style="width:220px"><button class="btn" type="submit">+ Add overhead</button></form>

        <h3 style="margin:20px 0 4px">Activities</h3>
        <p class="muted" style="font-size:13px;margin:0 0 6px">Each activity prices one measure. <b>Machine:</b> flat rate per unit, rate per unit + labour, or the machine's overhead &amp; direct cost per hour + operator (+ an optional rate per unit for consumables). <b>Manual:</b> flat rate per unit, or rate per unit + overhead &amp; direct cost. Time is minutes per unit, a number or a formula such as <code>0.2 + 0.01 * material_t_mm</code>, or a table looked up on the part (thickness, diameter, weight) that is set in rates.yaml, as the SteelYield export writes it. Every priced line carries its minutes and the summary its hours.</p>
        <div class="filters" style="margin:6px 0">
          <div><label for="af-q">Find</label><input type="search" id="af-q" value="${esc(AF.q)}" placeholder="weld, drilling, note…"></div>
          <div><label for="af-m">Measure</label><select id="af-m"><option value="">all</option>${[...new Set(items.map(([, it]) => it.measure))].map(m => `<option value="${esc(m)}" ${m === AF.measure ? "selected" : ""}>${esc(String(m).replace(/_/g, " "))}</option>`).join("")}</select></div>
          <div><label for="af-k">Work</label><select id="af-k"><option value="">all</option><option value="machine" ${AF.kind === "machine" ? "selected" : ""}>Machine</option><option value="manual" ${AF.kind === "manual" ? "selected" : ""}>Manual</option></select></div>
          <label style="display:flex;gap:6px;align-items:center;margin:0 0 8px"><input type="checkbox" id="af-all"> Tick all shown</label>
          <span class="muted" id="af-n" style="margin-bottom:8px"></span></div>
        <div class="bulk" id="abulk" hidden><b id="acount"></b>
          <select id="aact" aria-label="Change to make"><option value="adjust_percent">Change rates by %</option><option value="set_markup">Set markup % to</option>
            <option value="clear_markup">Use the default markup</option><option value="set_min">Set minimum charge to</option><option value="clear_min">Remove minimum charge</option></select>
          <input type="number" step="any" id="aval" aria-label="Value" placeholder="+5 or -3">
          <button class="btn primary" type="button" id="ago">Apply to ticked</button><button class="btn link" type="button" id="anone">Untick all</button></div>
        <div class="note ok" id="aflash" role="status" ${flash ? "" : "hidden"}>${esc(flash)}</div>
        ${items.map(([name, it]) => `<div class="actrow" data-row="${esc(name)}" style="display:flex;gap:8px;align-items:flex-start">
          <input type="checkbox" class="asel" value="${esc(name)}" ${SEL.has(name) ? "checked" : ""} aria-label="Tick ${esc(name.replace(/_/g, " "))}" style="margin-top:19px">
          <div style="flex:1;min-width:0">${actEditor(name, it)}</div></div>`).join("")}
        <form class="row" data-addact style="margin-top:8px"><input type="text" placeholder="new activity, e.g. shot_blasting" aria-label="New activity name" style="width:240px">
          <select aria-label="Measure">${Object.entries(R.measures).map(([m, u]) => `<option value="${m}">${esc(m.replace(/_/g, " "))} (${esc(u)})</option>`).join("")}</select><button class="btn" type="submit">+ Add activity</button></form>
        <div class="err" id="rerr" role="alert" style="margin-top:10px"></div>
        <div class="row" style="margin-top:12px;position:sticky;bottom:0;background:var(--panel,#fff);padding:8px 0"><button class="btn primary" type="button" id="rsave">Save rates</button><span class="why" id="rok" role="status"></span></div></div>`;
      wireRates();
    };
    const actEditor = (name, it) => {
      const c = it.costing || {}, kind = c.kind || "machine", model = c.model || "flat", rk = ruleKind(it), key = `${kind}/${model}`;
      const needMin = model !== "flat", needLab = model === "rate_plus_labour" || model === "machine_hour", needMach = model === "machine_hour", needOh = model === "rate_plus_overhead";
      const by = it.by == null ? "" : Array.isArray(it.by) ? it.by.join(", ") : it.by;
      return `<details class="act" style="border:1px solid var(--line);border-radius:10px;padding:8px 12px;margin:8px 0" data-act="${esc(name)}">
        <summary><b>${esc(name.replace(/_/g, " "))}</b> <span class="muted">· ${esc((it.measure || "").replace(/_/g, " "))} · ${esc(kind)}: ${esc(MODEL_TXT[key] || model)}</span></summary>
        <div class="grid2" style="margin-top:8px">
          <div><label>Measure</label><select data-a="measure">${Object.entries(R.measures).map(([m, u]) => `<option value="${m}" ${m === it.measure ? "selected" : ""}>${esc(m.replace(/_/g, " "))} (${esc(u)})</option>`).join("")}</select></div>
          <div><label>Work</label><select data-a="kind"><option value="machine" ${kind === "machine" ? "selected" : ""}>Machine</option><option value="manual" ${kind === "manual" ? "selected" : ""}>Manual</option></select></div>
          <div style="grid-column:1/-1"><label>Cost model</label><select data-a="model">${R.models[kind].map(m => `<option value="${m}" ${m === model ? "selected" : ""}>${esc(MODEL_TXT[kind + "/" + m])}</option>`).join("")}</select></div>
          <div><label>Rate per unit ${model === "machine_hour" ? "(optional: consumables)" : ""}</label><select data-a="rk">
            ${model === "machine_hour" ? `<option value="none" ${rk === "none" ? "selected" : ""}>none</option>` : ""}
            <option value="rate" ${rk === "rate" ? "selected" : ""}>one rate</option><option value="rates" ${rk === "rates" ? "selected" : ""}>looked up</option>
            <option value="bands" ${rk === "bands" ? "selected" : ""}>in bands</option><option value="formula" ${rk === "formula" ? "selected" : ""}>formula</option></select></div>
          <div>${rk === "rate" ? `<label>${esc(ccy)} per unit</label><input type="number" step="any" data-a="rate" value="${esc(it.rate ?? "")}">`
            : rk === "formula" ? `<label>Formula</label><input type="text" data-a="formula" value="${esc(it.formula || "")}">`
            : rk === "rates" || rk === "bands" ? `<label>By (fields, comma separated)</label><input type="text" data-a="by" value="${esc(by)}" placeholder="${rk === "bands" ? "thickness_mm" : "grade, family"}">` : ""}</div>
          ${rk === "rates" || rk === "bands" ? `<div style="grid-column:1/-1" data-grid="${rk}"></div>` : ""}
          ${needMin ? (c.minutes && typeof c.minutes === "object"
            ? `<div><label>Minutes per unit</label><span class="muted" style="font-size:13px">looked up by ${esc([].concat(c.minutes.by || []).join(", ") || "rule")} (a table: edit it in rates.yaml)</span></div>`
            : `<div><label>Minutes per unit</label><input type="text" data-a="minutes" value="${esc(c.minutes ?? "")}" placeholder="e.g. 0.5"></div>`) : ""}
          ${needMach ? `<div><label>Machine</label><select data-a="machine"><option value="">choose…</option>${opt("machines", c.machine)}</select></div>` : ""}
          ${needLab ? `<div><label>Labour${model === "machine_hour" ? " (blank: unmanned)" : ""}</label><select data-a="labour"><option value="">${model === "machine_hour" ? "none" : "choose…"}</option>${opt("labour", c.labour)}</select></div>
            <div><label>Operators</label><input type="number" step="0.5" min="0" data-a="operators" value="${esc(c.operators ?? 1)}"></div>` : ""}
          ${needOh ? `<div><label>Overhead</label><select data-a="overhead"><option value="">choose…</option>${opt("overheads", c.overhead)}</select></div>` : ""}
          <div><label>Minimum charge per line</label><input type="number" step="any" min="0" data-a="min" value="${esc(it.min ?? "")}"></div>
          <div><label>Markup % (blank: default)</label><input type="number" step="any" data-a="markup_percent" value="${esc(it.markup_percent ?? "")}"></div>
          <div style="grid-column:1/-1"><label>Note</label><input type="text" data-a="note" value="${esc(it.note || "")}"></div>
        </div>
        <div class="row" style="justify-content:space-between;margin-top:6px"><span class="muted" data-ex style="font-size:13px"></span><button class="btn link" type="button" data-actrm>Remove activity</button></div>
      </details>`;
    };
    // Pull every activity's inputs into D, so a redraw keeps what was typed.
    const readActs = () => {
      document.querySelectorAll("details.act").forEach(d => {
        const name = d.dataset.act, it = D.items[name]; if (!it) return;
        const v = k => { const e = d.querySelector(`[data-a="${k}"]`); return e ? e.value : undefined; };
        it.measure = v("measure"); it.note = v("note") || undefined;
        const keptMin = it.costing && typeof it.costing.minutes === "object" ? it.costing.minutes : null;
        const c = it.costing = {kind: v("kind"), model: v("model")};
        if (keptMin) c.minutes = keptMin;   // a table of times has no box here; keep it as it was
        if (!R.models[c.kind].includes(c.model)) c.model = "flat";
        const rk = v("rk") || "rate", prev = {rates: it.rates, bands: it.bands};
        for (const k of ["rate", "rates", "bands", "formula", "by"]) delete it[k];
        if (rk === "rate" || (rk === "none" && c.model !== "machine_hour")) it.rate = numOrNull(v("rate")) ?? 0;
        if (rk === "formula") it.formula = v("formula") || "0";
        if (rk === "rates" || rk === "bands") { const by = (v("by") || "").split(",").map(x => x.trim()).filter(Boolean);
          it.by = by.length === 1 ? by[0] : by; it[rk] = gridTable(name, rk, prev[rk]); }
        for (const k of ["minutes", "machine", "labour", "operators", "overhead"]) { const x = v(k); if (x !== undefined && x !== "") c[k] = k === "operators" || (k === "minutes" && !isNaN(Number(x))) ? Number(x) : x; }
        if (c.model === "flat") { delete c.minutes; delete c.machine; delete c.labour; delete c.operators; delete c.overhead; }
        for (const k of ["min", "markup_percent"]) { const x = numOrNull(v(k)); if (x == null) delete it[k]; else it[k] = x; }
        if (c.kind === "machine" && c.model === "flat" && !it.costing.minutes) it.costing = {kind: "machine", model: "flat"};
      });
    };
    const example = d => {
      const it = D.items[d.dataset.act], c = it.costing || {}, out = d.querySelector("[data-ex]"); if (!out) return;
      const base = "rate" in it ? Number(it.rate) || 0 : null, m = Number(c.minutes), h = m / 60;
      if (c.model === "flat") { out.textContent = base != null ? `${money(base, ccy)} per unit` : "Rate per unit depends on the part."; return; }
      if (isNaN(m)) { out.textContent = "Time depends on the part (formula or table)."; return; }
      let t = base || 0; const bits = base ? [`rate ${money(base, ccy)}`] : [];
      if (c.labour && res.labour[c.labour] != null) { const x = h * hr("labour", res.labour[c.labour]) * (Number(c.operators) || 1); t += x; bits.push(`labour ${money(x, ccy)}`); }
      if (c.model === "machine_hour" && res.machines[c.machine]) { const x = h * hr("machines", res.machines[c.machine]); t += x; bits.push(`machine ${money(x, ccy)}`); }
      if (c.model === "rate_plus_overhead" && res.overheads[c.overhead]) { const x = h * hr("overheads", res.overheads[c.overhead]); t += x; bits.push(`overhead ${money(x, ccy)}`); }
      out.textContent = `${base == null && "rate" in it === false && c.model !== "machine_hour" ? "Rate depends on the part; " : ""}per unit: ${bits.join(" + ")} = ${money(t, ccy)}`;
    };
    // A lookup or band table as rows, from the grid when it is drawn.
    const gridTable = (name, rk, before) => {
      const g = G[name]; if (!g || g.rk !== rk) return {...(before || {})};
      const o = {}, what = name.replace(/_/g, " ");
      for (const r of g.rows) {
        const k = String(r.key).trim();
        if (!k || /^[\/*]*$/.test(k) && rk === "bands") throw new Error(`${what}: a row has no ${rk === "bands" ? "band" : "key"}.`);
        if (k in o) throw new Error(`${what}: ${k} is in the table twice.`);
        if (r.rate === "" || r.rate == null || isNaN(Number(r.rate))) throw new Error(`${what}: ${k} has no rate.`);
        o[k] = Number(r.rate);
      }
      return o;
    };
    const gridFields = d => { const host = d.querySelector("[data-grid]"), byIn = d.querySelector('[data-a="by"]');
      const by = (byIn ? byIn.value : "").split(",").map(x => x.trim()).filter(Boolean);
      return host.dataset.grid === "bands" ? [`band (${by[0] || "value"})`] : by.length ? by : ["key"]; };
    const splitKey = (key, n) => { const p = String(key).split("/"); if (n === 1) return [String(key)];
      while (p.length < n) p.push("*"); return [...p.slice(0, n - 1), p.slice(n - 1).join("/")]; };
    const drawGrid = d => {
      const name = d.dataset.act, it = D.items[name], host = d.querySelector("[data-grid]"); if (!host) return;
      const rk = host.dataset.grid;
      if (!G[name] || G[name].rk !== rk) G[name] = {rk, rows: Object.entries(it[rk] || {}).map(([key, rate]) => ({key, rate})), f: {q: "", parts: {}, lo: "", hi: ""}};
      const g = G[name], fields = gridFields(d), multi = rk === "rates" && fields.length > 1;
      host.innerHTML = `<label>${rk === "bands" ? "Bands" : "Looked-up rates"} <span class="muted" style="font-weight:400">(${rk === "bands" ? "lower bound in, upper out: 0-12, 25+, &lt;10" : "* matches anything; the most specific key wins"})</span></label>
        <div class="filters" style="margin:4px 0 6px">
          <div><label>Find</label><input type="search" data-g="q" value="${esc(g.f.q)}" placeholder="${rk === "bands" ? "12-25" : "a5, S355…"}" aria-label="Find in ${esc(name)}" style="width:140px"></div>
          ${multi ? fields.map((f, i) => `<div><label>${esc(f)}</label><select data-g="p" data-i="${i}" aria-label="Filter ${esc(name)} by ${esc(f)}"></select></div>`).join("") : ""}
          <div><label>Rate from</label><input type="number" step="any" data-g="lo" value="${esc(g.f.lo)}" style="width:80px" aria-label="Rate from"></div>
          <div><label>to</label><input type="number" step="any" data-g="hi" value="${esc(g.f.hi)}" style="width:80px" aria-label="Rate to"></div>
          <div><label>Change shown by %</label><input type="number" step="any" data-g="pct" placeholder="+5 or -3" style="width:90px" aria-label="Change the shown rates by percent"></div>
          <button class="btn" type="button" data-g="apply">Apply</button><button class="btn link" type="button" data-g="add">+ Add row</button>
          <span class="muted" data-g="n" style="font-size:12px"></span></div>
        <div style="max-height:320px;overflow:auto"><table class="grid"><thead><tr>${fields.map(f => `<th>${esc(f)}</th>`).join("")}<th class="n">${esc(ccy)}</th><th></th></tr></thead><tbody></tbody></table></div>`;
      const rows = () => {
        const n = fields.length, f = g.f, q = f.q.trim().toUpperCase(), lo = numOrNull(f.lo), hi = numOrNull(f.hi);
        const shown = g.rows.map((r, i) => i).filter(i => { const r = g.rows[i], p = splitKey(r.key, n), x = Number(r.rate);
          if (q && !`${r.key} ${r.rate}`.toUpperCase().includes(q)) return false;
          if (multi && Object.entries(f.parts).some(([j, val]) => val !== "" && p[j] !== val)) return false;
          if (lo != null && !(x >= lo)) return false;
          if (hi != null && !(x <= hi)) return false;
          return true; });
        host.querySelectorAll('[data-g="p"]').forEach(sel => { const j = Number(sel.dataset.i), cur = f.parts[j] || "";
          const vals = [...new Set(g.rows.map(r => splitKey(r.key, n)[j]))].sort();
          sel.innerHTML = `<option value="">all</option>${vals.map(x => `<option ${x === cur ? "selected" : ""}>${esc(x)}</option>`).join("")}`; });
        host.querySelector("tbody").innerHTML = shown.map(i => { const r = g.rows[i];
          return `<tr data-r="${i}">${splitKey(r.key, n).map((p, j) => `<td><input type="text" data-gk="${j}" value="${esc(p)}" aria-label="${esc(fields[j])}"></td>`).join("")}
            <td class="n"><input type="number" step="any" data-gr value="${esc(r.rate)}" style="width:100px;text-align:right" aria-label="Rate"></td>
            <td><button class="btn link" type="button" data-grm>Remove</button></td></tr>`; }).join("")
          || `<tr><td colspan="${n + 2}" class="muted">${g.rows.length ? "No row matches the filters." : "No rows yet: + Add row."}</td></tr>`;
        host.querySelector('[data-g="n"]').textContent = `${shown.length} of ${g.rows.length} shown`;
        host.querySelectorAll("tr[data-r]").forEach(tr => { const r = g.rows[tr.dataset.r];
          tr.querySelectorAll("[data-gk]").forEach(inp => inp.addEventListener("change", () => {
            r.key = n === 1 ? inp.value.trim() : [...tr.querySelectorAll("[data-gk]")].map(x => x.value.trim() || "*").join("/"); }));
          tr.querySelector("[data-gr]").addEventListener("change", e => { r.rate = e.target.value === "" ? "" : Number(e.target.value); });
          tr.querySelector("[data-grm]").addEventListener("click", () => { g.rows.splice(Number(tr.dataset.r), 1); rows(); }); });
        return shown;
      };
      host.querySelector('[data-g="q"]').addEventListener("input", e => { g.f.q = e.target.value; rows(); });
      host.querySelector('[data-g="lo"]').addEventListener("input", e => { g.f.lo = e.target.value; rows(); });
      host.querySelector('[data-g="hi"]').addEventListener("input", e => { g.f.hi = e.target.value; rows(); });
      host.addEventListener("change", e => { if (e.target.dataset.g === "p") { g.f.parts[e.target.dataset.i] = e.target.value; rows(); } });
      host.querySelector('[data-g="apply"]').addEventListener("click", () => {
        const pct = Number(host.querySelector('[data-g="pct"]').value); if (!pct) { host.querySelector('[data-g="n"]').textContent = "Enter a % to change by, e.g. 5 or -3."; return; }
        const shown = rows(); shown.forEach(i => { const r = g.rows[i]; if (r.rate !== "" && !isNaN(Number(r.rate))) r.rate = r2(Number(r.rate) * (1 + pct / 100)); });
        rows(); host.querySelector('[data-g="pct"]').value = "";
        host.querySelector('[data-g="n"]').textContent = `${shown.length} rate(s) changed by ${pct > 0 ? "+" : ""}${pct}%. Save rates to keep them.`; });
      host.querySelector('[data-g="add"]').addEventListener("click", () => {
        g.rows.push({key: rk === "bands" ? "" : fields.map(() => "*").join("/"), rate: ""}); g.f = {q: "", parts: {}, lo: "", hi: ""};
        host.querySelectorAll('[data-g="q"],[data-g="lo"],[data-g="hi"]').forEach(x => { x.value = ""; });
        rows(); const last = host.querySelector("tbody tr:last-child input"); if (last) last.focus(); });
      rows();
    };
    // Show the activities the filters let through; tick boxes and the bulk bar.
    const filterActs = () => {
      const q = AF.q.trim().toUpperCase(); let n = 0;
      document.querySelectorAll(".actrow").forEach(row => { const it = D.items[row.dataset.row], c = it.costing || {};
        const ok = (!q || `${row.dataset.row} ${it.measure} ${it.note || ""} ${it.by || ""} ${Object.keys(it.rates || it.bands || {}).join(" ")}`.toUpperCase().replace(/_/g, " ").includes(q.replace(/_/g, " ")))
          && (!AF.measure || it.measure === AF.measure) && (!AF.kind || (c.kind || "machine") === AF.kind);
        row.hidden = !ok; if (ok) n++; });
      $("#af-n").textContent = `${n} of ${Object.keys(D.items).length} shown`;
      const shown = [...document.querySelectorAll(".actrow:not([hidden]) .asel")];
      $("#af-all").checked = shown.length > 0 && shown.every(c => c.checked);
      $("#abulk").hidden = !SEL.size; $("#acount").textContent = `${SEL.size} ticked`;
      const a = $("#aact").value; $("#aval").hidden = a.startsWith("clear");
      $("#aval").placeholder = a === "adjust_percent" ? "+5 or -3" : a === "set_markup" ? "%" : ccy;
    };
    const bulkApply = () => {
      const a = $("#aact").value, raw = $("#aval").value, x = Number(raw);
      if (!a.startsWith("clear") && (raw === "" || isNaN(x))) { $("#rerr").textContent = "Enter the value to apply."; return; }
      if (a === "adjust_percent" && !x) { $("#rerr").textContent = "Enter a % to change by, e.g. 5 or -3."; return; }
      if (!readSafe()) return;
      $("#rerr").textContent = "";
      let done = 0; const skipped = [];
      for (const name of SEL) { const it = D.items[name]; if (!it) continue;
        if (a === "adjust_percent") { const f = 1 + x / 100;
          if ("rate" in it) { it.rate = r2(Number(it.rate) * f); done++; }
          else if (it.rates || it.bands) { const k = it.rates ? "rates" : "bands"; it[k] = Object.fromEntries(Object.entries(it[k]).map(([kk, v]) => [kk, r2(Number(v) * f)])); done++; }
          else skipped.push(`${name.replace(/_/g, " ")} (${"formula" in it ? "formula" : "no rate per unit"})`); }
        else if (a === "set_markup") { it.markup_percent = x; done++; }
        else if (a === "clear_markup") { delete it.markup_percent; done++; }
        else if (a === "set_min") { it.min = x; done++; }
        else if (a === "clear_min") { delete it.min; done++; } }
      const what = {adjust_percent: `rates changed by ${x > 0 ? "+" : ""}${x}%`, set_markup: `markup set to ${x}%`, clear_markup: "back on the default markup",
        set_min: `minimum charge set to ${x}`, clear_min: "minimum charge removed"}[a];
      flash = `${done} activit${done === 1 ? "y" : "ies"}: ${what}.${skipped.length ? ` Not changed: ${skipped.join(", ")}; edit those by hand.` : ""} Save rates to keep the change.`;
      const open = [...document.querySelectorAll("details.act[open]")].map(d => d.dataset.act);
      draw(); open.forEach(n => { const d = document.querySelector(`details.act[data-act="${CSS.escape(n)}"]`); if (d) d.open = true; });
      flash = "";
    };
    const wireRates = () => {
      document.querySelectorAll("[data-res]").forEach(inp => inp.addEventListener("input", () => {
        const t = inp.dataset.res, k = inp.dataset.k, val = inp.value === "" ? null : Number(inp.value);
        if (t === "labour") res.labour[k] = {rate_per_hour: val}; else res[t][k][inp.dataset.f] = val;
        const b = document.querySelector(`[data-hr="${t}/${k}"]`); if (b) { const x = hr(t, res[t][k]); b.textContent = isNaN(x) ? "–" : x.toFixed(2); }
        document.querySelectorAll("details.act").forEach(example);
      }));
      document.querySelectorAll("[data-rm]").forEach(b => b.addEventListener("click", () => { readSafe(); delete res[b.dataset.rm][b.dataset.k]; draw(); }));
      document.querySelectorAll("[data-add]").forEach(f => f.addEventListener("submit", e => { e.preventDefault(); readSafe();
        const t = f.dataset.add, k = f.querySelector("input").value.trim().replace(/\s+/g, "_").toLowerCase(); if (!k) return;
        if (res[t][k]) { $("#rerr").textContent = `There is already ${k}.`; return; }
        res[t][k] = t === "labour" ? {rate_per_hour: 30} : t === "machines" ? {overhead_per_year: 0, direct_cost_per_year: 0, hours_per_year: 1800, utilisation_percent: 75} : {overhead_per_year: 0, direct_cost_per_year: 0, hours_per_year: 1800}; draw(); }));
      document.querySelectorAll("details.act").forEach(drawGrid);
      $("#af-q").addEventListener("input", e => { AF.q = e.target.value; filterActs(); });
      $("#af-m").addEventListener("change", e => { AF.measure = e.target.value; filterActs(); });
      $("#af-k").addEventListener("change", e => { AF.kind = e.target.value; filterActs(); });
      document.querySelectorAll(".asel").forEach(c => c.addEventListener("change", () => { c.checked ? SEL.add(c.value) : SEL.delete(c.value); filterActs(); }));
      $("#af-all").addEventListener("change", e => { document.querySelectorAll(".actrow:not([hidden]) .asel").forEach(c => { c.checked = e.target.checked; c.checked ? SEL.add(c.value) : SEL.delete(c.value); }); filterActs(); });
      $("#anone").addEventListener("click", () => { SEL.clear(); document.querySelectorAll(".asel").forEach(c => { c.checked = false; }); filterActs(); });
      $("#aact").addEventListener("change", filterActs);
      $("#ago").addEventListener("click", bulkApply);
      filterActs();
      document.querySelectorAll("details.act").forEach(d => {
        d.querySelectorAll("[data-a]").forEach(inp => inp.addEventListener("change", () => {
          const open = [...document.querySelectorAll("details.act[open]")].map(x => x.dataset.act);
          if (inp.dataset.a === "by") { readSafe(); drawGrid(d); return; }
          if (["kind", "model", "rk"].includes(inp.dataset.a)) { if (!readSafe()) return; draw(); open.forEach(n => { const x = document.querySelector(`details.act[data-act="${CSS.escape(n)}"]`); if (x) x.open = true; }); }
          else { readSafe(); example(d); } }));
        d.querySelector("[data-actrm]").addEventListener("click", () => { if (!confirm(`Remove the activity ${d.dataset.act}?`)) return; readSafe(); delete D.items[d.dataset.act]; draw(); });
        example(d);
      });
      $("form[data-addact]").addEventListener("submit", e => { e.preventDefault(); readSafe();
        const f = e.target, k = f.querySelector("input").value.trim().replace(/\s+/g, "_").toLowerCase(); if (!k) return;
        if (D.items[k]) { $("#rerr").textContent = `There is already an activity ${k}.`; return; }
        D.items[k] = {measure: f.querySelector("select").value, rate: 0, costing: {kind: "machine", model: "flat"}}; draw();
        const x = document.querySelector(`details.act[data-act="${CSS.escape(k)}"]`); if (x) { x.open = true; x.scrollIntoView({block: "center"}); } });
      $("#r-ccy").addEventListener("change", () => { D.currency = $("#r-ccy").value.trim().toUpperCase() || "GBP"; });
      $("#r-mk").addEventListener("change", () => { const x = numOrNull($("#r-mk").value); if (x == null) delete D.markup_percent; else D.markup_percent = x; });
      $("#rsave").addEventListener("click", async () => {
        $("#rerr").textContent = ""; $("#rok").textContent = "";
        if (!readSafe()) return;
        if (!operator()) { $("#rerr").textContent = "Enter your name on a quote first, so the change is recorded against it."; return; }
        try { const r = await post("/api/rates", {data: D, operator: operator()}); Object.assign(R, r); $("#rok").textContent = "Saved. Price quotes again to use the new rates."; say("Rates saved."); }
        catch (err) { $("#rerr").textContent = err.message; }
      });
    };
    const readSafe = () => { try { readActs(); return true; } catch (err) { $("#rerr").textContent = err.message; return false; } };
    draw();
  }

  /* bill of works */
  async function billTab() {
    const rateItems = await api("/api/rates/items");
    const ALL = [["drawing", "Drawing"], ["assembly", "Assembly"], ["line", "Line"], ["mark", "Mark"], ["description", "Description"], ["profile", "Profile"],
      ["grade", "Grade"], ["qty_total", "Qty"], ["length_mm", "Length"], ["width_mm", "Width"], ["thickness_mm", "Thickness"], ["kg_per_m", "kg/m"],
      ["kg_each", "Weight each"], ["kg_total", "Weight total"], ["paint_m2_each", "Paint m² each"], ["holes_by_diameter", "Holes (dia x no.)"],
      ["slots_total", "Slots"], ["copes_notches_total", "Copes"], ["weld_size", "Weld"], ["weld_mm", "Weld length"], ["release", "Release"], ["note", "Note"]];
    const on = new Set(S.bill_columns || []), mat = new Set(S.material_items || []);
    $("#setbody").innerHTML = `<div class="card" style="max-width:820px"><h2>Bill of works</h2>
      <form id="bform"><h3 style="margin:8px 0">Columns shown</h3>
        <p class="muted" style="font-size:13px;margin-top:0">In the bill of materials editor and each file's details. Every column is still kept and exported.</p>
        <div style="columns:3;font-size:14px">${ALL.map(([k, v]) => `<label style="display:block"><input type="checkbox" name="bc" value="${k}" ${on.has(k) ? "checked" : ""}> ${v}</label>`).join("")}</div>
        <h3 style="margin:16px 0 4px">Material, for the material / processing split</h3>
        <p class="muted" style="font-size:13px;margin-top:0">Which priced items are material. Everything else is processing.</p>
        <div style="columns:3;font-size:14px">${rateItems.map(k => `<label style="display:block"><input type="checkbox" name="mi" value="${esc(k)}" ${mat.has(k) ? "checked" : ""}> ${esc(k.replace(/_/g, " "))}</label>`).join("")}</div>
        <p class="muted" style="font-size:13px">Processing rates are in <code>${esc(config.rates_file)}</code>.</p>
        <div class="row" style="margin-top:12px"><button class="btn primary" type="submit">Save</button><span class="why" id="bok" role="status"></span><span class="err" id="berr" role="alert"></span></div></form></div>`;
    $("#bform").addEventListener("submit", async e => {
      e.preventDefault();
      try { await saveSetting("bill_columns", [...document.querySelectorAll("[name=bc]:checked")].map(c => c.value));
        await saveSetting("material_items", [...document.querySelectorAll("[name=mi]:checked")].map(c => c.value));
        $("#bok").textContent = "Saved. The split shows on each quote when it is next priced."; }
      catch (err) { $("#berr").textContent = err.message; }
    });
  }

  /* statuses */
  function statuses() {
    const sales = [...S.sales_statuses], ords = [...S.order_statuses], live = new Set(S.live_order_statuses);
    const draw = () => {
      $("#setbody").innerHTML = `<div class="card" style="max-width:820px"><h2>Quote status</h2>
        <p class="muted" style="font-size:13px;margin-top:0">Open, Awaiting approval, Won and Closed always stay. Add your own beside them. Won raises a sales order.</p>
        <ul style="padding-left:18px">${sales.map((s, i) => `<li>${esc(s)} ${FIXED_SALES.includes(s) ? `<span class="muted" style="font-size:12px">(standard)</span>` : `<button class="btn link" type="button" data-srm="${i}">Remove</button>`}</li>`).join("")}</ul>
        <form id="sadd" class="row"><label class="sr" for="snew">New status</label><input type="text" id="snew" placeholder="e.g. Revised, On hold" style="width:220px"><button class="btn" type="submit">Add status</button></form>
        <h2 style="margin-top:20px">Sales order status</h2>
        <p class="muted" style="font-size:13px;margin-top:0">Ticked statuses are live jobs: only those go into batches and nesting.</p>
        <ul style="padding-left:18px;list-style:none">${ords.map((s, i) => `<li><label><input type="checkbox" data-live="${esc(s)}" ${live.has(s) ? "checked" : ""}> live</label> · ${esc(s)}
          ${["Open", "Closed"].includes(s) ? "" : `<button class="btn link" type="button" data-orm="${i}">Remove</button>`}</li>`).join("")}</ul>
        <form id="oadd" class="row"><label class="sr" for="onew">New order status</label><input type="text" id="onew" placeholder="e.g. Awaiting steel" style="width:220px"><button class="btn" type="submit">Add status</button></form>
        <div class="row" style="margin-top:14px"><button class="btn primary" type="button" id="ssave">Save statuses</button><span class="why" id="sok" role="status"></span><span class="err" id="serr" role="alert"></span></div></div>`;
      document.querySelectorAll("[data-srm]").forEach(b => b.addEventListener("click", () => { sales.splice(Number(b.dataset.srm), 1); draw(); }));
      document.querySelectorAll("[data-orm]").forEach(b => b.addEventListener("click", () => { live.delete(ords[Number(b.dataset.orm)]); ords.splice(Number(b.dataset.orm), 1); draw(); }));
      document.querySelectorAll("[data-live]").forEach(c => c.addEventListener("change", () => { c.checked ? live.add(c.dataset.live) : live.delete(c.dataset.live); }));
      $("#sadd").addEventListener("submit", e => { e.preventDefault(); const v = $("#snew").value.trim(); if (v && !sales.includes(v)) sales.push(v); draw(); });
      $("#oadd").addEventListener("submit", e => { e.preventDefault(); const v = $("#onew").value.trim(); if (v && !ords.includes(v)) ords.push(v); draw(); });
      $("#ssave").addEventListener("click", async () => {
        $("#serr").textContent = "";
        try { await saveSetting("sales_statuses", sales); await saveSetting("order_statuses", ords);
          await saveSetting("live_order_statuses", ords.filter(s => live.has(s))); $("#sok").textContent = "Saved."; }
        catch (err) { $("#serr").textContent = err.message; }
      });
    };
    draw();
  }

  /* nesting settings: every setting of the bevel nest engine, except the lengths, premiums and
     price, which come from the catalogue */
  const PRESETS = {"Back-to-back drill/saw 1250, gripper, L-R": {feed: "L2R", measuring: "gripper_truck", max_cw: 45, max_ccw: 60, max_clamp_open: 1270},
    "Back-to-back drill/saw 1050, gripper, R-L": {feed: "R2L", measuring: "gripper_truck", max_cw: 60, max_ccw: 45, max_clamp_open: 1130},
    "Back-to-back saw/drill 1050, wheels, L-R": {feed: "L2R", measuring: "measuring_wheels", max_cw: 60, max_ccw: 45, max_clamp_open: 1130, wheel_to_blade: 600},
    "Stand-alone saw 750, gripper, L-R": {feed: "L2R", measuring: "gripper_truck", clamp_distance: 170, clear_cut: 30, max_cw: 45, max_ccw: 60, max_clamp_open: 765}};
  function nestTab() {
    const c = nestCfg(), m = c.machine, sp = c.supply;
    const L = (id, label, v, hint = "") => `<div><label for="${id}">${label} (${esc(lenUnit())})</label><input type="text" id="${id}" value="${esc(v == null || v === "" ? "" : lenInput(v))}" ${hint ? `placeholder="${esc(hint)}"` : ""}></div>`;
    const N = (id, label, v, step = "any") => `<div><label for="${id}">${label}</label><input type="number" id="${id}" step="${step}" value="${esc(v ?? "")}"></div>`;
    const C = (id, label, v, help = "") => `<label style="display:block;margin:6px 0"><input type="checkbox" id="${id}" ${v ? "checked" : ""}> <b>${label}</b>${help ? ` <span class="muted" style="font-size:13px">· ${help}</span>` : ""}</label>`;
    const sel = (id, label, v, opts) => `<div><label for="${id}">${label}</label><select id="${id}" style="padding:8px;border:1px solid var(--line);border-radius:8px;font:inherit;width:100%">${opts.map(([k, t]) => `<option value="${k}" ${String(k) === String(v) ? "selected" : ""}>${esc(t)}</option>`).join("")}</select></div>`;
    const ry = m.roller_y === "unknown" ? ["", ""] : (m.roller_y || ["", ""]);
    const mpS = S.material_pricing || {mode: "flat", remnant_charge_percent: 100};
    $("#setbody").innerHTML = `<form id="mpform" novalidate><div class="card" style="max-width:900px"><h2>Material at quote stage</h2>
        <p class="muted" style="font-size:13px;margin-top:0">How a new quote prices its steel. Each quote can change it under Material.</p>
        <label style="display:block;margin:4px 0"><input type="radio" name="mpmode" value="flat" ${mpS.mode !== "nested" ? "checked" : ""}> <b>Flat rate</b> <span class="muted" style="font-size:13px">· each part's own weight at the catalogue rate</span></label>
        <label style="display:block;margin:4px 0"><input type="radio" name="mpmode" value="nested" ${mpS.mode === "nested" ? "checked" : ""}> <b>Nested</b> <span class="muted" style="font-size:13px">· the bars the quote's nest buys, on the settings below</span></label>
        <div class="grid2" style="margin-top:8px"><div><label for="mp-pct">Charge remnant off-cuts at (% of their value)</label><input type="number" id="mp-pct" min="0" max="100" step="1" value="${esc(mpS.remnant_charge_percent)}"></div></div>
        <p class="muted" style="font-size:13px">100%: the customer pays for whole bars and the remnants are yours to keep. 0%: remnants go back into stock at no charge to the customer.</p>
        <div class="err" id="mperr" role="alert"></div>
        <div class="row"><button class="btn primary" type="submit">Save</button><span class="why" id="mpok" role="status"></span></div></div></form>
      <form id="nsform" novalidate>
      <div class="card" style="max-width:900px"><h2>Nesting · machine</h2>
        <p class="muted" style="font-size:13px;margin-top:0">The bevel nest engine's saw and clamp geometry. Every machine is different: a preset is only a starting point.</p>
        <div class="row" style="gap:8px;flex-wrap:wrap"><label for="ns-pre" class="sr">Machine preset</label><select id="ns-pre" style="padding:8px;border:1px solid var(--line);border-radius:8px;font:inherit"><option value="">Machine preset…</option>${Object.keys(PRESETS).map(k => `<option>${esc(k)}</option>`).join("")}</select></div>
        <div class="grid2" style="margin-top:8px">
          ${sel("ns-feed", "Feed direction", m.feed, [["L2R", "Left to right"], ["R2L", "Right to left"]])}
          ${sel("ns-meas", "Measuring system", m.measuring, [["gripper_truck", "Gripper truck"], ["measuring_wheels", "Measuring wheels"]])}
          ${L("ns-kerf", "Saw cut width / kerf", m.cut_width)}${L("ns-clear", "Clean / clear cut", m.clear_cut)}
          ${L("ns-clamp", "Clamp distance (clamp to blade)", m.clamp_distance)}${L("ns-open", "Max clamp opening", m.max_clamp_open)}
          ${N("ns-cw", "Max saw angle CW °", m.max_cw)}${N("ns-ccw", "Max saw angle CCW °", m.max_ccw)}${N("ns-mina", "Min saw angle °", m.min_angle)}${N("ns-ptol", "Mitres share a cut within °", m.pair_tol ?? 0.25)}
          ${L("ns-roll", "Clamp roller diameter", m.roller_dia)}${L("ns-cwid", "Clamp width", m.clamp_width)}${L("ns-caxis", "Clamp axis position", m.clamp_axis)}
          ${L("ns-ry1", "Roller 1 lowest Y", ry[0], "blank: unknown")}${L("ns-ry2", "Roller 2 lowest Y", ry[1], "blank: unknown")}
          ${L("ns-wheel", "Measuring wheel to blade", m.wheel_to_blade)}
          ${sel("ns-xf", "X-limit formula", m.xlimit_form, [["explicit", "explicit (default)"], ["geometric", "geometric"]])}
          ${L("ns-minp", "Min piece override", m.min_piece_override, "blank: calculated")}
        </div>
        <p class="muted" id="ns-minpiece" style="font-size:13px"></p></div>
      <div class="card" style="max-width:900px"><h2>Supply and remnants</h2>
        <p class="muted" style="font-size:13px;margin-top:0">Stock lengths, the premium on a length, and the price per tonne come from <button class="btn link" type="button" id="ns-cat">the catalogue</button>, for each section and grade.</p>
        ${sel("ns-mode", "Supplied as", sp.mode, [["stock", "Stock lengths from the catalogue"], ["mill", "Mill: ordered to length"]])}
        <div class="grid2" id="ns-mill" ${sp.mode === "mill" ? "" : "hidden"}>${L("ns-mmin", "Mill length from", sp.mill.min)}${L("ns-mmax", "Mill length to", sp.mill.max)}${L("ns-mstep", "In steps of", sp.mill.step)}</div>
        <div class="grid2" style="margin-top:8px">${L("ns-rem", "An offcut is a remnant from", sp.remnant_min)}</div>
        <p class="muted" style="font-size:13px;margin:10px 0 4px">By section type (blank: the figure above):</p>
        <div class="grid2">${Object.entries({I: "I / H sections", U: "Channels", L: "Angles", T: "Tees", M: "Square / rectangular hollow", RO: "Circular hollow", RU: "Round bar", B: "Flats"}).map(([k, t]) => L(`ns-rc-${k}`, t, sp.remnant_by_code[k])).join("")}</div>
        <p class="muted" style="font-size:13px;margin:10px 0 4px">By profile (a pattern with *, one per line, e.g. <code>UB610*: 3000</code>):</p>
        <textarea id="ns-rr" rows="3">${esc((sp.remnant_rules || []).map(r => `${r.profile}: ${r.min}`).join("\n"))}</textarea></div>
      <div class="card" style="max-width:900px"><h2>Nest rules</h2>
        ${C("ns-comb", "Combine grades", c.combine_grades, "different grades share bars; the bar is bought in the highest grade")}
        ${C("ns-flip", "Turn parts end-for-end", c.flip_parts, "so bevels line up better")}
        ${C("ns-pair", "Pair mitres on the same cut line", c.pair_mitres, "angled ends within the tolerance above share one cut")}
        ${C("ns-sq", "Treat unsawable angles as square", c.force_square, "nested square, finished elsewhere")}
        ${C("ns-planes", "Nest web-plane and flange-plane cuts together", c.mix_planes, "never on the same bar")}
        ${C("ns-block", "Block basis", c.block_mode, "nest on longest-point lengths, ignoring bevels (off when pairing mitres or mixing planes)")}
        ${C("ns-sqf", "Square cut at the front of each bar", c.square_front)}
        ${C("ns-tack", "Tack small pieces into runs", c.tack_small, "shorter pieces are stitch-cut to a neighbour")}
        ${C("ns-grp", "Keep small pieces together", c.group_small, "with tacking on")}
        ${C("ns-nodr", "No hollow sections with bottom-face holes", c.no_drill_m)}
        ${C("ns-split", "2:1 haunch and split-tee nesting", c.split_halves, "halves of one section nest as one piece")}
        <div class="grid2" style="margin-top:8px">
          ${sel("ns-phase", "Orders on a bar", c.phase_mode, [["off", "Mix freely (best yield)"], ["prefer", "Keep apart, merge emptiest bars only"], ["strict", "Keep apart (never mix)"]])}
          ${sel("ns-long", "Longest part on each bar", c.long_pos, [["off", "Anywhere"], ["front", "At the front"], ["back", "At the back"], ["either", "At either end"]])}
          ${L("ns-run", "Small piece / run length", c.run_min)}
          ${sel("ns-eff", "Optimiser effort", c.effort, [[0, "0 · quick"], [1, "1 · normal"], [2, "2 · harder"], [3, "3 · hardest"]])}
          ${N("ns-seed", "Seed", c.seed, 1)}${L("ns-sltol", "Split halves: lengths agree within", c.split_len_tol)}${N("ns-satol", "Split halves: skews agree within °", c.split_ang_tol)}
        </div>
        <div class="err" id="nserr" role="alert"></div>
        <div class="row" style="margin-top:12px"><button class="btn primary" type="submit">Save nesting settings</button><button class="btn link" type="button" id="ns-reset">Back to the engine's defaults</button><span class="why" id="nsok" role="status"></span></div></div></form>`;
    const mp = () => { const t = $("#ns-minp").value.trim(), meas = $("#ns-meas").value;
      const v = t ? parseLen(t) : meas === "measuring_wheels" ? parseLen($("#ns-wheel").value) : parseLen($("#ns-clamp").value) + parseLen($("#ns-kerf").value);
      $("#ns-minpiece").textContent = isNaN(v) ? "" : `Shortest piece the saw can cut: ${len(v)}. Shorter parts are listed as exceptions.`; };
    ["ns-minp", "ns-meas", "ns-wheel", "ns-clamp", "ns-kerf"].forEach(id => $("#" + id).addEventListener("input", mp)); mp();
    $("#ns-pre").addEventListener("change", () => { const p = PRESETS[$("#ns-pre").value]; if (!p) return;
      const map = {feed: "ns-feed", measuring: "ns-meas", max_cw: "ns-cw", max_ccw: "ns-ccw", max_clamp_open: "ns-open", clamp_distance: "ns-clamp", clear_cut: "ns-clear", wheel_to_blade: "ns-wheel"};
      for (const [k, v] of Object.entries(p)) { const el = $("#" + map[k]); if (el) el.value = typeof v === "number" && el.type === "text" ? lenInput(v) : v; } mp(); });
    $("#ns-mode").addEventListener("change", () => { $("#ns-mill").hidden = $("#ns-mode").value !== "mill"; });
    $("#ns-cat").addEventListener("click", () => settings("catalogue"));
    $("#mpform").addEventListener("submit", async e => { e.preventDefault(); $("#mperr").textContent = ""; $("#mpok").textContent = "";
      try { await saveSetting("material_pricing", {mode: document.querySelector("[name=mpmode]:checked").value, remnant_charge_percent: $("#mp-pct").value});
        $("#mpok").textContent = "Saved. Reprice a quote, or change its Material, to use it."; } catch (err) { $("#mperr").textContent = err.message; } });
    $("#ns-reset").addEventListener("click", async () => { if (!confirm("Put every nesting setting back to the engine's defaults?")) return; await saveSetting("nest_engine", {}); settings("nesting"); });
    $("#nsform").addEventListener("submit", async e => {
      e.preventDefault(); $("#nserr").textContent = ""; $("#nsok").textContent = "";
      const bad = [];
      const len_ = (id, opt = false) => { const t = $("#" + id).value.trim(); if (!t && opt) return null; const v = parseLen(t); if (isNaN(v) || v < 0) bad.push($(`label[for=${id}]`).textContent); return v; };
      const num = id => { const v = Number($("#" + id).value); if ($("#" + id).value === "" || isNaN(v)) bad.push($(`label[for=${id}]`).textContent); return v; };
      const chk = id => $("#" + id).checked;
      const r1 = len_("ns-ry1", true), r2 = len_("ns-ry2", true);
      const rules = [];
      for (const ln of $("#ns-rr").value.split("\n")) { if (!ln.trim()) continue; const i = ln.lastIndexOf(":"); const v = i > 0 ? parseLen(ln.slice(i + 1)) : NaN;
        if (isNaN(v)) bad.push(`profile remnant "${ln.trim()}"`); else rules.push({profile: ln.slice(0, i).trim(), min: v}); }
      const byCode = {}; for (const k of ["I", "U", "L", "T", "M", "RO", "RU", "B"]) { const v = len_(`ns-rc-${k}`, true); if (v != null) byCode[k] = v; }
      const v = {
        machine: {feed: $("#ns-feed").value, measuring: $("#ns-meas").value, cut_width: len_("ns-kerf"), clear_cut: len_("ns-clear"), clamp_distance: len_("ns-clamp"),
          max_clamp_open: len_("ns-open"), max_cw: num("ns-cw"), max_ccw: num("ns-ccw"), min_angle: num("ns-mina"), pair_tol: num("ns-ptol"),
          roller_dia: len_("ns-roll"), clamp_width: len_("ns-cwid"), clamp_axis: len_("ns-caxis"), roller_y: r1 == null || r2 == null ? "unknown" : [r1, r2],
          wheel_to_blade: len_("ns-wheel"), xlimit_form: $("#ns-xf").value, min_piece_override: len_("ns-minp", true)},
        supply: {mode: $("#ns-mode").value, mill: {min: len_("ns-mmin"), max: len_("ns-mmax"), step: len_("ns-mstep")}, remnant_min: len_("ns-rem"), remnant_by_code: byCode, remnant_rules: rules},
        combine_grades: chk("ns-comb"), flip_parts: chk("ns-flip"), pair_mitres: chk("ns-pair"), force_square: chk("ns-sq"), mix_planes: chk("ns-planes"),
        block_mode: chk("ns-block"), square_front: chk("ns-sqf"), tack_small: chk("ns-tack"), group_small: chk("ns-grp"), no_drill_m: chk("ns-nodr"), split_halves: chk("ns-split"),
        phase_mode: $("#ns-phase").value, long_pos: $("#ns-long").value, run_min: len_("ns-run"), effort: Number($("#ns-eff").value), seed: num("ns-seed"),
        split_len_tol: len_("ns-sltol"), split_ang_tol: num("ns-satol")};
      if (bad.length) { $("#nserr").textContent = `Check: ${bad.join(", ")}.`; return; }
      if (v.supply.mill.min > v.supply.mill.max) { $("#nserr").textContent = "The mill length range runs from the shorter to the longer."; return; }
      try { await saveSetting("nest_engine", v); $("#nsok").textContent = "Saved. The next nest uses these."; }
      catch (err) { $("#nserr").textContent = err.message; }
    });
  }

  /* units */
  function unitsTab() {
    const u = S.units;
    $("#setbody").innerHTML = `<div class="card" style="max-width:620px"><h2>Units</h2>
      <form id="uform"><fieldset style="border:0;padding:0"><legend class="sr">Unit system</legend>
        <label style="display:block;margin:6px 0"><input type="radio" name="us" value="ISO" ${u.system === "ISO" ? "checked" : ""}> <b>ISO</b> · millimetres and kilograms</label>
        <label style="display:block;margin:6px 0"><input type="radio" name="us" value="imperial" ${u.system === "imperial" ? "checked" : ""}> <b>Imperial</b> · feet and inches, pounds</label></fieldset>
        <div id="uden" ${u.system === "imperial" ? "" : "hidden"}><label for="u-d">Round inches to</label>
          <select id="u-d" style="padding:8px;border:1px solid var(--line);border-radius:8px;font:inherit">${[2, 4, 8, 16, 32, 64].map(d => `<option value="${d}" ${d === Number(u.denominator) ? "selected" : ""}>1/${d}"</option>`).join("")}</select></div>
        <p class="muted" id="uprev" style="font-size:13px"></p>
        <p class="muted" style="font-size:13px">Drawings are read and kept in millimetres; this is how lengths and weights are shown and typed. Imperial lengths can be typed <code>12'-6 3/8"</code>, <code>150 1/4</code> (inches) or with <code>mm</code>.</p>
        <div class="row"><button class="btn primary" type="submit">Save</button><span class="why" id="uok" role="status"></span></div></form></div>`;
    const prev = () => { const keep = S.units; S.units = {system: document.querySelector("[name=us]:checked").value, denominator: Number($("#u-d").value)};
      $("#uden").hidden = S.units.system !== "imperial";
      $("#uprev").textContent = `Example: 7560 mm shows as ${len(7560)}, 305.39 kg as ${kg(305.39)}.`; S.units = keep; };
    document.querySelectorAll("[name=us]").forEach(r => r.addEventListener("change", prev)); $("#u-d").addEventListener("change", prev); prev();
    $("#uform").addEventListener("submit", async e => { e.preventDefault();
      await saveSetting("units", {system: document.querySelector("[name=us]:checked").value, denominator: Number($("#u-d").value)}); $("#uok").textContent = "Saved."; });
  }

  /* -- help ----------------------------------------------------------------------------- */
  const HELP_ALL = [
    ["Quotes", `<p>Make a quote with <b>+ New quote</b>, load the drawings (PDF, a combined PDF of many sheets, DXF, DWG, NC1, IFC or a zip of them) and choose <b>Price quote</b>. Each file and sheet is read on its own; <b>Details &amp; BOM</b> shows what was read from it, its parts and every hole, cut and weld.</p>
      <p>Check the price, adjust the bill of materials, markup or discount, add notes, then <b>Approve</b> and <b>Send</b>. Once approved, the price is fixed.</p>`],
    ["Sales status and orders", `<p>Every quote has a sales status: Open, Awaiting approval, Won or Closed, plus any you add under Settings, Statuses. Setting <b>Won</b> raises a sales order (SO00001 …) carrying the quote's bill.</p>
      <p><b>Sales orders</b> lists them; filter by customer, month, SO number or status. Tick live orders to make a production batch or to nest them.</p>`],
    ["Nesting", `<p>Only live jobs are nested: orders whose status is ticked as live under Settings, Statuses. Choose orders or a batch and <b>Nest</b>. Nesting runs on the bevel nest engine: parts are grouped by section and grade, bevelled ends are allowed for with the saw and clamp geometry, and the optimiser picks the cheapest mix of the catalogue's stock lengths. Lengths with a premium are tried too and offered where they save money. Plate parts are not nested in lengths; parts the saw cannot take are listed as exceptions with the reason.</p>
      <p>Settings, Nesting holds every setting of the engine: the machine (kerf, clear cut, clamp, saw angles and clamp rollers, with presets), mill supply, remnant lengths, and the rules (combine grades, turn parts, pair mitres, web and flange planes, orders kept apart, small-part runs, square front cut, effort). Stock lengths, premiums and prices come from the catalogue.</p>`],
    ["Rates", `<p>Settings, Rates holds what each activity costs. A <b>machine</b> activity is priced at a flat rate per unit, a rate per unit plus labour, or the machine's own hourly cost (its yearly overhead and direct cost over its productive hours) plus the operator, with an optional rate per unit for consumables. A <b>manual</b> activity is a flat rate per unit, or a rate per unit plus a share of the shop's overhead and direct cost. Time is minutes per unit: a number, a formula, or a table looked up on the part (set in rates.yaml; the SteelYield time export writes one). Priced lines carry their minutes and the summary its hours. Rates are cost; quotes add the markup. Price a quote again to use changed rates.</p>`],
    ["Stock and reserving material", `<p>The <b>Stock</b> screen holds every bar booked in from a delivery and every remnant kept from a cut batch, one row a piece, by catalogue section and grade. A piece is free, reserved to a sales order, used, or scrapped. <b>Sales order:</b> when a quote is marked Won, its order reserves material straight away unless you untick <i>Reserve material from stock when the order is raised</i>; any live order can reserve, reserve again or release under Sales orders, Material. The order is nested on free remnants first, then bars held, then the catalogue's stock lengths; the pieces used are reserved to it and the rest go on the <b>To buy</b> list. Earlier orders keep what they reserved. Bars marked Received go into stock reserved to their order. Closing an order releases what it holds. <b>Production:</b> nesting a batch nests its orders together on the pieces reserved to them and on free stock. <b>Mark batch cut</b> uses the stock pieces on its bars, puts the orders' other reserved pieces back as free, and books each remnant left into stock with where it came from.</p>`],
    ["Material: flat rate or nested", `<p>Each quote prices its steel one of two ways, under <b>Material</b> on the quote. <b>Flat rate</b>: each part's own weight at the catalogue rate for the shortest stock length it fits. <b>Nested</b>: the quote's parts are nested on the catalogue's stock lengths with your nesting settings, and the quote pays for the bars bought. The parts carry the bars' cost with their cut loss and scrap; the off-cuts long enough to keep are a <i>Remnant off-cuts</i> line of their own, charged at the share of their value set under Settings, Nesting (100%: the customer pays for whole bars). The nest shows each bar, the pieces on it with their end cuts and features, and the remnant it leaves. Plates, and sections the catalogue cannot supply, stay at the flat rate. If the bill changes, the quote is nested again when you next open it. New quotes start on the method chosen under Settings, Nesting.</p>`],
    ["Master catalogue and region", `<p>The catalogue follows the master catalogue. Under Settings, Catalogue, load the master catalogue workbook (.xlsx, sheets Definitions and Aliases) and the global grade catalogue (.csv), and choose <b>your region</b>. Sections and grades are then shown by your region's names: an Australian sees EA100*100*8 where the UK sees RSA100*100*8, both the same master section. A drawing that uses another region's name, or writes the size with X instead of *, still finds its catalogue line. Each line's mass per metre comes from the master section's sizes unless you enter your own. Lines whose section the master does not hold are marked <i>not in master</i> and still work by their own name.</p>`],
    ["Catalogue and prices", `<p>Settings, Catalogue holds what each section costs by grade: per tonne by default or per metre, with the stock lengths you hold and a premium on any length. <b>Add sections used in quotes</b> fills it from your bills, with no prices (nothing is priced from a guess). Select lines to change many at once: set or change prices by a percentage, switch basis, add or remove a length, or mark a length unavailable. Export and import CSV to edit in a spreadsheet.</p>
      <p>A quote prices each part's steel from the catalogue where it holds the section and grade; anything else falls back to the rates file. The quote shows how much of its cost is material and how much processing.</p>`],
    ["Customers", `<p>Settings, Customers keeps each customer's contact, address and delivery locations, and whether they are Open or Closed. A customer is added when you first quote them; a closed customer cannot be quoted until reopened.</p>`],
    ["Units", `<p>Settings, Units switches between ISO (mm, kg) and imperial (feet-inches rounded to the fraction you choose, pounds). Drawings are read in millimetres either way.</p>`],
  ];
  // What differs when this runs inside Steel Yield, topic for topic.
  const HELP_JOINED = {
    "Nesting": `<p>Sales orders and production batches are nested on Steel Yield's Nesting page. Under Sales orders, tick live orders and choose <b>Nest selected</b>, or choose <b>Nest batch</b>. They then wait on the Nesting page under <b>Sales orders from Quoting</b>. Sending an order again replaces what was waiting. The settings under Settings, Nesting are for pricing a quote and reserving its material.</p>`,
    "Stock and reserving material": `<p>Stock is the main <b>Inventory</b>. When a quote is marked Won, its order reserves bars there unless you untick <i>Reserve material from stock when the order is raised</i>; any live order can reserve, reserve again or release under Sales orders, Material. Offcuts are used first, then full bars. What Inventory cannot supply goes on the <b>To buy</b> list; bars marked Received are booked into Inventory, reserved to their order, with their heat number. Closing an order releases what it holds.</p>
      <p>On the Nesting page, <b>Mark cut</b> takes the bars out of Inventory and books the offcuts in with their heat numbers. When all of an order is cut, anything else reserved to it is released.</p>`};
  function help(topic) {
    const HELP = HELP_ALL.map(([t, b]) => [t, (S.joined && HELP_JOINED[t]) || b]);
    nav("help"); stopPoll(); current = null; renderList();
    $("#main").innerHTML = `<div class="card help" style="max-width:820px"><h1>Help</h1>
      <nav aria-label="Help topics" class="row" style="flex-wrap:wrap">${HELP.map(([t], i) => `<a class="btn link" href="#h${i}">${esc(t)}</a>`).join("")}</nav>
      ${HELP.map(([t, b], i) => `<section id="h${i}"><h3>${esc(t)}</h3>${b}</section>`).join("")}</div>`;
    if (topic) { const i = HELP.findIndex(([t]) => t === topic); if (i >= 0) document.getElementById("h" + i).scrollIntoView(); }
  }

  return {header, load, tabbar, len, kg, parseLen, lenUnit, salesCard, wireSales, materialCard, wireMaterial, stockPage, orders, nesting, settings, help, nav, quotesPage, backToQuotes,
          get S() { return S; }};
})();
