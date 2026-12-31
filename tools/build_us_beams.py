"""Convert US Tekla sheets of the ACY9 kind - single beams and column assemblies -
to IFC and DSTV NC1.

    py tools/build_us_beams.py <pdf or folder> --out <dir> [--reviewer NAME]

A sheet whose bill of material lists plates besides the rolled section is read
as an assembly (src/us_column_sheet.py); one that lists only the section is
read as a single member (src/us_beam_sheet.py).

Per sheet, in ``<out>/<sheet>/``: the IFC, its feature-evidence sidecar, the
reading evidence (every hole, slot, cope and plate with the printed figure
that states it and what the drawing measured) and the NC release register.

Where a folder holds more than one revision of a drawing, the newest is the one
that counts and the rest are marked SUPERSEDED; what changed between them is
listed in ``<out>/revisions.json``. NC1 files go to ``<out>/nc1/<drawing>/<mark>.nc1``,
one per part, only from the newest revision of each drawing.

An NC1 file is written for a part that is not approved for NC, because seeing
the program is part of reviewing it; but the file says, in its first lines, that
it is not approved and why. ``--reviewer`` records a named approval, and is
refused for any part that still has a blocker.
"""
from __future__ import annotations

import argparse
import importlib
import csv
import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import pymupdf                                                # noqa: E402

from src.fabrication_schema import ReleaseState              # noqa: E402
from src.feature_evidence import write as write_features      # noqa: E402
from src.ifc_fmv_writer import FmvWriter                      # noqa: E402
from src.nc1_writer import status_lines, write_nc1            # noqa: E402
from src.nc_release import approve_for_nc, write_nc_register  # noqa: E402
from src import au_beam_sheet, drawing_types, us_beam_sheet, us_column_sheet, voortman_sheet   # noqa: E402

try:
    from tools import unified_json                          # noqa: E402
except ImportError:                                         # packaged build
    import unified_json                                     # noqa: E402


class NotThisKindOfSheet(ValueError):
    pass


def split_pages(pdf: Path, dest: Path) -> list[Path]:
    """One drawing per page. A set issued as one PDF is many drawings, each
    with its own number and revision, and each is read, kept or removed on
    its own. A single-page file is returned as it is."""
    doc = pymupdf.open(pdf)
    if doc.page_count <= 1:
        return [pdf]
    # One drawing on several sheets ("Sheet: 1 / 4") stays whole: its later
    # sheets are its steps and views, not drawings of their own.
    if re.search(rf"\b1\s*/\s*{doc.page_count}\b", doc[0].get_text()):
        return [pdf]
    dest.mkdir(parents=True, exist_ok=True)
    out = []
    for i, page in enumerate(doc):
        number = _page_drawing_number(page)
        name = f"{pdf.stem} - p{i + 1:02d}" + (f" {number}" if number else "")
        name = re.sub(r"[^\w .\-]", "-", name)
        one = pymupdf.open()
        one.insert_pdf(doc, from_page=i, to_page=i)
        one.set_metadata({**(doc.metadata or {}), "subject": f"page {i + 1} of {pdf.name}"})
        path = dest / f"{name}.pdf"
        one.save(path)
        out.append(path)
    return out


def _page_drawing_number(page) -> str | None:
    words = page.get_text("words")
    for w in words:
        if w[4] == "No." and w[1] > page.rect.height * 0.8:
            cy = (w[1] + w[3]) / 2
            right = sorted((x for x in words if abs((x[1] + x[3]) / 2 - cy) < 4 and w[2] < x[0] < w[2] + 90
                            and not x[4].endswith(":")), key=lambda x: x[0])
            if right and right[0][0] - w[2] < 15:
                return right[0][4].replace("/", "-")
    m = re.search(r"DRAWING\s*(?:NO\.?|NUMBER)\s*[:#]?\s*([A-Z0-9][\w/\-]*)", page.get_text(), re.I)
    return m.group(1).replace("/", "-") if m else None


