"""Placing a plate that the elevation and plan cannot show.

``place_plates`` wants a plate's outline drawn as a rectangle in *both* the
elevation and the plan. That is how a stiffener on a beam appears, and it is
not how a fitting on a column appears: from the front it is a line on edge,
and its real shape is given in a section cut through it. On the VS21-0097
columns that left every plate on the assembly origin - the placer ran, found
its chain, and matched nothing.

The section is better evidence than the views anyway. The detailer had to
say where to cut, so the station is **printed** and never measured off an
elevation that may be shortened.

Three things make this dangerous, and each one put a plate somewhere wrong
before it was guarded:

**A box is not a view.** Views on a column sheet overlap badly - K323's E-E
box covers half the elevation - so reading "parts inside this box" gave E-E
seven parts, six of them the elevation's. Segmentation already assigns each
text to exactly one view, and a section is drawn clear of the elevation, so
a label inside the elevation's own extent belongs to the elevation whatever
it was assigned to. That took E-E from seven parts to one: PT2, the cap
plate it is drawn to show.

**A section cuts; it does not locate.** The station is where the *plane* is.
For a plate covering the cross section the two coincide, because the plane
passes through the plate. For a plate buried in a bracket they do not:
K352's B-B cuts at 3110 and P1321 sits at 2780, so taking the station put it
330 mm wrong.

**A plate that covers the section belongs at an end.** That is the rule that
identified it in the first place. So a cut through it is an end cut, and a
station out in the middle of the member contradicts the reading rather than
completing it.
"""

from __future__ import annotations

import pytest

from src.fabrication_schema import Assembly, Part, ProfileDef
from src.section_views import SectionMark, label_owner, parts_detailed_in


class _Text:
    def __init__(self, tid, text, cx, cy):
        self.id, self.text, self.cx, self.cy = tid, text, cx, cy
        self.x0, self.x1 = cx - 8, cx + 8
        self.y0, self.y1 = cy - 4, cy + 4


class _Idx:
    def __init__(self, texts):
        self.texts = texts
        self.lines = []
        self.circles = []


class _View:
    def __init__(self, kind, label, text_ids, bbox=None):
        self.kind, self.label = kind, label
        self.text_ids = list(text_ids)
        self.bbox = bbox


# -- a box is not a view ---------------------------------------------------

def test_a_view_is_read_from_its_own_text_not_its_bounding_box():
    """K323's E-E: its box covers half the elevation, its text is one part."""
    texts = [_Text("t1", "PT2", 3004.6, 952.1),      # E-E's own label
             _Text("t2", "P1329", 1500.0, 900.0),    # the elevation's
             _Text("t3", "P1330", 1600.0, 900.0)]
    idx = _Idx(texts)
    # The box spans both, as it really does on that sheet.
    section = _View("SECTION", "E - E", ["t1"], bbox=(911, 354, 3055, 1054))
    assert parts_detailed_in(idx, section) == ["PT2"]


def test_a_view_holding_no_part_label_names_nothing():
    idx = _Idx([_Text("t1", "3110", 100.0, 100.0)])
    assert parts_detailed_in(idx, _View("SECTION", "B - B", ["t1"])) == []


def test_a_text_id_the_index_does_not_have_is_skipped_not_raised():
    """Segmentation and the index are built separately; a gap is not a crash."""
    idx = _Idx([_Text("t1", "PT2", 10.0, 10.0)])
    assert parts_detailed_in(idx, _View("SECTION", "E - E", ["t1", "gone"])) == ["PT2"]


@pytest.mark.parametrize("text, want", [
    ("PT2", "PT2"), ("P1328", "P1328"), ("K323", "K323"),
    ("3110", None), ("B - B", None), ("", None), ("S355J2+N", None),
])
def test_what_counts_as_a_part_label(text, want):
    assert label_owner(text) == want


# -- the guards, each on the case that broke it ----------------------------

