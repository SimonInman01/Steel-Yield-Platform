"""Combined PDFs are read sheet by sheet."""

from __future__ import annotations

import os
from pathlib import Path

import pymupdf
import pytest

from src.pdf_pages import split


def _pdf(path: Path, pages: int) -> Path:
    doc = pymupdf.open()
    for i in range(pages):
        doc.new_page().insert_text((72, 72), f"SHEET {i + 1}")
    doc.save(path)
    return path


def test_one_page_is_left_as_it_is(tmp_path):
    p = _pdf(tmp_path / "a.pdf", 1)
    assert split(p, tmp_path / "out") == [p]
    assert not (tmp_path / "out").exists()


def test_each_page_becomes_its_own_sheet_in_order(tmp_path):
    sheets = split(_pdf(tmp_path / "set.pdf", 12), tmp_path / "out")
    assert [s.name for s in sheets][:2] == ["set p01.pdf", "set p02.pdf"]
    assert len(sheets) == 12
    for i, s in enumerate(sheets, 1):
        with pymupdf.open(s) as d:
            assert d.page_count == 1 and f"SHEET {i}" in d[0].get_text()


SAMPLES = Path(os.environ.get("MERK_SAMPLES", "/nonexistent"))


@pytest.mark.skipif(not (SAMPLES / "Merk B10 - MERK.pdf").is_file(),
                    reason="set MERK_SAMPLES to the Merk sample folder")
def test_a_combined_pdf_reads_the_same_as_its_sheets(tmp_path):
    from src.cli import convert
    names = ["Merk B10 - MERK.pdf", "Merk B12 - MERK.pdf"]
    doc = pymupdf.open()
    for n in names:
        doc.insert_pdf(pymupdf.open(SAMPLES / n))
    doc.save(tmp_path / "set.pdf")
    sheets = split(tmp_path / "set.pdf", tmp_path / "sheets")
    for n, s in zip(names, sheets):
        a = Path(convert(SAMPLES / n, tmp_path / "a" / s.stem)["outputs"]["Bill of work"])
        b = Path(convert(s, tmp_path / "b" / s.stem)["outputs"]["Bill of work"])
        rows = lambda p: [r.split(";", 1)[1] for r in p.read_text().splitlines()[1:]]  # noqa: E731
        assert rows(a) == rows(b)
