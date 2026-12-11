"""Price a bill of work from a rates table.

The rates are the estimator's, kept in a YAML file beside the job; nothing
here invents one. Each item in the table names the quantity it prices (its
``measure``) and how its rate is found, in one of four ways:

``rate: 9.5``
    Flat: the same rate for every unit.
``by: [grade, family]`` + ``rates: {"S355*/I": 1450, "*/*": 1400}``
    Looked up on the part's own values, joined with "/". Keys may use
    ``*`` wildcards; the most specific key that matches wins.
``by: thickness_mm`` + ``bands: {"0-12": 4.2, "12-25": 6.8, "25+": 11.5}``
    Banded on a number: lower bound included, upper excluded.
``formula: "0.35 + 0.012 * material_t_mm * diameter_mm / 22"``
    Worked out from the part: arithmetic, ``min``, ``max``, ``round`` over
    the parameters below.

Any item may add ``min: 5`` (a minimum charge per line) and ``note``.

How the unit cost is built - ``costing:`` - is one of five models, on a
machine or by hand:

machine ``flat``
    The unit rate above, nothing more.
machine ``rate_plus_labour``
    The unit rate, plus the operator's time: ``minutes`` per unit at the
    ``labour`` rate per hour, times ``operators``.
machine ``machine_hour``
    The machine's own hourly cost, worked out from its yearly overhead and
    direct cost over the hours it is productive (``resources.machines``), for
    ``minutes`` per unit, plus the operator(s) for the same time, plus the
    unit rate if one is given (consumables: drill bits, blades, gas).
manual ``flat``
    The unit rate, nothing more.
manual ``rate_plus_overhead``
    The unit rate (the labour), plus a share of the shop's overhead and
    direct cost for ``minutes`` per unit (``resources.overheads``).

``minutes`` may be a number or a formula over the same parameters as a rate.
With no ``costing`` an item is a flat unit rate, as before.

Every priced line says which rule set its rate. A line whose rate cannot be
found, or whose quantity is unknown (a part with no weight), is written as
UNPRICED with the reason - never priced at zero, so a short quote shows.

Parameters a rule can use: grade, family, dstv_code, profile, length_mm,
width_mm, thickness_mm, material_t_mm (what a drill or burner goes
through), kg_per_m, kg_each, qty_total, weld_size, throat_mm, diameter_mm
(holes), release.
"""

from __future__ import annotations

import ast
import csv
import fnmatch
import math
import operator
import re
from pathlib import Path

#: What each measure counts, from which bill-of-work line, in what unit.
MEASURES = {
    "steel_t": ("PART", "t"), "steel_kg": ("PART", "kg"), "pieces": ("PART", "each"),
    "plate_cut_m": ("PART", "m"), "holes": ("PART", "each"), "slots": ("PART", "each"),
    "copes": ("PART", "each"), "mitres": ("PART", "each"), "end_cuts": ("PART", "each"),
    "paint_m2": ("PART", "m2"), "weld_m": ("WELD", "m"), "weld_joints": ("WELD", "each"),
    "bought_in_each": ("BOUGHT_IN", "each"),
}

COLUMNS = ["drawing", "assembly", "line", "mark", "item", "measure", "quantity", "unit",
           "rate", "rule", "cost", "status", "note"]
SUMMARY_COLUMNS = ["item", "measure", "quantity", "unit", "cost", "unpriced_lines", "note"]


