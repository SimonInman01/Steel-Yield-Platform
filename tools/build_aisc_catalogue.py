"""Build an AISC profile catalogue from the AISC Properties Viewer workbook.

The workbook is a viewer, not a dataset: its visible sheet is a UI and the shape
tables sit off to the right in hidden columns, one block per family. Each block
is found by its own header row rather than by a fixed column, so a differently
laid out copy still reads.

Dimensions are converted to millimetres here, once, so nothing downstream has to
know the catalogue was imperial. The root radius is not tabulated by AISC - it
publishes the fillet distance k, measured from the outer flange face - so the
radius is derived as k - tf, which is its definition.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import xlrd

IN_TO_MM = 25.4
LBFT_TO_KGM = 1.4881639

# family -> (header token that starts the block, ifc profile class)
FAMILIES = {
    "W": "IfcIShapeProfileDef",
    "HP": "IfcIShapeProfileDef",
    "S": "IfcIShapeProfileDef",
    "M": "IfcIShapeProfileDef",
}


def _find_blocks(sheet):
    """Columns where a 'Shape' header starts a properties table.

    The header is read only as far as its own table. The blocks sit side by side
    with a couple of blank columns between them, so a fixed-width scan runs into
    the next table's header and its 'Shape', 'd' and 'tw' quietly overwrite this
    one's - which pointed the W reader at the channel columns and dropped 310 of
    375 sections.
    """
    out = []
    for r in range(min(sheet.nrows, 8)):
        for c in range(sheet.ncols):
            if str(sheet.cell_value(r, c)).strip().lower() != "shape":
                continue
            header, blanks = [], 0
            for cc in range(c, sheet.ncols):
                name = str(sheet.cell_value(r, cc)).strip()
                if cc > c and name.lower() == "shape":
                    break                      # the next table starts here
                if not name:
                    blanks += 1
                    if blanks >= 2:
                        break
                else:
                    blanks = 0
                header.append(name)
            out.append((r, c, header))
    return out


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f > 0 else None


def build(xls_path: Path) -> dict:
    sheet = xlrd.open_workbook(str(xls_path)).sheet_by_index(0)
    blocks = _find_blocks(sheet)
    if not blocks:
        raise SystemExit("no 'Shape' header found - is this the Properties Viewer?")

    families: dict[str, dict] = {}
    for hrow, hcol, header in blocks:
        idx = {name: hcol + i for i, name in enumerate(header) if name}
        need = ("d", "tw", "bf", "tf")
        if not all(k in idx for k in need):
            continue                      # angles, HSS and pipe are shaped differently
        for r in range(hrow + 1, sheet.nrows):
            shape = str(sheet.cell_value(r, hcol)).strip()
            if not shape:
                continue
            fam = "".join(ch for ch in shape.split("x")[0] if ch.isalpha()).upper()
            if fam not in FAMILIES:
                continue
            d, tw = _num(sheet.cell_value(r, idx["d"])), _num(sheet.cell_value(r, idx["tw"]))
            bf, tf = _num(sheet.cell_value(r, idx["bf"])), _num(sheet.cell_value(r, idx["tf"]))
            if not all((d, tw, bf, tf)):
                continue
            k = _num(sheet.cell_value(r, idx["k"])) if "k" in idx else None
            # AISC publishes k from the outer flange face, so the fillet radius
            # is k - tf. Anything non-positive means the table did not state it.
            radius = (k - tf) if (k and k > tf) else None
            # The designation carries the weight: W16x26 is 26 lb/ft.
            try:
                mass_lbft = float(shape.lower().split("x")[-1])
            except ValueError:
                mass_lbft = None
            sections = families.setdefault(
                fam, {"ifc_profile_class": FAMILIES[fam], "sections": {}})["sections"]
            sections[shape.upper().replace(" ", "")] = {
                "h": round(d * IN_TO_MM, 2),
                "b": round(bf * IN_TO_MM, 2),
                "tw": round(tw * IN_TO_MM, 2),
                "tf": round(tf * IN_TO_MM, 2),
                "r": round(radius * IN_TO_MM, 2) if radius else None,
                "mass_per_m": round(mass_lbft * LBFT_TO_KGM, 2) if mass_lbft else None,
                "imperial": {"d_in": d, "bf_in": bf, "tw_in": tw, "tf_in": tf,
                             "k_in": k, "mass_lb_per_ft": mass_lbft},
            }
    return families


def main(argv):
    if len(argv) < 3:
        raise SystemExit("usage: build_aisc_catalogue.py <AISC_Properties_Viewer.xls> <out.json>")
    families = build(Path(argv[1]))
    doc = {
        "_meta": {
            "source": f"AISC Properties Viewer ({Path(argv[1]).name}); "
                      "AISC v3.0 CD database (2001) and 9th Edition Manual (1989)",
            "units": "mm; mass_per_m in kg/m; original imperial values kept per section",
            "note": "Root radius is derived as k - tf, AISC not tabulating it directly. "
                    "Trusted catalogue: a profile that does not resolve here must not be "
                    "emitted as a parametric IFC profile.",
        },
        **families,
    }
    Path(argv[2]).write_text(json.dumps(doc, indent=2), encoding="utf-8")
    for fam, block in families.items():
        print(f"  {fam}: {len(block['sections'])} sections")
    print(f"written: {argv[2]}")


if __name__ == "__main__":
    main(sys.argv)
