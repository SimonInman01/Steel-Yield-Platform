"""NC1 and IFC as inputs: read into the model, and back out again.

The unit tests write their own small NC1 files. The sample-backed tests use a
paired NC1 + IFC export from ``$MODEL_SAMPLES`` (a folder holding ``nc1/``
with the .nc1 files and one ``.ifc``) and skip without it.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from src import bill_of_work, dstv_nc1
from src.model_convert import kind_of, read
from src.nc1_reader import parse
from src.nc_release import approve_for_nc

BEAM = """ST
** B1.nc1
  7130
  B1
  1
  B1
  S355-JR
  3
  UB254*146*31
  I
    5208.79,   5208.79
     251.40
     146.10
       8.60
       6.00
       7.60
     31.100
      1.060
      0.000
      0.000
      0.000
      0.000
  guid
AK
  v       0.00s      0.00       0.00       0.00       0.00       0.00       0.00
       5208.79       0.00       0.00       0.00       0.00       0.00       0.00
       5208.79     251.40       0.00       0.00       0.00       0.00       0.00
          0.00     251.40       0.00       0.00       0.00       0.00       0.00
          0.00       0.00       0.00       0.00       0.00       0.00       0.00
BO
  v      40.00s     50.00      22.00
  v      40.00s    120.00      22.00
  o    2641.05s     50.00      22.00      0.00l     30.00      0.00      0.00
EN
"""

PLATE = """ST
** P1.nc1
  7130
  P1
  1
  P1
  S275
  4
  PL10
  B
     386.72
     362.90
      10.00
      10.00
      10.00
       0.00
     78.500
      2.206
      0.000
      0.000
      0.000
      0.000
AK
  v       0.00u     74.22       0.00       0.00       0.00       0.00       0.00
         67.02       0.00       0.00       0.00       0.00       0.00       0.00
        319.70       0.00       0.00       0.00       0.00       0.00       0.00
        386.72      74.22       0.00       0.00       0.00       0.00       0.00
        386.72     362.90       0.00       0.00       0.00       0.00       0.00
          0.00     362.90       0.00       0.00       0.00       0.00       0.00
          0.00      74.22       0.00       0.00       0.00       0.00       0.00
BO
  v     100.00u    100.00      18.00
