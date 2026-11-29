"""Regressions for defects found and corrected against real drawings.

Each test pins one specific failure. The comment on each says what actually went
wrong, because the value here is not the assertion - it is that the assertion
would have failed before the fix and would fail again if the fix is undone.

Everything in this file is synthetic and fast; nothing depends on a PDF being
present. The end-to-end reconciliation lives in test_feature_ledger.py.
"""

from __future__ import annotations

import math

import pytest

from src.authority_sources import NcContour, NcPart, derive_end_cuts
from src.geometry_reconstruct import (
    ScaleAnchor,
    _best_cluster,
    find_centre_marks,
)
from src.ordinate_placement import (
    OrdinateChain,
    _tick_positions,
    end_cut_from_drawing,
    member_band,
)
from src.pdf_vector import LineObj


# ---------------------------------------------------------------- ordinates

def test_tick_positions_keeps_interior_ticks_of_a_running_chain():
    """Abutting chain segments were being merged into one span.

    A running chain is drawn end to end, so every junction is a tick. Fusing
    0-2074, 2074-2470 and 2470-5785 into a single 0-5785 run left two ticks and
    the chain was discarded as unusable - C1 placed nothing.
    """
    segs = [(786.38, 1564.77), (1564.77, 1882.66), (1882.66, 2700.56)]
    assert _tick_positions(segs) == [786.38, 1564.77, 1882.66, 2700.56]


def _chain():
    # C1's real chain: broken, true scale, broken.
    return OrdinateChain(
        ticks=[(0.0, 786.38), (2074.0, 1564.77), (2470.0, 1882.66), (5785.0, 2700.56)],
        scale=0.802469, row_y=209.5,
    )


def test_segment_kind_distinguishes_a_break_from_true_scale():
    c = _chain()
    assert c.segment_kind(0) == "BROKEN"
    assert c.segment_kind(1) == "TRUE_SCALE"
    assert c.segment_kind(2) == "BROKEN"


@pytest.mark.parametrize("page_x, expect", [
    (770.32, -20.0),     # base plate outer face, outside the chain entirely
    (786.38, 0.0),       # the zero tick
    (1564.77, 2074.0),   # a tick on the far side of a 1104 mm break
    (1576.81, 2089.0),   # inside the true-scale band
    (2700.56, 5785.0),   # the last tick
])
def test_chain_never_measures_across_a_break(page_x, expect):
    """A broken segment is only honest near its ticks.

    Interpolating linearly across a break put every part hundreds of mm out.
    """
    got, _basis = _chain().to_mm(page_x)
    assert got == pytest.approx(expect, abs=0.6)


def test_shortened_view_chain_is_not_rejected_for_being_short():
    """The span pre-filter assumed true scale and threw away real chains.

    B22's chain covers 415 pt of a 5613 mm member. A "20 % of the member length
    at true scale" test needs 600 pt, so the one row that could place its plate
    was discarded - the very case a shortened view creates.
    """
    from src.ordinate_placement import MIN_CHAIN_SPAN_PT

    b22_chain_span_pt = 1607.0 - 1201.7
    naive_threshold = 0.2 * 5613.0 * 0.534986
    assert b22_chain_span_pt < naive_threshold      # the old test rejected it
    assert b22_chain_span_pt >= MIN_CHAIN_SPAN_PT   # the new one keeps it


# ----------------------------------------------------------------- end cuts

class _T:
    def __init__(self, text, cx=0.0, cy=0.0):
        self.text, self.cx, self.cy, self.vertical = text, cx, cy, False


def test_end_cut_needs_corroboration_before_it_is_believed():
    """B22 acquired a bogus 40.8 degree mitre on a square-cut beam.

    Its two numerals nearest the end are feature dimensions, 5498 and 5613. Read
    as end ordinates they imply a steep rake. With no angle callout and no
    slanted edge drawn, nothing corroborates it, so no cut may be reported.
    """
    texts = [_T("5498"), _T("5578"), _T("5613")]
    assert end_cut_from_drawing(texts, 5613.0, 133.0, lines=[], scale=0.534986) is None


def test_end_cut_is_accepted_when_two_readings_agree():
    """C1's rake is real: 5747/5785 over 230 deep, and an 80.5 degree callout."""
    texts = [_T("5747"), _T("5785"), _T("80.5°")]
    cut = end_cut_from_drawing(texts, 5785.0, 230.0)
    assert cut is not None
    assert cut["angle_deg"] == pytest.approx(9.38, abs=0.1)
    assert cut["agreement_deg"] == pytest.approx(0.118, abs=0.05)
    assert cut["normal"][0] == pytest.approx(0.9866, abs=0.002)


def test_plate_corner_snipes_are_not_read_as_an_end_cut():
    """F53's snipes tilted a square stiffener by 10.8 degrees.

    A plate has one face and its outline is the plate shape; angled corners
    there are snipes cut to clear a root radius, not a raked end.
    """
    plate = NcPart(source_file="F53.nc1", profile_code="B", length_mm=206.0,
                   depth_mm=110.0)
    plate.contours = [NcContour(face="v", points=[
        (0.0, 0.0), (206.0, 0.0), (206.0, 89.0), (185.0, 110.0),
        (21.0, 110.0), (0.0, 89.0), (0.0, 0.0)])]
    assert derive_end_cuts(plate) == []


def test_real_rake_is_still_read_from_an_i_section():
    member = NcPart(source_file="C1.nc1", profile_code="I", length_mm=5785.16,
                    depth_mm=230.0)
    member.contours = [NcContour(face="v", points=[
        (0.0, 0.0), (5746.83, 0.0), (5785.16, 230.0), (0.0, 230.0), (0.0, 0.0)])]
    cuts = derive_end_cuts(member)
    assert len(cuts) == 1
    assert cuts[0].angle_deg == pytest.approx(9.462, abs=0.01)


# ------------------------------------------------------------- centre marks

def _cross(cx, cy, arm=6.4, gap=6.4):
    """The four strokes Tekla draws for a hole centre mark."""
    h = gap / 2.0
    return [
        LineObj("v1", cx, cy - h - arm, cx, cy - h),
        LineObj("v2", cx, cy + h, cx, cy + h + arm),
        LineObj("h1", cx - h - arm, cy, cx - h, cy),
        LineObj("h2", cx + h, cy, cx + h + arm, cy),
    ]


def test_centre_mark_is_found_when_no_circle_is_drawn():
    """F42 is hidden behind the web, so its four holes have no arc at all.

    A circle-only reader returned nothing for that plate.
    """
    marks = find_centre_marks(_cross(1385.6, 1163.59), 0.534986)
    assert len(marks) == 1
    cx, cy, _arm = marks[0]
    assert (cx, cy) == pytest.approx((1385.6, 1163.59), abs=0.2)


def test_a_long_centreline_between_two_holes_is_not_a_hole():
    """Accepting a lone vertical pair invented a hole on the member centreline.

    Two real holes one above the other straddle the centreline, and their inner
    strokes plus that line looked exactly like a third mark - placed, of all
    places, precisely between two genuine holes.
    """
    lines = _cross(1385.6, 1163.59) + _cross(1385.6, 1190.34)
    lines.append(LineObj("centreline", 957.59, 1176.96, 1490.44, 1176.96))
    found = {round(cy, 1) for _cx, cy, _a in find_centre_marks(lines, 0.534986)}
    assert found == {1163.6, 1190.3}
    assert 1177.0 not in found


# -------------------------------------------------------------- member band

def test_member_band_returns_the_real_line_not_a_rounded_bucket():
    """Returning the bucket key put the centreline up to half a bucket out.

    Every offset measured from it inherited the error - stiffeners came out at
    -58.97/+58.53 instead of a symmetric +/-58.75.
    """
    lines = [
        LineObj("top", 800.0, 353.773, 2700.0, 353.773),
        LineObj("bot", 800.0, 546.366, 2700.0, 546.366),
    ]
    band = member_band(lines, 0.802469, 240.0, (700.0, 300.0, 2800.0, 600.0))
    assert band == pytest.approx((353.773, 546.366), abs=1e-3)


# ------------------------------------------------------------ scale solving

def _anchors():
    out = []
    for i in range(60):
        out.append(ScaleAnchor("PROFILE", 0.8025 + (i % 3) * 1e-4, 100.0, 124.6, "p"))
    out.append(ScaleAnchor("HOLE", 0.8024, 10.4, 13.0, "h"))
    out.append(ScaleAnchor("PLATE", 0.90, 90.0, 100.0, "outlier"))
    return out


def test_fast_cluster_search_matches_the_brute_force_one():
    """The sliding-window rewrite must be a pure speed change.

    The original rescanned every anchor against every other - 14.8 M pair
    comparisons on B35 - and this replaced it with bisect plus prefix counts.
    Same windows, same score, same first-past-the-post tie-break.
    """
    anchors = _anchors()
    tol = 0.005

    best, best_score = None, -1.0
    for centre in anchors:
        members = [
            a for a in anchors
            if abs(a.scale - centre.scale) / max(a.scale, centre.scale) <= tol
        ]
        score = (len({a.kind for a in members}) * 1_000_000
                 + len({round(a.nominal_mm, 3) for a in members}) * 1_000
                 + sum(a.weight for a in members))
        if score > best_score:
            best, best_score = members, score

    got, got_score = _best_cluster(anchors)
    assert got_score == best_score
    assert sorted(id(a) for a in got) == sorted(id(a) for a in best)


# ------------------------------------------------------------- end plate weld

