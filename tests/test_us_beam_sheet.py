"""The ACY9 US beam sheets: read to the sixteenth, written to IFC and NC1.

The unit tests run anywhere. The sheet-backed ones look for the four ACY9
sheets in ``$ACY9_DIR`` (default ``drawings/ACY9`` beside the package) and skip
without them.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from src.fabrication_schema import Cope, Part, ProfileDef
from src.imperial import parse_inches

ACY9 = Path(os.environ.get("ACY9_DIR", Path(__file__).resolve().parent.parent
                           / "drawings" / "ACY9"))


def _sheet(name: str) -> Path:
    p = ACY9 / name
    if not p.is_file():
        pytest.skip(f"ACY9 sheet {name} not available")
    return p


# --- the parser ---------------------------------------------------------------

@pytest.mark.parametrize("text, inches", [
    ("13/16", 13 / 16),          # read as 1 3/16 before the fix
    ("3/4", 0.75),
    ("27-113/16", 27 * 12 + 1 + 13 / 16),   # the docstring's own example
    ("27-3 11/16", 27 * 12 + 3 + 11 / 16),
    ("8'-11 3/4", 107.75),
    ("10 1/2", 10.5),
    ("24", 24.0),
])
def test_bare_fractions_are_not_split_into_inches(text, inches):
    assert parse_inches(text) == pytest.approx(inches)


# --- the NC1 outline ------------------------------------------------------------

def _coped_beam() -> Part:
    p = Part(part_mark="T1", assembly_mark="T1", part_type="MAIN_MEMBER",
             profile=ProfileDef(designation="W12X16", resolved=True, dstv_code="I",
                                depth_mm=304.8, width_mm=101.35, web_thickness_mm=5.59,
                                flange_thickness_mm=6.73),
             manufacturing_length_mm=2787.65)
    p.features.cope_features = [
        Cope(end=e, flange="TOP", length_mm=63.5, depth_mm=25.4, radius_mm=12.7)
        for e in ("START", "FINISH")]
    return p


def test_web_outline_is_closed_and_cut_at_both_ends():
    from src.nc1_writer import web_outline
    pts = web_outline(_coped_beam())
    assert pts[0] == pts[-1] == (0.0, 0.0)
    assert (0.0, 279.4) in [(round(x, 2), round(y, 2)) for x, y in pts]
    # every arc point is exactly one radius from its centre, inside the cope
    for cx in (50.8, 2736.85):
        near = [(x, y) for x, y in pts if abs(x - cx) <= 12.71 and 279.39 <= y <= 292.11]
        assert len(near) == 7
        for x, y in near:
            assert ((x - cx) ** 2 + (y - 292.1) ** 2) ** 0.5 == pytest.approx(12.7, abs=0.01)


def test_flange_outline_starts_after_a_cope_deeper_than_the_flange():
    from src.nc1_writer import flange_outline
    pts = flange_outline(_coped_beam(), "TOP")
    assert pts[0][0] == pytest.approx(63.5) and pts[1][0] == pytest.approx(2724.15)
    assert flange_outline(_coped_beam(), "BOTTOM") is None


# --- the sheets -------------------------------------------------------------------

@pytest.fixture(scope="module")
def rev0():
    from src.us_beam_sheet import bundle
    return bundle(_sheet("101B36_-_BEAM_-_Rev_0.pdf"))


def test_scale_is_corroborated_by_three_kinds(rev0):
    _, report, _ = rev0
    assert set(report["scale_kinds_agreeing"]) == {"PROFILE", "HOLE", "DIMENSION"}
    assert report["scale_pt_per_in"] == pytest.approx(9.0, abs=0.001)   # 1:8


def test_the_break_is_measured_and_confirmed(rev0):
    _, report, _ = rev0
    assert report["break_removed_in"] == pytest.approx(0.844, abs=0.002)
    crossing = [c for c in report["checks"] if c["what"].startswith("across the break")]
    assert len(crossing) == 3 and all(c["ok"] for c in crossing)


def test_eight_holes_each_from_its_printed_figure(rev0):
    project, report, _ = rev0
    assert [h["validated"] for h in report["holes"]] == [True] * 8
    part = project.sheets[0].assemblies[0].parts[0]
    got = sorted((h.x_mm, h.y_mm) for h in part.features.holes)
    want = sorted((x * 25.4, 304.8 - t * 25.4)
                  for x in (2, 10.5, 99.25, 107.75)
                  for t in ((3, 6) if x in (2, 107.75) else (2.5, 5.5)))
    assert len(got) == len(want)
    for g, w in zip(got, want):
        assert g == pytest.approx(w, abs=0.01)
    assert all(h.diameter_mm == pytest.approx(20.6375, abs=0.01) for h in part.features.holes)


def test_copes_and_title_block(rev0):
    project, report, _ = rev0
    assert [(c["length_in"], c["depth_in"], round(c["drawn_radius_in"], 3), c["validated"])
            for c in report["copes"]] == [(2.5, 1.0, 0.5, True)] * 2
    prov = project.sheets[0].provenance
    assert (prov.drawing_number, prov.drawing_revision, prov.drawing_status) == \
        ("101B36", "0", "ISSUED FOR FABRICATION")
    part = project.sheets[0].assemblies[0].parts[0]
    assert part.nc_block_reasons == ["REVIEWER_APPROVAL_NOT_RECORDED"]


def test_a_sheet_for_approval_is_blocked():
    from src.us_beam_sheet import bundle
    project, _, _ = bundle(_sheet("101B35_-_BEAM_-_Rev_A.pdf"))
    part = project.sheets[0].assemblies[0].parts[0]
    assert part.release_state.value == "BLOCKED_RFI"
    assert any(r.startswith("DRAWING_STATUS_NOT_APPROVED") for r in part.nc_block_reasons)
