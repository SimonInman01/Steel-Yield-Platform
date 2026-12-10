"""Read a steel IFC model into the fabrication model.

The other way round from ``ifc_fmv_writer``: beams, columns, members and
plates come in with the section, length, grade, weight and holes the model
states, so the same IFC, NC1 and bill of work can be written from a model as
from a drawing.

How much an IFC says depends on who wrote it, so every value records where
it came from:

* **Marks.** Taken from whichever property the exporter used - Tekla's
  ``Part mark``, the AISC piece mark, the element ``Tag`` - in that order.
  A model with none (Tekla exports often have none) has its identical pieces
  grouped by shape, grade and holes, and each group named ``IFC-0001`` and
  flagged ``MARK_NOT_IN_IFC``.
* **Sections** from the swept profile: I, U, L, hollow and round tube with
  their dimensions, plates from their outline and extrusion depth.
* **Weight** as the exporter states it, else section x length.
* **Holes** from the openings cut in each element: the diameter is read,
  the position is not yet carried into the DSTV face frame, so holes are
  counted for pricing and kept out of NC until it is.
* **Assemblies** from ``IfcElementAssembly`` where the model has them,
  else the assembly-position property, else the parts stay loose.

Bolts (``IfcMechanicalFastener``) are counted as bought-in items.
"""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from pathlib import Path

from .fabrication_schema import (Assembly, Contour, DrawingSheet, FabricationProject,
                                 Hole, MaterialDef, Part, ProfileDef, Provenance,
                                 ReleaseState, SourceEvidence)

STEEL = ("IfcBeam", "IfcColumn", "IfcMember", "IfcPlate")

#: (pset, property) pairs tried in order for a part mark.
MARK_KEYS = (("Tekla Common", "Part mark"),
             # AISC: the indication mark is the part mark; PieceMark holds a name.
             ("AISC_EM11_Pset_PieceIdentification", "IndicationMark"),
             ("Identity Data", "Mark"), ("Pset_ManufacturerTypeInformation", "ProductionNumber"))
ASSEMBLY_KEYS = (("Tekla Common", "Assembly mark"), ("IFC", "ASSEMBLY_POS"),
                 ("IFC(1)", "ASSEMBLY_POS"),
                 ("AISC_EM11_Pset_PieceIdentification", "MainPieceTag"))
WEIGHT_KEYS = (("Tekla Quantity", "Weight"), ("BeamBaseQuantities", "NetWeight"),
               ("ColumnBaseQuantities", "NetWeight"), ("MemberBaseQuantities", "NetWeight"),
               ("PlateBaseQuantities", "NetWeight"), ("Qto_BeamBaseQuantities", "NetWeight"),
               ("Qto_ColumnBaseQuantities", "NetWeight"), ("Qto_MemberBaseQuantities", "NetWeight"),
               ("Qto_PlateBaseQuantities", "NetWeight"))
GRADE_KEYS = (("AISC_EM11_Pset_Material", "MaterialGrade"), ("Tekla Common", "Material"))
RACK_GAP_MM = 150.0
#: Widest opening still read as a slot rather than a cut-out.
SLOT_MAX_WIDTH_MM = 60.0


def _first(psets: dict, keys) -> object | None:
    for ps, k in keys:
        v = psets.get(ps, {}).get(k)
        if v not in (None, ""):
            return v
    return None


def _tag(element) -> str | None:
    """The element Tag, unless it is Tekla's "ID" + GUID, which names an
    object rather than a mark."""
    t = (getattr(element, "Tag", None) or "").strip()
    return t if t and not (t.startswith("ID") and len(t) > 30) else None


def _solids(item):
    """The extrusions an item is made of, through maps and clippings."""
    if item.is_a("IfcMappedItem"):
        for i in item.MappingSource.MappedRepresentation.Items:
            yield from _solids(i)
    elif item.is_a("IfcBooleanResult"):
        yield from _solids(item.FirstOperand)
    elif item.is_a("IfcExtrudedAreaSolid"):
        yield item