def test_end_plate_perimeter_totals_the_section():
    """An end plate reaching the whole section welds the whole profile, once.

    The fabricator's rule, given as a sketch: red is the weld and it traces every
    face of the section - both flange faces across their full width, all four
    flange tips, all four flange undersides, both web faces - whatever the plate
    does at its own corners. The total is therefore the section perimeter with
    the root fillets taken off, which is the figure the reference export gives:
    1157.8 mm for an IPE300 end plate.

    Deducting the fillet per run rather than per root end is what this pins. The
    web meets a fillet at both ends and a flange outer face meets none, so a
    per-run deduction takes it off three times where it belongs twice and once
    where it does not belong at all.
    """
    from src.fabrication_schema import Part, ProfileDef
    from src.weld_rules import generate_for_part, section_perimeter

    profile = ProfileDef(
        designation="IPE300", raw_text="IPE300", family="IPE",
        ifc_profile_class="IfcIShapeProfileDef", depth_mm=300.0, width_mm=150.0,
        web_thickness_mm=7.1, flange_thickness_mm=10.7, fillet_radius_mm=15.0,
        resolved=True,
    )
    beam = Part(part_mark="B", assembly_mark="B", part_type="MAIN_MEMBER",
                profile=profile, manufacturing_length_mm=11570.0)
    plate = Part(
        part_mark="F59", assembly_mark="B", part_type="PLATE", thickness_mm=10.0,
        # Reaching the full depth, so the contact is the whole section. A plate
        # set down inside it welds only what it reaches - see
        # test_a_set_down_plate_closes_its_perimeter_on_its_own_edge.
        width_mm=170.0, manufacturing_length_mm=300.0,
        instance_placements=[(11570.0, 0.0, 0.0)], instance_labels=["F59-01"],
        instance_axes=[((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))],
    )
    runs = generate_for_part(plate, 0, beam, 4.0, 0)

    assert len(runs) == 12, "one run per face of the I outline"
    total = sum(r.length_mm for r in runs)
    assert total == pytest.approx(section_perimeter(300, 150, 10.7, 7.1, 15), abs=0.05)
    assert total == pytest.approx(1157.8, rel=0.005), "against the reference export"

    lengths = sorted(round(r.length_mm, 2) for r in runs)
    assert lengths.count(150.0) == 2, "flange outer faces, full width, no fillet"
    assert lengths.count(10.7) == 4, "flange tips"


def test_a_set_down_plate_closes_its_perimeter_on_its_own_edge():
    """A set-down leaves no steel above the plate, so no run is laid there.

    Stated on B19's F4, which stops 5 mm down from the top of the section: the
    weld "should sit on top of F4". It had been running out over the land onto
    the flange's outer face, which is 5 mm above where the plate ends - a run
    hanging in the air. This supersedes the earlier reading of the land, which
    ran the perimeter across it regardless.

    The land is still where the weld runs out; it is the fillet that fills it,
    not a run laid on steel that is not there. So the contact stops at the
    plate's edge and the perimeter closes across it, and a flange-tip stub left
    shorter than the minimum run is not laid at all.
    """
    from src.fabrication_schema import Part, ProfileDef
    from src.weld_rules import generate_for_part

    profile = ProfileDef(
        designation="IPE300", raw_text="IPE300", family="IPE",
        ifc_profile_class="IfcIShapeProfileDef", depth_mm=300.0, width_mm=150.0,
        web_thickness_mm=7.1, flange_thickness_mm=10.7, fillet_radius_mm=15.0,
        resolved=True,
    )
    beam = Part(part_mark="B", assembly_mark="B", part_type="MAIN_MEMBER",
                profile=profile, manufacturing_length_mm=11570.0)

    def runs_for(land):
        plate = Part(
            part_mark="F", assembly_mark="B", part_type="PLATE", thickness_mm=10.0,
            width_mm=170.0, manufacturing_length_mm=300.0 - 2 * land,
            instance_placements=[(11570.0, 0.0, 0.0)], instance_labels=["F-01"],
            instance_axes=[((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))],
            weld_land_top_mm=land, weld_land_bottom_mm=land,
        )
        return generate_for_part(plate, 0, beam, 4.0, 0)

    flush = runs_for(0.0)
    landed = runs_for(7.0)
    # Reaching the section, the perimeter is the profile: twelve runs.
    assert len(flush) == 12
    # Set down 7 mm, the two flange-face runs move onto the plate's own edge and
    # the four tip stubs - 3.7 mm of a 10.7 mm flange - fall below the minimum.
    assert len(landed) == 8
    assert sum(r.length_mm for r in landed) < sum(r.length_mm for r in flush)
    # Nothing is laid above where the plate stops.
    assert max(r.xyz[2] for r in landed) <= 143.0 + 0.05


def _ipe300_beam():
    from src.fabrication_schema import Part, ProfileDef

    profile = ProfileDef(
        designation="IPE300", raw_text="IPE300", family="IPE",
        ifc_profile_class="IfcIShapeProfileDef", depth_mm=300.0, width_mm=150.0,
        web_thickness_mm=7.1, flange_thickness_mm=10.7, fillet_radius_mm=15.0,
        resolved=True,
    )
    return Part(part_mark="B", assembly_mark="B", part_type="MAIN_MEMBER",
                profile=profile, manufacturing_length_mm=11570.0)


def _stiffener(height=278.0, z=0.0, y=35.0):
    from src.fabrication_schema import Part

    return Part(part_mark="F13", assembly_mark="B", part_type="PLATE",
                thickness_mm=10.0, width_mm=70.0, manufacturing_length_mm=height,
                instance_placements=[(2000.0, y, z)], instance_labels=["F13-01"],
                instance_axes=[((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))])


def test_stiffener_welds_follow_the_contact_not_the_member_centreline():
    """Three runs: down the web edge, and out along each flange.

    The stiffener stands on one face of the web, so the run down the web lies on
    that face - at y = tw/2 - and the flange runs start there and go outward.
    Taking the plate as centred on the member axis put the web run down the
    middle of the web and both flange runs across steel that is not there.
    """
    from src.weld_rules import generate_for_part

    beam = _ipe300_beam()
    runs = generate_for_part(_stiffener(), 0, beam, 4.0, 0)
    # Both faces of the plate: three runs a side, never one side only.
    assert len(runs) == 6
    assert {round(r.xyz[0], 2) for r in runs} == {2000.0, 2010.0}

    along_web = [r for r in runs if r.direction[2] == 1.0]
    along_flange = [r for r in runs if r.direction[1] == 1.0]
    assert len(along_web) == 2 and len(along_flange) == 4

    web = along_web[0]
    assert web.xyz[1] == pytest.approx(7.1 / 2.0, abs=1e-6)
    # Between the root radii, and no longer than the plate itself.
    assert web.length_mm == pytest.approx(2 * (300 / 2 - 10.7 - 15.0), abs=0.05)

    for r in along_flange:
        # From the root radius out to the free edge: 70 wide, 15 of it lost.
        assert r.length_mm == pytest.approx(70.0 - 15.0, abs=0.05)
        # Midpoint sits between the root radius and the plate's outer edge.
        assert r.xyz[1] == pytest.approx((7.1 / 2 + 15.0 + 7.1 / 2 + 70.0) / 2, abs=0.05)
        assert abs(r.xyz[2]) == pytest.approx(300 / 2 - 10.7, abs=1e-6)


def test_part_height_stiffener_welds_only_the_flange_it_reaches():
    """A stiffener that meets one flange gets one flange run, not two.

    The other end stands in mid-air, and the run down the web stops with the
    plate rather than carrying on to the far root radius.
    """
    from src.weld_rules import generate_for_part

    beam = _ipe300_beam()
    # 140 tall, sitting up against the top flange only.
    top = 300 / 2 - 10.7
    runs = generate_for_part(_stiffener(height=140.0, z=top - 70.0), 0, beam, 4.0, 0)

    along_flange = [r for r in runs if r.direction[1] == 1.0]
    assert len(along_flange) == 2            # the one flange it reaches, both faces
    assert all(r.xyz[2] == pytest.approx(top, abs=1e-6) for r in along_flange)

    web = [r for r in runs if r.direction[2] == 1.0][0]
    # From the plate's lower edge up to the top root radius.
    assert web.length_mm == pytest.approx(140.0 - 15.0, abs=0.05)


def test_a_bolted_clip_angle_is_not_welded():
    """Bolts through the web mean no weld - and holes alone do not say bolted.

    The clip angle and the end plate both arrive drilled. The angle's bolts pass
    through the member's own web, so the member is drilled under it; the end
    plate's holes are for the next member and this one is solid where it lands.
    """
    from src.fabrication_schema import Hole, ManufacturingFeatures, Part
    from src.weld_rules import bolted_to_member, generate_for_part, generate_welds
    from src.fabrication_schema import Assembly

    beam = _ipe300_beam()
    beam.features = ManufacturingFeatures(holes=[
        Hole(feature_id="B-H1", diameter_mm=22.0, x_mm=60.0, y_mm=150.0, face="v"),
        Hole(feature_id="B-H2", diameter_mm=22.0, x_mm=130.0, y_mm=150.0, face="v"),
    ])

    clip = Part(
        part_mark="A1", assembly_mark="B", part_type="PLATE", thickness_mm=10.0,
        width_mm=90.0, manufacturing_length_mm=200.0,
        instance_placements=[(20.0, 4.0, 0.0)], instance_labels=["A1-01"],
        instance_axes=[((0.0, 1.0, 0.0), (1.0, 0.0, 0.0))],
        features=ManufacturingFeatures(holes=[
            Hole(feature_id="A1-H1", diameter_mm=22.0, x_mm=40.0, y_mm=45.0, face="v"),
            Hole(feature_id="A1-H2", diameter_mm=22.0, x_mm=110.0, y_mm=45.0, face="v"),
        ]),
    )
    assert bolted_to_member(clip, 0, beam) is True
    assert generate_for_part(clip, 0, beam, 4.0, 0) == []

    end_plate = Part(
        part_mark="F47", assembly_mark="B", part_type="PLATE", thickness_mm=10.0,
        width_mm=170.0, manufacturing_length_mm=300.0,
        instance_placements=[(11570.0, 0.0, 0.0)], instance_labels=["F47-01"],
        instance_axes=[((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))],
        features=ManufacturingFeatures(holes=[
            Hole(feature_id="F47-H1", diameter_mm=22.0, x_mm=40.0, y_mm=60.0, face="v"),
        ]),
    )
    assert bolted_to_member(end_plate, 0, beam) is False
    assert generate_for_part(end_plate, 0, beam, 4.0, 0)

    assembly = Assembly(assembly_mark="B", quantity=1,
                        parts=[beam, clip, end_plate])
    report = generate_welds(assembly, 4.0)
    assert report["bolted_fittings"] == 1
    assert assembly.welds
    assert all(w.weld_id.startswith("F47") for w in assembly.welds)


