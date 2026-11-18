"""Record what the reader makes of a sheet, so a change to it becomes visible.

    py tools/expectations.py --check      compare, exit non-zero on a difference
    py tools/expectations.py --update     rewrite the files
    py tools/expectations.py --check B22 C1      just those sheets

These are *regression* expectations, not an oracle. They say "this is what the
reader produced on this drawing, and somebody looked at it", which is a weaker
claim than "this is correct" and a far stronger one than nothing: a rule change
that quietly moves a hole, drops an outline or collapses a plate's instances
onto the datum stops being invisible.

Two drawing families are covered, read by the two different front doors:

  eltel   the Polish SC34 sheets, read by ``src.eltel_sheet``
  merk    the Tekla MERK sheets, read by ``src.pipeline.run``

They are recorded in one format because the part model is the same once read -
and the format is the point of comparison, so a sheet family that quietly
stopped filling a field shows up as a difference rather than as a convention.

Where a value has been checked against something outside the reader the sheet's
entry says so in ``corroborated``, and those are the ones worth defending
hardest: B22's holes against its NC1 export, C1's envelope and raked end against
the printed chain, the angle clips against the figures printed beside them.
Where a reading is *known to be wrong* the entry says that too, in
``known_open``. Recording a defect is deliberate - it is how the eventual fix
arrives as a reviewable diff instead of silently.

The expectations are written by this tool and only by this tool. Hand-editing a
figure here to make a test pass removes the only thing the file is for, and
typing the same numbers into a test as well guarantees the two drift apart.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DIR = ROOT / "tests" / "expectations"
SCHEMA = "fabrication-expectations/2"

# Where the drawings live. The ELTEL sheets are in the repo; the MERK set is a
# Tekla plot directory that is not, so it is looked for in the places it is
# actually kept and can be pointed somewhere else with PLOTFILES. A sheet whose
# drawing is not on this machine is skipped, not failed - the expectations are
# still readable, they just cannot be checked here.
SEARCH = [ROOT / "drawings"]
if os.environ.get("PLOTFILES"):
    SEARCH.append(Path(os.environ["PLOTFILES"]))
SEARCH += [
    Path(r"C:\TeklaStructuresModels\Reference DIGI-STEEL TEKLA-EXTEND-V11.0 1"
         r"\Reference DIGI-STEEL TEKLA-EXTEND-V11.0\PlotFiles"),
    Path.home() / "OneDrive - Voortman Steel Group" / "Pictures" / "PlotFiles",
]


@dataclass
class Sheet:
    """One drawing, how to read it, and what is known about the reading."""

    family: str                      # "eltel" | "merk"
    pattern: str                     # glob, so a Polish filename need not be spelt out
    corroborated: dict = field(default_factory=dict)
    known_open: dict = field(default_factory=dict)


SHEETS: dict[str, Sheet] = {
    # -- the Polish SC34 sheets -------------------------------------------
    "00007662": Sheet(
        "eltel", "*C18*00007662*.pdf",
        corroborated={
            "corner_cuts": "each clip matches the dimension printed beside it "
                           "on the sheet (20, 45, 50 and 75 mm)",
        },
        known_open={
            "placement": "the ELTEL reader does not place parts along the "
                         "member at all - every part is UNRESOLVED_ON_THIS_"
                         "SHEET and its instances are padded at the datum, so "
                         "the zeros here are a count, not a position",
        }),
    "00007663": Sheet(
        "eltel", "*C21*00007663*.pdf",
        corroborated={
            "corner_cuts": "each clip matches the dimension printed beside it "
                           "on the sheet (20, 45, 50 and 75 mm)",
        },
        known_open={
            "placement": "the ELTEL reader does not place parts along the "
                         "member at all - every part is UNRESOLVED_ON_THIS_"
                         "SHEET and its instances are padded at the datum, so "
                         "the zeros here are a count, not a position",
        }),

    # -- the Tekla MERK set ------------------------------------------------
    # B22 and C1 are the two that have been checked against something outside
    # the reader, so they are the ones a change here has to answer to first.
    "B22": Sheet(
        "merk", "Merk B22 - MERK.pdf",
        corroborated={
            "holes": "all 16 member holes agree with the NC1 export on both "
                     "face and position",
        }),
    "C1": Sheet(
        "merk", "Merk C1 - MERK.pdf",
        corroborated={
            "length": "the parts close the printed 5817 mm envelope to 5817.34",
            "end_cuts": "the raked end is read twice over - from the offset "
                        "height and from the printed 80.5 degrees - and the "
                        "cap plate seats on it to 0.004 mm",
        }),
    # Plate-heavy sheets. These are here for the instance placements: a plate
    # that loses an instance, or keeps the count and leaves one sitting at the
    # datum, is the failure this format exists to catch.
    "B48": Sheet("merk", "Merk B48 - MERK.pdf"),
    # The only radiused corners in the set, and the only part drawings. SP7 is
    # here as the control: same family, same two views, no radius - so a rule
    # that starts inventing arcs fails on it.
    "SP6": Sheet(
        "merk", "Merk SP6 - MERK.pdf",
        corroborated={
            "corner_cuts": "both corners read 15 mm against the R 15 printed "
                           "beside each of them",
            "outline": "the traced outline measures 279 x 71.4, the size the "
                       "schedule states, at one scale on both sides",
        }),
    "SP7": Sheet("merk", "Merk SP7 - MERK.pdf"),
    "B50": Sheet("merk", "Merk B50 - MERK.pdf"),
    "B34": Sheet("merk", "Merk B34 - MERK.pdf"),
    # The sheets where plates are still not placed along the member. Each of
    # these keeps the right number of instances and pads the ones it cannot
    # place at the datum, which is why the status matters more than the
    # coordinates: UNRESOLVED_ALONG_MEMBER is the reader saying so, not a
    # reading of (0, 0, 0). Recorded as they stand, defect included, so that
    # fixing them arrives here as a reviewable diff.
    "B35": Sheet(
        "merk", "Merk B35 - MERK.pdf",
        known_open={"placement": "2 plates UNRESOLVED_ALONG_MEMBER (F13, F59)"}),
    "C11": Sheet(
        "merk", "Merk C11 - MERK.pdf",
        known_open={"placement": "3 plates UNRESOLVED_ALONG_MEMBER "
                                 "(F16, F50, P16)"}),
    "B32": Sheet(
        "merk", "Merk B32 - MERK.pdf",
        known_open={"placement": "6 plates UNRESOLVED_ALONG_MEMBER "
                                 "(F13, F3, F4, F60, F62, F64)"}),
    "B38": Sheet(
        "merk", "Merk B38 - MERK.pdf",
        known_open={"placement": "4 plates UNRESOLVED_ALONG_MEMBER "
                                 "(F13, F3, F4, F58)"}),
    "C10": Sheet(
        "merk", "Merk C10 - MERK.pdf",
        known_open={"placement": "3 plates UNRESOLVED_ALONG_MEMBER "
                                 "(F17, F29, F7)"}),
    "B26": Sheet(
        "merk", "Merk B26 - MERK.pdf",
        known_open={
            "placement": "4 plates UNRESOLVED_ALONG_MEMBER (F13, F59, F60, SP4)",
            # Found by recording this sheet. The schedule reader takes two rows
            # that are not parts: the column heading Pos, whose "designation"
            # is the heading PROFIEL, and the finish note "conservering:",
            # whose designation is the heading FINISH. Both come out typed
            # SECONDARY_MEMBER with no quantity and no length, and no other
            # sheet in this set does it - so it is a B26 reading fault, not a
            # convention. It also drags the real member, B26 itself, out of
            # MAIN_MEMBER and into SECONDARY_MEMBER.
            "schedule": "two schedule heading rows are read as parts - 'Pos' "
                        "(PROFIEL) and 'conservering:' (FINISH) - and the real "
                        "member is typed SECONDARY_MEMBER as a result",
        }),
}


def dumps(obj) -> str:
    """JSON with every list of scalars kept on one line.

    The diff is what this file is for, and ``json.dumps(indent=2)`` spreads one
    hole's four numbers over six lines - so a sheet with two hundred holes
    becomes twelve hundred lines of brackets that nobody will read. One row per
    hole, per instance, per cut is the form a reviewer can actually scan.
    """
    def render(v, pad: str) -> str:
        inner = pad + "  "
        if isinstance(v, dict):
            if not v:
                return "{}"
            body = ",\n".join(f'{inner}{json.dumps(k, ensure_ascii=False)}: '
                              f'{render(x, inner)}' for k, x in v.items())
            return "{\n" + body + "\n" + pad + "}"
        if isinstance(v, (list, tuple)):
            if not v:
                return "[]"
            if all(x is None or isinstance(x, (str, int, float, bool)) for x in v):
                return json.dumps(list(v), ensure_ascii=False)
            body = ",\n".join(inner + render(x, inner) for x in v)
            return "[\n" + body + "\n" + pad + "]"
        return json.dumps(v, ensure_ascii=False)

    return render(obj, "") + "\n"


def drawing_for(pattern: str) -> Path | None:
    for root in SEARCH:
        try:
            hits = sorted(root.glob(pattern))
        except OSError:
            continue
        if hits:
            return hits[0]
    return None


def _r(v, places: int = 1):
    return None if v is None else round(float(v), places)


def _part_entry(part) -> dict:
    """One part, in the terms a reviewer would check it in."""
    f = part.features

    cuts = [
        {"end": c.end, "corner": c.corner, "face": c.face,
         # A chamfer and a radius are different operations in the shop, so a
         # reading that swaps one for the other has to fail here.
         "kind": c.kind, "radius_mm": _r(c.radius_mm),
         "along_mm": _r(c.along_mm), "across_mm": _r(c.across_mm)}
        for c in (f.corner_cuts or [])
    ]
    cuts.sort(key=lambda c: (c["face"] or "", c["end"], c["corner"],
                             c["along_mm"] or 0.0))

    # Position and face, not just a count. A count alone passes while every
    # hole slides down the member together, which is precisely the failure the
    # NC1 cross-check caught on B22.
    # An unplaced hole has no coordinate at all, and a null does not sort
    # against a float - so order on a key that treats "not read" as its own
    # value. Keeping those rows rather than dropping them is the point: a hole
    # the reader found but could not place is a fact about the sheet.
    holes = sorted(
        ([h.face or "?", _r(h.x_mm), _r(h.y_mm), _r(h.diameter_mm)]
         for h in (f.holes or [])),
        key=lambda h: (h[0], *(float("-inf") if v is None else v for v in h[1:])),
    )
    faces: dict[str, int] = {}
    for h in f.holes or []:
        faces[h.face or "?"] = faces.get(h.face or "?", 0) + 1

    ends = sorted(
        ({"end": e.end, "angle_deg": _r(e.angle_deg, 2),
          "x_at_centre": _r(e.x_at_centre)}
         for e in (f.end_cuts or [])),
        key=lambda e: (e["end"], e["x_at_centre"] or 0.0),
    )

    return {
        # The designation is the profile's, not the part's - it is what the
        # sheet prints beside the mark, and it is the field that says a
        # reading has changed shape rather than just moved.
        "designation": part.profile.designation if part.profile else None,
        "part_type": part.part_type,
        "quantity": part.quantity_per_assembly,
        "length_mm": _r(part.manufacturing_length_mm, 2),
        "holes": len(f.holes or []),
        "hole_faces": sorted(faces.items()),
        "hole_positions": holes,
        "contours": sorted(
            {c.contour_id.rsplit("-", 1)[-1]: len(c.points or [])
             for c in (f.contours or [])}.items()),
        "corner_cuts": cuts,
        "end_cuts": ends,
        "copes": len(f.cope_features or []),
        "notches": sorted(
            [n.edge, _r(n.start_mm), _r(n.length_mm), _r(n.depth_mm)]
            for n in (f.notch_features or [])),
        # Where each physical instance of this schedule row ended up. A plate
        # left at the origin reads as (0, 0, 0) here, which is what a collapsed
        # instance looks like and why the figures are recorded rather than the
        # count alone.
        "placement_status": part.placement_status,
        "instances": sorted(
            [_r(x), _r(y), _r(z)] for (x, y, z) in (part.instance_placements or [])
        ),
    }


def _assemblies(sheet_id: str, pdf: Path, family: str):
    """The assemblies on the sheet, whichever front door reads this family."""
    import pymupdf

    if family == "eltel":
        from src import eltel_sheet

        assembly, _report = eltel_sheet.build(pymupdf.open(pdf)[0], sheet_id)
        return [assembly]

    if family == "merk":
        from src.pipeline import run

        project, _diag = run(pdf, schema="IFC2X3")
        return [a for sh in project.sheets for a in sh.assemblies]

    raise ValueError(f"unknown drawing family {family!r}")


def read(sheet_id: str, pdf: Path, sheet: Sheet | None = None) -> dict:
    sheet = sheet or SHEETS[sheet_id]
    assemblies = _assemblies(sheet_id, pdf, sheet.family)

    parts: dict[str, dict] = {}
    for assembly in assemblies:
        for part in assembly.parts:
            entry = _part_entry(part)
            # A mark can appear twice on one sheet; keep the richer reading
            # rather than letting the second overwrite the first.
            prev = parts.get(part.part_mark)
            if prev is None or _richness(entry) > _richness(prev):
                parts[part.part_mark] = entry

    out = {
        "schema": SCHEMA,
        "sheet": sheet_id,
        "family": sheet.family,
        "source": pdf.name,
        "source_sha256": hashlib.sha256(pdf.read_bytes()).hexdigest(),
        "totals": {
            "parts": len(parts),
            "holes": sum(p["holes"] for p in parts.values()),
            "outlines": sum(1 for p in parts.values() if p["contours"]),
            "corner_cuts": sum(len(p["corner_cuts"]) for p in parts.values()),
            "end_cuts": sum(len(p["end_cuts"]) for p in parts.values()),
            "notches": sum(len(p["notches"]) for p in parts.values()),
            "instances": sum(len(p["instances"]) for p in parts.values()),
            "unresolved_placements": sum(
                1 for p in parts.values()
                if str(p["placement_status"]).startswith("UNRESOLVED")),
        },
        # The envelope the sheet itself states, kept beside the parts that have
        # to add up to it.
        "assemblies": sorted(
            {a.assembly_mark: {"quantity": a.quantity,
                               "overall_length_mm": _r(a.overall_length_mm, 2),
                               "parts": len(a.parts)}
             for a in assemblies}.items()),
        "parts": dict(sorted(parts.items())),
    }
    if sheet.corroborated:
        out["corroborated"] = sheet.corroborated
    if sheet.known_open:
        out["known_open"] = sheet.known_open
    return out


def _richness(entry: dict) -> tuple:
    return (len(entry["corner_cuts"]), entry["holes"], len(entry["contours"]),
            len(entry["instances"]))


def _near(a, b, tol: float) -> bool:
    if a is None or b is None:
        return a is b
    return abs(float(a) - float(b)) <= tol


def _coords(label: str, want: list, got: list, tol: float, cap: int = 3) -> list[str]:
    """Compare two lists of rounded coordinates, reporting at most ``cap``.

    A rule change that shifts a datum moves every hole on the sheet at once.
    Printing two hundred near-identical lines buries the one fact a reviewer
    needs, which is how many moved and by roughly how much.
    """
    if len(want) != len(got):
        return [f"{label}: expected {len(want)}, read {len(got)}"]
    bad = [(w, g) for w, g in zip(want, got)
           if not all(_near(a, b, tol) if isinstance(a, (int, float)) or a is None
                      else a == b
                      for a, b in zip(w, g))]
    if not bad:
        return []
    out = [f"{label}: {len(bad)} of {len(want)} differ by more than {tol} mm"]
    for w, g in bad[:cap]:
        out.append(f"    expected {w}, read {g}")
    if len(bad) > cap:
        out.append(f"    ... and {len(bad) - cap} more")
    return out


def differences(want: dict, got: dict, tol_mm: float = 0.3) -> list[str]:
    """Where the two readings part company, in words a reviewer can act on."""
    out: list[str] = []
    if want.get("source_sha256") != got.get("source_sha256"):
        return ["the drawing itself has changed, so the expectations do not "
                "apply to it - regenerate them and review the diff"]
    if want.get("schema") != got.get("schema"):
        return [f"recorded in {want.get('schema')}, this tool writes "
                f"{got.get('schema')} - regenerate them"]

    for key, a in want["totals"].items():
        b = got["totals"].get(key)
        if a != b:
            out.append(f"totals.{key}: expected {a}, read {b}")

    wa = {m: v for m, v in want.get("assemblies") or []}
    ga = {m: v for m, v in got.get("assemblies") or []}
    for mark, a in wa.items():
        b = ga.get(mark)
        if b is None:
            out.append(f"assembly {mark}: the reader no longer finds it")
            continue
        if a.get("quantity") != b.get("quantity") or a.get("parts") != b.get("parts"):
            out.append(f"assembly {mark}: expected {a}, read {b}")
        elif not _near(a.get("overall_length_mm"), b.get("overall_length_mm"), tol_mm):
            out.append(f"assembly {mark}.overall_length_mm: expected "
                       f"{a['overall_length_mm']}, read {b['overall_length_mm']}")

    for mark, a in want["parts"].items():
        b = got["parts"].get(mark)
        if b is None:
            out.append(f"{mark}: the reader no longer finds this part")
            continue
        for key in ("designation", "part_type", "quantity", "holes", "copes",
                    "placement_status"):
            if a.get(key) != b.get(key):
                out.append(f"{mark}.{key}: expected {a.get(key)!r}, read {b.get(key)!r}")
        for key in ("contours", "hole_faces", "notches"):
            av = [list(x) for x in a.get(key) or []]
            bv = [list(x) for x in b.get(key) or []]
            if av != bv:
                out.append(f"{mark}.{key}: expected {av!r}, read {bv!r}")
        if not _near(a.get("length_mm"), b.get("length_mm"), tol_mm):
            out.append(f"{mark}.length_mm: expected {a.get('length_mm')}, "
                       f"read {b.get('length_mm')} (over {tol_mm} mm)")

        out += _coords(f"{mark}.hole_positions",
                       a.get("hole_positions") or [], b.get("hole_positions") or [],
                       tol_mm)
        out += _coords(f"{mark}.instances",
                       a.get("instances") or [], b.get("instances") or [], tol_mm)

        ca, cb = a.get("corner_cuts") or [], b.get("corner_cuts") or []
        if len(ca) != len(cb):
            out.append(f"{mark}: expected {len(ca)} corner cuts, read {len(cb)}")
        else:
            for x, y in zip(ca, cb):
                for key in ("end", "corner", "face", "kind"):
                    if x[key] != y[key]:
                        out.append(f"{mark} cut {key}: expected {x[key]}, read {y[key]}")
                for key in ("along_mm", "across_mm", "radius_mm"):
                    if not _near(x[key], y[key], tol_mm):
                        out.append(f"{mark} cut {key}: expected {x[key]}, "
                                   f"read {y[key]} (over {tol_mm} mm)")

        ea, eb = a.get("end_cuts") or [], b.get("end_cuts") or []
        if len(ea) != len(eb):
            out.append(f"{mark}: expected {len(ea)} end cuts, read {len(eb)}")
        else:
            for x, y in zip(ea, eb):
                if x["end"] != y["end"]:
                    out.append(f"{mark} end cut: expected {x['end']}, read {y['end']}")
                if not _near(x["angle_deg"], y["angle_deg"], 0.05):
                    out.append(f"{mark} end cut angle_deg: expected "
                               f"{x['angle_deg']}, read {y['angle_deg']}")
                if not _near(x["x_at_centre"], y["x_at_centre"], tol_mm):
                    out.append(f"{mark} end cut x_at_centre: expected "
                               f"{x['x_at_centre']}, read {y['x_at_centre']}")

    for mark in got["parts"]:
        if mark not in want["parts"]:
            out.append(f"{mark}: a part the expectations do not know about")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("sheets", nargs="*", metavar="SHEET",
                    help="sheet ids to act on (default: all of them)")
    ap.add_argument("--update", action="store_true",
                    help="rewrite the expectation files from the current reader")
    ap.add_argument("--check", action="store_true", help="compare and report")
    args = ap.parse_args(argv)
    if not (args.update or args.check):
        args.check = True

    wanted = args.sheets or list(SHEETS)
    unknown = [s for s in wanted if s not in SHEETS]
    if unknown:
        print(f"unknown sheet(s): {', '.join(unknown)}")
        print(f"known: {', '.join(SHEETS)}")
        return 2

    DIR.mkdir(parents=True, exist_ok=True)
    bad = 0
    for sheet_id in wanted:
        sheet = SHEETS[sheet_id]
        pdf = drawing_for(sheet.pattern)
        if pdf is None:
            print(f"{sheet_id}: drawing not found ({sheet.pattern}) - skipped")
            continue
        got = read(sheet_id, pdf, sheet)
        path = DIR / f"{sheet_id}.json"
        if args.update:
            path.write_text(dumps(got), encoding="utf-8")
            t = got["totals"]
            print(f"{sheet_id:9} wrote {path.name:16} {t['parts']:3} parts, "
                  f"{t['holes']:4} holes, {t['outlines']:3} outlines, "
                  f"{t['instances']:3} instances, {t['corner_cuts']} corner cuts, "
                  f"{t['end_cuts']} end cuts")
            continue
        if not path.is_file():
            print(f"{sheet_id}: no expectations yet - run with --update")
            bad += 1
            continue
        want = json.loads(path.read_text(encoding="utf-8"))
        diffs = differences(want, got)
        if diffs:
            bad += 1
            print(f"{sheet_id}: {len(diffs)} difference(s)")
            for d in diffs:
                print(f"    {d}")
        else:
            print(f"{sheet_id}: matches")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
