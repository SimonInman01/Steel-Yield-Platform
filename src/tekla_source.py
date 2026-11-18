"""Authoritative source cross-check: a Tekla-exported IFC model.

Second authoritative source alongside DSTV/NC1, and complementary to it. NC1
carries features *within* a part - hole faces, coordinates, diameters - but says
nothing about where a part sits on the member or what welds join it. The model
carries exactly those.

As with NC1 this is an audit source first: differences are reported, and geometry
is adopted only on request, always re-stamped with its provenance.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.placement as placement

PART_CLASSES = ("IfcBeam", "IfcColumn", "IfcPlate", "IfcMember", "IfcBuildingElementPart")
WELD_PSET = "AISC_EM11_Pset_Weld"
PIECE_PSET = "AISC_EM11_Pset_PieceIdentification"
MATERIAL_PSET = "AISC_EM11_Pset_Material"


@dataclass
class TeklaWeld:
    weld_id: str | None
    weld_type: str | None
    throat_a_mm: float | None
    leg_z_mm: float | None
    length_mm: float | None
    intermittent: bool = False
    staggered: bool = False
    pitch_e_mm: float | None = None
    count_n: int | None = None
    xyz_local: tuple[float, float, float] | None = None
    direction_local: tuple[float, float, float] | None = None
    # The weld's own local Y and Z in member axes. A fillet's two legs lie along
    # these, so they are what orients the triangular section into the joint
    # corner; guessing a perpendicular instead drops the weld inside a part.
    leg_axis_local: tuple[float, float, float] | None = None
    leg_axis2_local: tuple[float, float, float] | None = None
    # The model's own weld solid, as polygon loops in member-local mm. Copying
    # this is exact; deriving a fillet triangle instead means guessing which
    # quadrant of the joint corner is free, and guessing wrong buries the weld
    # inside a part.
    brep_faces: list[list[tuple[float, float, float]]] | None = None


@dataclass
class TeklaPart:
    part_mark: str | None
    ifc_class: str
    name: str | None
    is_main: bool
    material: str | None = None
    origin_local: tuple[float, float, float] | None = None
    # Axis-aligned size of the part in member-local axes, which is what tells us
    # how the plate is turned: which of its thickness/width/length runs along the
    # member, across it, or up it.
    extent_local: tuple[float, float, float] | None = None


@dataclass
class TeklaAssembly:
    assembly_mark: str
    parts: list[TeklaPart] = field(default_factory=list)
    welds: list[TeklaWeld] = field(default_factory=list)

    @property
    def main(self) -> TeklaPart | None:
        return next((p for p in self.parts if p.is_main), None)


def _psets(f, element) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for rel in f.get_inverse(element):
        if not rel.is_a("IfcRelDefinesByProperties"):
            continue
        d = rel.RelatingPropertyDefinition
        if not d.is_a("IfcPropertySet"):
            continue
        out[d.Name] = {
            p.Name: (p.NominalValue.wrappedValue if getattr(p, "NominalValue", None) else None)
            for p in d.HasProperties if p.is_a("IfcPropertySingleValue")
        }
    return out


def _swept(item):
    """Unwrap clipping/boolean results down to the swept solid."""
    seen = 0
    while item is not None and seen < 8:
        seen += 1
        if item.is_a("IfcExtrudedAreaSolid"):
            return item
        if item.is_a("IfcBooleanResult") or item.is_a("IfcBooleanClippingResult"):
            item = item.FirstOperand
            continue
        if item.is_a("IfcMappedItem"):
            reps = item.MappingSource.MappedRepresentation.Items
            item = reps[0] if reps else None
            continue
        return None
    return None


def _curve_points(curve, depth: int = 0) -> list[tuple[float, float]]:
    """Every 2D point reachable from a curve.

    Tekla writes a plain IfcPolyline for a square-cornered plate but an
    IfcCompositeCurve of trimmed segments once a corner is radiused, so the
    outline has to be walked generically rather than assuming a polyline.
    """
    if curve is None or depth > 8:
        return []
    if curve.is_a("IfcCartesianPoint"):
        c = curve.Coordinates
        return [(float(c[0]), float(c[1]))] if len(c) >= 2 else []
    out: list[tuple[float, float]] = []
    for attr in curve:
        if isinstance(attr, (list, tuple)):
            for item in attr:
                if hasattr(item, "is_a"):
                    out.extend(_curve_points(item, depth + 1))
        elif hasattr(attr, "is_a"):
            out.extend(_curve_points(attr, depth + 1))
    return out


def _profile_centre(profile) -> np.ndarray:
    """Centre of a profile in its own 2D coordinates.

    Parameterised profiles (I, rectangle, circle) are centred on their origin,
    but an IfcArbitraryClosedProfileDef is an explicit polyline that usually is
    not - Tekla writes plate outlines running from a corner. Taking the sweep
    midpoint alone would then place the part half a plate away from where it is.
    """
    curve = getattr(profile, "OuterCurve", None)
    pts = _curve_points(curve)
    if pts:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        c = np.array([(min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0, 0.0])
    else:
        c = np.zeros(3)
    pos = getattr(profile, "Position", None)
    if pos is not None:
        loc = np.array(list(pos.Location.Coordinates) + [0.0])[:2]
        ref = pos.RefDirection.DirectionRatios if pos.RefDirection else (1.0, 0.0)
        cos, sin = float(ref[0]), float(ref[1])
        c = np.array([
            loc[0] + cos * c[0] - sin * c[1],
            loc[1] + sin * c[0] + cos * c[1],
            0.0,
        ])
    return c


def _solid_corners(solid) -> np.ndarray | None:
    """Eight corners of a swept solid's bounding box, in part-local coordinates."""
    pts = _curve_points(getattr(solid.SweptArea, "OuterCurve", None))
    if pts:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    else:
        pr = solid.SweptArea
        w = float(getattr(pr, "XDim", 0) or getattr(pr, "OverallWidth", 0) or 0)
        h = float(getattr(pr, "YDim", 0) or getattr(pr, "OverallDepth", 0) or 0)
        r = float(getattr(pr, "Radius", 0) or 0)
        if r:
            w = h = 2 * r
        if not (w and h):
            return None
        x0, x1, y0, y1 = -w / 2, w / 2, -h / 2, h / 2

    d = np.array(solid.ExtrudedDirection.DirectionRatios, dtype=float) * float(solid.Depth)
    base = [np.array([x, y, 0.0]) for x in (x0, x1) for y in (y0, y1)]
    corners = np.array([b for b in base] + [b + d for b in base])
    pos = solid.Position
    if pos is not None:
        M = placement.get_axis2placement(pos)
        corners = np.array([(M @ np.append(c, 1.0))[:3] for c in corners])
    return corners


