"""Convert an SDS2 beam detail to an IFC2X3 Fabrication Manufacturing View.

    python tools/convert_sds2.py <sheet.pdf> <out_dir>

Reads the sheet with the vector-text decoder, resolves the section from the AISC
catalogue, and writes through the same IFC writer and feature ledger the Tekla
route uses - so the output is checked the same way, and any feature that goes in
and does not come out is reported rather than lost.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pymupdf

from src.fabrication_schema import (
    Assembly,
    Provenance,
    DrawingSheet,
    EndCut,
    FabricationProject,
    Cope,
    Hole,
    ManufacturingFeatures,
    Part,
    ProfileDef,
    ReleaseState,
    SourceEvidence,
)
from src.ifc_fmv_writer import FmvWriter
from src.imperial import MM_PER_INCH, format_imperial, parse_inches
from src.profile_normalise import Catalogues
from src.sds2_source import (
    calibrate,
    find_copes,
    end_cut_normals,
    hole_positions,
    read,
    section_band,
)
from src.validation import reconcile_features
from src.vector_text import assemble, load_table, text_runs

BOLT_GAUGE_IN = 5.5          # the spacing between the two columns of a bolt group
GLYPHS = Path("catalogues/glyphs/sds2.json")


def _member_right(page, band) -> float:
    """Page x of the member's far end, from the flange line itself."""
    top = band[0]
    right = None
    for path in page.get_drawings():
        if path.get("type") != "s":
            continue
        for item in path["items"]:
            if item[0] != "l":
                continue
            a, b = item[1], item[2]
            if abs(a.y - top) > 0.4 or abs(b.y - top) > 0.4:
                continue
            x = max(a.x, b.x)
            right = x if right is None else max(right, x)
    return right if right is not None else 0.0


def _member_end(page, scale: float, band) -> float:
    """Page x of the member's left end, from the flange lines themselves."""
    top = band[0]
    left = None
    for path in page.get_drawings():
        if path.get("type") != "s":
            continue
        for item in path["items"]:
            if item[0] != "l":
                continue
            a, b = item[1], item[2]
            if abs(a.y - top) > 0.4 or abs(b.y - top) > 0.4:
                continue
            x = min(a.x, b.x)
            left = x if left is None else min(left, x)
    return left if left is not None else 0.0


