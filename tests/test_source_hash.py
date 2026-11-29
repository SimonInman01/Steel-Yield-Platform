"""The hash in the model must be the hash of the file the user handed in.

``_end_to_end`` is given a pymupdf document rather than a path, so the
selftest can run on a page it draws itself with no customer drawing in the
bundle. It staged that document with ``doc.tobytes()`` - a re-serialisation -
and the reader then hashed what had been staged. Every model produced by
``--convert`` recorded a SourceHash of a file that exists nowhere but the
output folder.

Nothing about the reading was wrong: same page, same geometry, same holes.
That is what makes it worth a test. A reviewer hashing the PDF they sent and
comparing it against the model gets a mismatch, on a model that is right, and
concludes the wrong thing about it.

The GUI button was never affected - ``App.convert`` passes the path straight
to the reader - and the selftest cannot be: it has no source file. So this
pins the one path that was wrong and the one that must stay as it is.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

pymupdf = pytest.importorskip("pymupdf")

import app  # noqa: E402


def _a_drawing(path: Path) -> Path:
    """A page with enough on it to be read, written once and left alone."""
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    page.draw_rect(pymupdf.Rect(80, 240, 700, 290))
    page.insert_text((80, 120), "Merk TEST - KOLOM", fontsize=14)
    page.insert_text((80, 330), "1  HEA200  S355  6000", fontsize=8)
    doc.save(path)
    doc.close()
    return path


def test_the_staged_drawing_is_the_users_own_bytes(tmp_path):
    src = _a_drawing(tmp_path / "handed_in.pdf")
    want = hashlib.sha256(src.read_bytes()).hexdigest()

    out = tmp_path / "out"
    try:
        app._end_to_end(pymupdf.open(src), out, "handed_in", source=src)
    except Exception:                                      # noqa: BLE001
        # Whether this synthetic page reads as steel is not what is on
        # trial. What was staged for the reader is, and it is staged first.
        pass

    staged = out / "handed_in.pdf"
    assert staged.is_file(), "nothing was staged for the reader"
    got = hashlib.sha256(staged.read_bytes()).hexdigest()
    assert got == want, (
        "the reader was given a re-serialisation, so the model will record "
        "a SourceHash of a file the user does not have")


def test_a_re_serialisation_really_is_a_different_file(tmp_path):
    """Guard the guard: if these ever matched, the test above proves nothing."""
    src = _a_drawing(tmp_path / "handed_in.pdf")
    original = hashlib.sha256(src.read_bytes()).hexdigest()
    round_trip = hashlib.sha256(pymupdf.open(src).tobytes()).hexdigest()
    assert original != round_trip


def test_the_selftest_still_hashes_the_page_it_drew(tmp_path):
    """No source file, so the document is the only thing there is to stage."""
    doc = pymupdf.open()
    doc.new_page(width=842, height=595)

    out = tmp_path / "out"
    try:
        app._end_to_end(doc, out, "selftest")
    except Exception:                                      # noqa: BLE001
        pass

    staged = out / "selftest.pdf"
    assert staged.is_file()
    assert staged.read_bytes()[:5] == b"%PDF-"


def test_the_source_is_never_overwritten_by_staging(tmp_path):
    """Stage into the folder the drawing is already in and it must survive."""
    src = _a_drawing(tmp_path / "handed_in.pdf")
    before = src.read_bytes()

    try:
        app._end_to_end(pymupdf.open(src), tmp_path, "handed_in", source=src)
    except Exception:                                      # noqa: BLE001
        pass

    assert src.read_bytes() == before, "staging truncated the user's drawing"