def _body(element):
    rep = element.Representation
    if not rep:
        return None
    for r in rep.Representations:
        if r.RepresentationIdentifier in ("Body", None):
            for it in r.Items:
                for s in _solids(it):
                    return s
    return None


def _unit_scale(f) -> float:
    """Model length unit to mm."""
    try:
        import ifcopenshell.util.unit as uu
        return uu.calculate_unit_scale(f) * 1000.0
    except Exception:
        return 1.0


def _outline(profile, mm: float) -> list[tuple[float, float]] | None:
    curve = getattr(profile, "OuterCurve", None)
    if curve is None:
        return None
    if curve.is_a("IfcPolyline"):
        return [(p.Coordinates[0] * mm, p.Coordinates[1] * mm) for p in curve.Points]
    if curve.is_a("IfcIndexedPolyCurve"):
        return [(c[0] * mm, c[1] * mm) for c in curve.Points.CoordList]
    return None


def _section(profile, mm: float) -> dict:
    """Family, DSTV code and dimensions of a swept profile."""
    k = profile.is_a()
    name = (getattr(profile, "ProfileName", None) or "").strip()
    g = lambda a: (getattr(profile, a, None) or 0) * mm or None  # noqa: E731
    if k == "IfcIShapeProfileDef" or profile.is_a("IfcIShapeProfileDef"):
        return dict(name=name, code="I", depth=g("OverallDepth"), width=g("OverallWidth"),
                    tw=g("WebThickness"), tf=g("FlangeThickness"), r=g("FilletRadius"))
    if profile.is_a("IfcUShapeProfileDef"):
        return dict(name=name, code="U", family="U", depth=g("Depth"), width=g("FlangeWidth"),
                    tw=g("WebThickness"), tf=g("FlangeThickness"), r=g("FilletRadius"))
    if profile.is_a("IfcLShapeProfileDef"):
        t = g("Thickness")
        return dict(name=name, code="L", family="L", depth=g("Depth"),
                    width=g("Width") or g("Depth"), t=t, tw=t, tf=t, r=g("FilletRadius"))
    if profile.is_a("IfcRectangleHollowProfileDef"):
        x, y = g("XDim"), g("YDim")
        return dict(name=name, code="M", family="SHS" if x == y else "RHS",
                    depth=y, width=x, t=g("WallThickness"), tw=g("WallThickness"),
                    tf=g("WallThickness"))
    if profile.is_a("IfcCircleHollowProfileDef"):
        return dict(name=name, code="RO", family="CHS", depth=2 * g("Radius"),
                    width=2 * g("Radius"), t=g("WallThickness"))
    if profile.is_a("IfcCircleProfileDef"):
        return dict(name=name, code="RU", family="RD", depth=2 * g("Radius"),
                    width=2 * g("Radius"))
    if profile.is_a("IfcRectangleProfileDef"):
        return dict(name=name, code="FLAT", depth=g("YDim"), width=g("XDim"))
    return dict(name=name, code=None)


def _holes(element, mm: float) -> list[dict]:
    """Holes cut in an element: one per round or obround cutter, so an
    opening that carries a bolt group counts each bolt hole."""
    out = []
    for rel in getattr(element, "HasOpenings", ()) or ():
        op = rel.RelatedOpeningElement
        rep = op.Representation
        found = False
        for r in (rep.Representations if rep else ()):
            for it in r.Items:
                for sol in _solids(it):
                    p = sol.SweptArea
                    if p.is_a("IfcCircleProfileDef"):
                        out.append({"d": round(2 * p.Radius * mm, 2), "slot": None})
                        found = True
                    else:
                        pts = _outline(p, mm)
                        if pts:
                            xs, ys = [q[0] for q in pts], [q[1] for q in pts]
                            w, ln = sorted((max(xs) - min(xs), max(ys) - min(ys)))
                            # An obround is small and its ends are arcs, so
                            # many vertices; a straight-sided cutter is the
                            # model shaping the part - a cope or a snipe.
                            if w and w <= SLOT_MAX_WIDTH_MM and len(pts) >= 8:
                                out.append({"d": round(w, 2),
                                            "slot": round(ln - w, 2) or None})
                            else:
                                out.append({"cut": True, "size": (round(w, 1), round(ln, 1))})
                            found = True
        if not found:
            out.append({"d": None, "slot": None})
    return out