def _safe(name: str) -> str:
    """A drawing or part mark as a file name: 1B1/1 is a mark, not a folder."""
    return re.sub(r"[^\w.\-]+", "-", name).strip("-") or "drawing"


def _us_tekla(page) -> str:
    bom = us_beam_sheet.bill_of_material(page)
    rows = bom.get("rows") or []
    if not bom.get("found") or not rows:
        raise NotThisKindOfSheet("no BILL OF MATERIAL table with rows on this page")
    if not any(re.match(r"^W\d+X\d+", (r.get("description") or "").replace(" ", "").upper())
               for r in rows):
        raise NotThisKindOfSheet("the bill of material lists no W-shape, so there is no member to read")
    plates = [r for r in rows if r.get("mark") and us_column_sheet.plate_size(
        r.get("description") or "", r.get("length") or "")]
    return "ASSEMBLY" if plates else "MEMBER"


def _eltham(page) -> str:
    rows = au_beam_sheet.material_list(page)
    if not rows:
        raise NotThisKindOfSheet("the material list has no row to read")
    name, prof = au_beam_sheet.catalogue(rows[0]["SECTION"])
    if prof is None:
        raise NotThisKindOfSheet(f"{rows[0]['SECTION']} is not in the Australian section catalogue")
    if len(rows) > 1:
        raise NotThisKindOfSheet("an assembly of several parts on an Eltham sheet is not read yet")
    return "AU_MEMBER"


def _voortman(page) -> str:
    if voortman_sheet.bom_by_words(page):
        return "VOORTMAN"
    raise NotThisKindOfSheet("a Voortman sheet with no bill of material on this page "
                             "(a later 'Step' sheet of a weldment)")


def _pipeline(page) -> str:
    import importlib.util
    try:
        found = importlib.util.find_spec("src.cli") is not None
    except Exception:                                         # noqa: BLE001
        found = False
    if not found:
        raise NotThisKindOfSheet(
            "this drawing type is read by the full layout pipeline, which the one-file "
            "converter does not carry - convert it with the repository (python -m src.cli)")
    return "PIPELINE"


#: Every reader the app has, by the name a drawing-type profile gives it
#: (rules/drawing_types/*.yaml, ``reader:``). Each one looks at the page and
#: either names the kind of sheet it will read or refuses with a reason.
READERS = {"us_tekla": _us_tekla, "eltham_au": _eltham, "voortman": _voortman,
           "pipeline": _pipeline}
#: Tried on a sheet no profile claims, in this order. The pipeline is left
#: out: it reads anything and on a sheet it was not written for reads it badly.
FALLBACK = ("us_tekla", "eltham_au", "voortman")
MODULES = {"ASSEMBLY": "us_column_sheet", "MEMBER": "us_beam_sheet", "AU_MEMBER": "au_beam_sheet",
           "VOORTMAN": "voortman_sheet", "PIPELINE": "pipeline_sheet"}


def identify(pdf: Path, profiles: Path | None = None) -> tuple[str, dict]:
    """Which source a sheet comes from and which reader takes it, with grounds.

    Drawings arrive from several issuers. Rather than each reader guessing, the
    sheet is ranked against every stored drawing type; the best one's reader
    gets it, and if that reader refuses, the next candidate's does. A sheet no
    profile claims is offered to every app reader in turn, so a new issuer's
    sheet that happens to fit an existing reader is still read.
    """
    page = pymupdf.open(pdf)[0]
    dt = drawing_types.identify_page(page, profiles)
    order = [c["reader"] for c in dt["candidates"]
             if c["share"] >= drawing_types.MATCH_FLOOR and c["reader"] in READERS]
    order += [r for r in FALLBACK if r not in order]
    refusals = []
    for name in order:
        try:
            kind = READERS[name](page)
        except NotThisKindOfSheet as e:
            refusals.append(f"{name}: {e}")
            continue
        dt["read_by"] = name
        dt["refused_by"] = refusals
        return kind, dt
    best = dt["candidates"][0] if dt["candidates"] else None
    known = ", ".join(sorted({c["title"] for c in dt["candidates"] if c.get("title")}))
    raise NotThisKindOfSheet(
        ("this sheet looks like " + best["title"] + " but " if best and best["share"] >= drawing_types.MATCH_FLOOR
         else "this sheet matches none of the known drawing sources (" + known + "); ")
        + "; ".join(refusals))