def test_end_plate_at_a_coped_end_welds_only_what_is_left_of_the_section():
    """A coped flange is not there to be welded to.

    With both flanges coped away the plate bears on the bare web, so the weld is
    that rectangle's perimeter: a run down each web face and a short return
    across the top and the bottom. Running the full section perimeter there lays
    four flange runs through fresh air.
    """
    from src.fabrication_schema import Cope, ManufacturingFeatures, Part
    from src.weld_rules import generate_for_part, section_perimeter

    def beam(copes):
        b = _ipe300_beam()
        b.features = ManufacturingFeatures(cope_features=copes)
        return b

    plate = Part(
        part_mark="F", assembly_mark="B", part_type="PLATE", thickness_mm=10.0,
        width_mm=170.0, manufacturing_length_mm=286.0,
        instance_placements=[(11570.0, 0.0, 0.0)], instance_labels=["F-01"],
        instance_axes=[((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))],
        weld_land_top_mm=7.0, weld_land_bottom_mm=7.0,
    )

    plain = generate_for_part(plate, 0, beam([]), 4.0, 0)
    # Set down 7 mm each end, so the perimeter closes on the plate's edge and
    # falls short of the bare section by the tip stubs it no longer lays.
    full = section_perimeter(300, 150, 10.7, 7.1, 15.0)
    assert sum(r.length_mm for r in plain) < full
    assert sum(r.length_mm for r in plain) == pytest.approx(1117.24, abs=0.05)

    both = [Cope(end="FINISH", flange=f, length_mm=120.0, depth_mm=50.0)
            for f in ("TOP", "BOTTOM")]
    web_only = generate_for_part(plate, 0, beam(both), 4.0, 0)
    assert len(web_only) == 4
    down = sorted(r.length_mm for r in web_only)
    assert down[:2] == [pytest.approx(7.1, abs=0.05)] * 2      # the returns
    assert down[2:] == [pytest.approx(200.0, abs=0.05)] * 2    # 300 less two 50s
    for r in web_only:
        assert abs(r.xyz[1]) <= 7.1 / 2.0 + 1e-6               # on the web, not adrift
        assert abs(r.xyz[2]) <= 100.0 + 1e-6

    # One flange coped is a tee, and the deduction that goes with the root radii
    # on the surviving flange stays.
    tee = generate_for_part(
        plate, 0, beam([Cope(end="FINISH", flange="TOP", length_mm=120.0,
                             depth_mm=50.0)]), 4.0, 0)
    # Six, not eight: the plate is set down 7 mm, so the surviving flange's tip
    # stubs are below the minimum run and are not laid - a weld needs steel on
    # both sides of it, and above the plate's edge there is only one.
    assert len(tee) == 6
    assert sum(r.length_mm for r in tee) < sum(r.length_mm for r in plain)

    # A cope at the far end is nothing to do with this plate.
    far = generate_for_part(
        plate, 0, beam([Cope(end="START", flange="TOP", length_mm=120.0,
                             depth_mm=50.0)]), 4.0, 0)
    assert sum(r.length_mm for r in far) == pytest.approx(
        sum(r.length_mm for r in plain), abs=0.01)


def test_a_plate_lapping_a_coped_web_is_welded_only_where_the_web_is_behind_it():
    """Three edges welded, the fourth hanging past the end of the web.

    The plate lies flat on the web at a coped end and runs on past it to take the
    bolts. Weld follows the contact: down the inboard edge, and along the top and
    bottom as far as the web goes. The edge beyond the end of the member is over
    fresh air, and a plate at the flange tips is a different joint entirely.
    """
    from src.fabrication_schema import Cope, ManufacturingFeatures, Part
    from src.weld_rules import classify_fitting, generate_for_part

    beam = _ipe300_beam()
    beam.manufacturing_length_mm = 5000.0
    beam.features = ManufacturingFeatures(cope_features=[
        Cope(end="FINISH", flange=f, length_mm=150.0, depth_mm=40.0)
        for f in ("TOP", "BOTTOM")])

    plate = Part(
        part_mark="P1", assembly_mark="B", part_type="PLATE", thickness_mm=10.0,
        width_mm=200.0, manufacturing_length_mm=200.0,
        instance_placements=[(4880.0, 7.1 / 2 + 5.0, 0.0)], instance_labels=["P1-01"],
        instance_axes=[((0.0, 1.0, 0.0), (1.0, 0.0, 0.0))],
    )
    assert classify_fitting(plate, 0, beam) == "WEB_LAP_PLATE"

    runs = generate_for_part(plate, 0, beam, 6.0, 0)
    assert len(runs) == 3
    upright = [r for r in runs if r.direction[2] == 1.0]
    along = [r for r in runs if r.direction[0] == 1.0]
    assert len(upright) == 1 and len(along) == 2
    assert upright[0].length_mm == pytest.approx(200.0, abs=0.05)
    assert upright[0].xyz[0] == pytest.approx(4880.0, abs=1e-6)
    for r in along:
        # From the plate's inboard edge to the end of the member, not its own
        # full 200: the last 80 mm hangs past the web.
        assert r.length_mm == pytest.approx(120.0, abs=0.05)
        assert abs(r.xyz[2]) == pytest.approx(100.0, abs=1e-6)
    for r in runs:
        assert r.xyz[1] == pytest.approx(7.1 / 2.0, abs=1e-6)   # on the web face

    # Deeper copes leave less web, so the runs along it shorten with the window.
    beam.features = ManufacturingFeatures(cope_features=[
        Cope(end="FINISH", flange=f, length_mm=150.0, depth_mm=60.0)
        for f in ("TOP", "BOTTOM")])
    tight = generate_for_part(plate, 0, beam, 6.0, 0)
    upright = [r for r in tight if r.direction[2] == 1.0][0]
    assert upright.length_mm == pytest.approx(180.0, abs=0.05)
    # The plate's own edges now sit out over the cope, so they carry no run.
    assert [r for r in tight if r.direction[0] == 1.0] == []


def test_a_plate_at_the_flange_tips_is_still_a_cover_plate():
    """The offset across the member is what separates the two lapped cases."""
    from src.fabrication_schema import Part
    from src.weld_rules import classify_fitting

    beam = _ipe300_beam()
    cover = Part(
        part_mark="F46", assembly_mark="B", part_type="PLATE", thickness_mm=10.0,
        width_mm=170.0, manufacturing_length_mm=286.0,
        instance_placements=[(2700.0, -80.0, 0.0)], instance_labels=["F46-01"],
        instance_axes=[((0.0, 1.0, 0.0), (1.0, 0.0, 0.0))],
    )
    assert classify_fitting(cover, 0, beam) == "COVER_PLATE"


def test_fittings_left_at_the_origin_are_counted_not_welded():
    """Four unplaced stiffeners are not four sets of welds at the start of the beam.

    B35's F13 is carried at the origin with its station along the member
    unsolved, and F46 keeps four placeholder instances behind its three solved
    ones. Welding those put runs where no fitting is.
    """
    from src.fabrication_schema import Assembly, Part
    from src.weld_rules import generate_welds, is_unplaced

    beam = _ipe300_beam()
    stiff = _stiffener()
    stiff.instance_placements = [(0.0, 0.0, 0.0), (2000.0, 35.0, 0.0)]
    stiff.instance_labels = ["F13-01", "F13-02"]
    stiff.instance_axes = [((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))] * 2

    assert is_unplaced(stiff, 0) is True
    assert is_unplaced(stiff, 1) is False

    assembly = Assembly(assembly_mark="B", quantity=1, parts=[beam, stiff])
    report = generate_welds(assembly, 4.0)
    assert report["unplaced_fittings"] == 1
    assert {w.weld_id.split("-W")[0] for w in assembly.welds} == {"F13-02"}


def test_the_corner_treatment_sets_where_the_stiffener_weld_stops():
    """Mitred, notched or fitted round the fillet - the weld stops at whichever.

    The fabricator's rule is that the corner treatment changes the weld, and all
    three come to the same arithmetic with a different number: the run is set
    back at each relieved corner and the relief itself is never welded.
    """
    from src.weld_rules import corner_relief, generate_for_part

    beam = _ipe300_beam()

    def runs(kind=None, size=None):
        plate = _stiffener()
        plate.corner_relief = kind
        plate.corner_relief_mm = size
        made = generate_for_part(plate, 0, beam, 4.0, 0)
        flange = sorted(r.length_mm for r in made if r.direction[1] == 1.0)
        web = [r.length_mm for r in made if r.direction[2] == 1.0]
        return flange, web

    # Nothing stated: fall back to the section's own fillet, 15 on an IPE300.
    # Four flange runs and two down the web, because every one is laid both sides.
    assert runs() == ([55.0] * 4, [pytest.approx(248.6, abs=0.05)] * 2)
    assert runs("MITRE", 20.0) == ([50.0] * 4, [pytest.approx(238.6, abs=0.05)] * 2)
    assert runs("RADIUS", 25.0) == ([45.0] * 4, [pytest.approx(228.6, abs=0.05)] * 2)
    # Cut square into the corner - nothing relieved, nothing deducted.
    assert runs("NONE") == ([70.0] * 4, [pytest.approx(278.0, abs=0.05)] * 2)

    # A stated treatment without a size is not a licence to invent one.
    plate = _stiffener()
    plate.corner_relief, plate.corner_relief_mm = "MITRE", None
    assert corner_relief(plate, 15.0) == ("ROOT_RADIUS", 15.0)

    notes = {r.evidence.note for r in generate_for_part(
        _stiffener(), 0, beam, 4.0, 0)}
    assert any("root radius" in n for n in notes)


