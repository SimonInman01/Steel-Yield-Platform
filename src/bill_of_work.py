"""Bill of work: the quantities a price is built from (requirement OR4).

One row per part, with steel weight, cut length, paint area, holes, cuts and
release state, then per assembly the weld runs by size and the bought-in
items. A job summary totals tonnage by grade and profile family and counts
the work by kind.

The export carries quantities, never prices: rates belong to the estimating
system. What it does carry is how each quantity is known. A blocked part is
in the bill and marked, not left out, so a quote is never silently short of
steel; a weld whose length the drawing leaves to the joint is counted as a
joint with no length, not as nothing.

CSV, semicolon-separated like ``batch_summary.csv``, so a spreadsheet in a
comma-decimal locale opens it in columns.
"""

from __future__ import annotations

import csv
import math
from collections import Counter, defaultdict
from pathlib import Path

COLUMNS = [
    "drawing", "assembly", "line", "mark", "description",
    "qty_per_assembly", "assemblies", "qty_total",
    "profile", "family", "dstv_code", "grade",
    "length_mm", "width_mm", "thickness_mm", "material_t_mm", "kg_per_m",
    "kg_each", "kg_total", "weight_basis",
    "paint_m2_each", "paint_m2_total",
    "holes_by_diameter", "holes_total", "slots_total",
    "copes_notches_total", "skew_mitre_cuts_total", "end_cuts_total",
    "plate_cut_perimeter_mm_total", "cut_basis",
    "weld_size", "weld_mm", "weld_joints_unmeasured",
    "release", "open_issues",
]

#: Reasons every part carries until a person signs it off. Listing them on
#: every row hides the ones that matter to a price.
ROUTINE = ("REVIEWER_APPROVAL_NOT_RECORDED", "DRAWING_STATUS_UNKNOWN",
           "DRAWING_REVISION_UNKNOWN",
           # Where a part sits and which way it faces matter to NC, not to
           # how much steel, cutting and welding it takes.
           "MEMBER_DATUM_CONVENTION_UNRESOLVED", "PROFILE_ROTATION_UNRESOLVED",
           "PART_PLACEMENT")


def _n(v, nd=1):
    return None if v is None else round(float(v), nd)


def _dims(part):
    """(length, width, thickness) as the part states them."""
    prof = part.profile
    t = part.thickness_mm or (prof.thickness_mm if prof else None)
    return part.manufacturing_length_mm, part.width_mm, t


def paint_m2(part) -> tuple[float | None, str]:
    """Outside surface of one piece, m², and how it was worked out.

    Sections are taken flat-sided, fillets and ends ignored, which is how
    a coating estimate is usually made; plates are both faces and edges.
    """
    L, W, t = _dims(part)
    prof = part.profile
    code = (prof.dstv_code or "").upper() if prof else ""
    if part.part_type == "PLATE" or code == "B":
        if L and W and t:
            return (2 * L * W + 2 * (L + W) * t) / 1e6, "PLATE_FACES_AND_EDGES"
        return None, "PLATE_SIZE_UNKNOWN"
    if not (prof and L):
        return None, "PROFILE_OR_LENGTH_UNKNOWN"
    h, b, tw = prof.depth_mm, prof.width_mm, prof.web_thickness_mm
    if code in ("I", "U") and h and b:
        per = 2 * h + 4 * b - 2 * (tw or 0)
    elif code == "L" and h and b:
        per = 2 * (h + b)
    elif code == "M" and h and b:
        per = 2 * (h + b)               # outside only: tubes are sealed
    elif code == "RO" and h:
        per = math.pi * h
    else:
        return None, "PROFILE_GEOMETRY_UNKNOWN"
    return per * L / 1e6, "SECTION_PERIMETER_FILLETS_IGNORED"