def _f(v) -> float | None:
    if v in (None, ""):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def load(path: str | Path) -> dict:
    import yaml
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    items = data.get("items") or {}
    for name, spec in items.items():
        m = spec.get("measure")
        if m not in MEASURES:
            raise ValueError(f"rate {name!r}: unknown measure {m!r}; "
                             f"one of {', '.join(MEASURES)}")
        ways = [k for k in ("rate", "rates", "bands", "formula") if k in spec]
        cm = _costing(spec)
        if len(ways) > 1 or (not ways and cm["model"] != "machine_hour"):
            raise ValueError(f"rate {name!r}: give exactly one of rate, rates, bands, formula")
        _check_costing(name, cm, data.get("resources") or {})
        if ("rates" in spec or "bands" in spec) and "by" not in spec:
            raise ValueError(f"rate {name!r}: 'rates' and 'bands' need 'by'")
        if "formula" in spec:
            _check_formula(spec["formula"], name)
    data["items"] = items
    return data


# -- cost models ----------------------------------------------------------------------

MODELS = {"machine": ("flat", "rate_plus_labour", "machine_hour"),
          "manual": ("flat", "rate_plus_overhead")}


def _costing(spec: dict) -> dict:
    c = dict(spec.get("costing") or {})
    c.setdefault("kind", "machine")
    c.setdefault("model", "flat")
    return c


def _check_costing(name: str, c: dict, res: dict) -> None:
    kind, model = c["kind"], c["model"]
    if kind not in MODELS or model not in MODELS[kind]:
        raise ValueError(f"rate {name!r}: costing {kind}/{model} is not one of "
                         + ", ".join(f"{k}/{m}" for k, ms in MODELS.items() for m in ms))
    if model == "flat":
        return
    if c.get("minutes") in (None, ""):
        raise ValueError(f"rate {name!r}: {model} needs minutes per unit")
    if isinstance(c["minutes"], str):
        _check_formula(c["minutes"], name)
    need = {"rate_plus_labour": [("labour", "labour")],
            "machine_hour": [("machine", "machines"), ("labour", "labour")],
            "rate_plus_overhead": [("overhead", "overheads")]}[model]
    for key, table in need:
        if key == "labour" and model == "machine_hour" and not c.get("labour"):
            continue                                   # an unmanned machine
        if not c.get(key) or c[key] not in (res.get(table) or {}):
            raise ValueError(f"rate {name!r}: {model} needs {key} from resources.{table}")
        hourly(res, table, c[key])


def hourly(res: dict, table: str, key: str) -> float:
    """Cost per hour of a labour rate, a machine or a shop overhead."""
    r = (res.get(table) or {}).get(key)
    if r is None:
        raise ValueError(f"no {table} {key!r}")
    if table == "labour":
        v = _f(r.get("rate_per_hour") if isinstance(r, dict) else r)
        if v is None or v < 0:
            raise ValueError(f"labour {key!r}: give rate_per_hour")
        return v
    year = (_f(r.get("overhead_per_year")) or 0) + (_f(r.get("direct_cost_per_year")) or 0)
    hours = _f(r.get("hours_per_year"))
    use = _f(r.get("utilisation_percent")) or 100.0
    if not hours or hours <= 0 or use <= 0:
        raise ValueError(f"{table} {key!r}: give hours_per_year (and utilisation_percent)")
    return year / (hours * use / 100.0)


def unit_cost(spec: dict, params: dict, rates: dict) -> tuple[float | None, str]:
    """The cost of one unit under the item's cost model, and how it was made."""
    c = _costing(spec)
    has_rule = any(k in spec for k in ("rate", "rates", "bands", "formula"))
    base, rule = find_rate(spec, params) if has_rule else (0.0, "")
    if base is None:
        return None, rule
    if c["model"] == "flat":
        return base, rule
    res = rates.get("resources") or {}
    mins = c["minutes"]
    if isinstance(mins, str):
        try:
            mins = _eval(mins, params)
        except KeyError as k:
            return None, f"minutes formula needs {k.args[0]}, which this line does not have"
    mins = float(mins)
    h = mins / 60.0
    parts = [f"{rule} {base:g}"] if has_rule and rule else []
    total = base
    if c["model"] in ("rate_plus_labour", "machine_hour") and c.get("labour"):
        ops = float(c.get("operators") or 1)
        lab = hourly(res, "labour", c["labour"])
        total += h * lab * ops
        parts.append(f"{c['labour']} {lab:.2f}/h x {ops:g}")
    if c["model"] == "machine_hour":
        mh = hourly(res, "machines", c["machine"])
        total += h * mh
        parts.append(f"{c['machine']} {mh:.2f}/h")
    if c["model"] == "rate_plus_overhead":
        oh = hourly(res, "overheads", c["overhead"])
        total += h * oh
        parts.append(f"{c['overhead']} overhead {oh:.2f}/h")
    return total, f"{c['kind']} {c['model'].replace('_', ' ')}: {mins:g} min; " + " + ".join(parts)