def kind_of(pdf: Path) -> str:
    return identify(pdf)[0]


def _rev_rank(prov, revisions) -> tuple:
    """Newest last. A sheet with no revision at all is the oldest state of it."""
    if not prov.drawing_revision:
        return (0, datetime.min)
    row = next((r for r in revisions if r["rev"] == prov.drawing_revision), None)
    when = datetime.strptime(row["date"], "%m/%d/%Y") if row else datetime.min
    return (1, when)


def _signature(project) -> dict:
    """What a part *is*: size, grade, count and its holes in its own frame."""
    out = {}
    for p in project.sheets[0].assemblies[0].parts:
        out[p.part_mark] = {
            "section": p.profile.designation if p.profile else None,
            "grade": p.material.grade if p.material else None,
            "length_mm": p.manufacturing_length_mm,
            "per_assembly": p.quantity_per_assembly,
            "holes": sorted((h.kind, round(h.diameter_mm or 0, 1),
                             round(h.slot_length_mm or 0, 1), round(h.x_mm or 0, 1),
                             round(h.y_mm or 0, 1)) for h in p.features.holes),
            "copes": sorted((c.end, round(c.length_mm, 1), round(c.depth_mm, 1))
                            for c in p.features.cope_features),
        }
    return out


def _same_holes(a, b, tol_mm: float = 0.6) -> bool:
    """Equal to within what reading a 1:16 drawing can tell apart."""
    if len(a) != len(b):
        return False
    return all(x[0] == y[0] and abs(x[1] - y[1]) < 0.05 and abs(x[2] - y[2]) < 0.05
               and abs(x[3] - y[3]) <= tol_mm and abs(x[4] - y[4]) <= tol_mm
               for x, y in zip(a, b))


def _same_part(a, b) -> bool:
    return (a["length_mm"] == b["length_mm"] and a["per_assembly"] == b["per_assembly"]
            and _same_holes(a["holes"], b["holes"]))


def _describe_change(mark, a, b) -> list[str]:
    if a is None:
        return [f"{mark} added ({b['section']}, {len(b['holes'])} holes)"]
    if b is None:
        return [f"{mark} removed ({a['section']})"]
    out = []
    for k in ("section", "grade", "length_mm", "per_assembly"):
        if a[k] != b[k]:
            out.append(f"{mark}: {k} {a[k]} -> {b[k]}")
    if not _same_holes(a["holes"], b["holes"]):
        da = sorted({h[1] for h in a["holes"]})
        db = sorted({h[1] for h in b["holes"]})
        if len(a["holes"]) != len(b["holes"]):
            out.append(f"{mark}: {len(a['holes'])} holes -> {len(b['holes'])}")
        if da != db:
            out.append(f"{mark}: hole size {', '.join(f'{d:g}' for d in da)} mm -> "
                       f"{', '.join(f'{d:g}' for d in db)} mm")
        if len(a["holes"]) == len(b["holes"]) and da == db:
            out.append(f"{mark}: hole positions moved")
    if a["copes"] != b["copes"]:
        out.append(f"{mark}: copes changed")
    return out


