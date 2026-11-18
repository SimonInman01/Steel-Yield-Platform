"""Authoritative source cross-check: DSTV/NC1.

A controlled manufacturing export is far stronger evidence than anything read off
a drawing, so it is used to *audit* a PDF-derived reconstruction, not to patch it.
Where the two disagree the disagreement is reported: which of a drawing and a
model governs is a contract-policy decision, not something this module decides.

NC1 is also the only source here that carries machining face codes (v / o / u / h),
so it is what can retire HOLE_FACE_SEMANTICS_UNRESOLVED.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

# DSTV face codes.
FACE_NAMES = {"v": "web", "o": "top_flange", "u": "bottom_flange", "h": "rear_web"}


@dataclass
class NcHole:
    face: str
    x_mm: float
    y_mm: float
    diameter_mm: float
    slot_len_mm: float | None = None


@dataclass
class NcContour:
    """One AK block: the outline of a face, in that face's own (x, y) mm."""

    face: str
    points: list[tuple[float, float]] = field(default_factory=list)


@dataclass
class NcEndCut:
    """A non-square end, as a plane in member-centred coordinates.

    ``normal`` points out of the member along +x, ``x_at_centre`` is where the
    plane crosses the member axis. ``angle_deg`` is measured off square, so 0 is
    a plain saw cut.
    """

    end: str                       # START or FINISH
    normal: tuple[float, float, float]
    x_at_centre: float
    angle_deg: float
    evidence: str = ""


@dataclass
class NcPart:
    source_file: str
    order: str | None = None
    drawing: str | None = None
    phase: str | None = None
    part_mark: str | None = None
    material: str | None = None
    quantity: int | None = None
    profile: str | None = None
    profile_code: str | None = None
    length_mm: float | None = None
    depth_mm: float | None = None
    width_mm: float | None = None
    flange_thickness_mm: float | None = None
    web_thickness_mm: float | None = None
    radius_mm: float | None = None
    mass_per_m: float | None = None
    holes: list[NcHole] = field(default_factory=list)
    contours: list[NcContour] = field(default_factory=list)
    end_cuts: list[NcEndCut] = field(default_factory=list)

    @property
    def hole_faces(self) -> set[str]:
        return {h.face for h in self.holes}


_NUM = re.compile(r"^-?\d+(?:\.\d+)?$")


def parse_nc1(path: str | Path) -> NcPart:
    """Parse the ST header and BO (hole) block of a DSTV NC1 file."""
    path = Path(path)
    raw = path.read_text(encoding="utf-8", errors="replace").splitlines()
    part = NcPart(source_file=path.name)

    block = None
    header: list[str] = []
    for line in raw:
        tag = line.strip()
        if tag in ("ST", "BO", "AK", "IK", "SI", "SC", "KA", "EN", "PU", "KO"):
            block = tag
            continue
        if block == "ST":
            header.append(line.rstrip())
        elif block == "AK":
            fields = line.split()
            if not fields:
                continue
            # The first line of a block carries the face code; the rest are bare
            # vertices belonging to the face most recently named.
            if fields[0] in FACE_NAMES:
                ak_face = fields[0]
                part.contours.append(NcContour(face=ak_face))
                fields = fields[1:]
            if not part.contours or len(fields) < 2:
                continue
            try:
                x = float(re.sub(r"[^0-9.\-]", "", fields[0]))
                y = float(re.sub(r"[^0-9.\-]", "", fields[1]))
            except ValueError:
                continue
            part.contours[-1].points.append((x, y))
        elif block == "BO":
            fields = line.split()
            if len(fields) < 4 or fields[0] not in FACE_NAMES:
                continue
            face = fields[0]
            # The X token may carry a trailing contour flag, e.g. "384.00o".
            xs, ys = fields[1], fields[2]
            x = float(re.sub(r"[^0-9.\-]", "", xs))
            y = float(re.sub(r"[^0-9.\-]", "", ys))
            dia = float(fields[3])
            part.holes.append(NcHole(face=face, x_mm=x, y_mm=y, diameter_mm=dia))

    # The ST block is positional, not typed: order, drawing, phase, piece, steel
    # quality, quantity, profile, code, then the numeric block. Sorting fields by
    # whether they look numeric silently shifts every value by one.
    vals = [h.strip() for h in header if h.strip() != ""]
    if vals and vals[0].startswith("**"):
        vals = vals[1:]

    def at(i: int) -> str | None:
        return vals[i] if i < len(vals) else None

    part.order = at(0)
    part.drawing = at(1)
    part.phase = at(2)
    part.part_mark = at(3)
    part.material = at(4)
    try:
        part.quantity = int(float(at(5))) if at(5) else None
    except ValueError:
        part.quantity = None
    part.profile = at(6)
    part.profile_code = at(7)

    dims: list[float] = []
    for v in vals[8:]:
        if _NUM.match(v):
            dims.append(float(v))
        else:
            break
    for attr, i in (("length_mm", 0), ("depth_mm", 1), ("width_mm", 2),
                    ("flange_thickness_mm", 3), ("web_thickness_mm", 4),
                    ("radius_mm", 5), ("mass_per_m", 6)):
        if i < len(dims):
            setattr(part, attr, dims[i])
    part.end_cuts = derive_end_cuts(part)
    return part