def _material_t(part) -> float | None:
    """The thickness a drill or burner goes through: the plate, the web of
    an I or channel, the leg of an angle, the wall of a tube."""
    prof = part.profile
    if part.part_type == "PLATE" or (prof and prof.dstv_code == "B"):
        return part.thickness_mm or (prof.thickness_mm if prof else None)
    if not prof:
        return None
    return prof.web_thickness_mm or prof.thickness_mm or prof.flange_thickness_mm


def _perimeter(points) -> float:
    return sum(math.dist(a, b) for a, b in zip(points, points[1:]))


def part_row(drawing: str, asm, part) -> dict:
    prof, mat = part.profile, part.material
    q = part.quantity_per_assembly or 1
    n_asm = asm.quantity or 1
    total = q * n_asm
    L, W, t = _dims(part)

    if part.mass_kg is not None:
        kg, basis = part.mass_kg, "STATED"
    elif part.mass_kg_computed is not None:
        kg, basis = part.mass_kg_computed, "COMPUTED_FROM_STATED_SIZE"
    else:
        kg, basis = None, "UNKNOWN"
    if prof is not None and not prof.resolved and kg is not None:
        basis += "_PROFILE_UNRESOLVED"

    area, _how = paint_m2(part)

    feats = part.features
    holes = [h for h in feats.holes if not getattr(h, "slot_length_mm", None)]
    slots = [h for h in feats.holes if getattr(h, "slot_length_mm", None)]
    by_d = Counter(_n(h.diameter_mm, 1) for h in holes)
    holes_txt = "|".join(f"{d:g}x{c}" if d is not None else f"?x{c}"
                         for d, c in sorted(by_d.items(), key=lambda kv: (kv[0] is None, kv[0] or 0)))
    # Readers either count cuts or list them; take whichever says more, so
    # the same cope is not counted twice.
    copes = max(feats.copes, len(feats.cope_features)) \
        + max(feats.notches, len(feats.notch_features)) + len(feats.corner_cuts)
    mitres = feats.mitres

    is_plate = part.part_type == "PLATE" or (prof and (prof.dstv_code or "") == "B")
    perim, cut_basis = None, ""
    if is_plate:
        outer = next((c for c in feats.contours if c.is_outer and c.points), None)
        if outer is not None:
            perim = _perimeter(outer.points) + sum(
                _perimeter(c.points) for c in feats.contours if not c.is_outer and c.points)
            cut_basis = outer.status if outer.status.startswith("STATED") else "DRAWN_OUTLINE"
        elif L and W:
            perim, cut_basis = 2 * (L + W), "STATED_BLANK"
    end_cuts = None if is_plate else 2 * total

    issues = [r for r in part.nc_block_reasons if not r.startswith(ROUTINE)]
    if not (mat and mat.grade):
        issues.insert(0, "MATERIAL_GRADE_NOT_STATED")
    return {
        "drawing": drawing, "assembly": asm.assembly_mark, "line": "PART",
        "mark": part.part_mark,
        "description": (prof.raw_text if prof and prof.raw_text else
                        prof.designation if prof else ""),
        "qty_per_assembly": q, "assemblies": n_asm, "qty_total": total,
        "profile": prof.designation if prof else "",
        "family": prof.family if prof else "",
        "dstv_code": prof.dstv_code if prof else "",
        "grade": mat.grade if mat and mat.grade else "NOT_STATED",
        "length_mm": _n(L), "width_mm": _n(W), "thickness_mm": _n(t),
        "material_t_mm": _n(_material_t(part)),
        "kg_per_m": _n(prof.mass_per_m if prof and prof.mass_per_m else
                       (kg / L * 1000 if kg and L else None), 2),
        "kg_each": _n(kg, 2), "kg_total": _n(kg * total, 2) if kg is not None else None,
        "weight_basis": basis,
        "paint_m2_each": _n(area, 3),
        "paint_m2_total": _n(area * total, 3) if area is not None else None,
        "holes_by_diameter": holes_txt, "holes_total": len(holes) * total,
        "slots_total": len(slots) * total,
        "copes_notches_total": copes * total, "skew_mitre_cuts_total": mitres * total,
        "end_cuts_total": end_cuts,
        "plate_cut_perimeter_mm_total": _n(perim * total, 0) if perim else None,
        "cut_basis": cut_basis,
        "release": part.release_state.value,
        "open_issues": " | ".join(issues),
    }


