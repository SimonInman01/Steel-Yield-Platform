"""From cost to price: markup (profit) per item, then a discount on the whole.

The rates table gives cost. Each quote then sets:

    {"markup_percent": 15,                 profit on cost, every item
     "item_markup": {"painting": 25},      per item, overriding it
     "discount": {"type": "percent" | "amount", "value": 5, "reason": "..."}}

sell(item)  = cost(item) x (1 + markup/100)
subtotal    = sum of sell
discount    = subtotal x value/100, or the amount (never more than subtotal)
total       = subtotal - discount        what the customer pays, ex VAT
profit      = total - cost               margin = profit / total

The default markup comes from ``markup_percent`` in the rates file (and an
item's own ``markup_percent`` there), so a quote starts from house policy and
the operator changes it per quote.
"""

from __future__ import annotations

MAX_MARKUP = 1000.0


class TermsError(ValueError):
    pass


def defaults(rates: dict) -> dict:
    return {"markup_percent": float(rates.get("markup_percent") or 0),
            "item_markup": {k: float(v["markup_percent"]) for k, v in rates["items"].items()
                            if v.get("markup_percent") is not None},
            "discount": None}


def check(terms: dict, items: list[str]) -> dict:
    """Validate terms from the operator; returns them cleaned."""
    def pct(v, what):
        try:
            n = float(v)
        except (TypeError, ValueError):
            raise TermsError(f"{what} must be a number.") from None
        if not -100 < n <= MAX_MARKUP:
            raise TermsError(f"{what} must be between -100 and {MAX_MARKUP:g}%.")
        return round(n, 3)

    out = {"markup_percent": pct(terms.get("markup_percent", 0), "Markup"), "item_markup": {},
           "discount": None, "currency": str(terms.get("currency") or "").strip().upper() or None}
    for k, v in (terms.get("item_markup") or {}).items():
        if k not in items:
            raise TermsError(f"No priced item called {k}.")
        if v not in (None, ""):
            out["item_markup"][k] = pct(v, f"Markup on {k.replace('_', ' ')}")
    d = terms.get("discount")
    if d and str(d.get("value") or "").strip() not in ("", "0"):
        kind = d.get("type")
        if kind not in ("percent", "amount"):
            raise TermsError("A discount is a percent or an amount.")
        try:
            val = float(d["value"])
        except (TypeError, ValueError):
            raise TermsError("The discount must be a number.") from None
        if val < 0 or (kind == "percent" and val > 100):
            raise TermsError("A percent discount is between 0 and 100.")
        out["discount"] = {"type": kind, "value": round(val, 2),
                           "reason": str(d.get("reason") or "").strip()[:200]}
    return out


def apply(items: list[dict], terms: dict) -> dict:
    """items: pricing summary rows (item, cost, ...), costs already in the
    quote's currency. Returns the price build."""
    lines, cost, sub = [], 0.0, 0.0
    for i in items:
        c = float(i.get("cost") or 0)
        m = terms["item_markup"].get(i["item"], terms["markup_percent"])
        sell = round(c * (1 + m / 100), 2)
        lines.append({**i, "cost": round(c, 2), "markup_percent": m, "sell": sell})
        cost += c
        sub += sell
    sub, cost = round(sub, 2), round(cost, 2)
    d = terms.get("discount")
    disc = 0.0
    if d:
        disc = sub * d["value"] / 100 if d["type"] == "percent" else d["value"]
        disc = round(min(disc, sub), 2)
    total = round(sub - disc, 2)
    profit = round(total - cost, 2)
    return {"lines": lines, "cost": cost, "markup": round(sub - cost, 2), "subtotal": sub,
            "discount": disc, "discount_terms": d, "total": total, "profit": profit,
            "margin_percent": round(profit / total * 100, 1) if total else 0.0}