def _clipped(element) -> bool:
    rep = element.Representation
    return bool(rep) and any(i.is_a("IfcBooleanResult")
                             for r in rep.Representations for i in r.Items)


def _cut_length(element) -> float | None:
    """True length of a member trimmed by clipping planes: the longest
    extent of its built solid, in its own frame."""
    ext = _extents(element)
    return max(ext) if ext else None


def _extents(element) -> tuple[float, float, float] | None:
    """Size of the built solid along its own axes, mm."""
    try:
        import ifcopenshell.geom
        import numpy as np
        st = ifcopenshell.geom.settings()
        sh = ifcopenshell.geom.create_shape(st, element)
        v = np.asarray(sh.geometry.verts).reshape(-1, 3)
        return tuple(float(x) * 1000.0 for x in (v.max(0) - v.min(0)))
    except Exception:
        return None


def _grade(element, psets) -> str | None:
    g = _first(psets, GRADE_KEYS) or _material_name(element)
    # "STEEL/S235JR" is a material type and a grade; the grade is the price.
    return str(g).split("/")[-1].strip() if g else None


def _material_name(element) -> str | None:
    try:
        import ifcopenshell.util.element as ue
        mat = ue.get_material(element)
        if mat is not None:
            return getattr(mat, "Name", None) or getattr(
                getattr(mat, "ForLayerSet", None), "LayerSetName", None)
    except Exception:
        pass
    return None


def read_element(element, mm: float) -> dict | None:
    import ifcopenshell.util.element as ue

    psets = ue.get_psets(element)
    solid = _body(element)
    sec = _section(solid.SweptArea, mm) if solid else {"name": "", "code": None}
    depth = solid.Depth * mm if solid else None
    outline = _outline(solid.SweptArea, mm) if solid else None
    # A plate is swept through its thickness; a flat bar modelled as a beam
    # is swept along its length. Both are DSTV "B".
    is_plate = element.is_a("IfcPlate") or (sec.get("code") is None and bool(outline))
    is_flat = sec.get("code") == "FLAT" and not is_plate
    d = {
        "guid": element.GlobalId, "class": element.is_a(), "name": element.Name or "",
        "mark": _first(psets, MARK_KEYS) or _tag(element),
        "assembly": _first(psets, ASSEMBLY_KEYS),
        "grade": _grade(element, psets), "weight": _first(psets, WEIGHT_KEYS),
        "holes": _holes(element, mm), "plate": bool(is_plate), **sec,
    }
    if is_plate:
        d["thickness"] = depth
        if outline:
            xs, ys = [p[0] for p in outline], [p[1] for p in outline]
            x0, y0 = min(xs), min(ys)
            pts = [(round(x - x0, 2), round(y - y0, 2)) for x, y in outline]
            L, W = max(xs) - x0, max(ys) - y0
            if W > L:                       # DSTV: x along the longer side
                pts = [(y, x) for x, y in pts]
                L, W = W, L
            d.update(length=L, width=W, outline=pts)
        elif sec.get("code") == "FLAT":
            L, W = max(sec["depth"], sec["width"]), min(sec["depth"], sec["width"])
            d.update(length=L, width=W)
    elif is_flat:
        t, w = sorted((sec["depth"] or 0, sec["width"] or 0))
        d.update(plate=True, thickness=t or None, width=w or None, length=depth)
    else:
        d["length"] = depth
    cuts = [h for h in d["holes"] if h.get("cut")]
    d["holes"] = [h for h in d["holes"] if not h.get("cut")]
    d["cut_outs"] = len(cuts)
    if solid is not None and (cuts or (d["plate"] and outline and _clipped(element))) \
            and d["plate"]:
        # A plate's outline is drawn before the clipping planes trim it, so
        # it is not the shape that gets cut. Its size comes from the trimmed
        # solid; the outline is kept but kept out of NC.
        ext = _extents(element)
        if ext:
            t, w, ln = sorted(ext)
            d.update(length=round(ln, 2), width=round(w, 2), outline_clipped=True)
    elif solid is not None and not element.is_a("IfcPlate") and _clipped(element):
        # The sweep runs long and clipping planes trim it to the cut length;
        # the cut length is what is bought, sawn and drilled to.
        cut = _cut_length(element)
        if cut:
            d["swept_length"], d["length"] = d.get("length"), round(cut, 2)
    if solid is None:
        # A boundary-rep body (a bent or cut part exported as faces) has no
        # profile to read. The exporter's own quantities still give its size
        # and weight, which is what a price needs.
        q = psets.get("Tekla Quantity", {}) or psets.get("BeamBaseQuantities", {})
        d.update(name=element.ObjectType or element.Name or "", code=None, brep=True,
                 length=q.get("Length"), depth=q.get("Height"), width=q.get("Width"))
    return d