def revision_changes(group: list[dict]) -> list[dict]:
    out = []
    for older, newer in zip(group, group[1:]):
        sa, sb = _signature(older["project"]), _signature(newer["project"])
        # A part renamed with nothing else changed is one change, not two.
        changes = []
        gone = [m for m in sa if m not in sb]
        new = [m for m in sb if m not in sa]
        for g in list(gone):
            twin = next((n for n in new if _same_part(sa[g], sb[n])), None)
            if twin:
                gone.remove(g)
                new.remove(twin)
                changes.append(f"{g} ({sa[g]['section']}) renamed {twin} ({sb[twin]['section']})")
        for m in gone:
            changes += _describe_change(m, sa[m], None)
        for m in new:
            changes += _describe_change(m, None, sb[m])
        for m in sa:
            if m in sb:
                changes += _describe_change(m, sa[m], sb[m])
        ta, tb = older["sheet"]["title"], newer["sheet"]["title"]
        if ta["fields"].get("surface_prep") != tb["fields"].get("surface_prep"):
            changes.append(f"surface prep {ta['fields'].get('surface_prep')} -> {tb['fields'].get('surface_prep')}")
        out.append({"from": older["pdf"].name, "to": newer["pdf"].name,
                    "changes": changes or ["no change to the steel or the notes read"]})
    return out


def mark_clashes(current: list[dict]) -> list[str]:
    """The same part mark meaning different steel on two current drawings."""
    seen: dict[str, tuple[str, dict]] = {}
    out = []
    for d in current:
        drawing = d["project"].sheets[0].provenance.drawing_number
        for mark, sig in _signature(d["project"]).items():
            if mark == drawing:
                continue                              # an assembly's own member
            # How many a column uses is the drawing's business; what the part
            # *is* - size, section, holes - has to agree wherever the mark is.
            a, b = seen.get(mark, (None, None))[1], sig
            if mark in seen and (a["length_mm"] != b["length_mm"] or a["section"] != b["section"]
                                 or not _same_holes(a["holes"], b["holes"])):
                diff = _describe_change(mark, seen[mark][1], sig)
                out.append(f"{mark} on {seen[mark][0]} and on {drawing} is not the same part: "
                           + "; ".join(x.split(': ', 1)[-1] for x in diff))
            seen.setdefault(mark, (drawing, sig))
    return out


