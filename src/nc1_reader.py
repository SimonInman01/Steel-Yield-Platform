"""Read DSTV NC1 files into the fabrication model.

Where ``authority_sources`` uses an NC1 to *audit* a drawing, this reads a
set of NC1 files as the job itself: one part per file, with the section, the
holes and slots, the outlines and the end cuts the file states. Everything
downstream - IFC, NC1 out, the bill of work - then runs from it exactly as it
does from a drawing.

What an NC1 says, and does not:

* **It is a machine file, so its geometry is read, not inferred.** Holes are
  stamped ``AUTHORITATIVE_DSTV_NC1`` and validated. Release still needs a
  named reviewer: a file being machine-readable is not an approval.
* **It has no assembly.** Parts are listed loose under the order number,
  which is the only grouping the format carries. Welds are not in NC1.
* **It gives one count per mark for the job.** Each mark is modelled once on
  a viewing rack and carries that count; the bill of work multiplies through.

ST header, positionally: order, drawing, phase, piece, grade, quantity,
profile, profile code, then length, height, flange width, flange thickness,
web thickness, radius, weight per metre, paint area per metre, and the web
and flange cut angles at each end. For a plate (code ``B``) the height is the
plate's width, the flange width its thickness, and the weight is per square
metre.
"""

from __future__ import annotations

import re
from pathlib import Path

from .authority_sources import FACE_NAMES, NcContour, NcPart, derive_end_cuts
from .fabrication_schema import (Assembly, Contour, DrawingSheet, EndCut,
                                 FabricationProject, Hole, MaterialDef, Part,
                                 ProfileDef, Provenance, ReleaseState,
                                 SourceEvidence)

BLOCKS = ("ST", "BO", "AK", "IK", "SI", "SC", "KA", "EN", "PU", "KO", "TO", "UE")
_NUMTOK = re.compile(r"^(-?\d+(?:\.\d+)?)([a-z]?)$")

#: DSTV code to the family the IFC writer draws it by. I sections keep the
#: catalogue's own family where the name gives one (HEA, IPE, UB).
CODE_FAMILY = {"U": "U", "L": "L", "B": "PLT"}
RACK_GAP_MM = 150.0


def _f(tok: str) -> float | None:
    m = _NUMTOK.match(tok.strip())
    return float(m.group(1)) if m else None


def _shoelace(pts) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:] + pts[:1]))) / 2


def parse(path: str | Path) -> dict:
    """Everything an NC1 states, as plain values."""
    path = Path(path)
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    head: list[str] = []
    holes, outer, inner, marks = [], [], [], []
    block, current = None, None
    for raw in lines:
        tag = raw.strip()
        if tag in BLOCKS:
            block, current = tag, None
            continue
        if not tag:
            continue
        if block == "ST":
            if not tag.startswith("**"):
                head.append(tag)
            continue
        toks = tag.split()
        if block == "BO":
            if toks[0] not in FACE_NAMES or len(toks) < 4:
                continue
            h = {"face": toks[0], "x": _f(toks[1]), "y": _f(toks[2]),
                 "d": _f(toks[3]), "depth": None, "slot": None, "slot_angle": 0.0}
            if len(toks) >= 5:
                m = _NUMTOK.match(toks[4])
                if m:
                    h["depth"] = float(m.group(1))
                    if m.group(2) == "l" and len(toks) >= 6:
                        h["slot"] = _f(toks[5])
                        if len(toks) >= 8:
                            h["slot_angle"] = _f(toks[7]) or 0.0
            holes.append(h)
        elif block in ("AK", "IK"):
            if toks[0] in FACE_NAMES:
                current = {"face": toks[0], "points": []}
                (outer if block == "AK" else inner).append(current)
                toks = toks[1:]
            if current is None or len(toks) < 2:
                continue
            x, y = _f(toks[0]), _f(toks[1])
            if x is not None and y is not None:
                current["points"].append((x, y))
        elif block == "SI" and toks[0] in FACE_NAMES:
            marks.append(" ".join(toks))

    def at(i):
        return head[i] if i < len(head) else None

    nums = []
    for v in head[8:]:
        # "3475.98,   3475.98": length and saw length on one line.
        x = _f(v.replace(",", " ").split()[0]) if v.strip() else None
        if x is None:
            break
        nums.append(x)
    keys = ("length", "height", "flange_width", "flange_t", "web_t", "radius",
            "weight", "paint", "web_start_deg", "web_end_deg",
            "flange_start_deg", "flange_end_deg")
    st = dict(zip(keys, nums))
    try:
        qty = int(float(at(5))) if at(5) else None
    except ValueError:
        qty = None
    return {"file": path.name, "order": at(0), "drawing": at(1), "phase": at(2),
            "piece": at(3), "grade": at(4), "qty": qty, "profile": at(6),
            "code": (at(7) or "").upper(), **st,
            "holes": holes, "outer": outer, "inner": inner, "marks": marks}