def _signature(d: dict) -> tuple:
    r = lambda v: round(v, 0) if isinstance(v, (int, float)) else v  # noqa: E731
    return (d["class"], d.get("name"), d.get("code"), r(d.get("depth")), r(d.get("width")),
            r(d.get("thickness")), r(d.get("length")), d.get("grade"),
            tuple(sorted(Counter((h["d"], h["slot"]) for h in d["holes"]).items(), key=str)))


def _profile(d: dict) -> ProfileDef:
    ev = SourceEvidence(extraction_method="DERIVED", raw_value=d.get("name"),
                        confidence=0.95, note="IFC swept profile")
    if d["plate"]:
        t, w = d.get("thickness"), d.get("width")
        return ProfileDef(designation=f"PLT{t:g}*{w:g}" if t and w else (d.get("name") or "PLATE"),
                          raw_text=d.get("name"), family="PLT", dstv_code="B",
                          ifc_profile_class="IfcArbitraryClosedProfileDef",
                          resolved=bool(t and w), thickness_mm=round(t, 2) if t else None,
                          width_mm=round(w, 2) if w else None, evidence=ev)
    code = d.get("code")
    known = code in ("I", "U", "L", "M")
    return ProfileDef(
        designation=d.get("name") or code or "?", raw_text=d.get("name"),
        family=d.get("family") or ("I" if code == "I" else code), dstv_code=code,
        resolved=known and bool(d.get("depth") and d.get("width")),
        depth_mm=d.get("depth"), width_mm=d.get("width"),
        web_thickness_mm=d.get("tw"), flange_thickness_mm=d.get("tf"),
        fillet_radius_mm=d.get("r"), thickness_mm=d.get("t"),
        block_reason=None if known else (
            "IFC_BODY_IS_BREP_NO_PROFILE" if d.get("brep")
            else f"IFC_PROFILE_{code or 'UNREAD'}_NOT_MODELLED"),
        evidence=ev)


