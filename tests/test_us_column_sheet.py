"""The ACY9 column assemblies: every plate placed, every hole from its figure.

Sheet-backed: looks for the column sheets in ``$ACY9_DIR`` (default
``drawings/ACY9``) and skips without them.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

ACY9 = Path(os.environ.get("ACY9_DIR", Path(__file__).resolve().parent.parent
                           / "drawings" / "ACY9"))


def _sheet(name: str) -> Path:
    p = ACY9 / name
    if not p.is_file():
        pytest.skip(f"ACY9 sheet {name} not available")
    return p


@pytest.fixture(scope="module")
def c14():
    from src.us_column_sheet import bundle
    return bundle(_sheet("102C14_-_COLUMN_-_Rev_0.pdf"))


@pytest.fixture(scope="module")
def c15():
    from src.us_column_sheet import bundle
    return bundle(_sheet("102C15_-_COLUMN_-_Rev_A.pdf"))


def _parts(project):
    return {p.part_mark: p for p in project.sheets[0].assemblies[0].parts}


def test_every_view_is_at_one_sixteenth(c14):
    _, report, _ = c14
    assert {v["view"] for v in report["views"]} == {"FRONT", "PLAN", "A-A", "B-B"}
    assert all(v["scale"] == "1:16" for v in report["views"])
    assert all(c["ok"] for c in report["checks"])


def test_plates_are_placed_from_two_views_at_their_bill_size(c14):
    project, report, _ = c14
    for p in report["plates"]:
        assert p["placed"], p["mark"]
        assert all(len(i["views"]) >= 2 for i in p["instances"])
    parts = _parts(project)
    assert len(parts["p9"].instance_placements) == 2
    # The web tab sits an eighth below the centreline, as B-B prints.
    box = next(p for p in report["plates"] if p["mark"] == "p7")["instances"][0]["box"]
    assert box["Z"][1] == pytest.approx(-0.125, abs=0.03)


def test_rev0_base_plate_holes_are_one_and_seven_eighths(c14):
    project, _, _ = c14
    bp = _parts(project)["BP1"]
    assert len(bp.features.holes) == 4
    assert all(h.diameter_mm == pytest.approx(47.625, abs=0.01) for h in bp.features.holes)
    assert all(h.validation_status.value == "VALIDATED" for h in bp.features.holes)


def test_slots_follow_their_printed_chains(c14):
    project, report, _ = c14
    p9 = next(p for p in report["plates"] if p["mark"] == "p9")
    xs = sorted(f["printed"]["X"] for f in p9["instances"][0]["features"])
    assert xs == [188.5, 192.0, 195.5, 199.0, 202.5]           # 15'-8 1/2 + 3 1/2 ...
    slot = _parts(project)["p9"].features.holes[0]
    assert (slot.kind, slot.slot_axis) == ("SLOT", "WIDTH")
    # 1 1/16 x 1 5/16 printed: width 26.9875, overall 33.3375, so 6.35 of travel.
    assert (slot.diameter_mm, slot.slot_length_mm) == pytest.approx((26.9875, 6.35), abs=0.01)


def test_issued_sheet_needs_only_a_signature(c14):
    project, _, _ = c14
    for p in _parts(project).values():
        assert p.nc_block_reasons == ["REVIEWER_APPROVAL_NOT_RECORDED"], p.part_mark


def test_c15_stiffeners_clipped_and_flange_holes_found(c15):
    project, report, _ = c15
    parts = _parts(project)
    assert len(parts) == 7 and all(p.placement_status == "VALIDATED" for p in parts.values())
    assert parts["p24"].corner_relief == "MITRE"
    # 14'-0 3/8 + 4, printed; the stiffener's lower face is drawn there.
    box = next(p for p in report["plates"] if p["mark"] == "p24")["instances"][0]["box"]
    assert box["X"][0] == pytest.approx(172.375, abs=0.03)
    flange = parts["102C15"].features.holes
    assert len(flange) == 6 and {h.face for h in flange} == {"u"}
    assert all(h.validation_status.value == "VALIDATED" for h in flange)


def test_c15_p20_gauge_disagreement_is_an_open_conflict(c15):
    project, _, _ = c15
    assert [c.conflict_id for c in project.conflicts] == ["p20-PATTERN"]
    assert "OPEN_CONFLICT:p20-PATTERN" in _parts(project)["p20"].nc_block_reasons


def test_plate_nc1_writes_slots_as_inner_contours(c14, tmp_path):
    from src.authority_sources import parse_nc1
    from src.nc1_writer import write_nc1
    p7 = _parts(c14[0])["p7"]
    path = write_nc1(p7, tmp_path / "p7.nc1", order="ACY9", drawing="102C14")
    text = path.read_text()
    assert text.count("\nIK\n") == 6 and "\nBO\n" not in text
    nc = parse_nc1(path)
    assert (nc.profile_code, nc.length_mm, nc.depth_mm) == ("B", 339.72, 279.4)


# --- welds ---------------------------------------------------------------------

def _welds(project):
    return project.sheets[0].assemblies[0].welds


def test_c14_welds_all_sized_from_their_symbols(c14):
    project, report, _ = c14
    ws = _welds(project)
    assert len(ws) == 18 and all(w.source == "DRAWING_SYMBOL" for w in ws)
    legs = {w.weld_id.split("-W")[0].rsplit("-", 1)[0]: w.leg_z_mm for w in ws}
    # Rev 0 calls the base plate 1/4 both sides; the tabs 5/16.
    assert legs["BP1"] == pytest.approx(6.35) and legs["p9"] == pytest.approx(7.94, abs=0.01)
    assert legs["p7"] == pytest.approx(7.94, abs=0.01)
    # round the I outline on the base plate: twelve runs
    assert sum(1 for w in ws if w.weld_id.startswith("BP1")) == 12


def test_c15_stiffener_to_flange_is_five_eighths(c15):
    project, _, _ = c15
    to_flange = [w for w in _welds(project) if w.weld_id.startswith("p24") and ":TF" in w.evidence.raw_value
                 or w.weld_id.startswith("p24") and ":BF" in w.evidence.raw_value]
    assert len(to_flange) == 8
    assert all(w.leg_z_mm == pytest.approx(15.875, abs=0.01) for w in to_flange)


def test_c15_cap_weld_does_not_run_through_the_doublers(c15):
    project, report, _ = c15
    assert report["welds"]["runs_trimmed_where_a_corner_is_filled"] > 0
    assert all(w.source == "DRAWING_SYMBOL" for w in _welds(project))


def test_welds_sit_on_their_joints_in_the_ifc(c15, tmp_path):
    import ifcopenshell
    from src.ifc_fmv_writer import FmvWriter
    project, _, _ = c15
    w = FmvWriter(project, author="pytest")
    w.build()
    f = ifcopenshell.open(str(w.write(tmp_path / "c15.ifc")))
    checks = []
    for el in f.by_type("IfcFastener"):
        for rel in el.IsDefinedBy:
            for p in rel.RelatingPropertyDefinition.HasProperties:
                if p.Name == "GeometryCheck":
                    checks.append(p.NominalValue.wrappedValue)
    assert len(checks) == len(_welds(project)) and set(checks) == {"ON_JOINT"}
