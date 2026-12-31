"""A slot that was read correctly has to be built correctly.

Reading it was only half. The slot reached the model as a feature and then:

- the plate had no outline at all, so the writer extruded nothing and the
  holes and the slot were cut out of a part that was never built;
- the part was treated as unplaced - a rule meant for fittings dumped at a
  member's origin - so even with an outline no solid was written;
- every hole became an ``IfcCircle``, so the slot would have been a 22 mm
  round hole with its thirty millimetres of travel simply gone.

The last one is why this measures the steel removed rather than counting
entities. A slot drawn as a circle still produces a void, still looks like a
hole in a viewer, and is only caught by asking how much material went.
"""

from __future__ import annotations

import math
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import regress  # noqa: E402


def _pdfs() -> Path:
    found = regress.corpus()
    if found is None:
        pytest.skip("the drawing/NC1 test corpus is not on this machine")
    return found[0]


def _built(name: str):
    from src.feature_evidence import write as write_evidence
    from src.ifc_fmv_writer import FmvWriter
    from src.read_drawing import read

    path = _pdfs() / name
    if not path.is_file():
        pytest.skip(f"{name} is not in this copy of the corpus")
    reading = read(path)
    out = Path(tempfile.mkdtemp()) / "model.ifc"
    writer = FmvWriter(reading.project, author="Part Creator")
    writer.build()
    writer.write(out)
    write_evidence(reading.project, out)
    return reading.project.sheets[0].assemblies[0].parts[0], out


def _volume(ifc: Path) -> float:
    """The solid's own volume in mm3, from its triangles."""
    import ifcopenshell
    import ifcopenshell.geom

    model = ifcopenshell.open(str(ifc))
    element = next(e for e in model.by_type("IfcProduct")
                   if e.Representation is not None)
    shape = ifcopenshell.geom.create_shape(ifcopenshell.geom.settings(),
                                           element)
    v, idx = shape.geometry.verts, shape.geometry.faces
    total = 0.0
    for i in range(0, len(idx), 3):
        a, b, c = idx[i] * 3, idx[i + 1] * 3, idx[i + 2] * 3
        p1 = (v[a], v[a + 1], v[a + 2])
        p2 = (v[b], v[b + 1], v[b + 2])
        p3 = (v[c], v[c + 1], v[c + 2])
        total += (p1[0] * (p2[1] * p3[2] - p3[1] * p2[2])
                  - p2[0] * (p1[1] * p3[2] - p3[1] * p1[2])
                  + p3[0] * (p1[1] * p2[2] - p2[1] * p1[2])) / 6.0
    return abs(total) * 1e9                      # the file is in metres


def test_the_plate_is_actually_built():
    """It had no outline and no placement, so nothing was written at all."""
    part, ifc = _built("F1001 - .pdf")
    assert any(c.is_outer for c in part.features.contours)
    volume = _volume(ifc)
    gross = part.manufacturing_length_mm * part.width_mm * part.thickness_mm
    assert 0.9 * gross < volume < gross


def test_the_slot_removes_a_slots_worth_of_steel():
    """The measure a picture cannot give: how much material went.

    Four 22 mm holes and a 22 wide slot travelling 30, through 10 mm. If
    the slot were cut as a circle the plate would weigh 6,600 mm3 more and
    look perfectly correct on screen.
    """
    part, ifc = _built("F1001 - .pdf")
    gross = part.manufacturing_length_mm * part.width_mm * part.thickness_mm
    removed = gross - _volume(ifc)

    hole = math.pi * 11.0 ** 2 * 10.0
    as_a_slot = 4 * hole + hole + 22.0 * 30.0 * 10.0
    as_a_circle = 5 * hole
    # Within one per cent: the arcs are triangulated, so a little less than
    # the true area comes out.
    assert abs(removed - as_a_slot) < 0.01 * as_a_slot
    assert abs(removed - as_a_circle) > 0.2 * as_a_circle


def test_the_viewer_draws_a_slot_and_names_it_one():
    """Not a circle, and not listed as a bare diameter."""
    import re

    from editor.model_load import load
    from editor.viewer import build

    _part, ifc = _built("F1001 - .pdf")
    sheet = load(ifc)
    slots = [h for h in sheet.parts[0].holes if h.kind == "SLOT"]
    assert len(slots) == 1
    assert slots[0].slot_length_mm == pytest.approx(30.0)
    assert slots[0].diameter_mm == pytest.approx(22.0)

    page = build(sheet, None, live=False)
    assert re.search(r"<rect class='hole'[^>]*rx=", page), \
        "the slot is not drawn as an obround"
    assert "slot" in page


def test_every_script_block_in_the_page_parses():
    """A page test cannot see a syntax error.

    The markup is identical either way, so every string assertion above
    passes while nothing on the page runs. Each block is parsed.
    """
    import re
    import shutil
    import subprocess

    if not shutil.which("node"):
        pytest.skip("node is not on this machine")

    from editor.model_load import load
    from editor.viewer import build

    _part, ifc = _built("F1001 - .pdf")
    page = build(load(ifc), None, live=False)
    blocks = re.findall(r"<script[^>]*>(.*?)</script>", page, re.S)
    assert blocks
    folder = Path(tempfile.mkdtemp())
    for i, block in enumerate(blocks):
        js = folder / f"block{i}.js"
        js.write_text(block, encoding="utf-8")
        done = subprocess.run(["node", "--check", str(js)],
                              capture_output=True, text=True)
        assert done.returncode == 0, f"block {i}: {done.stderr[:500]}"


def test_a_flat_is_not_given_a_drawn_thickness_line():
    """A B profile is one thickness through and the face view is the plate.

    The inset line belongs to the rolled sections, where it shows the web
    or the flange being cut and the two differ. On a flat it marks no edge.
    """
    from editor.faces import thickness_of
    from editor.model_load import load

    _part, ifc = _built("F1001 - .pdf")
    plate = load(ifc).parts[0]
    assert plate.part_type == "PLATE"
    assert thickness_of(plate, "v") is None