def _centre_offset(element) -> np.ndarray | None:
    """Part centre relative to its own placement origin, in part-local mm.

    Tekla places a part at its profile origin and sweeps from there, whereas this
    tool places a part at its centre. Comparing the two directly would offset
    every plate by half its thickness or half its length, so the sweep is resolved
    and the mid-point taken.
    """
    if not element.Representation:
        return None
    for rep in element.Representation.Representations:
        for item in rep.Items:
            solid = _swept(item)
            if solid is None:
                continue
            d = np.array(solid.ExtrudedDirection.DirectionRatios, dtype=float)
            depth = float(solid.Depth)
            centre = _profile_centre(solid.SweptArea) + 0.5 * depth * d
            pos = solid.Position
            if pos is not None:
                M = placement.get_axis2placement(pos)
                centre = (M @ np.append(centre, 1.0))[:3]
            return centre
    return None


def _brep_faces(element, to_local) -> list[list[tuple[float, float, float]]]:
    """Polygon loops of a faceted B-rep body, transformed into member-local mm."""
    out: list[list[tuple[float, float, float]]] = []
    if not element.Representation:
        return out
    for rep in element.Representation.Representations:
        if rep.RepresentationIdentifier != "Body":
            continue
        for item in rep.Items:
            if not item.is_a("IfcFacetedBrep"):
                continue
            for face in item.Outer.CfsFaces:
                for bound in face.Bounds:
                    loop = bound.Bound
                    if not loop.is_a("IfcPolyLoop"):
                        continue
                    pts = [to_local(p.Coordinates) for p in loop.Polygon]
                    if len(pts) >= 3:
                        out.append(pts)
    return out


