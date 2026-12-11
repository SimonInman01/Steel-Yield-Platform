"""Material at quote stage: a flat rate, or the quote's own nest.

Flat rate prices each part's net weight at the catalogue rate for the
shortest stock length it fits. Nested prices the bars the nest buys: each
section and grade is nested on the bevel nest engine in the page, on the
catalogue's lengths, and the page sends back which pieces went on which bar
and the off-cut each bar leaves. The server prices those bars itself from
the catalogue; nothing priced is taken from the page.

What a nest buys splits three ways: the parts (with the cut loss and scrap
it takes to make them), and the remnant off-cuts long enough to keep. The
parts carry the bars' cost less the remnants; the remnants are a line of
their own on the quote, charged at the share of their value set under
Settings (100% by default: the customer pays for whole bars).

A nest is for one bill: it holds a fingerprint of the parts it was made
from, and once the bill changes it is out of date and steel goes back to the
flat rate until the quote is nested again.
"""

from __future__ import annotations

import hashlib
import json

from .nesting import nc_parts

MODES = ("flat", "nested")


def _f(v):
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def part_key(r: dict) -> str:
    return f"{r.get('drawing') or ''}|{r.get('assembly') or ''}|{r.get('mark') or ''}"


def fingerprint(rows: list[dict]) -> str:
    """What a nest depends on: each part line's section, grade, length and quantity."""
    sig = sorted((part_key(r), str(r.get("profile") or "").upper(), str(r.get("grade") or "").upper(),
                  round(_f(r.get("length_mm")) or 0, 1), round(_f(r.get("qty_total")) or 0, 3))
                 for r in rows if r.get("line") == "PART")
    return hashlib.sha1(json.dumps(sig).encode()).hexdigest()[:16]


def brief(pf: dict) -> list[str]:
    """A part's features, as a nest line lists them."""
    out = []
    if pf.get("ends"):
        e = pf["ends"]
        out.append(f"{e.get('text')}" + (" (both ends)" if e.get("both") else ""))
    n = sum(g.get("count", 0) for g in pf.get("hole_groups") or [] if g.get("kind") != "SLOT")
    s = sum(g.get("count", 0) for g in pf.get("hole_groups") or [] if g.get("kind") == "SLOT")
    if n:
        dias = sorted({g.get("dia") for g in pf["hole_groups"] if g.get("kind") != "SLOT" and g.get("dia")})
        out.append(f"{n} hole{'s' if n > 1 else ''}" + (" Ø" + "/".join(f"{d:g}" for d in dias) if dias else ""))
    if s:
        out.append(f"{s} slot{'s' if s > 1 else ''}")
    for k, one, many in (("copes", "cope", "copes"), ("notches", "notch", "notches"),
                         ("corner_cuts", "corner cut", "corner cuts"), ("bends", "bend", "bends")):
        c = len(pf.get(k) or [])
        if c:
            out.append(f"{c} {one if c == 1 else many}")
    inner = [c for c in pf.get("contours") or [] if not c.get("outer")]
    if inner:
        out.append(f"{len(inner)} cut-out{'s' if len(inner) > 1 else ''}")
    return out


def parts_for(rows: list[dict], ends: dict, number: str, features: dict) -> tuple[list, list]:
    """The quote's PART lines in the engine's part form, each with its key and features."""
    lines = []
    for r in rows:
        if r.get("line") != "PART":
            continue
        e = ends.get((r.get("mark"), r.get("profile"))) or {}
        lines.append({"line": "PART", "mark": r.get("mark"), "profile": r.get("profile"),
                      "family": r.get("family"), "grade": r.get("grade"), "qty": r.get("qty_total"),
                      "length_mm": r.get("length_mm"), "width_mm": r.get("width_mm"),
                      "kg_per_m": r.get("kg_per_m"), "depth_mm": e.get("depth"),
                      "data": json.dumps(r), "nest": e.get("nest") or {}, "order": number,
                      "quote": number, "drawing": r.get("drawing"), "key": part_key(r)})
    parts, skipped = nc_parts(lines)
    by_key = {ln["key"]: ln for ln in lines}
    for p in parts:
        src = by_key.get(p["key"]) or {}
        data = json.loads(src.get("data") or "{}")
        pf = features.get((data.get("assembly"), p["mark"])) or features.get((None, p["mark"]))
        p["features"] = brief(pf) if pf else []
    return parts, skipped


# -- checking what the page sends ------------------------------------------------------------