def _evidence(d: dict) -> dict:
    project, report, sheet = d["project"], d["report"], d["sheet"]
    prov = project.sheets[0].provenance
    asm = project.sheets[0].assemblies[0]
    common = {
        "source": d["pdf"].name, "sha256": prov.sha256, "kind": d["kind"],
        "drawing": prov.drawing_number, "revision": prov.drawing_revision,
        "status": prov.drawing_status, "current": d["current"],
        "superseded_by": d["superseded_by"], "title_block": sheet["title"],
        "bill_of_material": {k: v for k, v in sheet["bom"].items() if k != "bbox"},
        "blockers": project.blockers,
        "conflicts": [c.model_dump(mode="json") for c in project.conflicts],
        "parts": [{"mark": p.part_mark, "type": p.part_type,
                   "section": p.profile.designation if p.profile else None,
                   "per_assembly": p.quantity_per_assembly, "holes": len(p.features.holes),
                   "geometry_status": p.geometry_status.value,
                   "release_state": p.release_state.value,
                   "nc_block_reasons": p.nc_block_reasons, "notes": p.validation_messages}
                  for p in asm.parts],
        "assembly_notes": asm.validation_messages,
        "nc1": d.get("nc1", []),
        "drawing_type": {k: v for k, v in (d.get("drawing_type") or {}).items() if k != "candidates"}
        | {"candidates": [{k: c[k] for k in ("name", "share")}
                          for c in (d.get("drawing_type") or {}).get("candidates", [])[:4]]},
    }
    if d["kind"] == "VOORTMAN":
        common.update({"bill_read_by": sheet["bom"]["read_by"], "parts_read": sheet["parts"],
                       "scale": report.get("scale"), "section": report.get("section"),
                       "placed": [{k: v for k, v in pl.items() if k != "page"} for pl in report.get("placed", [])],
                       "unplaced": report.get("unplaced"), "notes": report["notes"],
                       "layout": report.get("layout"), "steel_pen_pt": report.get("steel_pen_pt"),
                       "refused": report["refused"], "checks": report["checks"]})
    elif d["kind"] == "PIPELINE":
        common.update({k: report.get(k) for k in ("notation", "views", "ifc_check")})
    elif d["kind"] == "AU_MEMBER":
        common.update({
            "scale": report["scale"], "views": report["views"], "checks": report["checks"],
            "holes": report["holes"], "end_cuts": report["end_cuts"],
            "notes": report["notes"], "refused": report["refused"],
            "source_page": d["pdf"].stem.rsplit(" - p", 1)[-1] if " - p" in d["pdf"].stem else None})
    elif d["kind"] == "MEMBER":
        common.update({
            "scale": {"pt_per_in": report["scale_pt_per_in"], "ratio": report.get("scale_ratio"),
                      "anchors": report["anchors"], "kinds_agreeing": report["scale_kinds_agreeing"]},
            "view_break_removed_in": report["break_removed_in"], "checks": report["checks"],
            "holes": report["holes"], "copes": report["copes"],
            "setbacks_not_applied": report["setbacks"], "notes": report["notes"],
            "refused": report["refused"]})
    else:
        def box(b):
            return {k: [round(v[0], 4), round(v[1], 4)] for k, v in b.items()}
        common.update({
            "views": report["views"], "checks": report["checks"], "refused": report["refused"],
            "weld_sizes_read": report["weld_sizes"],
            "plates": [{"mark": p["mark"], "size_in": p["size_in"], "per_assembly": p["per_assembly"],
                        "placed": p["placed"],
                        "instances": [{"box_in": box(i["box"]), "views": i["views"],
                                       "features": [{k: v for k, v in f.items() if k != "page"}
                                                    | {"page": list(f["page"])}
                                                    for f in i.get("features", [])]}
                                      for i in p["instances"]]}
                       for p in report["plates"]],
            "member_holes": report.get("member_holes", []),
            "weld_summary": report.get("welds"),
            "welds": [{"id": w.weld_id, "joint": w.evidence.raw_value,
                       "leg_in": round(w.leg_z_mm / 25.4, 4), "length_in": round(w.length_mm / 25.4, 3),
                       "source": w.source, "size_from": w.evidence.note,
                       "status": w.validation_status.value, "block_reason": w.block_reason}
                      for w in asm.welds]})
    return common


def _observations(d: dict) -> tuple[dict, dict]:
    """What this sheet showed about its kind of sheet.

    The first dict is what should hold on every sheet of the kind - recorded by
    agreement, and a sheet that disagrees is flagged for a person to check.
    The second is what legitimately varies from sheet to sheet - only counted.
    Neither is ever used to read a sheet: a profile says what to expect, the
    sheet says what is so.
    """
    report, sheet, kind = d["report"], d["sheet"], d["kind"]
    title = sheet.get("title") or {}
    ts = (title.get("fields") or {}).get("scale") or title.get("scale")
    vs = (report.get("scale") or {}).get("ratio") if isinstance(report.get("scale"), dict) else None
    if vs is None and report.get("views"):
        got = [v.get("scale") for v in report["views"] if isinstance(v, dict) and v.get("scale")]
        vs = got[0] if got else None
    seen = {"_sheet": d["pdf"].name,
            "title_block_scale_holds": (str(ts).replace(" ", "") == str(vs).replace(" ", "")) if ts and vs else None,
            "steel_pen_pt": report.get("steel_pen_pt"),
            "units": "inch" if kind in ("MEMBER", "ASSEMBLY") else "mm"}
    tally = {"reader_kind": kind,
             "views_drawn_at": (f"{vs} under a {ts} title block" if ts and vs and seen["title_block_scale_holds"] is False
                                else f"{vs}, as the title block says" if vs else None),
             "layout": report.get("layout"),
             "bill_read_by": (sheet.get("bom") or {}).get("read_by"),
             "placed": ("all parts placed" if report.get("placed") and not report.get("unplaced")
                        else "laid out" if kind == "VOORTMAN" else None)}
    return seen, tally