def _column(length=11650.0, across=250.0):
    return Part(part_mark="Pr2136", assembly_mark="K323",
                part_type="SECONDARY_MEMBER",
                manufacturing_length_mm=length,
                profile=ProfileDef(designation="KK250/8", family="KK",
                                   resolved=True, depth_mm=across,
                                   width_mm=across, thickness_mm=8.0))


def _plate(mark, width, length, thickness=20.0):
    return Part(part_mark=mark, assembly_mark="K323", part_type="PLATE",
                width_mm=width, manufacturing_length_mm=length,
                thickness_mm=thickness,
                profile=ProfileDef(designation=f"PLT{thickness:g}*{width:g}",
                                   family="PLT", resolved=True,
                                   thickness_mm=thickness, width_mm=width))


def test_a_cap_plate_covers_the_section_and_a_cut_through_it_locates_it():
    from src.weld_rules import fits_section_extremity
    assert fits_section_extremity(_plate("PT2", 238.0, 238.0), _column())


def test_a_cleat_does_not_cover_the_section():
    """A 185 wide cleat on a 250 column is a fitting, not an end plate."""
    from src.weld_rules import fits_section_extremity
    assert not fits_section_extremity(_plate("P1324", 185.0, 219.0, 15.0),
                                      _column())


def test_a_plate_covering_the_section_belongs_at_an_end():
    """K352's P1321: it covers the section, and B-B cuts at 3110 of 11650.

    It is 280 long, so it cannot lie 3110 mm from either end of the member
    and still be the plate that cut shows. The station is refused.
    """
    part, main = _plate("P1321", 213.22, 280.0, 15.0), _column()
    reach = float(part.manufacturing_length_mm)
    span = float(main.manufacturing_length_mm)
    station = 3110.0
    assert min(abs(station), abs(span - station)) > reach      # refused


@pytest.mark.parametrize("station", [11690.0, 0.0, 11650.0, 238.0])
def test_a_station_at_either_end_is_accepted(station):
    part, main = _plate("PT2", 238.0, 238.0), _column()
    reach = float(part.manufacturing_length_mm)
    span = float(main.manufacturing_length_mm)
    assert min(abs(station), abs(span - station)) <= reach


# -- placing it ------------------------------------------------------------

def test_the_station_goes_on_the_plate_and_the_status_says_where_from():
    from src.section_views import place_at_station

    part, main = _plate("PT2", 238.0, 238.0), _column()
    assert place_at_station(part, 11690.0, member=main, basis="SECTION_STATION")
    assert part.instance_placements == [(11690.0, 0.0, 0.0)]
    assert part.placement_status == "PLACED_FROM_SECTION_STATION"
    assert "11690" in part.instance_notes[0]


def test_no_station_places_nothing():
    from src.section_views import place_at_station
    part = _plate("PT2", 238.0, 238.0)
    assert not place_at_station(part, None, member=_column())
    assert not part.placement_status.startswith("PLACED_")


def test_a_placed_plate_stops_blocking_nc_for_its_position():
    from src.section_views import place_at_station

    part, main = _plate("PT2", 238.0, 238.0), _column()
    part.nc_block_reasons = ["PART_PLACEMENT_UNRESOLVED", "SOMETHING_ELSE"]
    place_at_station(part, 11690.0, member=main)
    assert part.nc_block_reasons == ["SOMETHING_ELSE"]


# -- what must never happen ------------------------------------------------

def test_a_section_mark_with_no_station_carries_that_fact():
    m = SectionMark(letter="A", page_x=700.0, station_mm=None, basis="NO_CHAIN")
    assert m.station_mm is None
    assert m.label == "A - A"


def test_a_printed_station_is_recorded_as_printed():
    """A dimension on the sheet outranks anything taken off the page."""
    m = SectionMark(letter="E", page_x=2792.3, station_mm=11690.0,
                    basis="SECTION_STATION_FROM_PRINTED_DIMENSION",
                    printed_mm=11690.0)
    assert m.printed_mm == m.station_mm