def _profile(d: dict, catalogues) -> ProfileDef:
    code, text = d["code"], d["profile"] or ""
    ev = SourceEvidence(source_object_ids=[d["file"]], extraction_method="DERIVED",
                        raw_value=text, confidence=1.0, note="DSTV NC1 ST header")
    h, b = d.get("height"), d.get("flange_width")
    tf, tw, r = d.get("flange_t"), d.get("web_t"), d.get("radius")
    if code == "B":
        t, w = b, h
        return ProfileDef(designation=f"PLT{t:g}*{w:g}" if t and w else text,
                          raw_text=text, family="PLT", dstv_code="B",
                          ifc_profile_class="IfcArbitraryClosedProfileDef",
                          resolved=bool(t and w), thickness_mm=t, width_mm=w,
                          evidence=ev)
    family = CODE_FAMILY.get(code)
    if code == "I":
        hit = catalogues.lookup_section(text) if catalogues else None
        family = hit[0] if hit else "I"
    elif code == "M":
        family = "SHS" if h and b and abs(h - b) < 0.01 else "RHS"
    elif family is None:
        family = code or None
    known = code in ("I", "U", "L", "M")
    prof = ProfileDef(
        designation=text, raw_text=text, family=family, dstv_code=code or None,
        resolved=known and bool(h and b),
        depth_mm=h, width_mm=b, web_thickness_mm=tw, flange_thickness_mm=tf,
        fillet_radius_mm=r, mass_per_m=d.get("weight"),
        # Legs and walls are one thickness, which is what the angle and
        # hollow writers ask for.
        thickness_mm=tw if code in ("L", "M") else None,
        block_reason=None if known else f"DSTV_CODE_{code or 'MISSING'}_NOT_MODELLED",
        evidence=ev)
    return prof


def to_part(d: dict, catalogues=None) -> Part:
    code = d["code"]
    is_plate = code == "B"
    prof = _profile(d, catalogues)
    mark = d["piece"] or Path(d["file"]).stem
    ev = SourceEvidence(source_object_ids=[d["file"]], extraction_method="DERIVED",
                        confidence=1.0, note="read from DSTV NC1")
    L = d.get("length")
    part = Part(
        part_mark=mark, assembly_mark=d["order"] or "NC1", mark_kind="PART",
        part_type="PLATE" if is_plate else "MAIN_MEMBER",
        ifc_class="IfcPlate" if is_plate else "IfcMember",
        profile=prof,
        material=MaterialDef(grade=(d["grade"] or "").strip(),
                             raw_text=d["grade"], resolved=bool(d["grade"]), evidence=ev),
        quantity_per_assembly=d["qty"] or 1, quantity_in_project=d["qty"],
        manufacturing_length_mm=L,
        width_mm=prof.width_mm if is_plate else None,
        thickness_mm=prof.thickness_mm if is_plate else None,
        local_datum_convention="PART_LOCAL_DSTV_X_ALONG_LENGTH",
        profile_rotation_deg=0.0,
        evidence=ev)

    for k, c in enumerate(d["outer"] + d["inner"], 1):
        pts = list(c["points"])
        if len(pts) < 3:
            continue
        if pts[0] != pts[-1]:
            pts.append(pts[0])
        is_outer = c in d["outer"]
        # A member has an outline per face; the part's own outer contour is
        # its plate face, or the web of a section.
        if not is_plate and not (is_outer and c["face"] == "v"):
            continue
        part.features.contours.append(Contour(
            contour_id=f"{mark}-{'AK' if is_outer else 'IK'}{k}-{c['face']}",
            points=pts, is_outer=is_outer, closed=True, simple=True,
            area_mm2=round(_shoelace(pts[:-1]), 1), status="AUTHORITATIVE_DSTV_NC1",
            evidence=ev))

    for i, h in enumerate(d["holes"], 1):
        slot = h["slot"] or None
        angle = (h["slot_angle"] or 0.0) % 180
        part.features.holes.append(Hole(
            feature_id=f"{mark}-NC{i:03d}", kind="SLOT" if slot else "ROUND",
            diameter_mm=h["d"], slot_length_mm=slot,
            slot_axis=("LENGTH" if abs(angle) < 45 or abs(angle - 180) < 45 else "WIDTH")
            if slot else None,
            x_mm=h["x"], y_mm=h["y"], face=h["face"],
            datum="PART_LOCAL_DSTV_X_ALONG_LENGTH_Y_ON_FACE",
            coordinate_status="AUTHORITATIVE_DSTV_NC1",
            validation_status=ReleaseState.VALIDATED,
            evidence=SourceEvidence(source_object_ids=[d["file"]], extraction_method="DERIVED",
                                    raw_value=f"{h['face']} {h['x']} {h['y']} d{h['d']}"
                                              + (f" l{slot}" if slot else ""),
                                    confidence=1.0)))
    if part.features.holes:
        part.features.validation_status = ReleaseState.VALIDATED

    if not is_plate:
        nc = NcPart(source_file=d["file"], profile_code=code, length_mm=L,
                    depth_mm=d.get("height"),
                    contours=[NcContour(face=c["face"], points=c["points"]) for c in d["outer"]])
        for cut in derive_end_cuts(nc):
            part.features.end_cuts.append(EndCut(
                end=cut.end, normal=cut.normal, x_at_centre=cut.x_at_centre,
                angle_deg=cut.angle_deg, source="DSTV_NC1",
                evidence=SourceEvidence(source_object_ids=[d["file"]],
                                        extraction_method="DERIVED", raw_value=cut.evidence)))
        part.features.mitres = len(part.features.end_cuts)

    # Steel: an NC1 states weight per metre (per square metre for a plate).
    w = d.get("weight")
    if is_plate:
        outer = next((c for c in part.features.contours if c.is_outer), None)
        area = (outer.area_mm2 if outer else None) or (
            L * prof.width_mm if L and prof.width_mm else None)
        if area and w:
            part.mass_kg_computed = round(area / 1e6 * w, 3)
        elif area and prof.thickness_mm:
            part.mass_kg_computed = round(area * prof.thickness_mm * 7.85e-6, 3)
    elif w and L:
        part.mass_kg_computed = round(w * L / 1000, 3)
    if d.get("paint") and L and not is_plate:
        part.validation_messages.append(f"NC1_PAINT_M2_PER_M: {d['paint']}")
    return part


