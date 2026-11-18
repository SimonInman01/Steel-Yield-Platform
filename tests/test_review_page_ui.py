"""The page's chrome: whose product it is, what units it shows, what it hides.

Three rules are being defended here, and each one is a decision rather than a
style preference.

**Nothing hard-codes our name.** The page is meant to ship under someone
else's, so the product name, descriptor, accent and logo all come from one
place and a deployment overrides them with a file.

**Units are display only.** The model is millimetres throughout. Switching to
feet and inches must change what is shown and nothing that is measured,
written or sent anywhere - so the conversion lives in the page and never in
the data.

**A section earns its heading.** A part with no notch does not need a heading
telling you so on every visit. Hidden by default, restorable in settings, so
the reviewer who wants the full shape of the part can still have it.
"""

from __future__ import annotations

import json
import re

import pytest

from editor.brand import Brand, load
from editor.model_load import CornerCut, EndCut, Hole, Notch, Part, Sheet
from editor.viewer import build


def _part(**kw) -> Part:
    base = dict(part_mark="C1", assembly_mark="C1", parent_mark=None,
                part_type="MAIN_MEMBER", designation="HEA240",
                length_mm=5785.0, thickness_mm=None, width_mm=None, quantity=1,
                profile_width_mm=240.0, profile_depth_mm=230.0,
                profile_family="I")
    base.update(kw)
    return Part(**base)


def _sheet(part=None) -> Sheet:
    return Sheet(sheet_id="00007662", source_path="",
                 parts=[part or _part(holes=[Hole(
                     feature_id="H001", diameter_mm=22.0, x_mm=3409.0,
                     y_mm=45.0, face="v", coordinate_status="VECTOR_DERIVED")])])


def _script(page: str) -> str:
    return re.findall(r"<script[^>]*>(.*?)</script>", page, re.S)[1]


# -- white label ---------------------------------------------------------

def test_the_page_carries_the_brand_it_is_given():
    page = build(_sheet(), brand=Brand(product="Voortman Review",
                                       descriptor="shop drawing intake",
                                       accent="#0b7a4b"))
    assert "Voortman Review" in page
    assert "shop drawing intake" in page
    assert "--pick:#0b7a4b" in page


def test_the_document_is_named_as_well_as_the_product():
    """A reviewer with four tabs open needs to know which sheet this is."""
    page = build(_sheet(), brand=Brand(product="Acme"))
    assert "<title>00007662 &#183; Acme</title>" in page


def test_a_brand_file_that_is_missing_or_broken_falls_back(tmp_path):
    assert load(tmp_path / "nothing.json").product == Brand().product
    bad = tmp_path / "brand.json"
    bad.write_text("{not json", encoding="utf-8")
    assert load(bad).product == Brand().product
    bad.write_text(json.dumps(["a", "list"]), encoding="utf-8")
    assert load(bad).product == Brand().product


def test_a_brand_cannot_inject_a_colour_that_is_not_one(tmp_path):
    """A half-understood value in a theme is how text ends up invisible."""
    f = tmp_path / "brand.json"
    f.write_text(json.dumps({"accent": "red; content:url(http://x)"}),
                 encoding="utf-8")
    got = load(f)
    assert got.accent is None and got.css == ""


def test_a_logo_may_not_make_the_page_fetch_anything(tmp_path):
    """A review copy handed to a fabricator must open with no network."""
    f = tmp_path / "brand.json"
    f.write_text(json.dumps({"logo_data_uri": "https://example.com/logo.png"}),
                 encoding="utf-8")
    assert load(f).logo_data_uri is None
    f.write_text(json.dumps({"logo_data_uri": "data:image/png;base64,iVBOR"}),
                 encoding="utf-8")
    assert load(f).logo_data_uri.startswith("data:image/")


# -- units ---------------------------------------------------------------

def test_the_page_offers_both_unit_systems():
    page = build(_sheet())
    assert 'id="u-mm"' in page and 'id="u-imp"' in page


