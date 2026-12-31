"""The per-feature record the IFC points at but cannot hold.

``Pset_DrawingEvidence`` on every part already names an
``EvidenceJSONURI``. This writes it.

It exists because a property set is a flat list of names and values, so it can
say a part has eleven holes at five diameters but not what each hole's own
station, gauge and drawing evidence are - and a plate's holes are cut into its
profile rather than as openings, so for a plate there is not even an entity to
hang a property set on.

A reviewer correcting a part needs the second kind of fact, and needs it for
plates as much as for members. So one record per feature, keyed the way the
model keys them, carrying the ink each value was read from.
"""

from __future__ import annotations

import json
from pathlib import Path

from .fabrication_schema import FabricationProject, corner_cut_id


def _hole(h) -> dict:
    ev = h.evidence
    return {
        "feature_id": h.feature_id,
        # What shape it is, not only how big. Without this a slot arrives at
        # the viewer as a circle and is drawn as one.
        "kind": h.kind,
        "slot_length_mm": h.slot_length_mm,
        "diameter_mm": h.diameter_mm,
        "x_mm": h.x_mm,
        "y_mm": h.y_mm,
        "face": h.face,
        "coordinate_status": h.coordinate_status,
        # Which edge the gauge is measured from, and therefore which way it
        # runs. Without it the editor has to assume, and it assumed wrong:
        # a member gauge is measured up from the bottom flange and was being
        # drawn down from the top of the view.
        "datum": h.datum,
        "evidence": {
            "raw_value": ev.raw_value if ev else None,
            "page": ev.page if ev else None,
            "extraction_method": ev.extraction_method if ev else None,
            "confidence": ev.confidence if ev else None,
            # Where on the sheet this hole is drawn, in PDF points. Without it
            # the editor can show what a value is but never how it was read.
            "ink": list(ev.ink) if ev and ev.ink else None,
        },
    }


def _corner_cut(c, mark: str, n: int) -> dict:
    """A clipped corner, in the terms the drawing dimensions it in.

    Carried for the same reason a hole is: the IFC holds the cut as a property
    set, which can say a part has a 20 x 20 clip but not which end, which edge,
    or what ink it was read from - and those are exactly what a reviewer needs
    to tell a misread cut from a real one.
    """
    ev = c.evidence
    return {
        # Formed by the model, not by the editor, so a correction made against
        # this id still finds its cut when the sheet is read again.
        "cut_id": corner_cut_id(mark, c, n),
        "end": c.end,
        "corner": c.corner,
        # A chamfer is sawn, a radius is cut on a profile machine. Different
        # operations, so the editor shows and names them apart.
        "kind": c.kind,
        "radius_mm": c.radius_mm,
        "along_mm": c.along_mm,
        "across_mm": c.across_mm,
        # The reader's own word for the leg or face - "DRILLED_LEG",
        # "SECOND_LEG" - not a DSTV code. An angle is detailed once per leg and
        # the reader names the view it read, which is a weaker and truer claim
        # than naming a face of the section.
        "face": c.face,
        "source": c.source,
        "evidence": {
            "raw_value": ev.raw_value if ev else None,
            "note": ev.note if ev else None,
            "extraction_method": ev.extraction_method if ev else None,
            "ink": list(ev.ink) if ev and ev.ink else None,
        },
    }


def _end_cut(c) -> dict:
    """A raked or mitred end, as the plane it is.

    ``angle_deg`` is measured off square and is read twice over and agreed, so
    it is a solid figure. The *direction* is not: the reader forms the plane's
    normal with a fixed sign (``nz = -run``, and run is the difference of two
    sorted ordinates, so it is always positive) and never establishes which
    flange the long side is on. That is carried here as ``direction_read:
    false`` so the editor can say so instead of drawing a guess and letting it
    pass for a reading.
    """
    ev = c.evidence
    return {
        "end": c.end,
        "angle_deg": c.angle_deg,
        "x_at_centre": c.x_at_centre,
        "normal": list(c.normal),
        "source": c.source,
        "direction_read": c.source != "DRAWING",
        "evidence": {
            "raw_value": ev.raw_value if ev else None,
            "note": ev.note if ev else None,
            "extraction_method": ev.extraction_method if ev else None,
            "ink": list(ev.ink) if ev and ev.ink else None,
        },
    }


def _notch(n) -> dict:
    """A bite out of an edge, in the terms it is cut in.

    Everything runs along the edge that is bitten, so on a flange it runs
    along the member and on an end it runs across it. Carried for the same
    reason a hole is: the IFC holds it as a property set, which can say a part
    has a notch but not what ink it was read from.
    """
    ev = n.evidence
    return {
        "edge": n.edge,
        "start_mm": n.start_mm,
        "length_mm": n.length_mm,
        "depth_mm": n.depth_mm,
        "radius_mm": n.radius_mm,
        "face": n.face,
        "source": n.source,
        "evidence": {
            "raw_value": ev.raw_value if ev else None,
            "note": ev.note if ev else None,
            "ink": list(ev.ink) if ev and ev.ink else None,
        },
    }