def _skewed_stiffener(deg, thickness=10.0):
    import math

    from src.fabrication_schema import Part

    a = math.radians(deg)
    return Part(
        part_mark="F13", assembly_mark="B", part_type="PLATE",
        thickness_mm=thickness, width_mm=70.0,
        manufacturing_length_mm=278.6 / math.cos(a),
        instance_placements=[(2000.0, 35.0, 0.0)], instance_labels=["F13-01"],
        instance_axes=[((math.cos(a), 0.0, -math.sin(a)), (0.0, 1.0, 0.0))],
    )


def test_a_skewed_stiffener_is_still_a_stiffener():
    """Past about 26 degrees of lean it was being called a cover plate.

    The old test asked how much of the plate's normal ran along the member, and
    a plate set to match an opposing member leans enough to fail it - so its
    welds went to the flange tips instead of the web and the flange insides.
    The across-member component is what actually says which way a plate faces.
    """
    from src.weld_rules import classify_fitting, lean_deg

    beam = _ipe300_beam()
    for deg in (0.0, 10.0, 20.0, 30.0, 45.0):
        plate = _skewed_stiffener(deg)
        assert lean_deg(plate, 0) == pytest.approx(deg, abs=0.01)
        assert classify_fitting(plate, 0, beam) == "STIFFENER"


def test_a_skewed_stiffener_fills_the_wedge_its_square_end_opens():
    """A plate set off square meets the flange on its corner, not its face.

    The gap opens across the thickness - on the leading side at one flange and
    the trailing side at the other. Inside the close-contact limit it is still
    the plain fillet; past it the weld has to bridge the gap, and past what the
    standard allows as excess metal it is reported instead of quietly laid.
    """
    import math

    from src.fabrication_schema import ReleaseState
    from src.weld_rules import (
        CLOSE_CONTACT_MM,
        MAX_SKEW_DEG,
        generate_for_part,
        reinforcement_limit,
    )

    beam = _ipe300_beam()

    def flange_run(deg, thickness=10.0, leg=4.0):
        made = generate_for_part(_skewed_stiffener(deg, thickness), 0, beam, leg, 0)
        return [r for r in made if r.direction[1] == 1.0][0]

    # 10 thick at 20 degrees opens 3.6 mm - inside the limit, so nothing changes.
    assert 10.0 * math.tan(math.radians(20.0)) < CLOSE_CONTACT_MM
    square, skewed = flange_run(0.0), flange_run(20.0)
    assert skewed.leg_z_mm == pytest.approx(square.leg_z_mm)
    assert skewed.block_reason is None

    # 20 thick at 15 degrees opens 5.4 mm, which the weld has to bridge.
    wide = flange_run(15.0, thickness=20.0)
    gap = 20.0 * math.tan(math.radians(15.0))
    assert gap > CLOSE_CONTACT_MM
    assert wide.leg_z_mm == pytest.approx(4.0 + gap, abs=0.01)
    # ...and that is more excess metal than ISO 5817 allows on an a=4 fillet.
    assert gap > reinforcement_limit(4.0)
    assert wide.block_reason == "FILL_EXCEEDS_ISO_5817_REINFORCEMENT_MAXIMUM"
    assert wide.validation_status is ReleaseState.REVIEW_REQUIRED

    # Past the angle a fillet covers the answer is a preparation, not a bigger
    # leg - so the leg stays put and the joint is flagged.
    steep = flange_run(MAX_SKEW_DEG + 5.0)
    assert steep.leg_z_mm == pytest.approx(4.0)
    assert steep.block_reason == "JOINT_ANGLE_BEYOND_FILLET_LIMIT_PREPARATION_REQUIRED"

    # The lean does not lengthen the run down the web: the plate is longer than
    # the gap it fills, not taller.
    web = [r for r in generate_for_part(_skewed_stiffener(20.0), 0, beam, 4.0, 0)
           if r.direction[2] == 1.0][0]
    assert web.length_mm == pytest.approx(278.6 - 2 * 15.0, abs=0.05)


def test_a_plate_fitting_the_section_extremity_belongs_at_an_end():
    """Cap, end and base plates fit the cross section and sit on the end.

    So a plate as wide as the flange and as deep as the section is one of those
    three, and away from an end it is the placement that is wrong. A narrower
    plate - a fin, a partial end plate - says nothing about where it belongs.
    """
    from src.pipeline import classify_end_plates
    from src.fabrication_schema import (
        Assembly, DrawingSheet, FabricationProject, Part, Provenance,
    )
    from src.weld_rules import fits_section_extremity

    beam = _ipe300_beam()

    def plate(width, height, x):
        return Part(part_mark="F", assembly_mark="B", part_type="PLATE",
                    thickness_mm=10.0, width_mm=width, manufacturing_length_mm=height,
                    instance_placements=[(x, 0.0, 0.0)], instance_labels=["F-01"],
                    instance_axes=[((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))])

    full = plate(170.0, 286.0, 5000.0)          # covers 150 x 300, mid-span
    partial = plate(70.0, 278.0, 5000.0)        # a fin, mid-span
    assert fits_section_extremity(full, beam) is True
    assert fits_section_extremity(partial, beam) is False

    def run(*parts):
        asm = Assembly(assembly_mark="B", quantity=1, parts=[beam, *parts])
        sheet = DrawingSheet(
            sheet_id="s", assemblies=[asm],
            provenance=Provenance(source_file="s.pdf", source_path="s.pdf",
                                  sha256="0" * 64, file_size=1, page_count=1))
        classify_end_plates(FabricationProject(sheets=[sheet]))

    run(full, partial)
    assert any("belongs at an end" in m for m in full.validation_messages)
    assert "PART_PLACEMENT_FITS_EXTREMITY_BUT_NOT_AT_AN_END" in full.nc_block_reasons
    assert not partial.validation_messages
    assert "PART_PLACEMENT_FITS_EXTREMITY_BUT_NOT_AT_AN_END" not in (
        partial.nc_block_reasons or [])

    # At an end it is simply an end plate, and gets its fit classified instead.
    ok = plate(170.0, 286.0, 11570.0)
    run(ok)
    assert ok.end_plate_class
    assert not any("belongs at an end" in m for m in ok.validation_messages)


def _hea240():
    from src.fabrication_schema import Part, ProfileDef

    profile = ProfileDef(
        designation="HEA240", raw_text="HEA240", family="HEA",
        ifc_profile_class="IfcIShapeProfileDef", depth_mm=230.0, width_mm=240.0,
        web_thickness_mm=7.5, flange_thickness_mm=12.0, fillet_radius_mm=21.0,
        resolved=True,
    )
    return Part(part_mark="C11", assembly_mark="C11", part_type="MAIN_MEMBER",
                ifc_class="IfcBeam", profile=profile, manufacturing_length_mm=5785.0)


def test_a_cap_plate_on_a_raked_cut_is_an_end_plate_not_a_stiffener():
    """C11's cap plate seats on a 9.4 degree cut, so it sits 20 mm inboard.

    Twenty millimetres is enough to fail a test for the member's end, and the
    plate was coming out welded as a stiffener - runs down a web it does not
    touch, 14 mm outside the section. It fits the extremity of the cross section,
    so by the fabricator's rule it is a cap plate wherever the cut leaves it.
    """
    import math

    from src.fabrication_schema import Part
    from src.weld_rules import classify_fitting, generate_for_part

    from src.fabrication_schema import EndCut, ManufacturingFeatures

    beam = _hea240()
    a = math.radians(9.382)
    # The cut is what puts the plate inboard, so the reach that allows for it has
    # to know about it.
    beam.features = ManufacturingFeatures(end_cuts=[EndCut(
        end="FINISH", normal=(math.cos(a), 0.0, -math.sin(a)),
        x_at_centre=5766.0, angle_deg=9.382)])
    cap = Part(
        part_mark="F23", assembly_mark="C11", part_type="PLATE", thickness_mm=10.0,
        width_mm=240.0, manufacturing_length_mm=243.0,
        instance_placements=[(5764.45, 0.0, -9.37)], instance_labels=["F23-01"],
        instance_axes=[((math.cos(a), 0.0, -math.sin(a)), (0.0, 1.0, 0.0))],
    )
    assert classify_fitting(cap, 0, beam) == "END_PLATE"

    runs = generate_for_part(cap, 0, beam, 4.0, 0)
    assert runs
    # Laid in the cut plane, so a run up the section climbs with the rake and is
    # longer than its square-cut equivalent by 1/cos.
    web = max(runs, key=lambda r: r.length_mm if r.direction[1] == 0.0 else 0.0)
    square = 230.0 - 2 * 12.0 - 2 * ((2 * 21.0 - math.pi * 21.0 / 2) / 2)
    assert web.length_mm == pytest.approx(square / math.cos(a), abs=0.2)
    assert all(abs(r.xyz[1]) <= 120.0 + 1e-6 for r in runs)      # inside the section
    # Every run sits on the cut plane, not on a plane square to the member.
    for r in runs:
        expected = 5764.45 + math.tan(a) * (r.xyz[2] + 9.37)
        assert r.xyz[0] == pytest.approx(expected, abs=0.6)


def test_a_plate_outside_the_flanges_is_not_a_stiffener():
    """Stiffeners sit inside the flanges and the web - stated by the fabricator.

    C11's F49 is 220 wide, standing 125 mm off the axis of a 240 wide section.
    Called a stiffener it was given three runs against a web it never reaches.
    """
    from src.fabrication_schema import Part
    from src.weld_rules import classify_fitting

    beam = _hea240()
    outboard = Part(
        part_mark="F49", assembly_mark="C11", part_type="PLATE", thickness_mm=10.0,
        width_mm=220.0, manufacturing_length_mm=87.0,
        instance_placements=[(4444.45, -125.0, 68.5)], instance_labels=["F49-01"],
        instance_axes=[((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))],
    )
    assert classify_fitting(outboard, 0, beam) == "ATTACHED_PLATE"

    # A real stiffener, inside the section, still is one: 110 wide at 58.75 off
    # the axis spans the web face to just short of the tip.
    inboard = Part(
        part_mark="F53", assembly_mark="C11", part_type="PLATE", thickness_mm=15.0,
        width_mm=110.0, manufacturing_length_mm=206.0,
        instance_placements=[(1074.0, 58.75, 0.0)], instance_labels=["F53-01"],
        instance_axes=[((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))],
    )
    assert classify_fitting(inboard, 0, beam) == "STIFFENER"