SQUARE_TOL_MM = 0.5


def derive_end_cuts(part: NcPart) -> list[NcEndCut]:
    """Read a raked or mitred end off the web contour.

    The web outline is the one that sees the cut across the full depth, so it is
    what states the angle. C1's reads 5746.83 at the bottom and 5785.16 at the
    top of a 230 deep section - a single plane at 9.46 degrees off square, and
    the flange outlines agree with it exactly (5746.83 + 12/230 x 38.33 =
    5748.83, the value DSTV prints for the bottom flange). A cut is only reported
    when the two ends of that edge actually differ, so a plain saw cut stays
    square rather than acquiring a fractional angle from rounding.
    """
    import math

    # Plates only ever have the one face, and its outline is the plate shape:
    # F53's angled corners are snipes cut to clear a root radius, not an end cut.
    # Reading them as a rake tilts a perfectly square stiffener by 10.8 degrees.
    if (part.profile_code or "").strip().upper() == "B":
        return []
    web = next((c for c in part.contours if c.face == "v" and len(c.points) >= 4), None)
    if not web or not part.depth_mm or not part.length_mm:
        return []
    depth = float(part.depth_mm)
    length = float(part.length_mm)
    out: list[NcEndCut] = []
    for end, keep in (("FINISH", max), ("START", min)):
        # The two vertices of the outline that lie on this end of the part.
        edge = [p for p in web.points
                if abs(p[0] - (length if end == "FINISH" else 0.0))
                <= max(60.0, length * 0.02)]
        lo = next((p for p in edge if abs(p[1]) <= SQUARE_TOL_MM), None)
        hi = next((p for p in edge if abs(p[1] - depth) <= SQUARE_TOL_MM), None)
        if lo is None or hi is None:
            continue
        run = hi[0] - lo[0]
        if abs(run) <= SQUARE_TOL_MM:
            continue                       # square cut: nothing to model
        # Plane through both vertices. Member z is the depth measured from the
        # centreline, so y=0 is z=-depth/2 and y=depth is z=+depth/2.
        nx, nz = depth, -run
        n = math.hypot(nx, nz)
        nx, nz = nx / n, nz / n
        if end == "START":
            nx, nz = -nx, -nz
        x_centre = (lo[0] + hi[0]) / 2.0
        out.append(NcEndCut(
            end=end,
            normal=(round(nx, 6), 0.0, round(nz, 6)),
            x_at_centre=round(x_centre, 3),
            angle_deg=round(abs(math.degrees(math.atan2(run, depth))), 3),
            evidence=(f"AK face v: x={lo[0]:.2f} at depth 0, x={hi[0]:.2f} at "
                      f"depth {depth:.0f}"),
        ))
    return out


def find_nc1(directory: str | Path, part_mark: str) -> Path | None:
    d = Path(directory)
    if not d.is_dir():
        return None
    for cand in (f"{part_mark}.nc1", f"{part_mark}.NC1", f"{part_mark}.nc"):
        p = d / cand
        if p.is_file():
            return p
    hits = [p for p in d.rglob("*.nc1") if p.stem.upper() == part_mark.upper()]
    return hits[0] if hits else None


# --------------------------------------------------------------------------
# Comparison
# --------------------------------------------------------------------------

def _cmp(name: str, derived, authoritative, tol: float = 0.5) -> dict:
    if derived is None:
        verdict = "NOT_DERIVED"
        agree = None
    elif authoritative is None:
        verdict = "NOT_IN_SOURCE"
        agree = None
    elif isinstance(derived, (int, float)) and isinstance(authoritative, (int, float)):
        agree = abs(float(derived) - float(authoritative)) <= tol
        verdict = "AGREE" if agree else "CONFLICT"
    else:
        agree = str(derived).strip().upper() == str(authoritative).strip().upper()
        verdict = "AGREE" if agree else "CONFLICT"
    return {"field": name, "derived": derived, "authoritative": authoritative,
            "verdict": verdict, "agree": agree}