def read(path: str | Path) -> tuple[FabricationProject, dict]:
    import ifcopenshell

    path = Path(path)
    f = ifcopenshell.open(str(path))
    mm = _unit_scale(f)

    # Which assembly each element sits in, where the model says.
    in_asm: dict[int, str] = {}
    for a in f.by_type("IfcElementAssembly"):
        mark = a.Tag if a.Tag and not str(a.Tag).startswith("ID") else (a.Name or a.GlobalId)
        for rel in a.IsDecomposedBy:
            for e in rel.RelatedObjects:
                in_asm[e.id()] = str(mark)

    elems = [e for t in STEEL for e in f.by_type(t)]
    read_ok, failed = [], []
    for e in elems:
        try:
            d = read_element(e, mm)
            d["assembly"] = in_asm.get(e.id()) or d["assembly"]
            read_ok.append(d)
        except Exception as exc:
            failed.append({"guid": e.GlobalId, "error": f"{type(exc).__name__}: {exc}"})

    project_name = (f.by_type("IfcProject")[0].Name if f.by_type("IfcProject") else None) or path.stem
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for d in read_ok:
        key = ("MARK", str(d["mark"])) if d["mark"] else ("SHAPE",) + _signature(d)
        groups[(str(d["assembly"] or ""),) + key].append(d)

    by_asm: dict[str, list[Part]] = defaultdict(list)
    n_unmarked = 0
    for key in sorted(groups, key=str):
        ds = groups[key]
        d = ds[0]
        asm_mark = key[0] or project_name
        if key[1] == "MARK":
            mark = key[2]
        else:
            n_unmarked += 1
            mark = f"IFC-{n_unmarked:04d}"
        prof = _profile(d)
        ev = SourceEvidence(source_object_ids=[x["guid"] for x in ds][:50],
                            extraction_method="DERIVED", confidence=0.95,
                            note=f"IFC {d['class']} {d['name']!r}, {len(ds)} instance(s)")
        weights = [float(x["weight"]) for x in ds if x.get("weight") not in (None, "")]
        part = Part(
            part_mark=mark, assembly_mark=asm_mark, mark_kind="PART",
            part_type="PLATE" if d["plate"] else "MAIN_MEMBER",
            ifc_class="IfcPlate" if d["plate"] else d["class"],
            profile=prof,
            material=MaterialDef(grade=str(d["grade"] or "").upper(), raw_text=d["grade"],
                                 resolved=bool(d["grade"]), evidence=ev),
            quantity_per_assembly=len(ds), quantity_in_project=len(ds),
            manufacturing_length_mm=round(d["length"], 2) if d.get("length") else None,
            width_mm=prof.width_mm if d["plate"] else None,
            thickness_mm=prof.thickness_mm if d["plate"] else None,
            mass_kg=round(sum(weights) / len(weights), 3) if weights else None,
            evidence=ev)
        if part.mass_kg is None:
            part.mass_kg_computed = _mass(d)
        if d["plate"] and not d.get("outline") and d.get("length") and d.get("width"):
            # A flat or a rectangle-profile plate: the rectangle is its shape.
            L, W = d["length"], d["width"]
            d["outline"] = [(0.0, 0.0), (L, 0.0), (L, W), (0.0, W)]
        if d["plate"] and d.get("outline"):
            pts = list(d["outline"])
            if pts[0] != pts[-1]:
                pts.append(pts[0])
            clipped = d.get("outline_clipped")
            if d.get("cut_outs"):
                part.features.notches = d["cut_outs"]
            part.features.contours.append(Contour(
                contour_id=f"{mark}-IFC-OUTER", points=pts, is_outer=True, closed=True,
                simple=True,
                status="IFC_OUTLINE_BEFORE_CLIPPING" if clipped else "IFC_PROFILE_OUTLINE",
                evidence=ev))
            if clipped:
                part.nc_block_reasons.append(
                    "PLATE_OUTLINE_CUT_IN_IFC_NOT_READ: the outline is the shape "
                    "before the model's clips and cut-outs")
        for i, h in enumerate(d["holes"], 1):
            dia = h["d"]
            part.features.holes.append(Hole(
                feature_id=f"{mark}-IFC{i:03d}", diameter_mm=dia,
                kind="SLOT" if h["slot"] else "ROUND", slot_length_mm=h["slot"],
                coordinate_status="IFC_OPENING_POSITION_NOT_IN_DSTV_FRAME",
                validation_status=ReleaseState.REVIEW_REQUIRED,
                block_reason="HOLE_POSITION_NOT_YET_READ_FROM_IFC",
                evidence=SourceEvidence(extraction_method="DERIVED",
                                        raw_value=f"opening d{dia}" if dia else "opening")))
        if d.get("cut_outs") and not d["plate"]:
            part.features.copes = d["cut_outs"]
        if key[1] != "MARK":
            part.nc_block_reasons.append("MARK_NOT_IN_IFC")
        by_asm[asm_mark].append(part)

    asms = []
    for asm_mark, parts in sorted(by_asm.items()):
        _rack(parts)
        a = Assembly(assembly_mark=asm_mark, quantity=1, parts=parts)
        if asm_mark == project_name:
            a.validation_messages.append(
                "IFC_HAS_NO_ASSEMBLIES: these parts are listed loose under the project")
        asms.append(a)

    bolts = Counter()
    # In IFC2X3 a mechanical fastener is a kind of fastener and in IFC4 it is
    # not, so the two lists overlap in one schema and not the other.
    fasteners = {b.id(): b for b in f.by_type("IfcMechanicalFastener") + f.by_type("IfcFastener")}
    for b in fasteners.values():
        bolts[(b.Name or b.ObjectType or b.is_a()).strip()] += 1
    bought_in = [{"item": str(i), "qty": n, "material_no": "", "description": name}
                 for i, (name, n) in enumerate(sorted(bolts.items()), 1)]

    data = path.read_bytes()
    prov = Provenance(source_file=path.name, source_path=str(path),
                      sha256=hashlib.sha256(data).hexdigest(), file_size=len(data),
                      page_count=1, source_system=f"IFC {f.schema}",
                      drawing_number=project_name, drawing_status="IFC_MODEL")
    # A loose part list keyed on the project is not an assembly, and the
    # writer reads sheet_id == assembly_mark as exactly that.
    sheet = DrawingSheet(sheet_id=project_name, provenance=prov, assemblies=asms)
    project = FabricationProject(sheets=[sheet])
    from .nc_release import grade_project
    own = {id(p): list(p.nc_block_reasons) for a in asms for p in a.parts}
    grade_project(project)
    for a in asms:
        for p in a.parts:
            p.nc_block_reasons = sorted(set(p.nc_block_reasons) | set(own[id(p)]))

    parts = [p for a in asms for p in a.parts]
    report = {
        "source": f"IFC {f.schema}", "elements": len(elems), "failed": failed,
        "parts": len(parts), "assemblies": len(asms), "unmarked_groups": n_unmarked,
        "pieces": sum(p.quantity_per_assembly or 0 for p in parts),
        "holes": sum(len(p.features.holes) * (p.quantity_per_assembly or 1) for p in parts),
        "bought_in": bought_in,
        "codes": dict(Counter((p.profile.dstv_code or "?") for p in parts)),
    }
    return project, report