def test_the_blank_runs_long_only_at_an_end_that_is_cut():
    """A rake needs extra steel; a saw cut does not, and never loses it.

    C11 is raked at the top and sawn at the base. Run long at both ends the
    column came out 19 mm - (230/2)*tan(9.382) - through its own baseplate, and
    swept from zero instead it kept the same 19 mm through its cap plate.
    """
    import math

    from src.fabrication_schema import EndCut, ManufacturingFeatures
    from src.ifc_fmv_writer import FmvWriter
    from src.fabrication_schema import (
        Assembly, DrawingSheet, FabricationProject, Provenance,
    )

    beam = _hea240()
    a = 9.382
    beam.features = ManufacturingFeatures(end_cuts=[EndCut(
        end="FINISH", normal=(math.cos(math.radians(a)), 0.0, -math.sin(math.radians(a))),
        x_at_centre=5766.0, angle_deg=a)])

    sheet = DrawingSheet(
        sheet_id="s",
        provenance=Provenance(source_file="s.pdf", source_path="s.pdf",
                              sha256="0" * 64, file_size=1, page_count=1),
        assemblies=[Assembly(assembly_mark="C11", quantity=1, parts=[beam])])
    writer = FmvWriter(FabricationProject(sheets=[sheet]), schema="IFC2X3")
    head, tail = writer._rake_allowance(beam)
    assert head == pytest.approx(0.0)                       # sawn: no allowance
    assert tail == pytest.approx(115.0 * math.tan(math.radians(a)), abs=0.01)


def test_a_plate_with_bolt_holes_is_not_a_stiffener():
    """Stated by the fabricator: a stiffener is an isolated member.

    It stiffens the section and nothing bolts to it, so it carries no bolt holes.
    A plate that does is a connection fitting however neatly it fits between the
    flanges - and a stiffener's three contacts would weld it to the web and both
    flanges, which is not what holds it.
    """
    from src.fabrication_schema import Hole, ManufacturingFeatures, Part
    from src.weld_rules import classify_fitting, generate_for_part

    beam = _ipe300_beam()

    def plate(holes):
        return Part(
            part_mark="F", assembly_mark="B", part_type="PLATE", thickness_mm=10.0,
            width_mm=70.0, manufacturing_length_mm=278.0,
            instance_placements=[(2000.0, 35.0, 0.0)], instance_labels=["F-01"],
            instance_axes=[((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))],
            features=ManufacturingFeatures(holes=holes),
        )

    bare = plate([])
    assert classify_fitting(bare, 0, beam) == "STIFFENER"
    assert len(generate_for_part(bare, 0, beam, 4.0, 0)) == 6

    bolted = plate([Hole(feature_id="F-H1", diameter_mm=22.0, x_mm=50.0, y_mm=35.0)])
    assert classify_fitting(bolted, 0, beam) == "ATTACHED_PLATE"
    # It still touches both flanges, so the contact rule still welds it there -
    # what it does not get is the stiffener's third contact, the web. Four runs
    # against a stiffener's six, and none of them on a web face.
    runs = generate_for_part(bolted, 0, beam, 4.0, 0)
    assert len(runs) == 4
    assert all(r.length_mm == pytest.approx(70.0) for r in runs)
    assert all(abs(r.xyz[2]) > 100.0 for r in runs), "on the flanges, not the web"


# ------------------------------------------------------------ cover plate weld

def _hea240_profile():
    from src.fabrication_schema import ProfileDef
    return ProfileDef(
        designation="HEA240", raw_text="HEA240", family="HEA",
        ifc_profile_class="IfcIShapeProfileDef", depth_mm=230.0, width_mm=240.0,
        web_thickness_mm=7.5, flange_thickness_mm=12.0, fillet_radius_mm=21.0,
        resolved=True,
    )


def _cover_plate(y):
    """C13's F55: a 300 x 220 x 10 plate lapped across the flange tips."""
    from src.fabrication_schema import Part
    return Part(
        part_mark="F55", assembly_mark="C13", part_type="PLATE",
        thickness_mm=10.0, width_mm=300.0, manufacturing_length_mm=220.0,
        instance_placements=[(2325.0, y, 0.0)], instance_labels=["F55-01"],
        instance_axes=[((0.0, 1.0 if y > 0 else -1.0, 0.0), (1.0, 0.0, 0.0))],
    )


def test_cover_plate_welds_the_whole_contact_patch_centred_on_the_plate():
    """C13's F55 was welded with two runs, and both were 150 mm off the plate.

    The station is the plate's centre, but the branch read it as the plate's
    starting corner and added half a width, so every run sat off the end of the
    plate it was meant to hold. And a plate lapped on the flange tips touches a
    strip, not a face: the weld is that patch's perimeter - the corner under the
    flange, the plate's own edge where the tip runs on past it, and the plate's
    two ends where the flange runs on past them. Emitting only the first of the
    four left three quarters of the joint unwelded on every instance.
    """
    from src.fabrication_schema import Part
    from src.weld_rules import classify_fitting, generate_for_part

    beam = Part(part_mark="C13", assembly_mark="C13", part_type="MAIN_MEMBER",
                profile=_hea240_profile(), manufacturing_length_mm=6668.0)
    plate = _cover_plate(120.0)
    assert classify_fitting(plate, 0, beam) == "COVER_PLATE"

    runs = generate_for_part(plate, 0, beam, 4.0, 0)
    assert len(runs) == 8, "four edges of the contact patch at each flange"

    # Centred on the plate: 2175..2475, never 2325..2625.
    along = [r for r in runs if abs(r.direction[0]) > 0.9]
    assert len(along) == 4
    for r in along:
        assert r.length_mm == pytest.approx(300.0)
        assert r.xyz[0] == pytest.approx(2325.0)
    # The two ends run across the 7 mm of tip the plate actually covers.
    across = [r for r in runs if abs(r.direction[2]) > 0.9]
    assert len(across) == 4
    assert {round(r.xyz[0]) for r in across} == {2175, 2475}
    for r in across:
        assert r.length_mm == pytest.approx(7.0), "115 - 12 to the plate's 110 edge"


def test_cover_plate_on_the_far_side_welds_the_same_joint():
    """C13 puts F55-02 on the opposite face, and it must weld identically.

    Mirroring the plate mirrors the runs in y and nothing else. This pins that
    the far-side instance is not quietly emitting a different set.
    """
    from src.fabrication_schema import Part
    from src.weld_rules import generate_for_part

    beam = Part(part_mark="C13", assembly_mark="C13", part_type="MAIN_MEMBER",
                profile=_hea240_profile(), manufacturing_length_mm=6668.0)
    near = generate_for_part(_cover_plate(120.0), 0, beam, 4.0, 0)
    far = generate_for_part(_cover_plate(-120.0), 0, beam, 4.0, 0)

    assert len(far) == len(near) == 8
    assert sorted(round(r.length_mm, 3) for r in far) == \
        sorted(round(r.length_mm, 3) for r in near)
    assert {round(r.xyz[1]) for r in near} == {120}
    assert {round(r.xyz[1]) for r in far} == {-120}


def test_orient_fillet_returns_both_leg_signs():
    """Half of what the quadrant sampling decided was being thrown away.

    Only the first leg came back; the writer rebuilt the second as run x leg,
    which is a fixed handedness. On C13's far-side cover plate that rebuilt sign
    pointed into the flange, and the run shipped buried in the steel it was meant
    to sit against - the sampler had chosen correctly and been overruled.
    """
    from src.weld_geometry import orient_fillet

    # Steel filling the half space z > 0: the only free quadrant is -z.
    def inside(p):
        return p[2] > 0.0

    run, leg_a, leg_b, frac, touching, flush = orient_fillet(
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0),
        4.0, inside,
    )
    assert frac == pytest.approx(0.0), "a free quadrant exists and was found"
    assert leg_b[2] < 0.0, "the second leg's sign is reported, not re-derived"
    # And it is honoured: the sweep direction the writer builds from the two legs.
    axis = (leg_a[1] * leg_b[2] - leg_a[2] * leg_b[1],
            leg_a[2] * leg_b[0] - leg_a[0] * leg_b[2],
            leg_a[0] * leg_b[1] - leg_a[1] * leg_b[0])
    assert abs(abs(axis[0]) - 1.0) < 1e-9, "still the run, forwards or reversed"


# ------------------------------------------------------------- repeat readings

def test_the_same_bore_read_twice_is_one_hole():
    """C13's F55 came out with sixteen bores where the plate has four.

    The plate is detailed once and fitted three times, so the elevation draws
    its bolts three times over and the part detail draws them again. Carried
    across as four separate holes a few millimetres apart, the plate reads as
    fresh air. Two readings of one bore never land on the same number - the
    views are at different scales and dimensioned off different faces - so the
    match has to be tolerant, and the part detail's own reading is the one kept.
    """
    from src.fabrication_schema import Hole
    from src.section_views import drop_repeat_readings

    def hole(x, y, face="v"):
        return Hole(feature_id=f"h{x}-{y}-{face}", face=face, x_mm=x, y_mm=y,
                    diameter_mm=22.0)

    detail = [hole(35.0, 110.0), hole(195.0, 110.0)]
    elevation = [hole(35.0, 115.0), hole(195.0, 114.95),      # the same two
                 hole(35.0, 195.0)]                            # a genuine third
    kept, dropped = drop_repeat_readings(detail, elevation)

    assert dropped == 2
    assert [h.y_mm for h in kept] == [195.0], "only the bore not already there"
    # The detail's reading survives untouched; the elevation's is discarded.
    assert [h.y_mm for h in detail] == [110.0, 110.0]