# -- formulas ---------------------------------------------------------------------

_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Pow: operator.pow, ast.USub: operator.neg,
        ast.UAdd: operator.pos}
_FUNCS = {"min": min, "max": max, "round": round, "sqrt": math.sqrt, "ceil": math.ceil}


def _check_formula(text: str, name: str) -> None:
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"rate {name!r}: formula does not parse: {exc}") from None
    for node in ast.walk(tree):
        ok = isinstance(node, (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant,
                               ast.Name, ast.Load, ast.Call, *_OPS))
        if not ok or (isinstance(node, ast.Call) and not (
                isinstance(node.func, ast.Name) and node.func.id in _FUNCS)):
            raise ValueError(f"rate {name!r}: formula may only use numbers, "
                             f"parameters, + - * / ** and {', '.join(_FUNCS)}")


def _eval(text: str, params: dict) -> float:
    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant):
            return float(n.value)
        if isinstance(n, ast.Name):
            v = _f(params.get(n.id))
            if v is None:
                raise KeyError(n.id)
            return v
        if isinstance(n, ast.BinOp):
            return _OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp):
            return _OPS[type(n.op)](ev(n.operand))
        if isinstance(n, ast.Call):
            return float(_FUNCS[n.func.id](*[ev(a) for a in n.args]))
        raise ValueError(type(n).__name__)
    return ev(ast.parse(text, mode="eval"))


# -- finding a rate -----------------------------------------------------------------

def _by(spec) -> list[str]:
    b = spec.get("by")
    return [b] if isinstance(b, str) else list(b or [])


def find_rate(spec: dict, params: dict) -> tuple[float | None, str]:
    """(rate, which rule) or (None, why not)."""
    if "rate" in spec:
        return float(spec["rate"]), "flat"
    if "formula" in spec:
        try:
            return _eval(spec["formula"], params), f"formula {spec['formula']}"
        except KeyError as k:
            return None, f"formula needs {k.args[0]}, which this line does not have"
        except (ZeroDivisionError, ValueError, OverflowError) as exc:
            return None, f"formula failed: {exc}"
    keys = _by(spec)
    if "rates" in spec:
        value = "/".join(str(params.get(k) or "") for k in keys)
        best, best_key = None, None
        for pat, r in spec["rates"].items():
            if fnmatch.fnmatchcase(value.upper(), str(pat).upper()):
                specificity = len(str(pat).replace("*", ""))
                if best_key is None or specificity > best[1]:
                    best, best_key = (float(r), specificity), pat
        if best_key is None:
            return None, f"no rate for {'/'.join(keys)} = {value!r}"
        return best[0], f"{'/'.join(keys)} {best_key}"
    if "bands" in spec:
        v = _f(params.get(keys[0]))
        if v is None:
            return None, f"band needs {keys[0]}, which this line does not have"
        for band, r in spec["bands"].items():
            lo, hi = _band(str(band))
            if lo <= v < hi:
                return float(r), f"{keys[0]} {band}"
        return None, f"no band holds {keys[0]} = {v:g}"
    return None, "no rate given"