def weld_rows(drawing: str, asm) -> list[dict]:
    """Weld runs per size: measured length, and joints whose length the
    drawing leaves to the joint itself."""
    by: dict[str, dict] = defaultdict(lambda: {"mm": 0.0, "unmeasured": 0, "n": 0})
    for w in asm.welds:
        size = f"a{w.throat_a_mm:g}" if w.throat_a_mm else "a?"
        kind = (w.weld_type or "").upper()
        key = size if kind in ("", "FILLET", "UNKNOWN") else f"{kind} {size}"
        g = by[key]
        g["n"] += 1
        if w.length_mm is not None:
            g["mm"] += w.length_mm * (w.count or 1)
        else:
            g["unmeasured"] += w.count or 1
    n_asm = asm.quantity or 1
    out = []
    for size in sorted(by, key=lambda s: (len(s), s)):
        g = by[size]
        out.append({
            "drawing": drawing, "assembly": asm.assembly_mark, "line": "WELD",
            "mark": "", "description": f"{g['n']} weld callout(s)",
            "assemblies": n_asm, "weld_size": size,
            "weld_mm": round(g["mm"] * n_asm, 1),
            "weld_joints_unmeasured": g["unmeasured"] * n_asm,
            "open_issues": ("WELD_FULL_JOINT_LENGTH_NOT_PRINTED: length comes from the "
                            "joint geometry" if g["unmeasured"] else ""),
        })
    return out


def assembly_rows(drawing: str, asm, diag: dict | None) -> list[dict]:
    """Welds of one assembly, then - given ``diag`` - the reading's own
    job-level lines (bought-in items, unassigned holes). Pass ``diag`` for
    one assembly only, or those lines are counted once per assembly."""
    diag = diag or {}
    rows = weld_rows(drawing, asm)
    n_asm = asm.quantity or 1
    for item in diag.get("bought_in", []):
        rows.append({
            "drawing": drawing, "assembly": asm.assembly_mark, "line": "BOUGHT_IN",
            "mark": item.get("material_no") or "", "description": item["description"],
            "qty_per_assembly": item["qty"], "assemblies": n_asm,
            "qty_total": item["qty"] * n_asm,
            "open_issues": "not steel: listed for the order, not weighed",
        })
    rings = diag.get("hole_rings") or []
    if rings:
        by_d = Counter(r.get("diameter_mm") for r in rings)
        rows.append({
            "drawing": drawing, "assembly": asm.assembly_mark, "line": "HOLES_SEEN",
            "description": "hole outlines drawn on the assembly sheet",
            "holes_by_diameter": "|".join(
                f"{d:g}x{c}" if d is not None else f"?x{c}"
                for d, c in sorted(by_d.items(), key=lambda kv: (kv[0] is None, kv[0] or 0))),
            "holes_total": len(rings),
            "open_issues": "HOLES_NOT_ASSIGNED_TO_PARTS: counts drawn outlines, and a "
                           "hole shown in two views is counted twice. Take the part's "
                           "own drawing for the hole count",
        })
    return rows


def rows_for(project, diag: dict | None = None, drawing: str | None = None) -> list[dict]:
    out = []
    for sheet in project.sheets:
        name = drawing or (sheet.provenance.drawing_number if sheet.provenance else None) \
            or sheet.sheet_id
        for i, asm in enumerate(sheet.assemblies):
            for part in asm.parts:
                out.append(part_row(name, asm, part))
            out.extend(assembly_rows(name, asm, diag if i == 0 else None))
        diag = None                      # job-level lines once per project
    # Semicolons are the column separator; keep them out of the text.
    return [{c: ("" if r.get(c) is None else
                 str(r.get(c, "")).replace(";", ",") if isinstance(r.get(c), str) else r.get(c))
             for c in COLUMNS} for r in out]