def compare_part_to_nc1(part, nc: NcPart, hole_tol_mm: float = 0.5) -> dict:
    """Audit one reconstructed part against its NC1. Reports; never mutates."""
    prof = part.profile
    is_plate = nc.profile_code == "B" or (prof is not None and prof.family == "PLT")

    if is_plate:
        # For DSTV code B the numeric block is length / width / thickness - it does
        # not carry an I-section's depth and flange dimensions, and the profile name
        # is just "PLT<t>". Comparing it against an I-section layout invents
        # conflicts that are purely an artefact of the mapping.
        rows = [
            _cmp("part_mark", part.part_mark, nc.part_mark),
            _cmp("material", part.material.grade if part.material else None, nc.material),
            _cmp("length_mm", part.manufacturing_length_mm, nc.length_mm),
            _cmp("plate_width_mm", prof.width_mm if prof else None, nc.depth_mm),
            _cmp("plate_thickness_mm", part.thickness_mm, nc.width_mm),
        ]
    else:
        rows = [
            _cmp("part_mark", part.part_mark, nc.part_mark),
            _cmp("profile", prof.designation if prof else None, nc.profile),
            _cmp("material", part.material.grade if part.material else None, nc.material),
            _cmp("length_mm", part.manufacturing_length_mm, nc.length_mm),
            _cmp("depth_mm", prof.depth_mm if prof else None, nc.depth_mm),
            _cmp("width_mm", prof.width_mm if prof else None, nc.width_mm),
            _cmp("web_thickness_mm", prof.web_thickness_mm if prof else None, nc.web_thickness_mm),
            _cmp("flange_thickness_mm",
                 prof.flange_thickness_mm if prof else None, nc.flange_thickness_mm),
        ]

    # A hole count is only comparable once the along-member datum is proven; with
    # X unresolved the extraction cannot claim to have found exactly the same set.
    positional_ready = any(h.x_mm is not None for h in part.features.holes) or not part.features.holes
    if positional_ready:
        rows.append(_cmp("hole_count", len(part.features.holes), len(nc.holes)))
    else:
        rows.append({"field": "hole_count", "derived": len(part.features.holes),
                     "authoritative": len(nc.holes),
                     "verdict": "NOT_COMPARABLE_DATUM_UNRESOLVED", "agree": None})

    derived = part.features.holes
    nc_rows = [(h.face, round(h.x_mm, 2), round(h.y_mm, 2), round(h.diameter_mm, 2))
               for h in nc.holes]

    # Diameters and the set of hole heights are comparable even when the
    # along-member datum was never proven, so they are scored separately.
    d_dia = sorted({round(h.diameter_mm, 2) for h in derived if h.diameter_mm})
    n_dia = sorted({round(h.diameter_mm, 2) for h in nc.holes})
    d_y = sorted({round(h.y_mm, 1) for h in derived if h.y_mm is not None})
    n_y = sorted({round(h.y_mm, 1) for h in nc.holes})
    d_faces = sorted({h.face for h in derived if h.face})
    n_faces = sorted(nc.hole_faces)

    matched = 0
    unmatched_derived = []
    pool = list(nc_rows)
    for h in derived:
        if h.x_mm is None or h.y_mm is None:
            continue
        key = None
        for cand in pool:
            if (cand[0] == (h.face or cand[0])
                    and abs(cand[1] - h.x_mm) <= hole_tol_mm
                    and abs(cand[2] - h.y_mm) <= hole_tol_mm
                    and abs(cand[3] - (h.diameter_mm or 0)) <= hole_tol_mm):
                key = cand
                break
        if key:
            pool.remove(key)
            matched += 1
        else:
            unmatched_derived.append(
                {"feature_id": h.feature_id, "face": h.face,
                 "x_mm": h.x_mm, "y_mm": h.y_mm, "d_mm": h.diameter_mm}
            )

    positional = any(h.x_mm is not None for h in derived)
    return {
        "nc1_file": nc.source_file,
        "fields": rows,
        "field_conflicts": [r for r in rows if r["verdict"] == "CONFLICT"],
        "holes": {
            "derived_count": len(derived),
            "authoritative_count": len(nc.holes),
            "positionally_matched": matched if positional else None,
            "unmatched_derived": unmatched_derived[:20],
            "unmatched_authoritative": len(pool) if positional else None,
            "diameters_derived": d_dia,
            "diameters_authoritative": n_dia,
            "diameters_agree": d_dia == n_dia,
            "hole_heights_derived": d_y,
            "hole_heights_authoritative": n_y,
            "hole_heights_agree": d_y == n_y,
            "faces_derived": d_faces,
            "faces_authoritative": n_faces,
            "faces_agree": d_faces == n_faces,
            "along_member_x_derived": positional,
        },
    }


