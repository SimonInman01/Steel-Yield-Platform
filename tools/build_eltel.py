"""Read an ELTEL part sheet and write it out as IFC.

Kept as a tool rather than a notebook because the run has to be repeatable:
every figure it prints is one a reviewer checks against the sheet.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# The source filenames carry Polish diacritics and the Windows console is
# cp1252, so printing one raises where the work itself succeeded.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import hashlib                                             # noqa: E402

import pymupdf                                              # noqa: E402

from src.eltel_sheet import build, lay_out                  # noqa: E402
from src.fabrication_schema import (DrawingSheet,           # noqa: E402
                                    FabricationProject, Provenance)
from src.feature_evidence import write as write_evidence     # noqa: E402
from src.ifc_fmv_writer import FmvWriter                    # noqa: E402


def main(pdf: str, mark: str, out: str) -> None:
    page = pymupdf.open(pdf)[0]
    from src import issue_register
    from src.review_answers import Decision
    con = issue_register.connect()
    answers = [Decision(part=r["part"], question=r["question"],
                        answered=r["answered"], value=r["value"],
                        teaches=r["teaches"], author=r["author"], at=r["at"])
               for r in issue_register.answers_for(con, mark)]
    con.close()
    assembly, report = build(page, mark, decisions=answers)
    if answers:
        print(f"{len(answers)} reviewer answers applied")
        for line in report.get("decisions").used:
            print(f"   {line}")
    from src.eltel_sheet import plate_details
    from src.pdf_vector import extract
    details = plate_details(page, extract(page).circles)
    lay_out(assembly)

    print(f"labels {report['labels']}  chains {report['chains']}  "
          f"parts {report['parts']}")
    holes = sum(len(p.features.holes) for p in assembly.parts)
    print(f"holes {holes}  parts with holes "
          f"{sum(1 for p in assembly.parts if p.features.holes)}")
    kids = [p for p in assembly.parts if p.parent_mark]
    print(f"parts nested under another: "
          f"{sorted((p.part_mark, p.parent_mark) for p in kids) or None}")
    for line in report["refused"]:
        print(f"  refused: {line}")
    print(f"  merged: {len(report['merged'])} duplicate labels folded")
    for p in sorted(assembly.parts, key=lambda p: p.part_mark):
        print(f"    {p.part_mark:<6} {p.profile.designation:<16} "
              f"x{p.quantity_per_assembly}  {len(p.features.holes)} holes"
              + (f"  [in {p.parent_mark}]" if p.parent_mark else ""))
    if not out:
        return assembly, report

    data = Path(pdf).read_bytes()
    sheet = DrawingSheet(
        sheet_id=mark,
        provenance=Provenance(
            source_file=Path(pdf).name, source_path=str(pdf),
            sha256=hashlib.sha256(data).hexdigest(), file_size=len(data),
            page_count=1, source_system="ELTEL"),
        assemblies=[assembly],
        general_notes=[
            "Note 1: the erection positions are on assembly drawing 10008156, "
            "so every piece here is laid on a nominal rack for viewing",
            "Note 2: material S355J2 throughout"])
    project = FabricationProject(sheets=[sheet])
    writer = FmvWriter(project, author="claude")
    f = writer.build()
    written = writer.write(out)
    side = write_evidence(project, written, details)

    nests = f.by_type("IfcElementAssembly")
    print(f"\nIFC {written}")
    print(f"  assemblies {len(nests)}: "
          f"{sorted(a.Name for a in nests)}")
    print(f"  members {len(f.by_type('IfcMember'))}  "
          f"plates {len(f.by_type('IfcPlate'))}  "
          f"openings {len(f.by_type('IfcOpeningElement'))}")
    import ifcopenshell.geom
    st = ifcopenshell.geom.settings()
    built = 0
    for el in f.by_type("IfcMember") + f.by_type("IfcPlate"):
        if not el.Representation:
            continue
        try:
            shape = ifcopenshell.geom.create_shape(st, el)
            if len(shape.geometry.verts) > 0:
                built += 1
        except Exception:
            pass
    print(f"  solids that build: {built}")
    print(f"  feature evidence: {side.name}")
    return assembly, report


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "")
