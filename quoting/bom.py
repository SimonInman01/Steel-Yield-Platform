"""Operator adjustments to the bill of materials.

The bill as read from the files is never changed: it is kept as
``out/bill_as_read.csv``. What the operator changes is kept beside it in
``adjustments.json`` and laid over it each time the quote is priced, so
reading the files again keeps the changes, and every change can be seen
and undone.

    {"edits":   {row_id: {field: value, ...}},
     "removed": [row_id, ...],
     "added":   [{"id": "ADD-1", ...bill-of-work row...}],
     "next_add": 2}

A row's id is drawing|assembly|line|mark|weld_size, with #2, #3... for
repeats, so it survives a re-read of the same files.
"""

from __future__ import annotations

from collections import Counter

#: Fields an operator may change, and whether they are numbers.
EDITABLE = {
    "description": False, "profile": False, "grade": False,
    "qty_total": True, "length_mm": True, "width_mm": True, "thickness_mm": True,
    "kg_per_m": True, "kg_each": True, "paint_m2_each": True,
    "holes_by_diameter": False, "slots_total": True, "copes_notches_total": True,
    "weld_size": False, "weld_mm": True,
    "note": False,                       # the operator's own note on the line; not priced
}
#: Totals that go with the piece count: scaled when the quantity changes.
PER_PIECE_TOTALS = ("holes_total", "slots_total", "copes_notches_total",
                    "skew_mitre_cuts_total", "end_cuts_total", "plate_cut_perimeter_mm_total")
ADD_KINDS = ("PART", "BOUGHT_IN")


class BomError(ValueError):
    pass


def empty() -> dict:
    return {"edits": {}, "removed": [], "added": [], "next_add": 1}


def _f(v):
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _fmt(v: float | None) -> str:
    if v is None:
        return ""
    return str(int(v)) if float(v).is_integer() else f"{v:.3f}".rstrip("0").rstrip(".")


def with_ids(rows: list[dict]) -> list[dict]:
    seen: Counter = Counter()
    out = []
    for r in rows:
        base = "|".join(str(r.get(k) or "") for k in ("drawing", "assembly", "line", "mark",
                                                       "weld_size"))
        seen[base] += 1
        out.append({**r, "_id": base + (f"#{seen[base]}" if seen[base] > 1 else "")})
    return out


def check_value(field: str, value) -> str:
    if field not in EDITABLE:
        raise BomError(f"{field} cannot be changed here.")
    text = str(value if value is not None else "").strip().replace(";", ",")
    if EDITABLE[field]:
        if text == "":
            raise BomError(f"Give a number for {field.replace('_', ' ')}.")
        n = _f(text)
        if n is None or n < 0:
            raise BomError(f"{text!r} is not a number of 0 or more for {field.replace('_', ' ')}.")
        return _fmt(n)
    if field == "holes_by_diameter" and text:
        for part in text.split("|"):
            d, x, n = part.partition("x")
            if not x or _f(d) is None or _f(n) is None:
                raise BomError("Write holes as diameter x count per piece, e.g. 22x4|18x2.")
    return text[:500] if field == "note" else text[:200]


def _recompute(row: dict, old: dict, changed: set) -> None:
    """Keep the totals true to what was changed."""
    qty, old_qty = _f(row.get("qty_total")), _f(old.get("qty_total"))
    if "qty_total" in changed and qty is not None and old_qty:
        for c in PER_PIECE_TOTALS:
            if c not in changed and _f(old.get(c)) is not None:
                row[c] = _fmt(_f(old[c]) / old_qty * qty)
    if {"kg_per_m", "length_mm"} & changed and "kg_each" not in changed \
            and row.get("family") not in ("PLT", "FLT") and _f(row.get("kg_per_m")) \
            and _f(row.get("length_mm")):
        row["kg_each"] = _fmt(round(_f(row["kg_per_m"]) * _f(row["length_mm"]) / 1000, 3))
        changed.add("kg_each")
    if qty is not None and changed & {"qty_total", "kg_each", "paint_m2_each", "holes_by_diameter"}:
        if _f(row.get("kg_each")) is not None and changed & {"qty_total", "kg_each"}:
            row["kg_total"] = _fmt(round(_f(row["kg_each"]) * qty, 3))
        if _f(row.get("paint_m2_each")) is not None and changed & {"qty_total", "paint_m2_each"}:
            row["paint_m2_total"] = _fmt(round(_f(row["paint_m2_each"]) * qty, 3))
        if "holes_by_diameter" in changed or "qty_total" in changed:
            per = sum(_f(p.partition("x")[2]) or 0
                      for p in str(row.get("holes_by_diameter") or "").split("|") if p)
            if "holes_by_diameter" in changed:
                row["holes_total"] = _fmt(per * qty)
    if "kg_each" in changed or "qty_total" in changed:
        row["weight_basis"] = "ADJUSTED_BY_OPERATOR"