def _band(text: str) -> tuple[float, float]:
    t = text.replace(" ", "")
    m = re.fullmatch(r"(-?[\d.]+)\+", t) or re.fullmatch(r">=?(-?[\d.]+)", t)
    if m:
        return float(m.group(1)), math.inf
    m = re.fullmatch(r"<(-?[\d.]+)", t)
    if m:
        return -math.inf, float(m.group(1))
    m = re.fullmatch(r"(-?[\d.]+)-(-?[\d.]+)", t)
    if m:
        return float(m.group(1)), float(m.group(2))
    raise ValueError(f"band {text!r}: write it as 0-12, 12-25, 25+ or <12")


# -- quantities -----------------------------------------------------------------------

def quantities(row: dict, measure: str) -> list[tuple[float | None, dict]]:
    """(quantity, extra parameters) for one bill-of-work line and measure.
    Holes split by diameter, so each can carry its own rate."""
    want, _unit = MEASURES[measure]
    if measure == "holes" and row.get("line") == "HOLES_SEEN":
        return [(_f(row.get("holes_total")), {"unassigned": True})]
    if row.get("line") != want:
        return []
    g = lambda c: _f(row.get(c))  # noqa: E731
    if measure == "steel_t":
        kg = g("kg_total")
        return [(kg / 1000 if kg is not None else None, {})]
    if measure == "steel_kg":
        return [(g("kg_total"), {})]
    if measure == "pieces":
        return [(g("qty_total"), {})]
    if measure == "plate_cut_m":
        mm = g("plate_cut_perimeter_mm_total")
        return [(mm / 1000, {})] if mm else []
    if measure == "holes":
        qty = g("qty_total") or 0
        out = []
        for part in filter(None, str(row.get("holes_by_diameter") or "").split("|")):
            d, _, n = part.partition("x")
            out.append((float(n) * qty, {"diameter_mm": _f(d)}))
        return out
    col = {"slots": "slots_total", "copes": "copes_notches_total",
           "mitres": "skew_mitre_cuts_total", "end_cuts": "end_cuts_total",
           "paint_m2": "paint_m2_total", "bought_in_each": "qty_total",
           "weld_joints": "weld_joints_unmeasured"}.get(measure)
    if col:
        v = g(col)
        if measure == "paint_m2" and v is None:
            return [(None, {})]
        return [(v, {})] if v else []
    if measure == "weld_m":
        mm = g("weld_mm")
        return [(mm / 1000, {})] if mm else []
    return []


def _params(row: dict) -> dict:
    p = dict(row)
    size = str(row.get("weld_size") or "")
    m = re.search(r"a(\d+(?:\.\d+)?)", size)
    p["throat_mm"] = float(m.group(1)) if m else None
    return p


# -- pricing --------------------------------------------------------------------------

def price(rows: list[dict], rates: dict) -> list[dict]:
    out = []
    for row in rows:
        for name, spec in rates["items"].items():
            measure = spec["measure"]
            unit = MEASURES[measure][1]
            for qty, extra in quantities(row, measure):
                params = {**_params(row), **extra}
                line = {"drawing": row.get("drawing"), "assembly": row.get("assembly"),
                        "line": row.get("line"), "mark": row.get("mark"), "item": name,
                        "measure": measure, "unit": unit,
                        "quantity": None if qty is None else round(qty, 4)}
                if extra.get("diameter_mm") is not None:
                    line["note"] = f"d{extra['diameter_mm']:g}"
                if extra.get("unassigned"):
                    line.update(status="UNPRICED", rule="holes drawn on assembly views, not "
                                "assigned to parts", note="count them from the part drawings")
                    out.append(line)
                    continue
                if qty is None:
                    line.update(status="UNPRICED", rule="no quantity",
                                note="the bill of work has no figure for this")
                    out.append(line)
                    continue
                try:
                    rate, rule = unit_cost(spec, params, rates)
                except ValueError as exc:
                    rate, rule = None, str(exc)
                if rate is None:
                    line.update(status="UNPRICED", rule=rule)
                    out.append(line)
                    continue
                cost = qty * rate
                if spec.get("min") is not None and cost < float(spec["min"]):
                    cost, rule = float(spec["min"]), rule + f"; minimum {spec['min']}"
                status = "PRICED"
                if row.get("line") == "PART" and row.get("release") != "APPROVED_FOR_NC":
                    status = "PRICED_PART_NOT_RELEASED"
                if row.get("line") == "WELD" and measure == "weld_m" and \
                        _f(row.get("weld_joints_unmeasured")):
                    line["note"] = ((line.get("note") or "") +
                                    " plus full-length joints priced separately").strip()
                line.update(rate=round(rate, 4), rule=rule, cost=round(cost, 2), status=status)
                out.append(line)
    return [{c: ("" if r.get(c) is None else r.get(c)) for c in COLUMNS} for r in out]


