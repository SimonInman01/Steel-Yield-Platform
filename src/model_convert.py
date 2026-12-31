"""Convert a model source - NC1 files or an IFC - to the same outputs as a drawing.

IFC (the fabrication manufacturing view), NC1 for the parts a named reviewer
approves, the bill of work, the features JSON and a short report, all written
from the one model the reader built.

A model is not a drawing, so three drawing checks do not apply and are
lifted, with a note on the part saying so: there is no title block to give a
drawing status or revision, and a part laid out on a viewing rack needs no
erection position to be cut. Everything else - unread profiles, holes whose
position is not yet carried, the reviewer's approval - still blocks.
"""

from __future__ import annotations

import json
from pathlib import Path

from .fabrication_schema import ReleaseState

NOT_FOR_MODELS = ("DRAWING_STATUS_", "DRAWING_REVISION_", "PART_PLACEMENT_LAID_OUT")


def kind_of(source: Path) -> str | None:
    """"NC1", "IFC", "DXF" (profiles; DWG too) or None for what a path holds."""
    s = source.suffix.lower()
    if source.is_file():
        return {".nc1": "NC1", ".ifc": "IFC", ".dxf": "DXF", ".dwg": "DXF"}.get(s)
    if source.is_dir():
        files = [p for p in source.iterdir() if p.is_file()]
        if any(p.suffix.lower() == ".pdf" for p in files):
            return None
        if any(p.suffix.lower() == ".nc1" for p in files):
            return "NC1"
        if len([p for p in files if p.suffix.lower() == ".ifc"]) == 1:
            return "IFC"
        if any(p.suffix.lower() in (".dxf", ".dwg") for p in files):
            return "DXF"
    return None


def read(source: Path):
    kind = kind_of(source)
    if kind == "NC1":
        from .nc1_reader import read as read_nc1
        project, report = read_nc1(source)
    elif kind == "IFC":
        from .ifc_reader import read as read_ifc
        ifc = source if source.is_file() else next(
            p for p in source.iterdir() if p.suffix.lower() == ".ifc")
        project, report = read_ifc(ifc)
    elif kind == "DXF":
        from .dxf_reader import read_profiles
        project, report = read_profiles(source)
    else:
        raise ValueError(f"not an NC1 file or folder, an IFC or DXF: {source}")
    _lift_drawing_checks(project)
    return project, report


def _lift_drawing_checks(project) -> None:
    project.blockers = [b for b in project.blockers if not b.startswith(NOT_FOR_MODELS)]
    for _a, p in project.all_parts():
        lifted = [r for r in p.nc_block_reasons if r.startswith(NOT_FOR_MODELS)]
        if not lifted:
            continue
        p.nc_block_reasons = [r for r in p.nc_block_reasons if not r.startswith(NOT_FOR_MODELS)]
        p.validation_messages.append(
            "MODEL_SOURCE: drawing status, revision and erection position do not "
            "apply to a part read from a model")
        if p.release_state == ReleaseState.BLOCKED_RFI and not any(
                r.startswith("OPEN_CONFLICT") for r in p.nc_block_reasons):
            p.release_state = ReleaseState.REVIEW_REQUIRED


def convert_model(source: Path, out_dir: Path, schema: str = "IFC4",
                  author: str | None = None, reviewer: str | None = None) -> dict:
    from . import bill_of_work, dstv_nc1
    from .ifc_fmv_writer import FmvWriter
    from .nc_release import approve_for_nc, write_nc_register
    from .validation import validate_ifc, write_features_json

    source, out_dir = Path(source), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    project, report = read(source)
    stem = source.stem

    if reviewer:
        report["reviewer"] = {"name": reviewer, "approved": [
            p.part_mark for _a, p in project.all_parts() if approve_for_nc(p, reviewer)]}

    ifc_path = out_dir / f"{stem}_Fabrication_Manufacturing_View_Draft.ifc"
    writer = FmvWriter(project, schema=schema, author=author or "pdf_fabrication_interpreter")
    writer.build()
    writer.write(ifc_path)
    ifc_check = validate_ifc(ifc_path)

    nc = dstv_nc1.write(project, out_dir / "nc1", source_file=source.name)
    bow = bill_of_work.rows_for(project, report, drawing=stem)
    outputs = {
        "IFC draft": ifc_path,
        "Features JSON": write_features_json(project, out_dir / f"{stem}_Fabrication_Features.json"),
        "NC release register": write_nc_register(project, out_dir / f"{stem}_NC_Release_Register.csv"),
        "Bill of work": bill_of_work.write(bow, out_dir / f"{stem}_Bill_of_Work.csv"),
        "Bill of work totals": bill_of_work.write_summary(
            bow, out_dir / f"{stem}_Bill_of_Work_Summary.csv"),
    }
    report.update(
        ifc_issues=len(ifc_check["issues"]), ifc_entities=ifc_check["total_entities"],
        nc1_written=len(nc["written"]), nc1_refused=len(nc["refused"]),
        nc1_ledger=nc["ledger"])
    rep_path = out_dir / f"{stem}_Model_Conversion_Report.json"
    rep_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    outputs["Report"] = rep_path
    return {"project": project, "report": report, "ifc_check": ifc_check,
            "outputs": {k: str(v) for k, v in outputs.items()}}


def print_summary(result: dict) -> None:
    r = result["report"]
    print(f"Source          : {r['source']}")
    print(f"Parts           : {r['parts']} marks, {r['pieces']} pieces")
    print(f"Holes           : {r['holes']}")
    if r.get("failed"):
        print(f"Unreadable      : {len(r['failed'])}")
    print(f"IFC issues      : {r['ifc_issues']}")
    print(f"NC1             : {r['nc1_written']} written, {r['nc1_refused']} refused "
          "(each needs a named reviewer's approval)")
    for k, v in result["outputs"].items():
        print(f"{k:<16}: {v}")
