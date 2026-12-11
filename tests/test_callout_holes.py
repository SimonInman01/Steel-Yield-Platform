"""Holes stated by callout and placed by printed dimensions (the DRIOUN sheets)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from src.callout_holes import CALLOUT_RE
from src.fabrication_schema import SourceEvidence
from src.profile_normalise import Catalogues


def test_australian_sections_and_grade_resolve():
    cat = Catalogues()
    for name, depth, mass in [("UB310*40", 304, 40.4), ("310UB40.4", 304, 40.4),
                              ("UB150*18", 155, 18.0), ("PFC250*90", 250, 35.5),
                              ("250PFC", 250, 35.5), ("UC200*46", 203, 46.2)]:
        p = cat.resolve_profile(name, SourceEvidence())
        assert p.resolved and p.depth_mm == depth and p.mass_per_m == mass, name
        assert p.catalogue_id.startswith("AS/NZS3679.1")
    assert cat.resolve_profile("IPE200", SourceEvidence()).catalogue_id.startswith("EN10365")
    assert cat.resolve_material("300PLUS", SourceEvidence()).resolved


@pytest.mark.parametrize("text,count,dia", [("3 - 22ø", 3, 22.0), ("36 - 10ø", 36, 10.0),
                                            ("4-18Ø", 4, 18.0)])
def test_a_callout_states_count_and_diameter(text, count, dia):
    m = CALLOUT_RE.match(text)
    assert m and int(m.group(1)) == count and float(m.group(2)) == dia


SHEETS = Path(os.environ.get("DRIOUN_SHEETS", "/nonexistent"))


@pytest.mark.skipif(not (SHEETS / "UB-UC-PFC - DRIOUN p03.pdf").is_file(),
                    reason="set DRIOUN_SHEETS to the split DRIOUN sheets")
def test_the_drioun_sheets_as_drawn():
    import pymupdf

    from src.callout_holes import holes_from_callouts, skewed_ends
    from src.pdf_vector import extract
    from src.schedule_extract import extract_schedule

    cat = Catalogues()

    def read(n):
        idx = extract(pymupdf.open(SHEETS / f"UB-UC-PFC - DRIOUN {n}.pdf")[0])
        row = extract_schedule(idx).rows[0]

        class Main:
            profile = cat.resolve_profile(row.get("profile"), SourceEvidence())
            manufacturing_length_mm = float(row.get("length"))
        return Main, idx

    # DH2/1: 6 x 22 in the web at 35 / 7525, rows 62-152-242; 36 x 10 in the
    # bottom flange at 100, 550 ... 7460, 50 and 115 across.
    main, idx = read("p03")
    holes, rep = holes_from_callouts(main, idx)
    assert rep["placed"] == 42 and rep["unplaced"] == 0
    web = sorted((h.x_mm, h.y_mm) for h in holes if h.diameter_mm == 22)
    assert web == [(35, 62), (35, 152), (35, 242), (7525, 62), (7525, 152), (7525, 242)]
    flange = [h for h in holes if h.diameter_mm == 10]
    assert {h.face for h in flange} == {"u"} and {h.y_mm for h in flange} == {50, 115}
    assert sorted({h.x_mm for h in flange})[:3] == [100, 550, 1000]

    # RB18/7: a web hole lines up with the plan view's 4166 ordinate below it,
    # and must not take it - nothing joins them.
    main, idx = read("p41")
    holes, rep = holes_from_callouts(main, idx)
    assert all(h.x_mm != 4166 for h in holes)
    assert sorted((h.x_mm, h.y_mm) for h in holes if h.diameter_mm == 18) == \
        [(1176, 20), (1176, 70), (1356, 20), (1356, 70)]
    assert rep["stated"] == 8

    # M/179: both ends skewed 26 over 298, as printed. Its three holes run
    # down the skew; the middle one's station is not printed, and lies halfway
    # along the line between the two that are.
    main, idx = read("p07")
    holes, rep = holes_from_callouts(main, idx)
    assert sorted((h.x_mm, h.y_mm) for h in holes) == [(430, 239), (438, 149), (446, 59)]
    assert rep["unplaced"] == 0
    cuts, _ = skewed_ends(main, idx)
    assert [(c.end, c.angle_deg) for c in cuts] == [("START", 4.99), ("FINISH", 4.99)]