def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f != 0.0 else None          # Tekla writes 0 for "not used"


def load_assembly(path: str | Path, assembly_mark: str) -> TeklaAssembly | None:
    """Read one assembly, with every part position expressed in member-local mm."""
    f = ifcopenshell.open(str(path))
    hits = [a for a in f.by_type("IfcElementAssembly") if (a.Tag or "") == assembly_mark]
    if not hits:
        return None
    asm = hits[0]
    children = [
        o for rel in f.by_type("IfcRelAggregates") if rel.RelatingObject == asm
        for o in rel.RelatedObjects
    ]

    raw: list[tuple] = []
    for k in children:
        if k.is_a() not in PART_CLASSES:
            continue
        p = _psets(f, k)
        pid = p.get(PIECE_PSET, {})
        raw.append((
            k,
            pid.get("IndicationMark"),
            bool(pid.get("MainPieceTag")),
            (p.get(MATERIAL_PSET, {}) or {}).get("MaterialGrade"),
            placement.get_local_placement(k.ObjectPlacement),
        ))

    main = next((r for r in raw if r[2]), None)
    if main is None:
        return None
    inv_main = np.linalg.inv(main[4])

    # Prefer the tessellated bounding-box centre: it is unambiguous about which
    # end of a sweep the placement origin sits at. Fall back to resolving the
    # sweep analytically for parts whose body fails to build (Tekla writes some
    # clipped members that the kernel will not tessellate).
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)

    def world_centre(element, M):
        off = _centre_offset(element)
        return M @ np.append(off, 1.0) if off is not None else M[:, 3]

    def local_extent(element, M):
        """Part size along the member's own axes."""
        if not element.Representation:
            return None
        for rep in element.Representation.Representations:
            for item in rep.Items:
                solid = _swept(item)
                if solid is None:
                    continue
                corners = _solid_corners(solid)
                if corners is None:
                    continue
                loc = np.array([(inv_main @ M @ np.append(c, 1.0))[:3] for c in corners])
                size = loc.max(0) - loc.min(0)
                return tuple(round(float(v), 2) for v in size)
        return None

    out = TeklaAssembly(assembly_mark=assembly_mark)
    for k, mark, is_main, grade, M in raw:
        local = (inv_main @ world_centre(k, M))[:3]
        out.parts.append(TeklaPart(
            part_mark=mark, ifc_class=k.is_a(), name=k.Name, is_main=is_main,
            material=grade,
            origin_local=(round(float(local[0]), 3), round(float(local[1]), 3),
                          round(float(local[2]), 3)),
            extent_local=local_extent(k, M),
        ))

    for k in children:
        if not k.is_a("IfcFastener"):
            continue
        p = _psets(f, k)
        w = p.get(WELD_PSET)
        if not w:
            continue                       # a bolt assembly, not a weld
        M = placement.get_local_placement(k.ObjectPlacement)
        local = (inv_main @ M)[:3, 3]
        # The weld's own local X is the direction its run follows.
        R = inv_main[:3, :3] @ M[:3, :3]

        def unit(v, fallback):
            n = float(np.linalg.norm(v))
            return (v / n) if n > 1e-9 else np.array(fallback, dtype=float)

        run = unit(R[:, 0], (1.0, 0.0, 0.0))
        leg = unit(R[:, 1], (0.0, 1.0, 0.0))
        leg2 = unit(R[:, 2], (0.0, 0.0, 1.0))
        def to_local(coords, _M=M):
            p = _M @ np.append(np.array(coords, dtype=float), 1.0)
            q = (inv_main @ p)[:3]
            return (round(float(q[0]), 4), round(float(q[1]), 4), round(float(q[2]), 4))

        out.welds.append(TeklaWeld(
            direction_local=tuple(round(float(v), 6) for v in run),
            leg_axis_local=tuple(round(float(v), 6) for v in leg),
            leg_axis2_local=tuple(round(float(v), 6) for v in leg2),
            brep_faces=_brep_faces(k, to_local) or None,
            weld_id=str(w.get("WeldID")) if w.get("WeldID") is not None else None,
            weld_type=w.get("WeldType1"),
            throat_a_mm=_num(w.get("a")),
            leg_z_mm=_num(w.get("z")) or _num(w.get("c")) or _num(w.get("d")),
            length_mm=_num(w.get("l")),
            intermittent=bool(w.get("Intermittent")),
            staggered=bool(w.get("Staggered")),
            pitch_e_mm=_num(w.get("e")),
            count_n=int(w["n"]) if w.get("n") else None,
            xyz_local=(round(float(local[0]), 3), round(float(local[1]), 3),
                       round(float(local[2]), 3)),
        ))
    return out