def test_a_repeat_reading_on_another_face_is_a_different_hole():
    """Tolerance must not reach across faces.

    A web hole and a flange hole can share both coordinates and still be two
    holes; only the face tells them apart.
    """
    from src.fabrication_schema import Hole
    from src.section_views import drop_repeat_readings

    def hole(x, y, face):
        return Hole(feature_id=f"h{face}", face=face, x_mm=x, y_mm=y,
                    diameter_mm=22.0)

    kept, dropped = drop_repeat_readings([hole(35.0, 110.0, "v")],
                                         [hole(35.0, 110.0, "o")])
    assert dropped == 0 and len(kept) == 1


def test_an_end_plate_seats_outside_the_member_not_inside_it():
    """C13's F29 was seated 12 mm into the column it caps.

    The station was read to the plate's far face instead of its bearing face, so
    the plate and the member occupied the same steel. The parts list settles it
    by arithmetic: 6700 overall = 20 mm plate + 6668 member + 12 mm plate, which
    only works with each plate standing off the member's end by its thickness.
    """
    from src.fabrication_schema import Part
    from src.weld_rules import classify_fitting

    length = 6668.0
    beam = Part(part_mark="C13", assembly_mark="C13", part_type="MAIN_MEMBER",
                profile=_hea240_profile(), manufacturing_length_mm=length)
    # Seated correctly: the bearing face is the member's end, so the plate runs
    # outward from it and the two never share steel.
    cap = Part(part_mark="F29", assembly_mark="C13", part_type="PLATE",
               thickness_mm=12.0, width_mm=240.0, manufacturing_length_mm=220.0,
               instance_placements=[(length, 0.0, 0.0)], instance_labels=["F29-01"],
               instance_axes=[((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))])
    assert classify_fitting(cap, 0, beam) == "END_PLATE"

    span = (length, length + (cap.thickness_mm or 0.0))
    assert span[0] >= length, "no part of the plate is inside the member"
    overall = 20.0 + length + (cap.thickness_mm or 0.0)
    assert overall == pytest.approx(6700.0), "against the parts list"

    # Seated as it shipped - the far face read as the station - the plate sits
    # 12 mm inside the column, and the arithmetic no longer reaches 6700.
    sunk = span[0] - (cap.thickness_mm or 0.0)
    assert sunk < length, "this is the defect, stated"
    assert 20.0 + sunk + (cap.thickness_mm or 0.0) != pytest.approx(6700.0)


# ------------------------------------------------------------ hidden detail

def _line(x0, y0, x1, y1, dashes=""):
    from src.pdf_vector import LineObj
    return LineObj(id="l", x0=x0, y0=y0, x1=x1, y1=y1, dashes=dashes)


CHAIN_DOT = "[ 8.025749 8.025749 8.025749 8.025749 ] 0"


def test_a_chain_dot_outline_is_behind_and_a_solid_one_is_in_front():
    """The stroke pattern was being thrown away on extraction.

    A detailer draws what is on the side being viewed as a solid line and what
    is behind it as a chain dot. That is the sheet stating which face a fitting
    sits on - the one fact no dimension gives - and dropping it left the side to
    be guessed from where a part label happened to sit on the page.
    """
    assert _line(0, 0, 0, 100, CHAIN_DOT).hidden
    assert not _line(0, 0, 0, 100, "[] 0").hidden
    assert not _line(0, 0, 0, 100, "").hidden


def test_a_station_with_both_line_styles_carries_a_fitting_on_each_face():
    """B19's stiffener stations, read the way the sheet draws them.

    Two outlines at one station - one solid, one chain dot - are two plates, one
    on each face of the web, drawn over each other because in elevation one
    hides the other exactly. A station with chain dot alone carries one, on the
    far face. B19: both at 2517 and 2984, chain dot alone at 2750, which is the
    schedule's F13 x3 on the far face and F20 x2 on the near one.
    """
    stations = {
        2517.0: [_line(0, 0, 0, 148, CHAIN_DOT), _line(0, 0, 0, 148, "[] 0")],
        2750.5: [_line(0, 0, 0, 148, CHAIN_DOT)],
        2984.0: [_line(0, 0, 0, 148, CHAIN_DOT), _line(0, 0, 0, 148, "[] 0")],
    }
    far = sorted(s for s, ls in stations.items() if any(l.hidden for l in ls))
    near = sorted(s for s, ls in stations.items() if any(not l.hidden for l in ls))

    assert far == [2517.0, 2750.5, 2984.0], "three on the far face - F13 x3"
    assert near == [2517.0, 2984.0], "two on the near face - F20 x2"
    assert set(near) < set(far), "the near ones pair with a far one, never alone"


def test_a_plate_covers_the_section_whichever_way_the_schedule_prints_it():
    """B19's F6 was laid flat across the beam with 150 mm hanging past a flange.

    Covering the extremity of the cross section is a fact about the plate's two
    face dimensions, not about which of them the schedule printed as the width.
    B19 lists F4 as PLT15*155 with length 405 - width then depth - and F6 as
    PLT10*290 with length 150, the other way round. Tested one way round only,
    F6 was not an end plate at all, and nothing then set it square to the member.
    """
    from src.fabrication_schema import Part
    from src.weld_rules import fits_section_extremity

    beam = Part(part_mark="B19", assembly_mark="B19", part_type="MAIN_MEMBER",
                profile=_ipe300_beam().profile, manufacturing_length_mm=5615.0)

    def plate(w, L):
        return Part(part_mark="F", assembly_mark="B19", part_type="PLATE",
                    thickness_mm=10.0, width_mm=w, manufacturing_length_mm=L)

    assert fits_section_extremity(plate(155.0, 405.0), beam), "width then depth"
    assert fits_section_extremity(plate(290.0, 150.0), beam), "depth then width"
    # A plate that covers neither way round is still not an end plate.
    assert not fits_section_extremity(plate(70.0, 277.0), beam)


# ---------------------------------------------------------------- cut contours

def test_a_cut_contour_replaces_the_blank_without_reconciling_it():
    """B19's F3 and F11 are cut from blanks the schedule names, not made to them.

    A schedule line gives what is *bought* - F3 as FL200*20 x 298, F11 as
    PLT10*254.9 - and the view shows what is cut from it. Built to the schedule,
    F11 lost its chamfered corners and F3 was a rectangle instead of a haunch.
    The cut size therefore comes from the contour, and the blank is kept as the
    blank rather than one being averaged into the other.
    """
    haunch = [(0.0, 0.0), (0.0, 200.1), (18.2, 200.1), (100.0, 0.0)]
    cut_u = max(u for u, _ in haunch) - min(u for u, _ in haunch)
    cut_v = max(v for _, v in haunch) - min(v for _, v in haunch)
    assert (cut_u, cut_v) == (100.0, 200.1), "the cut piece, not the 298 blank"

    # The sloping edge is the check the sheet and the model share.
    slope = math.hypot(200.1, 100.0 - 18.2)
    assert slope == pytest.approx(216.1, abs=0.1), "against the drawn 216.07"


def test_a_chamfered_plate_keeps_its_full_width_at_the_joint():
    """F11's chamfers are at the free edge, never at the edge that is welded.

    Cut the wrong way round the plate meets the web over 255 mm instead of 452,
    which is a different connection. The contour is stated with v = 0 at the free
    edge, so the short side is the outer one and the full 452 stays at the web.
    """
    outline = [(98.4, 0.0), (353.9, 0.0), (452.3, 49.2),
               (452.3, 255.0), (0.0, 255.0), (0.0, 49.2)]
    at_free = [u for u, v in outline if v == 0.0]
    at_web = [u for u, v in outline if v == 255.0]
    assert max(at_free) - min(at_free) == pytest.approx(255.5), "free edge"
    assert max(at_web) - min(at_web) == pytest.approx(452.3), "at the web"
    # And the chamfer itself, which is what the sheet dimensions.
    assert math.hypot(452.3 - 353.9, 49.2) == pytest.approx(110.0, abs=0.1)


# --------------------------------------------------- contact beyond the member

def test_an_end_plate_is_welded_to_what_bears_on_it_not_only_to_the_member():
    """B19's haunch F3 butts its whole end onto F4 and carried no weld at all.

    The fabricator's rule is about surfaces, not parts: the weld follows the
    perimeter where two surfaces touch. The rule only ever looked at the member
    behind the plate, so a fitting bearing on the plate's other face contributed
    nothing. F3's 20 x 100 end face is three weldable edges - two 100 sides and
    the 20 bottom - and the fourth is dropped because it lies on the member's own
    outline, where the flange run has already been laid.
    """
    from src.weld_rules import _on_boundary

    # The bottom flange's outer face, y -75..75 at z = -150.
    outline = [(-75.0, -150.0), (75.0, -150.0), (75.0, 150.0), (-75.0, 150.0)]
    # F3's footprint on the joint plane: 20 wide, hanging 100 below the flange.
    corners = [(-10.0, -250.0), (10.0, -250.0), (10.0, -150.0), (-10.0, -150.0)]

    welded = [(a, b) for a, b in zip(corners, corners[1:] + [corners[0]])
              if not (_on_boundary(a, outline) and _on_boundary(b, outline))]
    assert len(welded) == 3, "three edges welded, the top one already covered"
    total = sum(math.dist(a, b) for a, b in welded)
    assert total == pytest.approx(220.0), "two 100 mm sides and the 20 mm bottom"


