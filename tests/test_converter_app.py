"""The local converter app: what it accepts, where it writes, what it refuses."""
from __future__ import annotations

import pytest

from converter.server import Workspace


def test_only_pdfs_and_only_inside_the_workspace(tmp_path):
    ws = Workspace(tmp_path / "ws")
    with pytest.raises(ValueError):
        ws.add("notes.txt", b"%PDF-1.7 ...")
    with pytest.raises(ValueError):
        ws.add("fake.pdf", b"hello")
    name = ws.add("../../escape.pdf", b"%PDF-1.7 minimal")
    assert (ws.inbox / name).is_file() and not (tmp_path / "escape.pdf").exists()


def test_the_same_file_twice_is_one_sheet(tmp_path):
    ws = Workspace(tmp_path / "ws")
    a = ws.add("one.pdf", b"%PDF-1.7 same bytes")
    b = ws.add("copy of one.pdf", b"%PDF-1.7 same bytes")
    assert a == b and len(list(ws.inbox.glob("*.pdf"))) == 1


def test_an_unreadable_sheet_is_reported_not_fatal(tmp_path):
    import pymupdf
    ws = Workspace(tmp_path / "ws")
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "not a shop drawing")
    ws.add("blank.pdf", doc.tobytes())
    info = ws.convert()
    import json
    data = json.loads(ws.data())
    assert info["sheets"] == 1 and data["sheets"] == []
    assert "BILL OF MATERIAL" in data["failed"][0]["error"]
