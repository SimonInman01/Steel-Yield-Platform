"""Write the viewer's data.json from a build_us_beams output folder.

    py tools/export_viewer.py <out> <viewer folder>

Reads each sheet's IFC (parts and weld solids, triangulated), its evidence
JSON and the NC1 files of the current revisions, plus revisions.json, and
writes one data.json the viewer page loads.
"""
from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import ifcopenshell                                           # noqa: E402

try:
    import ifcopenshell.geom                                  # noqa: E402
except Exception:                                             # noqa: BLE001
    ifcopenshell.geom = None

try:
    from tools import ifc_mesh                                # noqa: E402
except ImportError:                                           # packaged build
    import ifc_mesh                                           # noqa: E402

from src.authority_sources import parse_nc1                   # noqa: E402


def nc_read(path: str) -> dict:
    t = Path(path).read_text()
    n = parse_nc1(path)
    iks, blk = [], None
    for line in t.splitlines():
        tag = line.strip()
        if tag in ("ST", "BO", "AK", "IK", "EN"):
            blk = tag
        if tag == "IK":
            iks.append([])
            continue
        if blk == "IK" and iks:
            f = line.split()
            if f and f[0] in ("v", "o", "u", "h"):
                f = f[1:]
            if len(f) >= 2:
                iks[-1].append((float(f[0]), float(f[1])))
    return {"name": Path(path).name, "text": t, "code": n.profile_code, "profile": n.profile,
            "contours": [{"face": c.face, "pts": c.points} for c in n.contours],
            "holes": [h.__dict__ for h in n.holes], "slots": iks, "L": n.length_mm,
            "d": n.depth_mm, "b": n.width_mm, "tf": n.flange_thickness_mm}


def _kernel_shape(st, e):
    """IfcOpenShell's tessellation, or None where it fails or comes back empty -
    which some installations do for every element, without an error."""
    if st is None:
        return None
    try:
        g = ifcopenshell.geom.create_shape(st, e).geometry
        v = [round(x * 1000, 1) for x in g.verts]
        f = list(g.faces)
    except Exception:                                         # noqa: BLE001
        return None
    return (v, f) if v and f else None


def element_meshes(m, st) -> tuple[list[dict], str]:
    """Every element's triangles, and which engine made them."""
    els, own = [], 0
    for e in (m.by_type("IfcBeam") + m.by_type("IfcColumn") + m.by_type("IfcMember")
              + m.by_type("IfcPlate") + m.by_type("IfcFastener")):
        if not e.Representation:
            continue
        got = _kernel_shape(st, e)
        if got is None:
            try:
                got = ifc_mesh.mesh(e)
            except ValueError:
                continue
            own += 1
            # Our mesher cannot subtract: show each hole or cope as a dark
            # solid where it is cut.
            for v, f in ifc_mesh.openings(e):
                els.append({"name": e.Name, "tag": e.Tag, "cls": "IfcOpeningElement", "v": v, "f": f})
        v, f = got
        els.append({"name": e.Name, "tag": e.Tag, "cls": e.is_a(), "v": v, "f": f})
    return els, ("kernel" if own == 0 else "simplified")


def export(out: Path, viewer: Path) -> Path:
    st = None
    if ifcopenshell.geom is not None:
        try:
            st = ifcopenshell.geom.settings()
            st.set("use-world-coords", True)
        except Exception:                                     # noqa: BLE001
            st = None
    sheets = []
    for d in sorted(p for p in out.iterdir() if p.is_dir() and p.name != "nc1"
                    and any(p.glob("*_Evidence_and_Validation.json"))):
        ev = json.loads(next(d.glob("*_Evidence_and_Validation.json")).read_text())
        ifc = next(d.glob("*.ifc"))
        m = ifcopenshell.open(str(ifc))
        els, engine = element_meshes(m, st)
        keep = ("source", "kind", "drawing", "revision", "status", "current", "superseded_by",
                "parts", "conflicts", "assembly_notes", "checks", "refused", "blockers",
                "drawing_type")
        e = {k: ev.get(k) for k in keep}
        e["title"] = ev["title_block"]
        e["bom"] = ev["bill_of_material"]["rows"]
        if ev["kind"] == "VOORTMAN":
            e.update({k: ev.get(k) for k in ("scale", "parts_read", "placed", "unplaced", "notes",
                                             "section", "bill_read_by")})
        elif ev["kind"] == "AU_MEMBER":
            e.update({k: ev.get(k) for k in ("scale", "views", "holes", "end_cuts", "notes", "source_page")})
            for h in e["holes"] or []:
                h.pop("page_xy", None)
        elif ev["kind"] == "MEMBER":
            e.update({k: ev[k] for k in ("scale", "view_break_removed_in", "holes", "copes",
                                         "setbacks_not_applied", "notes")})
        else:
            e.update({k: ev[k] for k in ("views", "plates", "member_holes", "weld_summary")})
            for p in e["plates"]:
                for i in p["instances"]:
                    for f in i["features"]:
                        f.pop("page", None)
            groups = defaultdict(lambda: {"n": 0, "len": 0.0})
            for w in ev["welds"]:
                kind, a, b = re.match(r"(\w+) (\S+) to (\S+),", w["joint"]).groups()
                base = lambda x: re.sub(r"-\d+$", "", x)
                bb = re.sub(r"^\w+:", "", base(b)) if ":" in b else base(b)
                k = (kind, base(a), bb, w["leg_in"], w["source"], w["size_from"] or "")
                groups[k]["n"] += 1
                groups[k]["len"] += w["length_in"]
            e["weld_groups"] = [{"kind": k[0], "a": k[1], "b": k[2], "leg_in": k[3], "source": k[4],
                                 "from": k[5], "n": v["n"], "len_in": round(v["len"], 1)}
                                for k, v in groups.items()]
        nc = {}
        for path in ev.get("nc1") or []:
            r = nc_read(path)
            nc[r["name"][:-4]] = r
        sheets.append({"sheet": d.name, "ev": e, "els": els, "nc": nc,
                       "ifc_file": ifc.name, "schema": m.schema, "geometry": engine})
    rev_p, fail_p = out / "revisions.json", out / "failed.json"
    rev = json.loads(rev_p.read_text()) if rev_p.exists() else {"drawings": {}, "mark_clashes_between_current_drawings": []}
    failed = json.loads(fail_p.read_text()) if fail_p.exists() else []
    viewer.mkdir(parents=True, exist_ok=True)
    path = viewer / "data.json"
    path.write_text(json.dumps({"sheets": sheets, "revisions": rev, "failed": failed},
                               separators=(",", ":"), default=str))
    return path


if __name__ == "__main__":
    p = export(Path(sys.argv[1]), Path(sys.argv[2]))
    print(f"{p} ({p.stat().st_size // 1024} KB)")