def build(pdf: Path) -> tuple[FabricationProject, dict]:
    doc = pymupdf.open(str(pdf))
    page = doc[0]
    table = load_table(GLYPHS)
    raw = text_runs(page, table)
    strings = assemble([r for r in raw
                        if r.text.strip() and set(r.text.strip()) - {"◉", " "}])

    info = read(strings)
    info.hole_marks = read(raw).hole_marks
    if not (info.profile and info.cut_length_in):
        raise SystemExit("could not read the piece mark, section and length")

    cats = Catalogues()
    hit = cats.lookup_section(info.profile)
    if hit is None:
        raise SystemExit(f"{info.profile} is not in the catalogue")
    family, ifc_class, sec = hit

    scale = calibrate(info.hole_marks, BOLT_GAUGE_IN)
    band = section_band(page, scale, sec["h"])
    length_mm = info.cut_length_in * MM_PER_INCH

    ev = SourceEvidence(extraction_method="NATIVE_VECTOR",
                        raw_value=f"{info.profile} {format_imperial(info.cut_length_in)}")
    profile = ProfileDef(
        designation=info.profile, raw_text=info.profile, catalogue_id=info.profile,
        family=family, ifc_profile_class=ifc_class, depth_mm=sec["h"],
        width_mm=sec["b"], web_thickness_mm=sec["tw"], flange_thickness_mm=sec["tf"],
        fillet_radius_mm=sec["r"], mass_per_m=sec["mass_per_m"], resolved=True,
        evidence=ev,
    )

    # Holes, with the ordinates that were decoded for the groups that carry one.
    ordinates = []
    for r in strings:
        if not r.vertical:
            continue
        try:
            from src.imperial import parse_inches
            val = parse_inches(r.text)
        except Exception:
            continue
        if 0.0 < val < info.cut_length_in:
            ordinates.append(((r.x0 + r.x1) / 2.0, val))

    member_end = _member_end(page, scale, band)
    placed = hole_positions(info.hole_marks, band, scale, ordinates, member_end, length_mm)

    holes = []
    for i, (x, z, basis) in enumerate(placed, 1):
        holes.append(Hole(
            feature_id=f"{info.piece_mark}-H{i:03d}",
            kind="ROUND", diameter_mm=0.75 * MM_PER_INCH,
            x_mm=round(x, 2), y_mm=round(sec["b"] / 2.0 + z * 0.0, 2),
            face="v", datum="MEMBER_LOCAL_X_FROM_END1_Y_FROM_BOTTOM_FLANGE",
            coordinate_status=basis,
            validation_status=ReleaseState.REVIEW_REQUIRED,
            block_reason=None if basis == "ORDINATE" else
            "HOLE_X_MEASURED_NOT_FROM_A_PRINTED_ORDINATE",
            evidence=SourceEvidence(extraction_method="NATIVE_VECTOR",
                                    raw_value=f"bolt marker, z {z:+.1f} mm from centreline"),
        ))
    # y is measured up the web from the bottom flange, as DSTV face v expects.
    for hole, (_x, z, _b) in zip(holes, placed):
        hole.y_mm = round(sec["h"] / 2.0 + z, 2)

    # End reliefs, measured off the drawn step and confirmed by the callout
    # beside each one.
    printed = []
    for r in strings:
        try:
            v = parse_inches(r.text)
        except Exception:
            continue
        if 0.2 < v < 30.0:
            printed.append(((r.x0 + r.x1) / 2.0, v))
    member_x1 = member_end + length_mm * scale
    raw_copes = find_copes(page, band, scale, length_mm, member_end,
                           _member_right(page, band), sec["tf"], printed_in=printed)
    copes = [Cope(
        end=c["end"], flange=c["flange"],
        length_mm=c["length_mm"], depth_mm=c["depth_mm"], radius_mm=c["radius_mm"],
        source="DRAWING",
        evidence=SourceEvidence(
            extraction_method="NATIVE_VECTOR",
            raw_value=f"flat {c['flat_mm']:.2f} mm drawn, callout {c['printed_length_in']} in",
            note="length is the callout; the drawn flat stops at the fillet",
        ),
    ) for c in raw_copes]

    nx, _far = end_cut_normals(info.slope_deg or 0.0)
    cuts = []
    if info.slope_deg:
        for end, sign in (("START", -1.0), ("FINISH", 1.0)):
            cuts.append(EndCut(
                end=end,
                normal=(sign * nx[0], 0.0, sign * nx[2]),
                x_at_centre=0.0 if end == "START" else length_mm,
                angle_deg=round(info.slope_deg, 3), source="DRAWING",
                evidence=SourceEvidence(
                    extraction_method="DERIVED",
                    raw_value=f"work points {[format_imperial(v) for v in info.work_points_in]}"
                              f" over P/P {format_imperial(info.pp_length_in)}",
                    note="cut plumb in the erected position; both ends parallel",
                ),
            ))

    member = Part(
        part_mark=info.piece_mark or "UNKNOWN", assembly_mark=info.piece_mark or "UNKNOWN",
        part_type="MAIN_MEMBER", ifc_class="IfcBeam",
        profile=profile, manufacturing_length_mm=round(length_mm, 2),
        material_grade=info.grade, quantity_per_assembly=1,
        placement_xyz=(0.0, 0.0, 0.0), placement_status="VALIDATED",
        instance_placements=[(0.0, 0.0, 0.0)], instance_labels=[info.piece_mark or "M"],
        local_datum_convention="MEMBER_LOCAL_END1_ORIGIN_X_ALONG_AXIS",
        features=ManufacturingFeatures(holes=holes, end_cuts=cuts,
                                       cope_features=copes),
        evidence=ev,
    )

    assembly = Assembly(
        assembly_mark=info.piece_mark or "UNKNOWN", quantity=1,
        overall_length_mm=round(info.pp_length_in * MM_PER_INCH, 2),
        parts=[member],
    )
    data = pdf.read_bytes()
    sheet = DrawingSheet(
        sheet_id=pdf.stem,
        provenance=Provenance(
            source_file=pdf.name, source_path=str(pdf),
            sha256=hashlib.sha256(data).hexdigest(), file_size=len(data),
            page_count=1, source_system="SDS2",
        ),
        assemblies=[assembly],
        general_notes=[f"P/P {format_imperial(info.pp_length_in)}",
                       f"work points {[format_imperial(v) for v in info.work_points_in]}"],
    )
    project = FabricationProject(sheets=[sheet])
    diag = {
        "reading": {
            "piece_mark": info.piece_mark, "profile": info.profile, "grade": info.grade,
            "cut_length": format_imperial(info.cut_length_in),
            "pp_length": format_imperial(info.pp_length_in),
            "slope_deg": round(info.slope_deg or 0.0, 3),
            "scale_pt_per_mm": round(scale, 6),
            "section_band_pt": band,
            "holes": len(holes),
            "holes_from_ordinate": sum(1 for h in holes if h.coordinate_status == "ORDINATE"),
            "copes": [f"{c.end} {c.flange} {c.length_mm:g}x{c.depth_mm:g} r{c.radius_mm:g}"
                      for c in copes],
        }
    }
    doc.close()
    return project, diag


def main(argv):
    if len(argv) < 3:
        raise SystemExit(__doc__)
    pdf, out_dir = Path(argv[1]), Path(argv[2])
    out_dir.mkdir(parents=True, exist_ok=True)
    project, diag = build(pdf)
    for k, v in diag["reading"].items():
        print(f"  {k:<22} {v}")
    ifc = out_dir / f"{pdf.stem}_Fabrication_Manufacturing_View_Draft.ifc"
    writer = FmvWriter(project, schema="IFC2X3", author="pdf_fabrication_interpreter")
    writer.build()
    writer.write(ifc)
    ledger = reconcile_features(project, ifc)
    print("\n  feature ledger:")
    for row in ledger["rows"]:
        print(f"     {row['feature']:<16} {row['found_in_file']}/{row['expected_in_file']}"
              f"   {'ok' if row['accounted'] else 'LOST IN WRITE'}")
    for e in ledger["errors"]:
        print("  ", e)
    print(f"\n  written: {ifc}")


if __name__ == "__main__":
    main(sys.argv)