EN
"""


@pytest.fixture
def nc_dir(tmp_path):
    d = tmp_path / "job"
    d.mkdir()
    (d / "B1.nc1").write_text(BEAM)
    (d / "P1.nc1").write_text(PLATE)
    return d




def test_parse(tmp_path):
    p = tmp_path / "B1.nc1"
    p.write_text(BEAM)
    d = parse(p)
    assert (d["order"], d["piece"], d["grade"], d["qty"], d["code"]) == ("7130", "B1", "S355-JR", 3, "I")
    assert (d["length"], d["height"], d["flange_t"], d["web_t"], d["weight"]) == (
        5208.79, 251.4, 8.6, 6.0, 31.1)
    assert [h["slot"] for h in d["holes"]] == [None, None, 30.0]
    assert d["holes"][2]["face"] == "o"


def test_a_folder_of_nc1_becomes_loose_parts_under_the_order(nc_dir):
    assert kind_of(nc_dir) == "NC1"
    project, rep = read(nc_dir)
    parts = {p.part_mark: p for _a, p in project.all_parts()}
    assert rep["parts"] == 2 and rep["pieces"] == 7 and rep["holes"] == 3 * 3 + 4
    b, p = parts["B1"], parts["P1"]
    assert b.profile.resolved and b.profile.dstv_code == "I" and b.mass_kg_computed == pytest.approx(161.99, abs=0.01)
    assert b.features.holes[2].kind == "SLOT" and b.features.holes[2].slot_length_mm == 30
    assert p.part_type == "PLATE" and (p.width_mm, p.thickness_mm) == (362.9, 10.0)
    # Weight per square metre over the cut outline, not the blank.
    outline = p.features.contours[0]
    assert outline.status == "AUTHORITATIVE_DSTV_NC1"
    assert p.mass_kg_computed == pytest.approx(outline.area_mm2 / 1e6 * 78.5, abs=0.01)
    # Drawing-only checks are lifted; the reviewer's approval is not.
    assert b.nc_block_reasons == ["REVIEWER_APPROVAL_NOT_RECORDED"]


def test_nc1_in_nc1_out(nc_dir, tmp_path):
    project, _ = read(nc_dir)
    for _a, p in project.all_parts():
        approve_for_nc(p, "Reviewer")
    rep = dstv_nc1.write(project, tmp_path / "out", source_file="job")
    written = {w["part"] for w in rep["written"]}
    # The beam carries a slot, and the slot block is not yet confirmed.
    assert written == {"P1"}
    assert any("SLOT" in r for x in rep["refused"] for r in x["reasons"])
    a = parse(nc_dir / "P1.nc1")
    b = parse(tmp_path / "out" / "P1.CANDIDATE.nc1")
    for k in ("order", "piece", "grade", "qty", "code", "length", "height", "flange_width"):
        assert a[k] == b[k], k
    assert a["outer"][0]["points"][:6] == b["outer"][0]["points"][:6]   # the real outline
    assert [(h["x"], h["y"], h["d"]) for h in a["holes"]] == [(h["x"], h["y"], h["d"]) for h in b["holes"]]


def test_nc1_feeds_the_bill_of_work(nc_dir):
    project, rep = read(nc_dir)
    rows = {r["mark"]: r for r in bill_of_work.rows_for(project, rep) if r["line"] == "PART"}
    assert rows["B1"]["qty_total"] == 3 and rows["B1"]["holes_by_diameter"] == "22x2"
    assert rows["B1"]["slots_total"] == 3 and rows["P1"]["cut_basis"] == "DRAWN_OUTLINE"


def test_ifc_written_from_nc1_reads_back(nc_dir, tmp_path):
    pytest.importorskip("ifcopenshell")
    from src.ifc_fmv_writer import FmvWriter
    from src.ifc_reader import read as read_ifc

    project, _ = read(nc_dir)
    w = FmvWriter(project, schema="IFC4", author="t")
    w.build()
    path = tmp_path / "job.ifc"
    w.write(path)
    back, rep = read_ifc(path)
    got = {p.part_mark: p for _a, p in back.all_parts()}
    assert set(got) == {"B1", "P1"} and rep["failed"] == []
    assert got["B1"].profile.dstv_code == "I"
    assert got["B1"].manufacturing_length_mm == pytest.approx(5208.79, abs=0.5)
    assert got["P1"].thickness_mm == pytest.approx(10.0)


# -- a real paired export ---------------------------------------------------------

SAMPLES = Path(os.environ.get("MODEL_SAMPLES", "/nonexistent"))


@pytest.mark.skipif(not (SAMPLES / "nc1").is_dir(), reason="no paired NC1 + IFC sample")
def test_the_ifc_agrees_with_its_own_nc1():
    """Lidl, 10 Dec 2026: 665 marks in both, quantities all agree, sizes on
    567, hole counts on 551 (NC1 lists a through-hole in a tube once per
    wall; the IFC opening is one)."""
    nc, _ = read(SAMPLES / "nc1")
    ifc_path = next(SAMPLES.glob("*.ifc"))
    ip, _ = read(ifc_path)
    ifc = {}
    for _a, p in ip.all_parts():
        ifc.setdefault(p.part_mark, []).append(p)
    both = [(a, ifc[a.part_mark]) for _x, a in nc.all_parts() if a.part_mark in ifc]
    assert len(both) == len(list(nc.all_parts()))
    qty = sum(a.quantity_per_assembly == sum(b.quantity_per_assembly for b in bs) for a, bs in both)
    holes = sum(len(a.features.holes) == len(bs[0].features.holes) for a, bs in both)
    assert qty == len(both)
    assert holes >= 0.8 * len(both)
