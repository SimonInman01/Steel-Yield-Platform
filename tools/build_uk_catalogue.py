"""Build the UK section catalogue from the supplied profile tables.

    py tools/build_uk_catalogue.py [--profiles DIR]

The tables are the ones that came with this work - UB.csv, UC.csv, PFC.csv,
the hollow sections and the angles - and they carry every dimension a solid
needs: depth, width, web, flange, root radius and mass per metre. Until this
existed the catalogue held IPE, HEA, HEB and the AISC shapes and none of the
British sections these drawings are actually made of, so a hundred and fifty
parts were read, named, measured in length, and then written with no solid
because nothing knew how big a UB203*133*25 is.

**Keyed the way the drawings write it.** The tables say "178x102x19" and the
sheets say "UB178*102*19", so every section is stored under the spellings
that actually appear, and the mass per metre is kept beside the dimensions
so a reading can be checked against the weight the drawing prints.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "catalogues" / "profiles" / "uk_profiles.json"

#: Where the tables were supplied.
DEFAULT_PROFILES = Path(r"C:\Users\s.inman\PDF to IFC\profiles")

#: An I or channel section: one row per designation, dimensions in mm.
#: (file, family, ifc class, dstv code, column names for h/b/tw/tf/r)
ROLLED = [
    ("UB.csv", "UB", "IfcIShapeProfileDef", "I", "h", "b", "s", "t", "r"),
    ("UC.csv", "UC", "IfcIShapeProfileDef", "I", "h", "b", "s", "t", "r"),
    ("UBP.csv", "UBP", "IfcIShapeProfileDef", "I", "h", "b", "s", "t", "r"),
    ("PFC.csv", "PFC", "IfcUShapeProfileDef", "U", "H", "B", "s", "T", "r"),
    ("RSC.csv", "RSC", "IfcUShapeProfileDef", "U", "h", "b", "s", "t", "r1"),
]

#: Hollow sections, catalogued by their faces rather than a designation.
HOLLOW = [
    ("SHShf.csv", "SHS", "B", "B", "T"),
    ("SHScf.csv", "SHS", "B", "B", "T"),
    ("RHShf.csv", "RHS", "H", "B", "T"),
    ("RHScf.csv", "RHS", "H", "B", "T"),
    ("CHShf.csv", "CHS", "D", "D", "T"),
    ("CHScf.csv", "CHS", "D", "D", "T"),
]


def _num(row, key):
    try:
        return float(str(row[key]).strip())
    except (KeyError, TypeError, ValueError):
        return None


def _spellings(value: float) -> list[str]:
    """How one dimension may be written: 5, and 5.0.

    Tekla prints SHS150*150*5.0 and the table says 5. The same steel, and a
    catalogue keyed on only one of them resolves one sheet and not the next.
    """
    out = {f"{value:g}"}
    if abs(value - round(value)) < 1e-9:
        out.add(f"{value:.1f}")
    return sorted(out)


def _combinations(values: list[float]) -> list[list[str]]:
    """Every spelling of a whole designation."""
    import itertools

    return [list(c) for c in itertools.product(*(_spellings(v) for v in values))]


def _keys(family: str, parts: list[str]) -> list[str]:
    """Every spelling of one section that a sheet might print.

    The drawings in hand write UB178*102*19 and PFC-150*75*18, and a sheet
    from somewhere else may well write x for the separator or leave the
    hyphen out. All of them name the same steel.
    """
    out = set()
    for sep in ("*", "X", "-"):
        body = sep.join(parts)
        out.add(f"{family}{body}")
        out.add(f"{family}-{body}")
    return sorted(out)


def build(profiles: Path) -> dict:
    cat: dict = {
        "_meta": {
            "source": f"the section tables supplied with this work, in {profiles}",
            "units": "mm; mass_per_m in kg/m",
            "note": "Keyed under every spelling of a designation these sheets "
                    "use, because the tables write 178x102x19 and the drawings "
                    "write UB178*102*19. Mass per metre is carried so a "
                    "reading can be checked against the weight the drawing "
                    "prints for the same piece.",
        },
    }

    for name, family, ifc_class, code, c_h, c_b, c_tw, c_tf, c_r in ROLLED:
        path = profiles / name
        if not path.is_file():
            continue
        sections: dict = {}
        with path.open(encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                designation = (row.get("Designation") or "").strip()
                h, b = _num(row, c_h), _num(row, c_b)
                tw, tf = _num(row, c_tw), _num(row, c_tf)
                mass = _num(row, "M")
                if not (designation and h and b and tw and tf and mass):
                    continue
                entry = {"h": h, "b": b, "tw": tw, "tf": tf,
                         "r": _num(row, c_r) or 0.0, "mass_per_m": mass}
                for key in _keys(family, designation.upper().split("X")):
                    sections[key] = entry
        if sections:
            cat[family] = {"ifc_profile_class": ifc_class, "dstv_code": code,
                           "sections": sections}

    for name, family, c_h, c_b, c_t in HOLLOW:
        path = profiles / name
        if not path.is_file():
            continue
        block = cat.setdefault(family, {
            "ifc_profile_class": "IfcRectangleHollowProfileDef"
            if family != "CHS" else "IfcCircleHollowProfileDef",
            "dstv_code": "RO" if family == "CHS" else "M",
            "sections": {}})
        with path.open(encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                h, b, t = _num(row, c_h), _num(row, c_b), _num(row, c_t)
                mass = _num(row, "M")
                if not (h and b and t and mass):
                    continue
                # "a", "b" and "t" because that is how the resolver reads an
                # angle or a hollow section: a face and a wall, not a web and
                # a flange. A B profile has one thickness and so does these.
                entry = {"a": h, "b": b, "t": t, "mass_per_m": mass,
                         "r1": _num(row, "ro") or 0.0}
                values = [h, t] if family == "CHS" else [h, b, t]
                for parts in _combinations(values):
                    for key in _keys(family, parts):
                        block["sections"].setdefault(key, entry)

    for name, family, equal in (("EAngle.csv", "RSA", True),
                                ("UEAngle.csv", "RSA", False)):
        path = profiles / name
        if not path.is_file():
            continue
        block = cat.setdefault(family, {
            "ifc_profile_class": "IfcLShapeProfileDef", "dstv_code": "L",
            "sections": {}})
        with path.open(encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                a = _num(row, "a")
                b = a if equal else _num(row, "b")
                t, mass = _num(row, "t"), _num(row, "M")
                if not (a and b and t and mass):
                    continue
                entry = {"a": a, "b": b, "t": t, "mass_per_m": mass,
                         "r1": _num(row, "r1") or 0.0,
                         "r2": _num(row, "r2") or 0.0}
                for parts in _combinations([a, b, t]):
                    for key in _keys(family, parts) + _keys("L", parts):
                        block["sections"].setdefault(key, entry)
    return cat


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profiles", type=Path, default=DEFAULT_PROFILES)
    args = ap.parse_args(argv)
    if not args.profiles.is_dir():
        print(f"no section tables at {args.profiles}")
        return 2
    cat = build(args.profiles)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(cat, indent=1) + "\n", encoding="utf-8")
    families = {k: len(v["sections"]) for k, v in cat.items()
                if not k.startswith("_")}
    print(f"written to {OUT.relative_to(ROOT)}")
    for family, n in sorted(families.items()):
        print(f"   {family:5} {n:5} keys")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