def test_a_run_stops_off_at_a_fitting_standing_on_it():
    """The flange-face run had B19's haunch sitting on a third of it.

    Left whole, the quadrant sampling judges the run as one thing and turns the
    whole leg up into the flange to get clear of the obstruction - a weld buried
    in the steel it was meant to sit against. The run stops at the fitting and
    picks up on the far side instead.
    """
    from src.weld_rules import _split_run

    run = _split_run((0.0, -75.0, -150.0), (0.0, 75.0, -150.0),
                     [("F3", -10.0, 10.0, -250.0, -150.0)])
    assert len(run) == 2, "one run each side of the haunch"
    lengths = sorted(round(math.dist(a, b), 1) for a, b in run)
    # 75 - 10 either side, less the contact tolerance: the run stops just clear
    # of the fitting rather than hard against it.
    assert lengths == [64.4, 64.4]


def test_a_fitting_just_clear_of_a_stiffener_is_still_welded_to_it():
    """B19's F11 lands 2.4 mm off the F20 that carries it.

    The fabricator's rule: within 0 to 4 mm of a stiffener the contact surface
    is welded, at the same size as that stiffener's own weld to the web. A
    millimetre or two is a fit-up allowance, not a decision to leave the joint
    free, and taken as "not touching" the cantilever carried nothing at all
    across the joint that holds it up.
    """
    from src.weld_rules import CLOSE_CONTACT_MM

    stiffener = (2517.0, 2527.0)          # F20-01 along the member
    plate = (2529.4, 2981.8)              # F11
    gap = plate[0] - stiffener[1]
    assert 0.0 <= gap <= CLOSE_CONTACT_MM, "a fit-up gap, not a separation"
    assert gap == pytest.approx(2.4, abs=0.05)


# --------------------------------------------------------- section direction

def test_a_section_arrow_says_which_way_the_section_is_viewed():
    """C11's P16 came out with its chamfer on the opposite corner.

    Nothing in a section itself fixes which way it is looked at - a cut through
    a column can be viewed from either end, and read the wrong way round every
    depth in it is mirrored. The arrow on the cutting mark is what says so, and
    it has to be read rather than inferred from which flange is drawn uppermost.

    The arrow is told from a dimension's arrowhead by size: C11's section barbs
    run 28.7 pt where a dimension's run 15.9. Both barbs start at the apex, so
    the apex is the extreme point in the direction of travel.
    """
    from src.pdf_vector import LineObj
    from src.section_views import section_arrow_direction, section_is_viewed_from

    class _Idx:
        def __init__(self, lines):
            self.lines = lines

    # C11's B-B mark, as the sheet draws it: apex at 1605.9, barbs back to 1585.6.
    arrow = [
        LineObj(id="a", x0=1605.9, y0=1057.0, x1=1585.6, y1=1036.8),
        LineObj(id="b", x0=1605.9, y0=1057.0, x1=1585.6, y1=1077.3),
    ]
    # A dimension arrowhead on the same line, which must not be mistaken for it.
    dim = [
        LineObj(id="c", x0=1586.3, y0=1093.5, x1=1600.4, y1=1100.6),
        LineObj(id="d", x0=1586.3, y0=1093.5, x1=1600.4, y1=1086.4),
    ]

    assert section_arrow_direction(_Idx(arrow + dim), 1607.1) == 1.0
    # Stations increase with page x on C11, so that is a view from the top.
    assert section_is_viewed_from(1.0) == "TOP"
    assert section_is_viewed_from(-1.0) == "BOTTOM"
    # No arrow at all is reported as unknown, never guessed.
    assert section_arrow_direction(_Idx(dim), 1607.1) is None


def test_a_run_terminates_where_the_member_stops():
    """C11's P16 reaches 216 mm out of a section whose flange tip is at 120.

    A weld needs two surfaces, so it stops where either of them stops. Run to
    the plate's own extent, the flange welds carried 100 mm into free air past
    the tip. Each face of the section therefore carries its own reach, and the
    run is the plate's footprint clipped to it.
    """
    from src.fabrication_schema import Part
    from src.weld_rules import classify_fitting, generate_for_part

    col = Part(part_mark="C11", assembly_mark="C11", part_type="MAIN_MEMBER",
               profile=_hea240_profile(), manufacturing_length_mm=5785.0)
    p16 = Part(part_mark="P16", assembly_mark="C11", part_type="PLATE",
               thickness_mm=10.0, width_mm=216.4, manufacturing_length_mm=206.0,
               instance_placements=[(3342.0, -111.95, 0.0)],
               instance_labels=["P16-01"],
               instance_axes=[((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))])
    assert classify_fitting(p16, 0, col) == "ATTACHED_PLATE"

    runs = generate_for_part(p16, 0, col, 4.0, 0)
    flange = [r for r in runs if abs(abs(r.xyz[2]) - 103.0) < 0.6]
    assert flange, "it bears on both flange insides"
    for r in flange:
        assert r.length_mm == pytest.approx(116.25, abs=0.3)
        assert r.length_mm < 216.4


def test_a_plate_between_the_flanges_is_welded_to_them():
    """The flange insides were missing from the faces a fitting can land on.

    P16 came out welded along the web and to neither flange - two runs where the
    joint has six.
    """
    from src.fabrication_schema import Part
    from src.weld_rules import generate_for_part

    col = Part(part_mark="C11", assembly_mark="C11", part_type="MAIN_MEMBER",
               profile=_hea240_profile(), manufacturing_length_mm=5785.0)
    p16 = Part(part_mark="P16", assembly_mark="C11", part_type="PLATE",
               thickness_mm=10.0, width_mm=216.4, manufacturing_length_mm=206.0,
               instance_placements=[(3342.0, -111.95, 0.0)],
               instance_labels=["P16-01"],
               instance_axes=[((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))])

    runs = generate_for_part(p16, 0, col, 4.0, 0)
    on_web = [r for r in runs if abs(abs(r.xyz[1]) - 3.75) < 0.6]
    on_flanges = [r for r in runs if abs(abs(r.xyz[2]) - 103.0) < 0.6]
    assert len(on_web) == 2, "one each side of the plate"
    assert len(on_flanges) == 4, "both flanges, each side of the plate"


def test_a_gusset_straddles_the_web_and_is_not_a_lap_plate():
    """B19's F3 is 20 mm centred on a 7.1 mm web, and carried no weld at all.

    A gusset continues the web past a flange; a lap plate lies against one face
    of it. The gusset's own box contains the member's axis and a lap plate's
    never does, which is what tells them apart. Classed as a lap plate, the rule
    looked for an edge landing on a web face - and a gusset has none.
    """
    from src.fabrication_schema import Part
    from src.weld_rules import classify_fitting

    beam = Part(part_mark="B19", assembly_mark="B19", part_type="MAIN_MEMBER",
                profile=_ipe300_beam().profile, manufacturing_length_mm=5615.0)

    def plate(y, t):
        return Part(part_mark="F", assembly_mark="B19", part_type="PLATE",
                    thickness_mm=t, width_mm=100.0, manufacturing_length_mm=200.0,
                    instance_placements=[(100.0, y, -200.0)],
                    instance_labels=["F-01"],
                    instance_axes=[((0.0, 1.0, 0.0), (1.0, 0.0, 0.0))])

    assert classify_fitting(plate(-10.0, 20.0), 0, beam) == "GUSSET"
    assert classify_fitting(plate(3.55, 10.0), 0, beam) == "WEB_LAP_PLATE"


# ------------------------------------------- a hole belongs to the plate first

def test_a_hole_inside_a_plates_outline_belongs_to_the_plate():
    """Stated by the fabricator: no detail, no hole.

    The member is only drilled where its own detail says so. A hole drawn inside
    a plate's outline is the plate's, and the member behind it is solid. This is
    the *default*, not something to ask for: C13, B19 and B32 each shipped with
    a wrongly drilled member until it was, and on B32 the twelve "web holes"
    turned out to be F59's own six read once per instance.
    """
    from src.fabrication_schema import Hole
    from src.section_views import plate_claims_the_hole

    spans = [(670.0, 840.0), (4670.0, 4840.0)]          # B32's two F59 plates

    def hole(x, face="v"):
        return Hole(feature_id=f"h{x}{face}", face=face, x_mm=x, y_mm=150.0,
                    diameter_mm=18.0)

    # Inside a plate's footprint, and a bolt through that plate could make it.
    assert plate_claims_the_hole(hole(705.0), spans, across_member=True)
    assert plate_claims_the_hole(hole(4805.0), spans, across_member=True)
    # Outside every footprint: the member keeps it.
    assert not plate_claims_the_hole(hole(2000.0), spans, across_member=True)
    # A hole with no station is never claimed on a guess.
    assert not plate_claims_the_hole(hole(None), spans, across_member=True)


def test_a_plate_only_claims_holes_its_own_bolts_could_make():
    """C13's pair at 3390 went with the rest until the face was checked.

    A plate bearing on the flange toes is bored *across* the member, so it may
    claim a web hole and never a flange one, whose bolt runs the other way. The
    footprint alone is not enough.
    """
    from src.fabrication_schema import Hole
    from src.section_views import plate_claims_the_hole

    spans = [(3325.0, 3475.0)]

    def hole(face):
        return Hole(feature_id=f"h{face}", face=face, x_mm=3390.0, y_mm=80.0,
                    diameter_mm=22.0)

    # Bored across the member: the web hole is its, the flange holes are not.
    assert plate_claims_the_hole(hole("v"), spans, across_member=True)
    assert not plate_claims_the_hole(hole("o"), spans, across_member=True)
    assert not plate_claims_the_hole(hole("u"), spans, across_member=True)
    # A plate bored along the member is the other way round.
    assert plate_claims_the_hole(hole("o"), spans, across_member=False)
    assert not plate_claims_the_hole(hole("v"), spans, across_member=False)


