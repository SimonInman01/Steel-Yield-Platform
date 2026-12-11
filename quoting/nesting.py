"""Parts of live jobs, made ready for the bevel nesting engine.

Nesting itself runs in the page, on the Linear Nest engine (``static/
nest_engine.js``, the bevel nest app's own ``nest.js``): saw and clamp
geometry, shared mitre cuts, flipping, phases, small-part runs, remnants and
the optimiser all work as they do there, with every setting of that app.

What Steel Yield adds is where the parts and the stock come from. Parts are
the PART lines of live sales orders only - one order, several, or a
production batch - in the engine's own part form. Stock lengths, the premium
on a length and the price come from the catalogue for each section and grade,
so there are no lengths to type in.
"""

from __future__ import annotations

import json

PLATE_FAMILIES = {"PLT", "PL", "FL_PLATE", "PLATE"}


def _f(v):
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def nc_parts(lines: list[dict]) -> tuple[list[dict], list[dict]]:
    """PART bill lines -> (engine parts, lines left out and why)."""
    parts, skipped = [], []
    for r in lines:
        if r.get("line") != "PART":
            continue
        data = json.loads(r.get("data") or "{}")
        nest = json.loads(r.get("nest") or "{}") if isinstance(r.get("nest"), str) else (r.get("nest") or {})
        prof = (r.get("profile") or "").upper()
        fam = (r.get("family") or data.get("family") or "").upper()
        code = (nest.get("code") or data.get("dstv_code") or "").upper()
        length = _f(r.get("length_mm"))
        qty = int(round(_f(r.get("qty")) or 0))
        who = {"mark": r.get("mark"), "order": r.get("order"), "profile": prof}
        if fam in PLATE_FAMILIES or prof.startswith(("PLT", "PL")) or (code == "B" and not fam.startswith("FL")):
            skipped.append({**who, "why": "plate: nested on the sheet, not in lengths"})
            continue
        if not length or qty < 1:
            skipped.append({**who, "why": "no length or quantity"})
            continue
        if not code:
            code = {"UB": "I", "UC": "I", "IPE": "I", "HEA": "I", "HEB": "I", "HEM": "I", "PFC": "U",
                    "UPN": "U", "UPE": "U", "EA": "L", "UA": "L", "L": "L", "RSA": "L", "SHS": "M",
                    "RHS": "M", "CHS": "RO", "RB": "RU", "FL": "B", "T": "T"}.get(fam, "I")
        parts.append({
            "mark": r.get("mark") or "", "name": prof, "code": code, "flat": code == "B",
            "qty": qty, "length": length, "grade": r.get("grade") or "",
            "h": _f(nest.get("h")) or _f(r.get("depth_mm")) or _f(r.get("width_mm")) or 0,
            "b": _f(nest.get("b")) or 0, "tw": _f(nest.get("tw")) or 0, "tf": _f(nest.get("tf")) or 0,
            "kgm": _f(r.get("kg_per_m")) or 0,
            "tiltS": _f(nest.get("tiltS")) or 0.0, "tiltE": _f(nest.get("tiltE")) or 0.0,
            "flS": _f(nest.get("flS")) or 0.0, "flE": _f(nest.get("flE")) or 0.0,
            "flangeAngle": _f(nest.get("flangeAngle")) or 0.0, "flSrc": "drawing",
            "holesU": 0, "order": r.get("order") or "", "lot": r.get("order") or "",
            "quote": r.get("quote"), "drawing": r.get("drawing"), "key": r.get("key"),
        })
    return parts, skipped


def stock_for(parts: list[dict], catalogue) -> dict:
    """'PROFILE|GRADE' -> the catalogue's base price per tonne, the available
    stock lengths and each length's premium per tonne, for the engine."""
    out = {}
    for p in parts:
        key = f"{p['name']}|{p['grade']}"
        if key in out:
            continue
        hit = catalogue.find(p["name"], p["grade"])
        if not hit:
            out[key] = None
            continue
        kgm = hit.get("kg_per_m") or p["kgm"]
        per_t = (lambda v: None if v is None else (v if hit["basis"] == "tonne"
                 else (v / kgm * 1000 if kgm else None)))
        out[key] = {"designation": hit["designation"], "grade": hit["grade"], "basis": hit["basis"],
                    "price": hit["price"], "base_per_t": per_t(hit["price"]),
                    "lengths": [{"length_mm": L["length_mm"], "premium_per_t": per_t(L["premium"]) or 0}
                                for L in hit["lengths"] if L["available"]]}
    return out
