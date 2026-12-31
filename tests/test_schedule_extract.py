"""Parts-list columns bind by their headings."""

from __future__ import annotations

import pymupdf

from src.pdf_vector import extract
from src.schedule_extract import extract_schedule


def _sheet(cells):
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    for x, y, text in cells:
        page.insert_text((x, y), text, fontsize=7)
    return doc, page


def test_an_area_column_is_not_read_as_the_weight():
    # As on the DRIOUN workshop lists: AREA M2 sits between LENGTH and WEIGHT KG.
    head = [(40, 526, "MARK"), (96, 526, "SECTION"), (159, 526, "GRADE"), (207, 526, "Qty"),
            (230, 526, "LENGTH"), (272, 526, "AREA M2"), (317, 526, "WEIGHT KG")]
    row = [(39, 541, "DH2/1"), (97, 541, "UB310*40"), (159, 541, "300PLUS"), (211, 541, "1"),
           (236, 541, "7560"), (282, 541, "9.37"), (329, 541, "305.39")]
    doc, page = _sheet(head + row + [(232, 558, "TOTAL"), (283, 558, "9.37"), (330, 558, "305.39")])
    sched = extract_schedule(extract(page))
    (r,) = sched.rows
    assert r.get("weight") == "305.39" and r.get("length") == "7560"
    assert sched.totals.get("weight") == "305.39"