# --------------------------------------------------------------------------
# Audit and adoption
# --------------------------------------------------------------------------

AXES = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def derive_axes(extent, thickness, width, length, tol: float = 2.0):
    """Local frame that makes this tool's plate solid match a measured extent.

    The writer builds a plate as (length x width) swept by its thickness along
    local Z, with local X = width. Matching the measured extent therefore means
    finding which member axis the thickness runs along and which one the width
    runs along; the length follows. Returns ``(axis, ref)`` or None when the
    extent does not correspond to the scheduled dimensions.
    """
    if not extent or not (thickness and width and length):
        return None
    used: set[int] = set()

    def pick(target: float):
        best, err = None, tol
        for i, e in enumerate(extent):
            if i in used:
                continue
            if abs(e - target) <= err:
                best, err = i, abs(e - target)
        if best is not None:
            used.add(best)
        return best

    ti = pick(thickness)
    wi = pick(width)
    li = pick(length)
    if ti is None or wi is None or li is None:
        return None
    return AXES[ti], AXES[wi]


def audit_placements(project, tekla: TeklaAssembly) -> dict:
    """Compare reconstructed part placements against the model."""
    rows: list[dict] = []
    by_mark: dict[str, list[TeklaPart]] = {}
    for tp in tekla.parts:
        by_mark.setdefault(tp.part_mark or "?", []).append(tp)

    for _asm, part in project.all_parts():
        model = by_mark.get(part.part_mark, [])
        derived = part.instance_placements or (
            [part.placement_xyz] if part.placement_xyz else []
        )
        rows.append({
            "part_mark": part.part_mark,
            "derived_instances": len(derived),
            "model_instances": len(model),
            "count_agrees": len(derived) == len(model),
            "derived_xyz": [list(d) for d in derived][:8],
            "model_xyz": [list(m.origin_local) for m in model if m.origin_local][:8],
            "placement_status": part.placement_status,
        })
    return {
        "assembly": tekla.assembly_mark,
        "parts": rows,
        "count_mismatches": [r["part_mark"] for r in rows if not r["count_agrees"]],
    }


def member_frame_shift(project, tekla: TeklaAssembly) -> tuple[tuple[float, float, float], str]:
    """Offset from the model's member-local frame to this tool's.

    Shared by part placements and welds: applying it to one and not the other is
    what put B50's welds 14.55 mm inside the beam instead of on the joint.
    """
    scheduled = next(
        (p.manufacturing_length_mm for _a, p in project.all_parts()
         if p.part_type == "MAIN_MEMBER" and p.manufacturing_length_mm),
        None,
    )
    main = tekla.main
    fittings = [p for p in tekla.parts if not p.is_main and p.origin_local and p.extent_local]

    if fittings:
        lead = min(fittings, key=lambda p: p.origin_local[0] - p.extent_local[0] / 2.0)
        sx = lead.origin_local[0] + lead.extent_local[0] / 2.0     # its inner face
        shift = (sx, main.origin_local[1] if main else 0.0,
                 main.origin_local[2] if main else 0.0)
        basis = f"LEADING_FITTING_INNER_FACE:{lead.part_mark}"
        if scheduled:
            trail = max(fittings, key=lambda p: p.origin_local[0] + p.extent_local[0] / 2.0)
            far = trail.origin_local[0] - trail.extent_local[0] / 2.0 - sx
            if abs(far - scheduled) > 2.0 and main and main.origin_local:
                shift = (main.origin_local[0] - scheduled / 2.0,
                         main.origin_local[1], main.origin_local[2])
                basis = "MEMBER_SWEEP_CENTRE_UNVERIFIED"
        return shift, basis

    if main and main.origin_local:
        length = scheduled or (main.extent_local or (0.0, 0.0, 0.0))[0]
        return ((main.origin_local[0] - length / 2.0, main.origin_local[1],
                 main.origin_local[2]), "MEMBER_SWEEP_CENTRE")
    return ((0.0, 0.0, 0.0), "NONE")


