from pathlib import Path
import json
import pytest
from src.fabrication_schema import Cope, Hole, MaterialDef, Part, ProfileDef
from src.nc1_writer import write_nc1
from quoting.register import Register


def _beam_with_top_and_bottom_copes() -> Part:
    p = Part(
        part_mark="B10",
        assembly_mark="B10",
        mark_kind="ASSEMBLY",
        part_type="MAIN_MEMBER",
        profile=ProfileDef(
            designation="UB 406x178x60",
            family="UB",
            dstv_code="I",
            resolved=True,
            depth_mm=406.4,
            width_mm=177.9,
            web_thickness_mm=7.9,
            flange_thickness_mm=12.8,
            fillet_radius_mm=10.2,
            mass_per_m=60.1,
        ),
        material=MaterialDef(grade="S355JR", resolved=True),
        quantity_per_assembly=1,
        quantity_in_project=1,
        manufacturing_length_mm=4000.0,
    )
    p.features.cope_features = [
        Cope(end="START", flange="TOP", length_mm=120.0, depth_mm=30.0, radius_mm=12.0),
        Cope(end="FINISH", flange="BOTTOM", length_mm=100.0, depth_mm=25.0, radius_mm=12.0),
    ]
    p.features.copes = 2
    p.features.holes = [
        Hole(
            feature_id="MW01",
            kind="ROUND",
            diameter_mm=22.0,
            x_mm=60.0,
            y_mm=200.0,
            face="v",
        )
    ]
    return p


def test_nc1_writes_both_top_and_bottom_flange_copes(tmp_path: Path):
    part = _beam_with_top_and_bottom_copes()
    out = write_nc1(part, tmp_path / "B10.nc1", order="Q1", drawing="D1")
    text = out.read_text(encoding="ascii")
    assert "AK" in text
    assert "BO" in text
    assert "22.00" in text
    # Bottom cope at FINISH cuts upward to y = 25.00
    assert "25.00" in text
    # Top cope at START cuts downward to y = 406.4 - 30.0 = 376.40
    assert "376.40" in text


def test_register_nc_part_disambiguates_duplicate_part_marks_across_assemblies(tmp_path: Path):
    reg = Register(tmp_path)
    q = reg.create("Test Customer", "Simon")
    folder = reg._folder(q["number"])
    out_dir = folder / "out" / "sheet1"
    out_dir.mkdir(parents=True)

    def make_doc():
        assemblies = []
        for idx, (asm, length) in enumerate([("A1", 150.0), ("A2", 300.0)]):
            plt = Part(
                part_mark="p1",
                assembly_mark=asm,
                mark_kind="PART",
                part_type="PLATE",
                profile=ProfileDef(
                    designation="PL10X100",
                    family="PL",
                    dstv_code="B",
                    resolved=True,
                    thickness_mm=10.0,
                    width_mm=100.0,
                    depth_mm=100.0,
                ),
                material=MaterialDef(grade="S275JR", resolved=True),
                quantity_per_assembly=1,
                quantity_in_project=1,
                manufacturing_length_mm=length,
                width_mm=100.0,
                thickness_mm=10.0,
            )
            assemblies.append({"assembly_mark": asm, "parts": [plt.model_dump(mode="json")]})
        return {"assemblies": assemblies}

    (out_dir / "sheet1_Fabrication_Features.json").write_text(json.dumps(make_doc()), encoding="utf-8")
    q_data = reg._load(folder)
    q_data["result"] = {
        "runs": [
            {
                "source": "sheet1.pdf",
                "file": "sheet1.pdf",
                "ok": True,
                "bill": str(out_dir / "bill.csv"),
                "drawings": ["sheet1"],
            }
        ]
    }
    reg._save(folder, q_data)

    r1 = reg.nc_part(q["number"], 0, "p1", assembly="A1")
    r2 = reg.nc_part(q["number"], 0, "p1", assembly="A2")
    assert r1["error"] is None and r1["part"]["length"] == 150.0
    assert r2["error"] is None and r2["part"]["length"] == 300.0
