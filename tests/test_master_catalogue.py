"""The master catalogue: sections by every region's names, global grades, and
the steel catalogue tied to both."""

import io
import zipfile

import pytest

from quoting.catalogue import Catalogue
from quoting.db import DB
from quoting.master import Master, MasterError, kg_per_m, loose


def _xlsx(sheets: dict) -> bytes:
    """A minimal workbook, inline strings only."""
    def col(i):
        s = ""
        i += 1
        while i:
            i, r = divmod(i - 1, 26)
            s = chr(65 + r) + s
        return s
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        rns = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
        z.writestr("xl/workbook.xml", f'<workbook {ns} {rns}><sheets>' + "".join(
            f'<sheet name="{n}" sheetId="{i + 1}" r:id="rId{i + 1}"/>' for i, n in enumerate(sheets)) + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + "".join(f'<Relationship Id="rId{i + 1}" Target="worksheets/s{i + 1}.xml"/>' for i in range(len(sheets)))
                   + "</Relationships>")
        for i, rows in enumerate(sheets.values()):
            body = "".join(f'<row r="{r + 1}">' + "".join(
                f'<c r="{col(c)}{r + 1}" t="inlineStr"><is><t>{v}</t></is></c>' for c, v in enumerate(row) if v != "")
                + "</row>" for r, row in enumerate(rows))
            z.writestr(f"xl/worksheets/s{i + 1}.xml", f"<worksheet {ns}><sheetData>{body}</sheetData></worksheet>")
    return buf.getvalue()


DEFS = [["Prefix", "CatalogueItemType", "Region", "Name", "Height", "Width", "Web Thickness", "Flange Thickness",
         "Leg Thickness", "Root Radius"],
        ["IPE", "ProfileI", "GLOBAL", "IPE200", "200", "100", "5.6", "8.5", "", "12"],
        ["RSA", "ProfileL", "GLOBAL", "RSA100*100*8", "100", "100", "", "", "8", "12"],
        ["SHS", "ProfileM", "GLOBAL", "SHS80*80*8", "80", "80", "", "", "", ""]]
ALIASES = [["DefinitionName", "Region", "NamingConvention", "Alias", "Prefix"],
           ["IPE200", "DE", "Catalogue_Import", "IPE200", "IPE"],
           ["RSA100*100*8", "UK", "Catalogue_Import", "RSA100*100*8", "RSA"],
           ["RSA100*100*8", "AU", "Catalogue_Import", "EA100*100*8", "EA"],
           ["SHS80*80*8", "UK", "Catalogue_Import", "SHS80*80*8", "SHS"]]
GRADES = ("Global Grade ID,Category,Yield strength (MPa),Ultimate strength (MPa),Standard family,Region,"
          "Regions using this name,Source grade name,Product form,Density\n"
          'Y275_UT.EN,Structural,275,430,EN 10025,EU,"EU, UK, ZA, MENA",S275,Open / general,7850\n'
          "Y300_T+20_27J.AS.PLUS,Structural,300,440,AS/NZS 3679.1,AU,AU,300PLUS,Open / general,7850\n")


@pytest.fixture()
def master(tmp_path):
    db = DB(tmp_path / "t.db")
    m = Master(db)
    m.load_sections(_xlsx({"Definitions": DEFS, "Aliases": ALIASES}))
    m.load_grades(GRADES.encode())
    return m


def test_mass_from_the_sections_sizes():
    assert kg_per_m("ProfileI", {"h": 200, "b": 100, "tw": 5.6, "tf": 8.5, "r": 12}) == pytest.approx(22.4, abs=0.1)
    assert kg_per_m("ProfileRO", {"d": 168.3, "t": 5}) == pytest.approx(20.1, abs=0.1)
    assert loose("SHS80X80X8") == loose("shs 80*80*8") == "SHS80*80*8"


def test_a_section_is_found_by_any_regions_name_and_shown_by_yours(master):
    master.db.set_setting("region", "AU")
    s = master.section("RSA100*100*8")
    assert (s["name"], s["alias"], s["in_region"]) == ("RSA100*100*8", "EA100*100*8", True)
    assert master.section("SHS80X80X8")["name"] == "SHS80*80*8"
    assert master.section("UB999") is None
    assert [g["name"] for g in master.grades()] == ["300PLUS"]
    assert master.grade("s275")["id"] == "Y275_UT.EN"