def apply(base: list[dict], adj: dict) -> tuple[list[dict], dict]:
    """The bill to price, and what the adjustments did.

    Each row carries ``_id``, ``_changed`` (fields changed), ``_removed`` and
    ``_added``. Removed rows stay in the list, marked, so they can be shown
    and restored; ``priceable`` drops them."""
    rows = with_ids(base)
    ids = {r["_id"] for r in rows}
    edits, removed = adj.get("edits", {}), set(adj.get("removed", []))
    out = []
    for r in rows:
        row = {**r, "_changed": [], "_removed": r["_id"] in removed, "_added": False}
        e = edits.get(r["_id"])
        if e:
            for k, v in e.items():
                row[k] = v
            changed = set(e)
            _recompute(row, r, changed)
            row["_changed"] = sorted(changed)
        out.append(row)
    for a in adj.get("added", []):
        row = {**a, "_id": a["id"], "_changed": [], "_removed": a["id"] in removed,
               "_added": True}
        row.pop("id", None)
        _recompute(row, {}, {"qty_total", "holes_by_diameter"})
        out.append(row)
    orphan = [i for i in list(edits) + list(removed)
              if i not in ids and not i.startswith("ADD-")]
    stats = {"edited": sum(1 for r in out if r["_changed"] and not r["_added"]),
             "removed": sum(1 for r in out if r["_removed"]),
             "added": sum(1 for r in out if r["_added"] and not r["_removed"]),
             "no_longer_found": len(orphan)}
    return out, stats


def priceable(rows: list[dict]) -> list[dict]:
    return [{k: v for k, v in r.items() if not k.startswith("_") and k != "note"}
            for r in rows if not r["_removed"]]


def change(adj: dict, base: list[dict], req: dict) -> tuple[dict, list[str]]:
    """Apply one request to the adjustments; returns them and what was done, in words.

    req: {"set": {id: {field: value}}, "remove": [id], "restore": [id],
          "reset": [id], "add": {kind, description, ...}, "reset_all": bool}"""
    adj = {**empty(), **adj}
    adj["edits"] = {k: dict(v) for k, v in adj["edits"].items()}
    known = {r["_id"]: r for r in with_ids(base)} | {a["id"]: a for a in adj["added"]}
    said = []

    def name(i):
        r = known.get(i, {})
        return "/".join(x for x in (r.get("drawing"), r.get("mark") or r.get("description")) if x) or i

    if req.get("reset_all"):
        return empty(), ["reset every adjustment"]
    for i, fields in (req.get("set") or {}).items():
        if i not in known:
            raise BomError("That line is no longer in the bill; refresh the page.")
        for f, v in fields.items():
            v = check_value(f, v)
            if i.startswith("ADD-"):
                a = next(a for a in adj["added"] if a["id"] == i)
                a[f] = v
            elif str(known[i].get(f) or "") == v:
                adj["edits"].get(i, {}).pop(f, None)
            else:
                adj["edits"].setdefault(i, {})[f] = v
            said.append(f"{name(i)}: {f.replace('_', ' ')} {known[i].get(f) or '-'} -> {v or '-'}")
        if i in adj["edits"] and not adj["edits"][i]:
            del adj["edits"][i]
    for i in req.get("remove") or []:
        if i in known and i not in adj["removed"]:
            adj["removed"].append(i)
            said.append(f"removed {name(i)}")
    for i in req.get("restore") or []:
        if i in adj["removed"]:
            adj["removed"].remove(i)
            said.append(f"restored {name(i)}")
    for i in req.get("reset") or []:
        if adj["edits"].pop(i, None) is not None:
            said.append(f"undid changes to {name(i)}")
    a = req.get("add")
    if a:
        kind = a.get("kind") or "PART"
        if kind not in ADD_KINDS:
            raise BomError("Add a part or a bought-in item.")
        desc = str(a.get("description") or "").strip()
        if not desc:
            raise BomError("Describe the line you are adding.")
        row = {"id": f"ADD-{adj['next_add']}", "drawing": "ADDED", "assembly": "ADDED",
               "line": kind, "mark": str(a.get("mark") or f"ADD-{adj['next_add']}").strip(),
               "description": desc[:200], "qty_per_assembly": "", "assemblies": "",
               "release": "ADDED_BY_OPERATOR", "open_issues": ""}
        for f in ("qty_total", "profile", "grade", "length_mm", "kg_per_m", "kg_each",
                  "paint_m2_each", "holes_by_diameter"):
            if str(a.get(f) or "").strip():
                row[f] = check_value(f, a[f])
        if _f(row.get("qty_total")) is None:
            raise BomError("Give a quantity for the line you are adding.")
        if kind == "PART" and _f(row.get("kg_each")) is None and not (
                _f(row.get("kg_per_m")) and _f(row.get("length_mm"))):
            raise BomError("Give a weight each, or kg/m and length, so the steel can be priced.")
        if kind == "PART" and _f(row.get("kg_each")) is None:
            row["kg_each"] = _fmt(round(_f(row["kg_per_m"]) * _f(row["length_mm"]) / 1000, 3))
        row.setdefault("grade", "NOT_STATED")
        row["weight_basis"] = "ADJUSTED_BY_OPERATOR"
        adj["added"].append(row)
        adj["next_add"] += 1
        said.append(f"added {kind.lower().replace('_', '-')} {desc} x {row['qty_total']}")
    if not said:
        raise BomError("Nothing to change.")
    return adj, said
