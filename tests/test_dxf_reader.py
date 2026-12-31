"""DXF profiles read as parts; DXF/DWG sheets drawn to PDF with real text."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

ezdxf = pytest.importorskip("ezdxf")

from src import dxf_reader  # noqa: E402


def _plate(path: Path, units=4, text="P101 PL12 S355J2 QTY 4"):
    d = ezdxf.new()
    d.header["$INSUNITS"] = units
    m = d.modelspace()
    m.add_lwpolyline([(0, 0), (300, 0), (300, 200), (0, 200)], close=True)
    for x, y in [(40, 40), (260, 40), (40, 160), (260, 160)]:
        m.add_circle((x, y), 11)
    m.add_line((125, 89), (175, 89))                     # a slot, as arcs and lines
    m.add_line((175, 111), (125, 111))
    m.add_arc((175, 100), 11, -90, 90)
    m.add_arc((125, 100), 11, 90, 270)
    m.add_lwpolyline([(120, 140), (180, 140), (180, 170), (120, 170)], close=True)
    if text:
        m.add_text(text, dxfattribs={"height": 8}).set_placement((10, 180))
    m.add_line((-50, 100), (350, 100), dxfattribs={"layer": "CENTER"})
    d.saveas(path)
    return path


def test_a_profile_is_a_plate_with_its_holes_slot_and_cutout(tmp_path):
    doc = dxf_reader.load(_plate(tmp_path / "P101.dxf"))
    assert dxf_reader.kind(doc) == "PROFILES"
    (p,) = dxf_reader.profiles(doc, "P101.dxf")
    assert (p["piece"], p["profile"], p["grade"], p["qty"]) == ("P101", "PL12", "S355J2", 4)
    assert (p["length"], p["height"]) == (300, 200)
    round_holes = [h for h in p["holes"] if not h["slot"]]
    slots = [h for h in p["holes"] if h["slot"]]
    assert len(round_holes) == 4 and {h["d"] for h in round_holes} == {22}
    assert len(slots) == 1 and slots[0]["d"] == 22 and slots[0]["slot"] == 50
    assert slots[0]["slot_angle"] == 0
    assert len(p["inner"]) == 1


def test_several_parts_in_one_file_and_inches(tmp_path):
    d = ezdxf.new()
    d.header["$INSUNITS"] = 1
    m = d.modelspace()
    m.add_lwpolyline([(0, 0), (4, 0), (4, 2), (0, 2)], close=True)
    m.add_circle((1, 1), 0.4375)
    m.add_lwpolyline([(10, 0), (14, 0), (14, 4), (10, 4)], close=True)
    d.saveas(tmp_path / "cleats_PL10_x6.dxf")
    recs = dxf_reader.profiles(dxf_reader.load(tmp_path / "cleats_PL10_x6.dxf"), "cleats_PL10_x6.dxf")
    assert sorted((r["length"], r["height"]) for r in recs) == [(101.6, 50.8), (101.6, 101.6)]
    assert all(r["profile"] == "PL10" and r["qty"] == 6 for r in recs)
    hole = next(r for r in recs if r["holes"])["holes"][0]
    assert hole["d"] == pytest.approx(22.22, abs=0.01)


def test_a_wrong_units_header_is_caught(tmp_path):
    doc = dxf_reader.load(_plate(tmp_path / "x.dxf", units=6, text=None))   # metres
    (p,) = dxf_reader.profiles(doc, "x.dxf")
    assert p["length"] == 300 and "DXF_UNITS_HEADER_IGNORED" in doc.units_note


def test_profiles_become_parts_with_nc1_and_a_bill(tmp_path):
    from src.model_convert import convert_model
    src = tmp_path / "in"
    src.mkdir()
    _plate(src / "P101.dxf")
    d = ezdxf.new()
    d.modelspace().add_lwpolyline([(0, 0), (100, 0), (100, 50), (0, 50)], close=True)
    d.header["$INSUNITS"] = 4
    d.saveas(src / "bracket.dxf")
    res = convert_model(src, tmp_path / "out", reviewer="Test Reviewer")
    bill = Path(res["outputs"]["Bill of work"]).read_text(encoding="utf-8-sig")
    assert "P101;" in bill and "PLT12*200" in bill and "22x4" in bill
    rows = {r.split(";")[3]: r for r in bill.splitlines()[1:]}
    assert "PLATE_THICKNESS_NOT_IN_DXF" in rows["bracket"]


def test_a_drawing_sheet_goes_to_pdf_with_real_text(tmp_path):
    import pymupdf
    d = ezdxf.new()
    d.header["$INSUNITS"] = 4
    m = d.modelspace()
    for i in range(5):
        m.add_linear_dim(base=(0, 20 + i * 10), p1=(0, 0), p2=(100 + i * 10, 0)).render()
    m.add_text("MERKENPOSLIJST", dxfattribs={"height": 5}).set_placement((0, -20))
    m.add_text("IPE200", dxfattribs={"height": 3, "rotation": 90}).set_placement((150, 0))
    d.saveas(tmp_path / "sheet.dxf")
    assert dxf_reader.classify(tmp_path / "sheet.dxf") == "DRAWING"
    pdf = dxf_reader.render_pdf(tmp_path / "sheet.dxf", tmp_path / "sheet.pdf")
    text = pymupdf.open(pdf)[0].get_text()
    assert "MERKENPOSLIJST" in text and "IPE200" in text and "100" in text


def test_dwg_without_the_converter_says_how_to_get_it(tmp_path, monkeypatch):
    monkeypatch.setattr(dxf_reader, "dwg2dxf_path", lambda: None)
    (tmp_path / "a.dwg").write_bytes(b"AC1032")
    with pytest.raises(dxf_reader.DxfError, match="dwg2dxf"):
        dxf_reader.load(tmp_path / "a.dwg")


DWG = Path(os.environ.get("DWG_SAMPLE", ""))


@pytest.mark.skipif(not (DWG.is_file() and dxf_reader.dwg2dxf_path()),
                    reason="set DWG_SAMPLE to a Tekla sheet DWG with its PDF beside it")
def test_a_dwg_sheet_reads_the_same_parts_as_its_pdf(tmp_path):
    from src.cli import convert
    pdf = dxf_reader.render_pdf(DWG, tmp_path / "from_dwg.pdf")
    a = convert(pdf, tmp_path / "a")["outputs"]["Bill of work"]
    b = convert(DWG.with_suffix(".pdf"), tmp_path / "b")["outputs"]["Bill of work"]
    cols = lambda p: [";".join(r.split(";")[2:12]) for r in Path(p).read_text().splitlines()  # noqa: E731
                      if ";PART;" in r]
    assert cols(a) == cols(b)
