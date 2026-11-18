"""The pictorial review page.

Every open question carries a crop of the drawing showing the figures it is
about. The crop is only worth anything if it is *small* and if it is *true*:

- small, because a box round every number the description mentions is the whole
  sheet, which is what the reviewer was already looking at. B10's first crop came
  out as the entire A3.
- true, because the figures are found by searching the page for them. Nothing
  found, nothing drawn - a crop pointing at the wrong place would be worse than
  no crop.

The page is built from the bundle and changes nothing in it, which is what keeps
the review step optional.
"""

from __future__ import annotations

import json

import pymupdf
import pytest

from src.review import _needles, _tightest, build, load_job

from .conftest import B50_PDF


# -- what to circle -------------------------------------------------------

def test_the_candidate_values_are_what_gets_circled():
    """A length conflict is an argument between two numbers. Those two."""
    q = {"asks": "envelope 6118 exceeds member 6099 by 19 mm (F22@10, F24@10)",
         "options": [{"authority": "SCHEDULE", "value": 6099.0},
                     {"authority": "SCHEDULE", "value": 6118.0}]}
    assert _needles(q) == ["6099", "6118"]


def test_whole_numbers_do_not_pick_up_a_decimal_point():
    """6099.0 is typed on the sheet as 6099 and will never be found otherwise."""
    q = {"asks": "", "options": [{"value": 6099.0}]}
    assert _needles(q) == ["6099"]


def test_a_question_with_no_candidates_falls_back_to_its_words():
    q = {"asks": "envelope 5817 exceeds main member 5785 by 32 mm", "options": []}
    assert _needles(q) == ["5817", "5785", "32"]


def test_the_description_is_not_scraped_when_candidates_exist():
    """Scraping drags in every plate thickness the description lists, and the
    crop grows to the bounding box of all of them."""
    q = {"asks": "by 19 mm (thicknesses F22@10, F24@10, F25@10, F26@10)",
         "options": [{"value": 6099.0}, {"value": 6118.0}]}
    assert "10" not in _needles(q)


# -- keeping the crop small ----------------------------------------------

def _rect(x, y, w=40, h=12):
    return pymupdf.Rect(x, y, x + w, y + h)


PAGE = pymupdf.Rect(0, 0, 3370, 2384)


def test_hits_already_close_together_are_all_kept():
    hits = [_rect(800, 2100), _rect(900, 2120)]
    assert _tightest(hits, PAGE) == hits


def test_a_figure_scattered_over_the_sheet_keeps_only_its_densest_group():
    """The same number appears in the schedule, in a dimension and in a note.
    A box round all three is the drawing."""
    schedule = [_rect(800, 2100), _rect(900, 2110), _rect(820, 2150)]
    stray = [_rect(3200, 200)]
    kept = _tightest(schedule + stray, PAGE)
    assert len(kept) == 3
    assert all(r in schedule for r in kept)


def test_a_single_hit_is_left_alone():
    assert len(_tightest([_rect(100, 100)], PAGE)) == 1


# -- built from the bundle ------------------------------------------------

pytestmark = pytest.mark.skipif(not B50_PDF.is_file(),
                                reason="B50 reference PDF not available")


@pytest.fixture
def job(tmp_path):
    """A converted one-drawing job, with the source alongside."""
    import shutil

    from src.cli import main

    pdfs = tmp_path / "pdfs"
    pdfs.mkdir()
    shutil.copy(B50_PDF, pdfs / "Merk B50 - MERK.pdf")
    out = tmp_path / "out"
    assert main([str(pdfs), "--out", str(out)]) == 0
    return pdfs, out


def test_a_job_loads_its_sheets_with_their_sources(job):
    pdfs, out = job
    sheets = load_job(out, pdfs)
    assert [s.stem for s in sheets] == ["Merk B50 - MERK"]
    assert sheets[0].pdf.is_file()
    assert sheets[0].title_block           # XXX and friends are still open


def test_the_page_is_one_self_contained_file(job, tmp_path):
    pdfs, out = job
    page = build(out, pdfs, tmp_path / "review.html", job_name="test job")
    text = page.read_text(encoding="utf-8")
    assert page.stat().st_size > 1000
    assert "data:image/" in text            # pictures live in the file
    assert "http://" not in text.split("<script>")[0]   # nothing fetched at open


def test_the_page_carries_the_questions_and_a_picture_of_each(job, tmp_path):
    pdfs, out = job
    page = build(out, pdfs, tmp_path / "review.html")
    payload = json.loads(page.read_text(encoding="utf-8")
                         .split("const DATA = ", 1)[1].split(";\nconst answers", 1)[0])
    assert {q["key"] for q in payload["job_questions"]} >= {"drawing_status",
                                                            "execution_class"}
    assert payload["title_block_crop"], "the sheet's own XXX should be shown"
    assert len(payload["sheets"]) == 1
    assert payload["sheets"][0]["thumb"].startswith("data:image/")


def test_building_the_page_leaves_the_bundle_alone(job, tmp_path):
    """The review reads the bundle. It must not write to it."""
    pdfs, out = job
    before = {p: p.read_bytes() for p in out.rglob("*") if p.is_file()}
    build(out, pdfs, tmp_path / "review.html")
    after = {p: p.read_bytes() for p in out.rglob("*") if p.is_file()}
    assert before == after


def test_a_folder_with_no_converted_drawings_is_an_error(tmp_path):
    empty = tmp_path / "nothing"
    empty.mkdir()
    with pytest.raises(ValueError, match="no converted drawings"):
        build(empty, tmp_path, tmp_path / "review.html")
