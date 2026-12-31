"""The zonal-interpreter spec's Unified Intermediate Schema, written per sheet.

The converter's own files (Fabrication_Features.json, Evidence_and_Validation
.json) say more than this - every figure's chain, every refusal - but a tool
built to the spec reads this shape, so it is written beside them:

    header         drawing_no, assembly_mark, default_grade, default_hole_dia
    main_member    mark, profile, dstv_code, grade, length_mm, segments
    features       id, kind (HOLE | SLOT | COPE | SKEW_CUT | CUTOUT),
                   source_view, face, x_true, y_true, geometry, status
    parts          secondary parts (plates) with their insertion and size

Nothing in it is new: it is the same reading, in the spec's words. A feature
the drawing does not prove carries its status, so a consumer cannot take a
drawn-only figure for a printed one.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path


def _segments(report: dict | None, kind: str) -> list[dict]:
    """Pieces of a broken front view, as x_drawn (page) and x_true (mm)."""
    if not report:
        return []
    views = report.get("views") or []
    front = next((v for v in views if (v.get("kind") or v.get("name")) in ("FRONT",)), None)
    if not front or "breaks" not in front:
        return []
    if front.get("segments"):
        return front["segments"]
    x0, x1 = front.get("x", (None, None))
    if x0 is None:
        return []
    edges = [x0] + [(b[0] + b[1]) / 2 for b in front["breaks"]] + [x1]
    return [{"id": i, "x_drawn": [round(a, 2), round(b, 2)]} for i, (a, b) in enumerate(zip(edges, edges[1:]))]


def unified(project, report: dict | None = None, kind: str = "") -> dict:
    sheet = project.sheets[0]
    prov = sheet.provenance
    asm = sheet.assemblies[0]
    main = next((p for p in asm.parts if p.part_type == "MAIN_MEMBER"), asm.parts[0])
    holes = [h for p in asm.parts for h in p.features.holes]
    dias = Counter(round(h.diameter_mm, 1) for h in holes if h.diameter_mm)
    out = {
        "header": {
            "drawing_no": prov.drawing_number,
            "revision": prov.drawing_revision,
            "status": prov.drawing_status,
            "assembly_mark": asm.assembly_mark,
            "default_grade": main.material.grade if main.material else None,
            "default_hole_dia": dias.most_common(1)[0][0] if dias else None,
            "source_file": prov.source_file,
            "units": "mm",
        },
        "main_member": {
            "mark": main.part_mark,
            "profile": main.profile.designation if main.profile else None,
            "dstv_code": main.profile.dstv_code if main.profile else None,
            "grade": main.material.grade if main.material else None,
            "length_mm": main.manufacturing_length_mm,
            "segments": _segments(report, kind),
        },
        "features": [],
        "parts": [],
    }
    n = 0
    for p in asm.parts:
        is_main = p is main
        for h in p.features.holes:
            n += 1
            geo = {"diameter": h.diameter_mm}
            if h.kind == "SLOT":
                geo.update({"slot_length": h.slot_length_mm, "slot_axis": h.slot_axis})
            out["features"].append({
                "id": f"F{n}", "part": p.part_mark,
                "kind": "SLOT" if h.kind == "SLOT" else "HOLE",
                "source_view": "ELEVATION" if (h.face or "v") == "v" else "FLANGE_VIEW",
                "face": h.face or "v",
                "x_true": h.x_mm, "y_true": h.y_mm, "geometry": geo,
                "status": h.validation_status.value,
                "proof": h.evidence.raw_value, "problem": h.block_reason,
            })
        for c in p.features.cope_features:
            n += 1
            out["features"].append({
                "id": f"F{n}", "part": p.part_mark, "kind": "COPE", "source_view": "ELEVATION",
                "face": "o" if c.flange == "TOP" else "u",
                "x_true": 0.0 if c.end == "START" else p.manufacturing_length_mm, "y_true": None,
                "geometry": {"cope_length": c.length_mm, "cope_depth": c.depth_mm,
                             "root_radius": c.radius_mm},
                "status": "VALIDATED" if c.source == "DRAWING" else "REVIEW_REQUIRED",
            })
        for c in p.features.end_cuts:
            n += 1
            nx, ny, nz = c.normal
            rake = math.degrees(math.atan2(abs(nz), abs(nx)))
            skew = math.degrees(math.atan2(abs(ny), abs(nx)))
            out["features"].append({
                "id": f"F{n}", "part": p.part_mark, "kind": "SKEW_CUT",
                "source_view": "ELEVATION+FLANGE_VIEW", "face": None,
                "x_true": c.x_at_centre, "y_true": None,
                "geometry": {"end": c.end, "plane_normal": [round(v, 6) for v in c.normal],
                             "rake_deg": round(rake, 3), "plan_skew_deg": round(skew, 3)},
                "status": "VALIDATED" if c.source == "DRAWING" else "REVIEW_REQUIRED",
                "proof": c.evidence.raw_value,
            })
        if not is_main:
            out["parts"].append({
                "mark": p.part_mark, "ifc_class": p.ifc_class,
                "profile": p.profile.designation if p.profile else None,
                "size_mm": [p.thickness_mm, p.width_mm, p.manufacturing_length_mm],
                "per_assembly": p.quantity_per_assembly,
                "insertions": [list(x) for x in (p.instance_placements or [])],
                "status": p.placement_status,
            })
    out["welds"] = [{"id": w.weld_id, "type": w.weld_type, "leg_mm": w.leg_z_mm,
                     "length_mm": w.length_mm, "source": w.source,
                     "status": w.validation_status.value} for w in asm.welds]
    return out


def write(project, report: dict | None, path: Path, kind: str = "") -> Path:
    path.write_text(json.dumps(unified(project, report, kind), indent=1, default=str), encoding="utf-8")
    return path