def convert(pdfs: list[Path], out: Path, reviewer: str | None = None,
            schema: str = "IFC2X3", learn: Path | None = None) -> list[dict]:
    """Convert sheets. With `learn`, a folder of drawing-type profiles (seeded
    from the shipped ones), each sheet is identified against those profiles and
    what it showed is recorded into its type there, by agreement only."""
    profiles = drawing_types.working_directory(learn) if learn else None
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    done, failed = [], []
    expanded = []
    for pdf in pdfs:
        try:
            expanded += split_pages(pdf, out / "_pages")
        except Exception as e:                                # noqa: BLE001
            failed.append({"source": pdf.name, "error": f"could not open: {e}"})
    for pdf in expanded:
        # One sheet that cannot be read is reported and the rest go on: a
        # batch that dies on its third drawing has converted nothing anyone
        # can use.
        try:
            kind, dtype = identify(pdf, profiles)
            mod = importlib.import_module(f"src.{MODULES[kind]}")
            project, report, sheet = mod.bundle(pdf)
        except Exception as e:                                # noqa: BLE001
            msg = str(e) if isinstance(e, NotThisKindOfSheet) else f"the reader stopped: {type(e).__name__}: {e}"
            failed.append({"source": pdf.name, "error": msg})
            print(f"{pdf.stem:<26} NOT READ - {type(e).__name__}: {e}")
            continue
        done.append({"pdf": pdf, "kind": kind, "project": project, "report": report, "sheet": sheet,
                     "drawing_type": dtype})
        if profiles is not None and dtype.get("matched"):
            seen, tally = _observations(done[-1])
            try:
                dtype["learned"] = drawing_types.observe(dtype["matched"], seen, profiles, tally=tally)
            except Exception as e:                                       # noqa: BLE001
                dtype["learned"] = {"stored": False, "why": f"could not record: {e}"}
    (out / "failed.json").write_text(json.dumps(failed, indent=1), encoding="utf-8")

    by_drawing: dict[str, list[dict]] = {}
    for d in done:
        by_drawing.setdefault(d["project"].sheets[0].provenance.drawing_number, []).append(d)
    revisions = {}
    warnings = []
    for number, group in by_drawing.items():
        group.sort(key=lambda d: _rev_rank(d["project"].sheets[0].provenance,
                                           d["sheet"]["title"]["revisions"]))
        current = group[-1]
        ranks = [_rev_rank(d["project"].sheets[0].provenance, d["sheet"]["title"]["revisions"])
                 for d in group]
        if len(group) > 1 and ranks[-1] == ranks[-2]:
            warnings.append(
                f"{number}: {group[-2]['pdf'].name} and {current['pdf'].name} are different files "
                f"claiming the same revision ({current['project'].sheets[0].provenance.drawing_revision or 'none'}); "
                f"{current['pdf'].name} was taken as current only because it sorts last - say which governs")
        revisions[number] = {"current": current["pdf"].name,
                             "order": [g["pdf"].name for g in group],
                             "changes": revision_changes(group)}
        for d in group:
            d["current"] = d is current
            d["superseded_by"] = None if d is current else current["pdf"].name
            if d is not current:
                for asm in d["project"].sheets[0].assemblies:
                    asm.release_state = ReleaseState.SUPERSEDED
                    for p in asm.parts:
                        p.release_state = ReleaseState.SUPERSEDED
                        p.nc_block_reasons = sorted(set(p.nc_block_reasons) | {
                            f"SUPERSEDED_BY:{current['pdf'].name}"})
    clashes = mark_clashes([d for d in done if d["current"]])
    (out / "revisions.json").write_text(json.dumps(
        {"drawings": revisions, "mark_clashes_between_current_drawings": clashes,
         "warnings": warnings}, indent=1),
        encoding="utf-8")

    rows = []
    for d in done:
        project, pdf = d["project"], d["pdf"]
        sheet = project.sheets[0]
        prov = sheet.provenance
        asm = sheet.assemblies[0]
        if reviewer and d["current"]:
            for part in asm.parts:
                ok = approve_for_nc(part, reviewer)
                print(f"  {part.part_mark}: " + (f"approved for NC by {reviewer}" if ok else
                                                  f"approval refused - {part.nc_block_reasons}"))
        folder = out / pdf.stem
        folder.mkdir(parents=True, exist_ok=True)
        writer = FmvWriter(project, schema=schema, author="claude")
        writer.build()
        written = writer.write(folder / f"{pdf.stem}_Fabrication_Manufacturing_View_Draft.ifc")
        write_features(project, written)
        write_nc_register(project, folder / f"{pdf.stem}_NC_Release_Register.csv")
        d["ifc"] = written
        d["nc1"] = []
        if d["current"]:
            for part in asm.parts:
                try:
                    path = write_nc1(
                        part, out / "nc1" / _safe(prov.drawing_number or pdf.stem) / f"{_safe(part.part_mark)}.nc1",
                        order=prov.project_number or "", drawing=prov.drawing_number or "",
                        status_lines=status_lines(part, pdf.name, prov.drawing_revision,
                                                  prov.drawing_status))
                    d["nc1"].append(str(path))
                except ValueError as e:
                    print(f"  no NC1 for {part.part_mark}: {e}")
        unified_json.write(project, d["report"], folder / f"{pdf.stem}_Unified_Intermediate.json", d["kind"])
        (folder / f"{pdf.stem}_Evidence_and_Validation.json").write_text(
            json.dumps(_evidence(d), indent=1, default=str), encoding="utf-8")

        feats = [h for p in asm.parts for h in p.features.holes]
        ok = sum(1 for h in feats if h.validation_status == ReleaseState.VALIDATED)
        states = sorted({p.release_state.value for p in asm.parts})
        rows.append({
            "sheet": pdf.stem, "kind": d["kind"], "drawing": prov.drawing_number,
            "revision": prov.drawing_revision or "", "status": prov.drawing_status,
            "current": "yes" if d["current"] else f"no - superseded by {d['superseded_by']}",
            "assembly": asm.assembly_mark, "qty": asm.quantity,
            "parts": len(asm.parts), "pieces": sum(p.quantity_per_assembly or 1 for p in asm.parts),
            "holes_validated": f"{ok}/{len(feats)}",
            "welds": len(asm.welds),
            "welds_sized_by_symbol": sum(1 for w in asm.welds if w.source == "DRAWING_SYMBOL"),
            "release": "/".join(states), "conflicts": len(project.conflicts),
            "ifc": str(written), "nc1_files": len(d["nc1"]),
        })
        print(f"{pdf.stem:<26} rev {prov.drawing_revision or '-':<2} "
              f"{prov.drawing_status[:24]:<24} {asm.assembly_mark} x{asm.quantity}  "
              f"{len(asm.parts)} parts  holes {ok}/{len(feats)}  {'/'.join(states)}"
              + ("" if d["current"] else "  (superseded)"))
    if rows:
        with (out / "summary.csv").open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    for c in clashes:
        print(f"  MARK CLASH: {c}")
    return done


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("source", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--reviewer", default=None)
    ap.add_argument("--schema", default="IFC2X3", choices=["IFC2X3", "IFC4"])
    ap.add_argument("--learn", type=Path, default=None, metavar="FOLDER",
                    help="record what each sheet showed into the drawing-type profiles in FOLDER "
                         "(seeded from the shipped ones), by agreement only")
    a = ap.parse_args(argv)
    if not a.source.exists():
        print(f"No such file or folder: {a.source}")
        return 2
    pdfs = sorted(a.source.glob("*.pdf")) if a.source.is_dir() else [a.source]
    if not pdfs:
        print(f"No PDF drawings in {a.source}")
        return 2
    a.out.mkdir(parents=True, exist_ok=True)
    convert(pdfs, a.out, a.reviewer, a.schema, learn=a.learn)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
