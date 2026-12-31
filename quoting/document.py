"""The quote the customer receives: one printable page in the fabricator's brand.

The fabricator's logo, name, address and colour head it; Steel Yield shows
only as a small "Prepared with Steel Yield" mark in the footer.

It carries what was approved and nothing internal: no rate rules, no part
blockers. Items that could not be priced are listed as exclusions, so the
customer sees what the price does not cover. Self-contained HTML - no fonts
or images fetched - so it prints or saves to PDF anywhere.
"""

from __future__ import annotations

import base64
import re
from datetime import datetime
from html import escape
from pathlib import Path

#: Steel Yield's own mark: small, in the footer only. The quote is the fabricator's.
SY_MARK = ('<svg viewBox="0 0 32 32" aria-hidden="true">'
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
    "remnant": "Remnant off-cuts",
}
UNITS = {"t": "t", "kg": "kg", "m": "m", "m2": "m²", "each": "no."}
VALID_DAYS = 30


SYMBOLS = {"GBP": "£", "EUR": "€", "USD": "$", "AUD": "A$", "CAD": "C$", "NZD": "NZ$",
           "JPY": "¥", "INR": "₹"}


def _money(v, cur: str) -> str:
    sym = SYMBOLS.get(cur, "")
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


def _logo_img(brand: dict) -> str:
    """The fabricator's logo, embedded so the document stands alone.

    An <img> never runs script, so an SVG logo is safe here."""
    path = brand.get("logo_path")
    if not path or not Path(path).is_file():
        return ""
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".svg": "image/svg+xml"}.get(
        Path(path).suffix.lower(), "application/octet-stream")
    data = base64.b64encode(Path(path).read_bytes()).decode()
    alt = escape(brand.get("company") or "Company logo")
    return f'<img class="logo" src="data:{mime};base64,{data}" alt="{alt}">'