def adopt_placements(project, tekla: TeklaAssembly) -> dict:
    """Adopt model part positions where the reconstruction could not prove them.

    Two frame corrections are needed before a model position means anything here.
    First, Tekla places the main member at its *uncut* origin, which on a clipped
    member is not the start face, so positions are re-referenced to the member
    start and to the member centreline. Second, the model reports part centres
    while this writer sweeps a solid from its origin, so a centre is converted to
    an extrusion start along that part's own thickness axis.

    Only positions and orientations are taken, and only for parts whose instance
    count matches, so a mismatch is reported rather than papered over.
    """
    shift, shift_basis = member_frame_shift(project, tekla)

    by_mark: dict[str, list[TeklaPart]] = {}
    for tp in tekla.parts:
        by_mark.setdefault(tp.part_mark or "?", []).append(tp)

    for _asm, part in project.all_parts():
        model = by_mark.get(part.part_mark, [])
        derived = part.instance_placements or (
            [part.placement_xyz] if part.placement_xyz else []
        )
        rows.append({
            "part_mark": part.part_mark,
            "derived_instances": len(derived),
            "model_instances": len(model),
            "count_agrees": len(derived) == len(model),
            "derived_xyz": [list(d) for d in derived][:8],
            "model_xyz": [list(m.origin_local) for m in model if m.origin_local][:8],
            "placement_status": part.placement_status,
        })
    return {
        "assembly": tekla.assembly_mark,
        "parts": rows,
        "count_mismatches": [r["part_mark"] for r in rows if not r["count_agrees"]],
    }


def member_frame_shift(project, tekla: TeklaAssembly) -> tuple[tuple[float, float, float], str]:
    """Offset from the model's member-local frame to this tool's.

    Shared by part placements and welds: applying it to one and not the other is
    what put B50's welds 14.55 mm inside the beam instead of on the joint.
    """
    scheduled = next(
        (p.manufacturing_length_mm for _a, p in project.all_parts()
         if p.part_type == "MAIN_MEMBER" and p.manufacturing_length_mm),
        None,
    )
    main = tekla.main
    fittings = [p for p in tekla.parts if not p.is_main and p.origin_local and p.extent_local]

    if fittings:
        lead = min(fittings, key=lambda p: p.origin_local[0] - p.extent_local[0] / 2.0)
        sx = lead.origin_local[0] + lead.extent_local[0] / 2.0     # its inner face
        shift = (sx, main.origin_local[1] if main else 0.0,
                 main.origin_local[2] if main else 0.0)
        basis = f"LEADING_FITTING_INNER_FACE:{lead.part_mark}"
        if scheduled:
            trail = max(fittings, key=lambda p: p.origin_local[0] + p.extent_local[0] / 2.0)
            far = trail.origin_local[0] - trail.extent_local[0] / 2.0 - sx
            if abs(far - scheduled) > 2.0 and main and main.origin_local:
                shift = (main.origin_local[0] - scheduled / 2.0,
                         main.origin_local[1], main.origin_local[2])
                basis = "MEMBER_SWEEP_CENTRE_UNVERIFIED"
        return shift, basis

    if main and main.origin_local:
        length = scheduled or (main.extent_local or (0.0, 0.0, 0.0))[0]
        return ((main.origin_local[0] - length / 2.0, main.origin_local[1],
                 main.origin_local[2]), "MEMBER_SWEEP_CENTRE")
    return ((0.0, 0.0, 0.0), "NONE")


