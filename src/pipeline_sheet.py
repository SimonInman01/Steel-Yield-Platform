"""The layout pipeline (src/cli.py) as a converter-app reader.

The Dutch kolom and merk sheets, the Polish ELTEL member sheets and bare Tekla
assemblies are read by the original pipeline, which writes its own run folder.
The app wants every reader to answer ``bundle(pdf) -> (project, report,
sheet)`` so it can rank revisions, write IFC and NC1 and show evidence the same
way for every source; this adapter runs the pipeline into a scratch folder and
hands back what it made.
"""
from __future__ import annotations

import tempfile
from pathlib import Path


def bundle(pdf: str | Path, page_no: int = 0):
    from . import cli
    pdf = Path(pdf)
    out = Path(tempfile.mkdtemp(prefix="pipeline_"))
    res = cli.convert(pdf, out, page=page_no)
    project, diag = res["project"], res["diag"]
    prov = project.sheets[0].provenance
    rows = []
    for asm in project.sheets[0].assemblies:
        for p in asm.parts:
            rows.append({"mark": p.part_mark, "qty": p.quantity_per_assembly,
                         "description": p.profile.designation if p.profile else None,
                         "length": p.manufacturing_length_mm,
                         "grade": p.material.grade if p.material else None})
    sheet = {
        "pdf": pdf,
        "title": {"fields": dict(diag.get("title_block_keys") or {}),
                  "drawing_number": prov.drawing_number,
                  "revision": prov.drawing_revision, "revisions": []},
        "bom": {"found": bool(rows), "rows": rows, "read_by": "pipeline schedule"},
        "pipeline_outputs": res.get("outputs", {}),
    }
    report = {"drawing_type": diag.get("drawing_type"),
              "notation": diag.get("notation"),
              "views": diag.get("views"),
              "ifc_check": res.get("ifc_check")}
    return project, report, sheet