def audit_project(project, nc1_dir: str | Path) -> dict:
    """Compare every reconstructed part against its NC1, where one exists."""
    out: dict = {"nc1_dir": str(nc1_dir), "parts": [], "missing": []}
    for _asm, part in project.all_parts():
        path = find_nc1(nc1_dir, part.part_mark)
        if path is None:
            out["missing"].append(part.part_mark)
            continue
        nc = parse_nc1(path)
        out["parts"].append({"part_mark": part.part_mark, **compare_part_to_nc1(part, nc)})
    conflicts = sum(len(p["field_conflicts"]) for p in out["parts"])
    out["summary"] = {
        "parts_audited": len(out["parts"]),
        "parts_without_nc1": len(out["missing"]),
        "field_conflicts": conflicts,
    }
    return out


# --------------------------------------------------------------------------
# Adopting authoritative geometry
# --------------------------------------------------------------------------

def apply_nc1_features(part, nc: NcPart) -> dict:
    """Adopt the NC1's hole geometry as the governing feature set for a part.

    A DSTV/NC1 export is a controlled manufacturing document, so where one is
    supplied it outranks anything read off a drawing (authority rank 6 in
    rules/authority_policy.yaml). Adoption is explicit and one-way: every hole is
    re-stamped with NC1 provenance so nothing in the output can later be mistaken
    for a drawing-derived measurement, and the drawing-derived values it displaced
    are kept in the returned record for audit.

    This is the only path by which a member's along-member hole positions can
    become VALIDATED, because a shortened elevation cannot supply them.
    """
    from .fabrication_schema import Hole, ReleaseState, SourceEvidence

    previous = [
        {"feature_id": h.feature_id, "x_mm": h.x_mm, "y_mm": h.y_mm,
         "diameter_mm": h.diameter_mm, "face": h.face,
         "coordinate_status": h.coordinate_status}
        for h in part.features.holes
    ]

    adopted: list[Hole] = []
    for i, h in enumerate(nc.holes, start=1):
        adopted.append(Hole(
            feature_id=f"{part.part_mark}-NC{i:03d}",
            kind="ROUND",
            diameter_mm=h.diameter_mm,
            x_mm=h.x_mm,
            y_mm=h.y_mm,
            face=h.face,
            datum=("PART_LOCAL_DSTV_X_ALONG_LENGTH_Y_ON_FACE"),
            coordinate_status="AUTHORITATIVE_DSTV_NC1",
            validation_status=ReleaseState.VALIDATED,
            block_reason=None,
            evidence=SourceEvidence(
                source_object_ids=[nc.source_file],
                extraction_method="DERIVED",
                raw_value=f"{h.face} {h.x_mm:.2f} {h.y_mm:.2f} d{h.diameter_mm:.2f}",
                confidence=1.0,
                note=f"adopted from authoritative DSTV/NC1 {nc.source_file}",
            ),
        ))

    part.features.holes = adopted
    part.features.validation_status = ReleaseState.VALIDATED
    part.local_datum_convention = "PART_LOCAL_DSTV_X_ALONG_LENGTH"
    if part.profile_rotation_deg is None:
        part.profile_rotation_deg = 0.0
    part.validation_messages.append(
        f"FEATURES_ADOPTED_FROM_NC1 ({nc.source_file}): {len(adopted)} holes, "
        f"faces {sorted({h.face for h in adopted}) or 'none'}; "
        f"{len(previous)} drawing-derived candidates superseded."
    )
    return {
        "part_mark": part.part_mark,
        "nc1_file": nc.source_file,
        "adopted_holes": len(adopted),
        "superseded_drawing_candidates": previous,
        "faces": sorted({h.face for h in adopted}),
    }


def adopt_authoritative_features(project, nc1_dir: str | Path) -> dict:
    """Adopt NC1 features for every part that has one."""
    out: dict = {"nc1_dir": str(nc1_dir), "adopted": [], "no_nc1": []}
    for _asm, part in project.all_parts():
        path = find_nc1(nc1_dir, part.part_mark)
        if path is None:
            out["no_nc1"].append(part.part_mark)
            continue
        out["adopted"].append(apply_nc1_features(part, parse_nc1(path)))
    return out