def check(nest: dict, parts: list[dict], fp: str) -> dict:
    """The page's nest, checked against the quote's parts and cut down to what is priced."""
    if not isinstance(nest, dict) or nest.get("fingerprint") != fp:
        raise ValueError("The bill has changed since this nest was made; nest the quote again.")
    known = {p["key"]: p for p in parts}
    groups = []
    for g in nest.get("groups") or []:
        bars = []
        for b in g.get("bars") or []:
            L = _f(b.get("L"))
            keys = [str(k) for k in b.get("pieces") or []]
            if not L or L <= 0 or any(k not in known for k in keys):
                raise ValueError("The nest does not match the quote's parts; nest the quote again.")
            used = sum(known[k]["length"] for k in keys)
            rem = max(0.0, _f(b.get("remnant_mm")) or 0.0)
            if used > L + 1 or rem > L - used + 1:
                raise ValueError("A bar in the nest is shorter than what is cut from it; nest the quote again.")
            view = []
            for it in (b.get("view") or [])[:2000]:      # the layout, for drawing only
                if not isinstance(it, dict) or it.get("t") not in ("part", "gap", "clear", "final"):
                    continue
                k = it.get("k")
                view.append({"t": it["t"], "s": round(_f(it.get("s")) or 0, 1), "e": round(_f(it.get("e")) or 0, 1),
                             "k": k if k in known else None, "flip": bool(it.get("flip")), "shared": bool(it.get("shared")),
                             "lead": _f(it.get("lead")) or 0, "trail": _f(it.get("trail")) or 0,
                             "why": str(it.get("why") or "")[:80]})
            bars.append({"L": L, "pieces": keys, "remnant_mm": round(rem, 1),
                         "scrap_mm": round(max(0.0, L - used - rem), 1), "view": view})
        if bars:
            groups.append({"profile": str(g.get("profile") or ""), "grade": str(g.get("grade") or ""),
                           "remnant_min": _f(g.get("remnant_min")), "bars": bars})
    return {"fingerprint": fp, "groups": groups, "made_at": nest.get("made_at"),
            "notes": [str(x)[:200] for x in (nest.get("notes") or [])][:50]}


# -- pricing ------------------------------------------------------------------------------------

def _per_t(hit: dict, kgm: float | None, v: float) -> float | None:
    if hit["basis"] == "tonne":
        return v
    return v / kgm * 1000 if kgm else None


def price_nest(priced: list[dict], rows: list[dict], catalogue, nest: dict,
               remnant_percent: float) -> tuple[list[dict], list[str]]:
    """Re-cost the nested parts' steel from the bars bought, and make the
    remnant lines. Returns (remnant priced lines, notes for attention)."""
    parts = {part_key(r): r for r in rows if r.get("line") == "PART"}
    steel_lines: dict[str, list[dict]] = {}
    for p in priced:
        if p.get("item") == "steel" and p.get("line") == "PART":
            steel_lines.setdefault(part_key(p), []).append(p)
    rem_lines, notes = [], []
    for g in nest.get("groups") or []:
        row0 = next((parts[k] for b in g["bars"] for k in b["pieces"] if k in parts), None)
        if row0 is None:
            continue
        hit = catalogue.find(g["profile"] or row0.get("profile"), g["grade"] or row0.get("grade"))
        if not hit or hit["price"] is None:
            notes.append(f"{g['profile']} {g['grade']} is nested but has no catalogue price; priced at the flat rate")
            continue
        kgm = hit.get("kg_per_m") or _f(row0.get("kg_per_m"))
        if not kgm:
            notes.append(f"{g['profile']} has no mass per metre; priced at the flat rate")
            continue
        prem = {round(s["length_mm"]): s["premium"] for s in hit["lengths"]}
        bars_cost = rem_cost = rem_t = bars_t = 0.0
        net_kg: dict[str, float] = {}
        lengths: dict[float, int] = {}
        offcuts = []
        for b in g["bars"]:
            rate = _per_t(hit, kgm, hit["price"] + prem.get(round(b["L"]), 0.0)) or 0.0
            t = b["L"] / 1000 * kgm / 1000
            bars_t += t
            bars_cost += t * rate
            lengths[b["L"]] = lengths.get(b["L"], 0) + 1
            if b["remnant_mm"]:
                rt = b["remnant_mm"] / 1000 * kgm / 1000
                rem_t += rt
                rem_cost += rt * rate
                offcuts.append(b["remnant_mm"])
            for k in b["pieces"]:
                net_kg[k] = net_kg.get(k, 0.0) + (_f(parts[k].get("length_mm")) or 0) / 1000 * kgm
        buy = ", ".join(f"{n} × {L:g}" for L, n in sorted(lengths.items()))
        share = bars_cost - rem_cost
        total_net = sum(net_kg.values()) or 1.0
        for k, kg in net_kg.items():
            for p in steel_lines.get(k, []):
                tonnes = _f(p.get("quantity"))
                cost = share * kg / total_net / max(1, len(steel_lines[k]))
                p["cost"] = round(cost, 2)
                p["rate"] = round(cost / tonnes, 4) if tonnes else ""
                p["status"] = "PRICED" if p.get("status") == "UNPRICED" else p.get("status")
                p["rule"] = (f"nested {hit['designation']} {hit['grade'] or ''}: share of "
                             f"{len(g['bars'])} bar(s) ({buy} mm), with cut loss and scrap").strip()
        if rem_t:
            charged = rem_cost * remnant_percent / 100
            rem_lines.append({
                "drawing": "", "assembly": "", "line": "REMNANT", "mark": "",
                "item": "remnant", "measure": "steel_t", "unit": "t",
                "quantity": round(rem_t, 4), "rate": round(charged / rem_t, 4) if rem_t else "",
                "cost": round(charged, 2), "status": "PRICED",
                "rule": f"remnant off-cuts {hit['designation']} {hit['grade'] or ''}, "
                        f"{remnant_percent:g}% of their value".replace("  ", " "),
                "note": f"{len(offcuts)} off-cut(s): " + ", ".join(f"{o:g}" for o in offcuts) + " mm"})
    return rem_lines, notes


def summary_line(rem_lines: list[dict]) -> dict:
    return {"item": "remnant", "measure": "steel_t", "unit": "t",
            "quantity": round(sum(float(r["quantity"]) for r in rem_lines), 3),
            "cost": round(sum(float(r["cost"]) for r in rem_lines), 2), "unpriced_lines": 0,
            "note": "Remnant off-cuts left by the nest"}