def summary(priced: list[dict], rates: dict) -> list[dict]:
    by: dict[str, dict] = {}
    for r in priced:
        s = by.setdefault(r["item"], {"item": r["item"], "measure": r["measure"],
                                      "unit": r["unit"], "quantity": 0.0, "cost": 0.0,
                                      "unpriced_lines": 0})
        if r["status"] == "UNPRICED":
            s["unpriced_lines"] += 1
            continue
        s["quantity"] += _f(r["quantity"]) or 0
        s["cost"] += _f(r["cost"]) or 0
    out = []
    for name in rates["items"]:
        s = by.get(name) or {"item": name, "measure": rates["items"][name]["measure"],
                             "unit": MEASURES[rates["items"][name]["measure"]][1],
                             "quantity": 0, "cost": 0, "unpriced_lines": 0}
        s["quantity"], s["cost"] = round(s["quantity"], 3), round(s["cost"], 2)
        s["note"] = rates["items"][name].get("note", "")
        out.append(s)
    total = sum(s["cost"] for s in out)
    unpriced = sum(s["unpriced_lines"] for s in out)
    out.append({"item": "TOTAL", "measure": "", "quantity": "", "unit": rates.get("currency", ""),
                "cost": round(total, 2), "unpriced_lines": unpriced,
                "note": "incomplete: see UNPRICED lines" if unpriced else ""})
    return out


def write(rows: list[dict], rates: dict, out_dir: Path, stem: str) -> tuple[Path, Path, dict]:
    priced = price(rows, rates)
    summ = summary(priced, rates)
    out_dir.mkdir(parents=True, exist_ok=True)
    p1 = out_dir / f"{stem}_Priced.csv"
    p2 = out_dir / f"{stem}_Price_Summary.csv"
    for path, cols, data in ((p1, COLUMNS, priced), (p2, SUMMARY_COLUMNS, summ)):
        with path.open("w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, delimiter=";")
            w.writeheader()
            w.writerows({c: r.get(c, "") for c in cols} for r in data)
    return p1, p2, summ[-1]


def main(argv=None) -> int:
    """Reprice a bill of work without converting again:
    ``python -m src.pricing bill_of_work.csv rates.yaml [--out DIR]``"""
    import argparse
    from . import bill_of_work
    ap = argparse.ArgumentParser(description=main.__doc__)
    ap.add_argument("bill", type=Path)
    ap.add_argument("rates", type=Path)
    ap.add_argument("--out", type=Path, default=None)
    a = ap.parse_args(argv)
    rates = load(a.rates)
    stem = a.bill.stem.replace("_Bill_of_Work", "").replace("bill_of_work", "job")
    p1, p2, total = write(bill_of_work.read(a.bill), rates, a.out or a.bill.parent, stem)
    print(f"Total           : {total['cost']:,.2f} {rates.get('currency', '')}"
          + (f"  ({total['unpriced_lines']} line(s) UNPRICED)" if total["unpriced_lines"] else ""))
    print(f"Priced lines    : {p1}")
    print(f"Summary         : {p2}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