def render(q: dict, brand: dict | None = None) -> str:
    brand = brand or {}
    r = q.get("result") or {}
    cur = r.get("currency", "")
    accent = brand.get("colour") or "#1c2733"
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", accent):
        accent = "#1c2733"
    sell = lambda i: float(i.get("sell", i.get("cost")) or 0)  # noqa: E731
    items = [i for i in r.get("items", []) if sell(i) > 0]
    notes = q.get("notes") or {}
    item_notes = notes.get("items") or {}
    rows = "".join(
        f"<tr><td>{escape(LABELS.get(i['item'], i['item'].replace('_', ' ').capitalize()))}"
        + (f'<div class="inote">{escape(item_notes[i["item"]])}</div>' if item_notes.get(i["item"]) else "")
        + "</td>"
        f"<td class=n>{_qty(i['quantity'], i['unit'])} {UNITS.get(i['unit'], i['unit'])}</td>"
        f"<td class=n>{_money(sell(i), cur)}</td></tr>" for i in items)
    com = r.get("commercial") or {}
    disc_rows = ""
    if com.get("discount"):
        d = com.get("discount_terms") or {}
        what = f"Discount {d.get('value', 0):g}%" if d.get("type") == "percent" else "Discount"
        if d.get("reason"):
            what += f" - {escape(d['reason'])}"
        disc_rows = (f"<tr class=sub><td>Subtotal</td><td></td><td class=n>{_money(com['subtotal'], cur)}</td></tr>"
                     f"<tr class=sub><td>{what}</td><td></td><td class=n>-{_money(com['discount'], cur)}</td></tr>")
    excl = r.get("exclusions") or []
    excl_html = ""
    if excl:
        lis = "".join(
            f"<li>{escape(LABELS.get(e['item'], e['item']))}: {escape(_plain(e['reason']))}"
            f" ({e['lines']} line{'s' if e['lines'] != 1 else ''})</li>" for e in excl)
        excl_html = f"<h2>Not included in this price</h2><ul class=excl>{lis}</ul>"
    total = float(r.get("total") or 0)
    approved = q.get("status") in ("APPROVED", "SENT")
    quoted = _date(q.get("date_quoted")) if approved else "Not yet approved"
    company = escape(brand.get("company") or "")
    contact = [escape(x) for x in (brand.get("phone"), brand.get("email"), brand.get("website")) if x]
    address = "<br>".join(escape(x.strip()) for x in (brand.get("address") or "").splitlines() if x.strip())
    legal = " · ".join(escape(x) for x in (
        f"Registered no. {brand['registration']}" if brand.get("registration") else "",
        f"VAT no. {brand['vat_number']}" if brand.get("vat_number") else "") if x)
    terms = escape(brand.get("terms") or "").replace("\n", "<br>") or (
        "Quantities are taken from the drawings and models supplied and are subject to "
        "approved fabrication drawings. Prices exclude VAT, delivery and erection unless "
        f"stated. This quotation is valid for {VALID_DAYS} days from the date quoted.")
    draft = "" if approved else '<div class="draft">Draft - not yet approved</div>'
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>{escape(q['number'])} Quote - {escape(q['customer'])}</title>
<style>
:root{{--ink:#17202a;--muted:#5d6b78;--line:#dde3e8;--accent:{accent}}}
*{{box-sizing:border-box}}
body{{font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif;color:var(--ink);margin:0;background:#f3f5f7}}
.page{{max-width:800px;margin:24px auto;background:#fff;padding:40px 48px;border-radius:10px;box-shadow:0 4px 14px rgba(16,24,32,.06)}}
header{{display:flex;justify-content:space-between;align-items:flex-start;gap:24px;border-bottom:3px solid var(--accent);padding-bottom:16px}}
.from{{display:flex;flex-direction:column;gap:6px}}
.logo{{max-height:64px;max-width:240px;object-fit:contain;align-self:flex-start}}
.company{{font-weight:700;font-size:18px;color:var(--accent)}}
.addr{{color:var(--muted);font-size:12px}}
h1{{font-size:22px;margin:0;text-align:right;color:var(--accent)}}
.draft{{text-align:right;color:#b7791f;font-weight:700;font-size:12px;text-transform:uppercase;letter-spacing:.05em}}
.meta{{display:grid;grid-template-columns:repeat(2,1fr);gap:4px 24px;margin:20px 0}}
.meta div span{{color:var(--muted);display:inline-block;min-width:110px}}
h2{{font-size:15px;margin:28px 0 8px}}
table{{width:100%;border-collapse:collapse}}
th,td{{padding:8px 6px;border-bottom:1px solid var(--line);text-align:left}}
th{{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}}
.n{{text-align:right;font-variant-numeric:tabular-nums}}
tfoot tr.tot td{{font-weight:700;font-size:16px;border-bottom:none;border-top:2px solid var(--accent)}}
tfoot tr.sub td{{border-bottom:none;padding:4px 6px}}
tfoot tr.sub:first-child td{{border-top:2px solid var(--accent)}}
.excl li{{margin:2px 0}}
.inote{{color:var(--muted);font-size:12px;margin-top:2px;white-space:pre-line}}
p.note{{white-space:normal}}
.terms{{color:var(--muted);font-size:12px;margin-top:28px}}
footer{{margin-top:28px;padding-top:10px;border-top:1px solid var(--line);display:flex;justify-content:space-between;align-items:center;gap:16px;font-size:11px;color:var(--muted)}}
.sy{{display:flex;align-items:center;gap:5px;white-space:nowrap;opacity:.8}}
.sy svg{{width:14px;height:14px}}
@media print{{body{{background:#fff}}.page{{margin:0;box-shadow:none;border-radius:0;padding:0}}}}
</style></head><body><div class="page">
<header><div class="from">{_logo_img(brand)}{f'<div class="company">{company}</div>' if company else ''}
{f'<div class="addr">{address}</div>' if address else ''}
{f'<div class="addr">{" · ".join(contact)}</div>' if contact else ''}</div>
<div><h1>Quotation {escape(q['number'])}</h1>{draft}</div></header>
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
<tfoot>{disc_rows}<tr class=tot><td>Total (excluding VAT)</td><td></td><td class=n>{_money(total, cur)}</td></tr></tfoot></table>
{excl_html}
{f'<h2>Notes</h2><p class="note">{_lines(notes["customer"])}</p>' if notes.get("customer") else ""}
<p class="terms">{"All prices in " + escape(cur) + ". " if cur else ""}{terms}</p>
<footer><span>{legal}</span><span class="sy">{SY_MARK}Prepared with Steel Yield</span></footer>
</div></body></html>"""


def _lines(text: str) -> str:
    return "<br>".join(escape(x) for x in str(text).splitlines())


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