def summary(rows: list[dict]) -> list[dict]:
    """Job totals: tonnage by grade and by family, work by kind, and what
    is still open. Rows of ``group;key;value;unit;note``."""
    def f(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    parts = [r for r in rows if r["line"] == "PART"]
    out = []
    for key, label in (("grade", "tonnage_by_grade"), ("family", "tonnage_by_family")):
        tot: dict[str, float] = defaultdict(float)
        for r in parts:
            kg = f(r["kg_total"])
            if kg is not None:
                tot[r[key] or "?"] += kg
        for k in sorted(tot):
            out.append({"group": label, "key": k, "value": round(tot[k] / 1000, 4), "unit": "t"})

    no_kg = [r for r in parts if f(r["kg_total"]) is None]
    steel = sum(f(r["kg_total"]) or 0 for r in parts)
    out.append({"group": "steel", "key": "total", "value": round(steel / 1000, 4), "unit": "t",
                "note": f"{len(no_kg)} part line(s) without a weight" if no_kg else ""})
    out.append({"group": "steel", "key": "pieces", "value":
                sum(int(f(r["qty_total"]) or 0) for r in parts), "unit": "count"})
    for col, key, unit in (("paint_m2_total", "paint_area", "m2"),
                           ("holes_total", "holes_in_parts", "count"),
                           ("slots_total", "slots", "count"),
                           ("copes_notches_total", "copes_notches", "count"),
                           ("skew_mitre_cuts_total", "skew_mitre_cuts", "count"),
                           ("end_cuts_total", "section_end_cuts", "count"),
                           ("plate_cut_perimeter_mm_total", "plate_cut_perimeter", "mm")):
        out.append({"group": "work", "key": key,
                    "value": round(sum(f(r[col]) or 0 for r in parts), 3), "unit": unit})

    welds = [r for r in rows if r["line"] == "WELD"]
    by: dict[str, list[float]] = defaultdict(lambda: [0.0, 0])
    for r in welds:
        by[r["weld_size"]][0] += f(r["weld_mm"]) or 0
        by[r["weld_size"]][1] += int(f(r["weld_joints_unmeasured"]) or 0)
    for size in sorted(by, key=lambda s: (len(s), s)):
        mm, joints = by[size]
        out.append({"group": "weld_by_size", "key": size, "value": round(mm, 1), "unit": "mm",
                    "note": f"plus {joints} full-length joint(s) not measured" if joints else ""})

    out.append({"group": "open", "key": "parts_not_released",
                "value": sum(1 for r in parts if r["release"] != "APPROVED_FOR_NC"),
                "unit": "lines", "note": "included in the totals above, not left out"})
    out.append({"group": "open", "key": "bought_in_lines",
                "value": sum(1 for r in rows if r["line"] == "BOUGHT_IN"), "unit": "lines"})
    seen = sum(int(f(r["holes_total"]) or 0) for r in rows if r["line"] == "HOLES_SEEN")
    if seen:
        out.append({"group": "open", "key": "hole_outlines_not_assigned", "value": seen,
                    "unit": "count", "note": "drawn on assembly views, may repeat across views"})
    return out


SUMMARY_COLUMNS = ["group", "key", "value", "unit", "note"]


def write(rows: list[dict], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS, delimiter=";")
        w.writeheader()
        w.writerows(rows)
    return path


def write_summary(rows: list[dict], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=SUMMARY_COLUMNS, delimiter=";")
        w.writeheader()
        for r in summary(rows):
            w.writerow({c: r.get(c, "") for c in SUMMARY_COLUMNS})
    return path


def read(path: Path) -> list[dict]:
    with Path(path).open(newline="", encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh, delimiter=";"))
