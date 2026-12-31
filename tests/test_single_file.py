"""The one-file converter builds, imports from itself, and runs with no repo beside it."""
from __future__ import annotations

import subprocess
import sys


def test_single_file_runs_alone(tmp_path):
    sys.path.insert(0, "tools")
    from make_single_file import build
    target = build(tmp_path / "alone" / "acy9_converter.py")
    pdfs = tmp_path / "pdfs"
    pdfs.mkdir()
    import pymupdf
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "not a shop drawing")
    doc.save(pdfs / "blank.pdf")
    r = subprocess.run([sys.executable, "-I", str(target), "convert", str(pdfs),
                        "--out", str(tmp_path / "out")],
                       cwd=target.parent, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    assert "NOT READ" in r.stdout and (tmp_path / "out" / "failed.json").is_file()