def adopt_placements(project, tekla: TeklaAssembly) -> dict:
    """Adopt model part positions where the reconstruction could not prove them.

    Two frame corrections are needed before a model position means anything here.
    First, Tekla places the main member at its *uncut* origin, which on a clipped
    member is not the start face, so positions are re-referenced to the member
    start and to the member centreline. Second, the model reports part centres
    while this writer sweeps a solid from its origin, so a centre is converted to
    an extrusion start along that part's own thickness axis.

    Only positions and orientations are taken, and only for parts whose instance
    count matches, so a mismatch is reported rather than papered over.
    """
    # Locating the member's start face is the whole game here, and the member
    # itself cannot supply it: Tekla stores the *uncut* extrusion and clips it,
    # and the clip is not always symmetric (B35's is, B48's is not - assuming
    # symmetry put B48's end plates 225 mm inside the member).
    #
    # The assembly's own leading face is a reliable datum instead. The leftmost
    # part is the end plate, its outer face is the start of the assembly envelope,
    # and the member begins immediately behind it - so the member start is that
    # part's inner face. The result is checked against the far end before use.
    scheduled = next(
        (p.manufacturing_length_mm for _a, p in project.all_parts()
         if p.part_type == "MAIN_MEMBER" and p.manufacturing_length_mm),
        None,
    )
    main = tekla.main
    fittings = [p for p in tekla.parts if not p.is_main and p.origin_local and p.extent_local]

    shift = (0.0, 0.0, 0.0)
    shift_basis = "NONE"
    if fittings:
        lead = min(fittings, key=lambda p: p.origin_local[0] - p.extent_local[0] / 2.0)
        sx = lead.origin_local[0] + lead.extent_local[0] / 2.0     # its inner face
        shift = (sx, main.origin_local[1] if main else 0.0,
                 main.origin_local[2] if main else 0.0)
        shift_basis = f"LEADING_FITTING_INNER_FACE:{lead.part_mark}"

        if scheduled:
            trail = max(fittings, key=lambda p: p.origin_local[0] + p.extent_local[0] / 2.0)
            far = trail.origin_local[0] - trail.extent_local[0] / 2.0 - sx
            if abs(far - scheduled) > 2.0:
                # The trailing fitting does not sit on the far end, so the leading
                # one may not be an end plate either. Fall back and say so.
                if main and main.origin_local:
                    shift = (main.origin_local[0] - scheduled / 2.0,
                             main.origin_local[1], main.origin_local[2])
                    shift_basis = "MEMBER_SWEEP_CENTRE_UNVERIFIED"
    elif main and main.origin_local:
        length = scheduled or (main.extent_local or (0.0, 0.0, 0.0))[0]
        shift = (main.origin_local[0] - length / 2.0,
                 main.origin_local[1], main.origin_local[2])
        shift_basis = "MEMBER_SWEEP_CENTRE"

    by_mark: dict[str, list[TeklaPart]] = {}
    for tp in tekla.parts:
        if tp.origin_local and not tp.is_main:
            by_mark.setdefault(tp.part_mark or "?", []).append(tp)

    adopted: list[dict] = []
    skipped: list[dict] = []
    for _asm, part in project.all_parts():
        model = sorted(by_mark.get(part.part_mark, []), key=lambda t: t.origin_local[0])
        if not model:
            continue
        want = len(part.instance_placements) or (part.quantity_per_assembly or 0)
        if want and len(model) != want:
            skipped.append({"part_mark": part.part_mark, "derived": want,
                            "model": len(model), "reason": "INSTANCE_COUNT_MISMATCH"})
            continue

        # A placement the drawing already proved outranks the model (explicit
        # dimension, authority rank 2, over an authoritative model at rank 6), so
        # it is left alone. A material disagreement is reported instead of being
        # silently overwritten - which is also what stopped B50's proven -10/2911
        # end plates being nudged 0.05 mm by the model's rounding.
        if part.placement_status == "VALIDATED" and part.instance_placements:
            deltas = []
            for existing, m in zip(sorted(part.instance_placements),
                                   sorted(model, key=lambda z: z.origin_local[0])):
                centre = tuple(m.origin_local[i] - shift[i] for i in range(3))
                half_t = (part.thickness_mm or 0.0) / 2.0
                cand = tuple(centre[i] - half_t * (1.0 if i == 0 else 0.0) for i in range(3))
                deltas.append(max(abs(cand[i] - existing[i]) for i in range(3)))
            worst = max(deltas) if deltas else 0.0
            skipped.append({
                "part_mark": part.part_mark, "reason": "DRAWING_PROVEN_PLACEMENT_KEPT",
                "max_difference_mm": round(worst, 3),
                "note": ("model agrees within tolerance" if worst <= 1.0
                         else "MODEL DISAGREES - review"),
            })
            continue

        before = [list(x) for x in part.instance_placements]
        axes, notes, locs = [], [], []
        for m in model:
            frame = derive_axes(m.extent_local, part.thickness_mm, part.width_mm,
                                part.manufacturing_length_mm)
            axis, ref = frame or ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
            axes.append((axis, ref))
            centre = tuple(m.origin_local[i] - shift[i] for i in range(3))
            half_t = (part.thickness_mm or 0.0) / 2.0
            locs.append(tuple(round(centre[i] - half_t * axis[i], 3) for i in range(3)))
            notes.append(
                "position and orientation adopted from Tekla model" if frame
                else "position adopted from Tekla model; orientation UNRESOLVED"
            )
        part.instance_placements = locs
        part.instance_axes = axes
        part.instance_notes = notes
        part.instance_labels = [f"{part.part_mark}-{i + 1:02d}" for i in range(len(model))]
        part.placement_status = "VALIDATED_FROM_MODEL"
        part.validation_messages.append(
            f"PLACEMENTS_ADOPTED_FROM_MODEL: {len(model)} instances positioned from the "
            f"Tekla IFC; previously {before or 'unplaced'}."
        )
        adopted.append({"part_mark": part.part_mark, "instances": len(model),
                        "previous": before, "adopted": [list(x) for x in locs],
                        "frames": [list(a) for a, _r in axes]})

    return {"adopted": adopted, "skipped": skipped,
            "frame_shift_mm": [round(v, 3) for v in shift],
            "frame_shift_basis": shift_basis}