def _part(p) -> dict:
    ev = p.evidence
    return {
        "part_mark": p.part_mark,
        "parent_mark": p.parent_mark,
        "mark_kind": p.mark_kind,
        "assembly_mark": p.assembly_mark,
        "part_type": p.part_type,
        "designation": p.profile.designation if p.profile else None,
        # The grade as the sheet states it. Checked, not trusted: a grade and
        # a thickness are each read separately and one changes what the other
        # means, so the editor confirms them together.
        "grade": p.material.grade if p.material else None,
        # The section's own dimensions, not just its name. A face view has to
        # be drawn the true width of the leg it represents: drawn nominal, a
        # gauge lands in the wrong place by eye even though its number is right.
        "profile_width_mm": p.profile.width_mm if p.profile else None,
        "profile_depth_mm": p.profile.depth_mm if p.profile else None,
        "profile_family": p.profile.family if p.profile else None,
        # The material thicknesses. A face view without them shows the outline
        # of a part and not the steel: a fabricator reads the leg or web
        # thickness off the view to know what is being cut.
        "web_thickness_mm": p.profile.web_thickness_mm if p.profile else None,
        "flange_thickness_mm": (p.profile.flange_thickness_mm
                                if p.profile else None),
        "fillet_radius_mm": p.profile.fillet_radius_mm if p.profile else None,
        "length_mm": p.manufacturing_length_mm,
        "thickness_mm": p.thickness_mm,
        "width_mm": p.width_mm,
        "quantity": p.quantity_per_assembly,
        "placement_status": p.placement_status,
        # The reader's own account of what it could not read. This is the
        # editor's worklist: a reviewer should never have to hunt for the
        # problems, because the reader already knows what they are.
        "validation_messages": list(p.validation_messages),
        "evidence": {
            "raw_value": ev.raw_value if ev else None,
            "ink": list(ev.ink) if ev and ev.ink else None,
        },
        "holes": [_hole(h) for h in p.features.holes],
        "end_cuts": [_end_cut(c) for c in p.features.end_cuts],
        "notches": [_notch(n) for n in p.features.notch_features],
        "corner_cuts": [_corner_cut(c, p.part_mark, n)
                        for n, c in enumerate(p.features.corner_cuts, 1)],
        "bends": [
            {"bend_id": b.bend_id, "at_mm": b.at_mm,
             "angle_deg": b.angle_deg, "along": b.along,
             "leg_mm": list(b.leg_mm or []),
             "developed_mm": b.developed_mm,
             "evidence": b.evidence.raw_value if b.evidence else None}
            for b in p.features.bend_features
        ],
        "contours": [
            {"contour_id": c.contour_id, "status": c.status,
             "area_mm2": c.area_mm2, "points": [list(pt) for pt in c.points]}
            for c in p.features.contours
        ],
    }


def _detail(d: dict) -> dict:
    """A plate detail drawn on the sheet, matched to a part or not.

    Carried here because a plate whose detail did not match cannot be resolved
    without seeing what *is* drawn. The reviewer's question is "is one of these
    yours?", and that question cannot be asked from the model alone.
    """
    return {"width_mm": d["width_mm"], "height_mm": d["height_mm"],
            "holes": len(d["holes"]),
            "ink": [d["x0"], d["y0"], d["x1"], d["y1"]]}


def build(project: FabricationProject, details=None) -> dict:
    return {
        "format": "LogicSteel fabrication feature evidence",
        "version": "0.1",
        "sheets": [
            {
                "sheet_id": s.sheet_id,
                "source_file": s.provenance.source_file,
                "source_path": s.provenance.source_path,
                "sha256": s.provenance.sha256,
                "plate_details": [_detail(d) for d in (details or [])],
                "assemblies": [
                    {"assembly_mark": a.assembly_mark,
                     "parts": [_part(p) for p in a.parts]}
                    for a in s.assemblies
                ],
            }
            for s in project.sheets
        ],
    }


def write(project: FabricationProject, ifc_path: str | Path,
          details=None) -> Path:
    """Write the sidecar beside its IFC, named as the IFC says it is."""
    ifc_path = Path(ifc_path)
    sheet = project.sheets[0]
    out = ifc_path.parent / f"{sheet.provenance.source_file}.Fabrication_Features.json"
    out.write_text(json.dumps(build(project, details), indent=1, ensure_ascii=False),
                   encoding="utf-8")
    return out