def test_switching_units_changes_nothing_in_the_data():
    """The model is millimetres. The toggle is a view, not a conversion of it.

    If the payload ever carried imperial, every number written to IFC, NC1 or
    an answer would depend on what the last reviewer happened to click.
    """
    page = build(_sheet())
    payload = re.findall(r"window\.__PARTS__ = (.*?);\n", page, re.S)[0]
    data = json.loads(payload)
    # Millimetres, as a number, with no unit and no formatting applied.
    assert data[0]["holes"][0]["x"] == 3409.0
    assert isinstance(data[0]["holes"][0]["x"], float)
    assert data[0]["length"] == 5785.0


@pytest.mark.parametrize("mm,want", [
    (25.4, '1"'), (304.8, "1'-0\""), (0.0, '0"'),
    (38.1, '1 1/2"'), (3409.0, "11'-2 3/16\""),
])
def test_the_imperial_formatter_matches_how_a_sheet_writes_it(mm, want):
    """Checked against src/imperial.py, which parses the same notation.

    Thirds of an inch do not exist on a detail drawing; sixteenths do, and a
    fraction is always reduced.
    """
    from src.imperial import parse_inches

    ours = _js_fmt(mm)
    assert ours == want, f"{mm} mm -> {ours}"
    # And the reader that parses this notation agrees it means that length,
    # so what the page shows can be typed back in and land in the same place.
    spoken = ours.replace("'-", "-").replace('"', "")
    assert abs(parse_inches(spoken) * 25.4 - mm) < 0.8, spoken


def _js_fmt(mm: float) -> str:
    """The page's formatter, in Python, so the rule is tested not the engine."""
    sixteenths = 16
    neg = "-" if mm < 0 else ""
    total = round(abs(mm) / 25.4 * sixteenths)
    feet, total = divmod(total, 12 * sixteenths)
    inches, num = divmod(total, sixteenths)
    den = sixteenths
    while num and num % 2 == 0:
        num //= 2
        den //= 2
    frac = f"{inches} {num}/{den}" if num else str(inches)
    return neg + (f"{feet}'-{frac}\"" if feet else f'{frac}"')


# -- what is shown, and what is put away ---------------------------------

def test_settings_hold_the_things_set_once_and_forgotten():
    page = build(_sheet())
    for control in ("theme", "s-crop", "s-empty", "s-guide"):
        assert f'id="{control}"' in page, control
    assert 'id="drawer"' in page and 'id="setbtn"' in page


def test_the_guide_starts_hidden_rather_than_occupying_the_page():
    """It is onboarding. Shown once, then it is in the way."""
    page = build(_sheet())
    assert re.search(r'<div class="help guide" id="guide" hidden>', page)
    assert 'id="guidebtn"' in page, "and it has to be reachable again"


def test_a_section_with_nothing_in_it_is_not_rendered_by_default():
    js = _script(build(_sheet()))
    assert "function section(" in js
    assert "el.hidden = !show" in js


def test_the_sections_still_name_themselves_when_they_have_content():
    """The headings are what a reviewer scans for; only the empties go."""
    part = _part(
        corner_cuts=[CornerCut(cut_id="c", end="FINISH", corner="TOE",
                               along_mm=20.0, across_mm=20.0)],
        notches=[Notch(notch_id="n", edge="TOP", start_mm=79.5,
                       length_mm=103.2, depth_mm=38.7)],
        end_cuts=[EndCut(cut_id="e", end="FINISH", angle_deg=9.382,
                         x_at_centre=5766.0)])
    js = _script(build(_sheet(part)))
    for heading in ("'Holes'", "'Clipped corners'", "'Notches'", "'Raked ends'"):
        assert heading in js, heading


def test_the_header_leads_with_the_work_not_the_inventory():
    """"24 clipped corners" is a fact about the sheet; "3 parts need a
    decision" is the job. Only one of them belongs in a header."""
    page = build(_sheet())
    assert 'id="prog"' in page
    assert "clipped corners &#183;" not in page, "the count strip is gone"
    assert "need a decision" in _script(page)


def test_the_keyboard_walks_the_part_list():
    """Thirty parts is thirty reaches for the mouse otherwise."""
    js = _script(build(_sheet()))
    assert "'ArrowDown'" in js and "'ArrowUp'" in js
    assert "function show(" in js


def test_preferences_survive_no_storage_at_all():
    """Private windows and blocked site data must not break the page."""
    js = _script(build(_sheet()))
    loadp = js[js.index("function loadPrefs"):js.index("function savePrefs")]
    assert "try" in loadp and "catch" in loadp