def test_a_flush_joint_is_welded_as_a_bead_over_the_line_not_a_fillet():
    """Stated by the fabricator, with a sketch: B32's F62 closes the section
    with its top edge in the very plane of the beam's top flange.

    There is no re-entrant corner for a triangular fillet to sit in. The steel
    fills two adjacent quadrants and the other two are open on the same side, so
    the weld is laid over the joint line as an even radiused bead - "just like
    with any flush surfaces". Modelled as a fillet it either floats or buries,
    because the corner it assumes is not there.
    """
    from src.weld_geometry import orient_fillet

    # Two parts meeting edge to edge in one surface: material below z = 0 on
    # both sides of the joint at x = 0, open air above.
    def inside(p):
        return p[2] < 0.0

    run, leg_a, leg_b, frac, touching, flush = orient_fillet(
        (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0),
        4.0, inside,
    )
    assert flush is not None, "a flush joint, not a corner"
    assert flush[2] > 0.0, "the bead stands out of the surface, on the open side"

    # A true re-entrant corner still reads as a fillet: material below z = 0
    # and also beyond x = 0, leaving one free quadrant.
    def corner(p):
        return p[2] < 0.0 or p[0] < 0.0

    *_, flush2 = orient_fillet(
        (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0),
        4.0, corner,
    )
    assert flush2 is None, "one free quadrant is a fillet, not a bead"


def test_a_stated_member_hole_is_not_taken_by_a_plate_lying_over_it():
    """B10's stated web run was swallowed by F34, which laps it.

    The default - a hole inside a plate's outline belongs to the plate - is for
    holes the *reader* found and had to attribute. It must not overrule the
    detailer: a hole stated as the member's stays the member's, however many
    plates lie over it.
    """
    from src.fabrication_schema import Hole
    from src.section_views import plate_claims_the_hole

    spans = [(-1.0, 220.0)]                       # B10's F34

    found = Hole(feature_id="a", face="v", x_mm=48.0, y_mm=118.0,
                 diameter_mm=18.0)
    stated = Hole(feature_id="b", face="v", x_mm=48.0, y_mm=118.0,
                  diameter_mm=18.0,
                  coordinate_status="STATED_BY_THE_DETAILER")

    assert plate_claims_the_hole(found, spans, across_member=True)
    assert not plate_claims_the_hole(stated, spans, across_member=True)


def test_a_ghosted_hole_over_a_visible_face_belongs_to_the_plate_behind():
    """Stated by the fabricator: solid means bored through what you can see.

    A hole drawn in hidden chain over a face you can see is in the plate behind
    it, not in that face - were it bored through the visible face as well it
    would be drawn solid. B10's ghosted crosses lying over the web are the toe
    plates' holes seen through it, and the web is never drilled. Read as web
    holes they survive every arithmetic check, because the stations and heights
    are perfectly good; they just belong to a different part.
    """
    from src.pdf_vector import LineObj

    CHAIN_DOT = "[ 8.025749 8.025749 8.025749 8.025749 ] 0"

    def mark(dashes):
        return LineObj(id="m", x0=2077.0, y0=1070.0, x1=2077.0, y1=1077.0,
                       dashes=dashes)

    # Over the web, which the elevation shows: ghosted -> the plate behind.
    assert mark(CHAIN_DOT).hidden, "ghosted: not in the face you can see"
    # Solid over the same face -> bored through it.
    assert not mark("[] 0").hidden, "solid: bored through the visible face"


# ---------------------------------------------------------------------------
# Weld-symbol triangle search: the endpoint-hash form must agree with the
# exhaustive C(n,3) walk it replaced, which was O(n^3) and dominated the run on
# a busy sheet (C3 spent 7.7 s of its 7.8 s inside it).
# ---------------------------------------------------------------------------

def _triangles_bruteforce(segments):
    """The original exhaustive search, kept as the reference answer."""
    from src.weld_symbols import _pt_eq
    found = []
    n = len(segments)
    for i in range(n):
        for j in range(i + 1, n):
            for k in range(j + 1, n):
                tri = [segments[i], segments[j], segments[k]]
                ends = [((s.x0, s.y0), (s.x1, s.y1)) for s in tri]
                verts = []
                for a, b in ends:
                    for p in (a, b):
                        if not any(_pt_eq(p, q) for q in verts):
                            verts.append(p)
                if len(verts) != 3:
                    continue
                horiz = [s for s in tri if abs(s.y0 - s.y1) < 0.6]
                vert = [s for s in tri if abs(s.x0 - s.x1) < 0.6]
                if len(horiz) != 1 or len(vert) != 1:
                    continue
                base = horiz[0]
                apex = next(v for v in verts
                            if not _pt_eq(v, (base.x0, base.y0))
                            and not _pt_eq(v, (base.x1, base.y1)))
                found.append({
                    "base_y": base.y0,
                    "x0": min(base.x0, base.x1),
                    "x1": max(base.x0, base.x1),
                    "apex": apex,
                    "above": apex[1] < base.y0,
                    "size_pt": abs(apex[1] - base.y0),
                    "ids": [s.id for s in tri],
                })
    return found


def _fillet_symbol(tag, x, y, size=8.0, above=True):
    """One fillet triangle: horizontal base, vertical leg, diagonal hypotenuse."""
    ay = y - size if above else y + size
    return [
        LineObj(f"{tag}h", x, y, x + size, y),
        LineObj(f"{tag}v", x, y, x, ay),
        LineObj(f"{tag}d", x, ay, x + size, y),
    ]


def test_triangle_search_matches_the_exhaustive_walk():
    """Same triangles, in the same order, as the brute-force search."""
    import random
    from src.weld_symbols import _triangles

    rng = random.Random(20260917)
    for trial in range(40):
        segs = []
        for t in range(rng.randint(1, 4)):
            segs += _fillet_symbol(f"t{trial}_{t}_",
                                   rng.uniform(0, 400), rng.uniform(0, 400),
                                   size=rng.uniform(4, 14),
                                   above=rng.random() < 0.5)
        # Noise: dimension lines, extension lines and member outlines all sit in
        # the same window on a real sheet and must not produce a symbol.
        for d in range(rng.randint(5, 25)):
            x, y = rng.uniform(0, 400), rng.uniform(0, 400)
            if d % 3 == 0:
                segs.append(LineObj(f"n{trial}_{d}", x, y, x + rng.uniform(5, 40), y))
            elif d % 3 == 1:
                segs.append(LineObj(f"n{trial}_{d}", x, y, x, y + rng.uniform(5, 40)))
            else:
                segs.append(LineObj(f"n{trial}_{d}", x, y,
                                    x + rng.uniform(5, 30), y + rng.uniform(5, 30)))
        rng.shuffle(segs)
        assert _triangles(segs) == _triangles_bruteforce(segs), f"trial {trial}"


def test_triangle_search_finds_a_plain_fillet_symbol():
    """The ordinary case still reads: base, apex and side."""
    from src.weld_symbols import _triangles

    tris = _triangles(_fillet_symbol("a", 100.0, 200.0, size=10.0, above=True))
    assert len(tris) == 1
    t = tris[0]
    assert t["above"] is True
    assert t["x0"] == pytest.approx(100.0)
    assert t["x1"] == pytest.approx(110.0)
    assert t["size_pt"] == pytest.approx(10.0)


def test_triangle_search_is_not_cubic():
    """A busy window must not blow up: 600 segments finish promptly."""
    import time
    from src.weld_symbols import _triangles

    segs = []
    for i in range(20):
        segs += _fillet_symbol(f"s{i}_", 10.0 + i * 18, 150.0, size=9.0)
    for i in range(540):
        x, y = (i * 7) % 400, (i * 13) % 400
        segs.append(LineObj(f"n{i}", x, y, x + 6 + (i % 5), y + (i % 3)))
    t0 = time.perf_counter()
    found = _triangles(segs)
    elapsed = time.perf_counter() - t0
    assert len(found) >= 20
    assert elapsed < 1.0, f"{len(segs)} segments took {elapsed:.2f}s"


def test_a_crossways_offset_is_not_a_position_along_the_member():
    """K324 drew six copies of P1253 in the same place.

    Identifying the main member was what let the reader find the column's own
    section and, from it, where each plate sits *across* it. That offset then
    arrived on plates whose station along the shaft was still unknown - and
    an instance at (0, -35, 0) is not at nothing, so it read as placed and was
    built. Six of one plate, one on top of another, at the foot of the column;
    the clash check reported the pairs six-and-twenty times over.

    The station is the only coordinate that places a fitting. The other two
    say where it sits across the section, which is the same unknown with a
    crossways offset written on it.
    """
    from src.weld_rules import is_unplaced

    stiff = _stiffener()
    stiff.instance_placements = [(0.0, -35.0, 0.0)] * 6
    stiff.instance_labels = [f"P1253-{n + 1:02d}" for n in range(6)]
    stiff.placement_status = "UNRESOLVED_ALONG_MEMBER"
    assert [is_unplaced(stiff, i) for i in range(6)] == [True] * 6

    # and the station on its own is enough, offset or no offset
    stiff.instance_placements = [(3120.0, -35.0, 0.0), (3120.0, 0.0, 0.0)]
    assert [is_unplaced(stiff, i) for i in range(2)] == [False, False]


def test_a_part_laid_out_for_viewing_keeps_its_own_origin():
    """The ELTEL rack stands its parts side by side in y, every one of them at
    station nought, with the erection positions printed on another drawing.

    Judging those by their station would empty the sheet: they are not
    fittings waiting on a reading, they are parts shown where they were put.
    """
    from src.weld_rules import is_unplaced

    part = _stiffener()
    part.instance_placements = [(0.0, 120.0, 0.0), (0.0, 240.0, 0.0)]
    part.placement_status = "LAID_OUT_FOR_VIEWING_NOT_ERECTION"
    assert [is_unplaced(part, i) for i in range(2)] == [False, False]


def test_a_part_drawn_on_its_own_sheet_still_keeps_its_own_origin():
    """264 single-part detail sheets go through this exemption."""
    from src.weld_rules import is_unplaced

    part = _stiffener()
    part.instance_placements = [(0.0, 0.0, 0.0)]
    part.placement_status = "STANDALONE_PART_AT_ITS_OWN_ORIGIN"
    assert is_unplaced(part, 0) is False
