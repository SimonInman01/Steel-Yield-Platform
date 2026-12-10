"""The quote the customer receives: one printable page, Steel Yield branded.

It carries what was approved and nothing internal: no rate rules, no part
blockers. Items that could not be priced are listed as exclusions, so the
customer sees what the price does not cover. Self-contained HTML - no fonts
or images fetched - so it prints or saves to PDF anywhere.
"""

from __future__ import annotations

from datetime import datetime
from html import escape

LOGO = ('<svg viewBox="0 0 32 32" width="34" height="34" aria-hidden="true">'
        '<rect width="32" height="32" rx="7" fill="#27384a"/>'
        '<path d="M7 23h18M9 17.5h14M11 12h10" stroke="#e8a33d" stroke-width="3" '
        'stroke-linecap="round"/></svg>')

#: How each priced item reads to a customer.
LABELS = {
    "steel": "Steel supply", "plate_cutting": "Plate profiling", "drilling": "Drilling",
    "slots": "Slotted holes", "copes_and_notches": "Copes and notches",
    "skew_and_mitre_cuts": "Skew and mitre cuts", "sawing": "Sawing",
    "painting": "Painting", "welding": "Welding", "full_length_welds": "Full-length welds",
    "bought_in": "Fixings and bought-in items",
}
UNITS = {"t": "t", "kg": "kg", "m": "m", "m2": "m²", "each": "no."}
VALID_DAYS = 30


def _money(v, cur: str) -> str:
    sym = {"GBP": "£", "EUR": "€", "USD": "$"}.get(cur, "")
    return f"{sym}{v:,.2f}" + ("" if sym else f" {cur}")


def _date(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        return datetime.fromisoformat(iso).strftime("%d %B %Y")
    except ValueError:
        return iso[:10]


def _qty(v, unit: str) -> str:
    v = float(v or 0)
    if unit in ("each", "kg"):
        return f"{v:,.0f}"
    return f"{v:,.3f}" if unit == "t" else f"{v:,.1f}"


def render(q: dict) -> str:
    r = q.get("result") or {}
    cur = r.get("currency", "")
    items = [i for i in r.get("items", []) if float(i.get("cost") or 0) > 0]
    rows = "".join(
        f"<tr><td>{escape(LABELS.get(i['item'], i['item'].replace('_', ' ').capitalize()))}</td>"
        f"<td class=n>{_qty(i['quantity'], i['unit'])} {UNITS.get(i['unit'], i['unit'])}</td>"
        f"<td class=n>{_money(float(i['cost']), cur)}</td></tr>" for i in items)
    excl = r.get("exclusions") or []
    excl_html = ""
    if excl:
        lis = "".join(
            f"<li>{escape(LABELS.get(e['item'], e['item']))}: {escape(_plain(e['reason']))}"
            f" ({e['lines']} line{'s' if e['lines'] != 1 else ''})</li>" for e in excl)
        excl_html = (f"<h2>Not included in this price</h2><ul class=excl>{lis}</ul>")
    total = float(r.get("total") or 0)
    quoted = _date(q.get("date_quoted"))
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>{escape(q['number'])} Quote - {escape(q['customer'])}</title>
<style>
:root{{--ink:#17202a;--muted:#5d6b78;--line:#dde3e8;--brand:#1c2733;--accent:#e8a33d}}
*{{box-sizing:border-box}}
body{{font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif;color:var(--ink);margin:0;background:#f3f5f7}}
.page{{max-width:800px;margin:24px auto;background:#fff;padding:40px 48px;border-radius:10px;box-shadow:0 4px 14px rgba(16,24,32,.06)}}
header{{display:flex;justify-content:space-between;align-items:flex-start;border-bottom:3px solid var(--accent);padding-bottom:16px}}
.brand{{display:flex;gap:10px;align-items:center;font-weight:700;font-size:20px;color:var(--brand)}}
h1{{font-size:22px;margin:0;text-align:right}}
.meta{{display:grid;grid-template-columns:repeat(2,1fr);gap:4px 24px;margin:20px 0}}
.meta div span{{color:var(--muted);display:inline-block;min-width:110px}}
h2{{font-size:15px;margin:28px 0 8px}}
table{{width:100%;border-collapse:collapse}}
th,td{{padding:8px 6px;border-bottom:1px solid var(--line);text-align:left}}
th{{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}}
.n{{text-align:right;font-variant-numeric:tabular-nums}}
tfoot td{{font-weight:700;font-size:16px;border-bottom:none;border-top:2px solid var(--ink)}}
.excl li{{margin:2px 0}}
.terms{{color:var(--muted);font-size:12px;margin-top:28px}}
@media print{{body{{background:#fff}}.page{{margin:0;box-shadow:none;border-radius:0;padding:0}}}}
</style></head><body><div class="page">
<header><div class="brand">{LOGO}<span>Steel Yield</span></div>
<div><h1>Quotation {escape(q['number'])}</h1></div></header>
<div class="meta">
<div><span>Customer</span>{escape(q['customer'])}</div>
<div><span>Date quoted</span>{escape(quoted)}</div>
<div><span>Quote number</span>{escape(q['number'])}</div>
<div><span>Prepared by</span>{escape(q.get('approved_by') or q.get('operator') or '')}</div>
<div><span>Steel</span>{r.get('steel_t', 0):,.3f} t, {r.get('pieces', 0):,} pieces</div>
<div><span>Valid for</span>{VALID_DAYS} days</div>
</div>
<h2>Price</h2>
<table><thead><tr><th>Work</th><th class=n>Quantity</th><th class=n>Amount</th></tr></thead>
<tbody>{rows}</tbody>
<tfoot><tr><td>Total (excluding VAT)</td><td></td><td class=n>{_money(total, cur)}</td></tr></tfoot></table>
{excl_html}
<p class="terms">Quantities are taken from the drawings and models supplied and are
subject to approved fabrication drawings. Prices exclude VAT, delivery and erection
unless stated. This quotation is valid for {VALID_DAYS} days from the date quoted.</p>
</div></body></html>"""


def _plain(reason: str) -> str:
    """An internal reason in a customer's words."""
    r = reason or ""
    if r.startswith("holes drawn on assembly"):
        return "holes shown on assembly drawings, to be confirmed from part drawings"
    if r == "no quantity":
        return "quantity not determinable from the information supplied"
    if r.startswith("no rate"):
        return "no rate held for this material or size"
    if r.startswith("formula needs") or r.startswith("band needs"):
        return "size information not given on the drawings"
    return r