def test_catalogue_lines_follow_the_master(master):
    cat = Catalogue(master.db, master)
    master.db.set_setting("region", "AU")
    it = cat.save({"designation": "EA100*100*8", "grade": "S275", "price": 1500})
    assert (it["designation"], it["section"], it["grade_id"], it["name"]) == \
        ("RSA100*100*8", "RSA100*100*8", "Y275_UT.EN", "EA100*100*8")
    assert it["kg_per_m"] == pytest.approx(12.3, abs=0.05)              # from the master's sizes
    assert cat.find("RSA100*100*8", "S275")["id"] == it["id"]          # the UK name finds the same line
    with pytest.raises(Exception):
        cat.save({"designation": "RSA 100*100*8", "grade": "S275"})    # one line per section and grade


FLATS = {"Definitions": [["CatalogueItemType", "Name", "Height", "Width"],
                         ["ProfileB", "SQ100", "100", "100"], ["ProfileB", "FLT100*8", "8", "100"],
                         ["ProfileB", "BFL1000*4", "1000", "1000"]],
         "Aliases": [["DefinitionName", "Region", "Alias"], ["SQ100", "DE", "FL100*8"], ["SQ100", "CH", "FLA100*6,5"],
                     ["SQ100", "DE", "V100"], ["SQ100", "JP", "SQ100*100"], ["SQ100", "AU", "SQ100"],
                     ["FLT100*8", "UK", "FLT100*8"], ["BFL1000*4", "DE", "BFL1000*4"], ["BFL1000*4", "DE", "BFL1000*10"]]}


def _flats_are_flats(m):
    for name in ("FL 100x8", "FL100*8", "FLT 100x8", "FB 100x8", "FLAT 8x100"):
        s = m.section(name)
        assert (s["name"], s["kg_per_m"]) == ("FLT100*8", 6.28), name
    for name in ("FL100*6,5", "BFL1000*4", "BFL1000*10"):              # no such flat in the master: never guessed
        assert m.section(name) is None, name
    for name in ("SQ100", "V100", "SQ 100x100"):
        assert m.section(name)["kg_per_m"] == 78.5, name
    assert m.describe("SQ100", "DE")["alias"] == "V100"
    assert [s["name"] for s in m.search("FL100*8")] == []


def test_a_flat_is_never_a_square_bar(tmp_path):
    m = Master(DB(tmp_path / "t.db"))
    m.load_sections(_xlsx(FLATS))
    _flats_are_flats(m)


def test_a_master_loaded_with_the_wrong_names_is_put_right(tmp_path):
    db = DB(tmp_path / "t.db")
    Master(db).load_sections(_xlsx(FLATS))
    with db.tx() as c:
        c.executemany("INSERT INTO master_aliases(norm, alias, region, name, loose) VALUES(?,?,?,?,?)",
                      [("FL100*8", "FL100*8", "DE", "SQ100", "FL100*8"), ("FLA100*6,5", "FLA100*6,5", "CH", "SQ100", "FLA100*6,5")])
    _flats_are_flats(Master(db))


def test_bad_master_files_are_refused(tmp_path):
    m = Master(DB(tmp_path / "t.db"))
    with pytest.raises(MasterError):
        m.load_sections(b"not a workbook")
    with pytest.raises(MasterError):
        m.load_sections(_xlsx({"Sheet1": [["a"]]}))
    with pytest.raises(MasterError):
        m.load_grades(b"a,b\n1,2\n")


def test_nc_header_carries_the_bevels():
    from quoting.register import _nc_header_angles
    text = "\n".join(["** note", "ST", "** M/1"] + [f"  {i}" for i in range(1, 25)] + ["EN"])
    out = _nc_header_angles(text, {"tiltS": -5.0, "tiltE": -5.0, "flS": 0, "flE": 2.5}).split("\n")
    i = out.index("ST") + 2
    assert out[i + 16: i + 20] == ["  5.000", "  5.000", "  0.000", "  2.500"]