def _provenance(paths: list[Path], order: str | None) -> Provenance:
    import hashlib
    h = hashlib.sha256()
    for p in sorted(paths):
        h.update(p.name.encode())
        h.update(p.read_bytes())
    first = paths[0]
    return Provenance(source_file=first.parent.name if len(paths) > 1 else first.name,
                      source_path=str(first.parent if len(paths) > 1 else first),
                      sha256=h.hexdigest(), file_size=sum(p.stat().st_size for p in paths),
                      page_count=len(paths), source_system="DSTV NC1",
                      drawing_number=order, drawing_status="NC1_EXPORT")


def read(source: str | Path) -> tuple[FabricationProject, dict]:
    """An NC1 file or a folder of them, as one project and a report."""
    from .profile_normalise import Catalogues

    source = Path(source)
    paths = sorted(p for p in source.rglob("*") if p.suffix.lower() == ".nc1") \
        if source.is_dir() else [source]
    if not paths:
        raise ValueError(f"no .nc1 files in {source}")
    try:
        cats = Catalogues()
    except Exception:                       # catalogues are a nicety here
        cats = None

    parsed, failed = [], []
    for p in paths:
        try:
            parsed.append(parse(p))
        except Exception as exc:            # one bad file must not lose the job
            failed.append({"file": p.name, "error": f"{type(exc).__name__}: {exc}"})
    orders = sorted({d["order"] for d in parsed if d["order"]})
    order = orders[0] if len(orders) == 1 else (source.stem if source.is_dir() else "NC1")

    parts, seen = [], {}
    for d in parsed:
        part = to_part(d, cats)
        part.assembly_mark = order
        if part.part_mark in seen:          # same mark twice: keep both, say so
            part.validation_messages.append(
                f"DUPLICATE_MARK: {part.part_mark} also in {seen[part.part_mark]}")
            part.part_mark = f"{part.part_mark}~{Path(d['file']).stem}"
        seen[part.part_mark] = d["file"]
        parts.append(part)
    _rack(parts)

    asm = Assembly(assembly_mark=order, quantity=1, parts=parts)
    asm.validation_messages.append(
        "NC1_HAS_NO_ASSEMBLIES: parts are loose under the order number; welds "
        "and assembly positions are not in the format")
    for f in failed:
        asm.validation_messages.append(f"NC1_UNREADABLE: {f['file']} {f['error']}")
    sheet = DrawingSheet(sheet_id=order, provenance=_provenance(paths, order),
                         assemblies=[asm])
    project = FabricationProject(sheets=[sheet], project_number=order)

    from .nc_release import grade_project
    grade_project(project)
    report = {
        "source": "DSTV NC1", "files": len(paths), "parts": len(parts),
        "failed": failed, "orders": orders,
        "codes": _count(d["code"] for d in parsed),
        "pieces": sum(p.quantity_per_assembly or 0 for p in parts),
        "holes": sum(len(p.features.holes) * (p.quantity_per_assembly or 1) for p in parts),
        "unmodelled": sorted({p.part_mark for p in parts
                              if p.profile and not p.profile.resolved}),
    }
    return project, report


def _count(it) -> dict:
    out: dict = {}
    for k in it:
        out[k] = out.get(k, 0) + 1
    return dict(sorted(out.items()))


def _rack(parts) -> None:
    """One of each mark, laid side by side so the set can be looked at.

    NC1 gives no positions, so these are for viewing only and say so.
    """
    y = 0.0
    for part in sorted(parts, key=lambda p: -(p.manufacturing_length_mm or 0)):
        pr = part.profile
        step = (part.width_mm if part.part_type == "PLATE" else
                (pr.width_mm if pr else None)) or 100.0
        part.placement_xyz = (0.0, y, 0.0)
        part.instance_placements = [(0.0, y, 0.0)]
        part.instance_notes = [f"one of {part.quantity_per_assembly} - laid out for "
                               "viewing, NC1 carries no position"]
        part.placement_status = "LAID_OUT_FOR_VIEWING_NOT_ERECTION"
        y += step + RACK_GAP_MM