def adopt_welds(project, tekla: TeklaAssembly) -> dict:
    """Attach the model's welds to the assembly, in this tool's member frame."""
    from .fabrication_schema import SourceEvidence, Weld

    shift, _basis = member_frame_shift(project, tekla)
    welds = []
    for i, w in enumerate(tekla.welds, start=1):
        welds.append(Weld(
            weld_id=w.weld_id or f"W{i:03d}",
            weld_type=w.weld_type or "UNKNOWN",
            throat_a_mm=w.throat_a_mm,
            leg_z_mm=w.leg_z_mm,
            length_mm=w.length_mm,
            intermittent=w.intermittent,
            staggered=w.staggered,
            pitch_mm=w.pitch_e_mm,
            count=w.count_n,
            xyz=(tuple(w.xyz_local[i] - shift[i] for i in range(3))
                 if w.xyz_local else None),
            direction=w.direction_local,
            leg_axis=w.leg_axis_local,
            leg_axis2=w.leg_axis2_local,
            brep_faces=([[tuple(p[i] - shift[i] for i in range(3)) for p in loop]
                         for loop in w.brep_faces] if w.brep_faces else None),
            source="TEKLA_MODEL",
            evidence=SourceEvidence(
                source_object_ids=[f"TeklaWeld:{w.weld_id}"],
                extraction_method="DERIVED",
                raw_value=f"a={w.throat_a_mm} z={w.leg_z_mm} l={w.length_mm}",
                note="adopted from the Tekla IFC model",
            ),
        ))
    for sheet in project.sheets:
        for asm in sheet.assemblies:
            if asm.assembly_mark == tekla.assembly_mark:
                asm.welds = welds
    return {
        "assembly": tekla.assembly_mark,
        "frame_shift_mm": [round(v, 3) for v in shift],
        "welds": len(welds),
        "throats_mm": sorted({w.throat_a_mm for w in welds if w.throat_a_mm}),
        "legs_mm": sorted({w.leg_z_mm for w in welds if w.leg_z_mm}),
        "total_length_mm": round(sum(w.length_mm or 0.0 for w in welds), 1),
    }