def section_area_mm2(d: dict) -> float | None:
    """Cross-section of a swept profile, flat-sided (root fillets ignored)."""
    import math
    code, h, b = d.get("code"), d.get("depth"), d.get("width")
    tw, tf, t = d.get("tw"), d.get("tf"), d.get("t")
    if code in ("I", "U") and h and b and tw and tf:
        return 2 * b * tf + (h - 2 * tf) * tw
    if code == "L" and h and b and t:
        return t * (h + b - t)
    if code == "M" and h and b and t:
        return 2 * t * (h + b - 2 * t)
    if code == "RO" and h and t:
        return math.pi / 4 * (h ** 2 - (h - 2 * t) ** 2)
    if code == "RU" and h:
        return math.pi / 4 * h ** 2
    return None


def _mass(d: dict) -> float | None:
    """kg from the model's own geometry, steel at 7850 kg/m3."""
    from .nc1_reader import _shoelace
    rho = 7.85e-6
    if d["plate"]:
        t = d.get("thickness")
        if d.get("outline") and t:
            return round(_shoelace(d["outline"]) * t * rho, 3)
        if d.get("length") and d.get("width") and t:
            return round(d["length"] * d["width"] * t * rho, 3)
        return None
    a = section_area_mm2(d)
    return round(a * d["length"] * rho, 3) if a and d.get("length") else None


def _rack(parts) -> None:
    from .nc1_reader import _rack as rack
    rack(parts)
    for p in parts:
        p.instance_notes = [f"one of {p.quantity_per_assembly} - laid out for viewing; "
                            "the model's own positions are not carried yet"]
