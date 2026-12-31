"""A section whose name is known but whose dimensions are not.

``ProfileDef.resolved`` means the section's dimensions are in hand. The
cutting-list reader set it true because the *sheet printed a name*, which is
a different claim, and the IFC writer believed it: it extruded a section
whose width was ``None`` and died on ``float(None)``.

The cost was not one part. ``build()`` raises once and the whole drawing
converts to nothing, so M1074 - and every other rolled section in a corpus
made almost entirely of them - failed outright in the application, after
being read perfectly.

The catalogues hold IPE, HEA, HEB and the AISC shapes. They hold none of the
British UB, UC, PFC, RSA, SHS or CHS these drawings are made of, so for now
those sections are correctly *unresolved*: named, measured in length, and
written without a solid.
"""

from __future__ import annotations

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


def _convert(name: str):
    """Everything the application does with a drawing, short of showing it."""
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
    return reading, out


def test_a_beam_sheet_converts_instead_of_killing_the_drawing():
    """M1074, the sheet that failed in the application."""
    reading, ifc = _convert("M1074 - Beam.pdf")
    part = reading.project.sheets[0].assemblies[0].parts[0]
    assert part.profile.designation == "UB203*133*25"
    assert part.manufacturing_length_mm == pytest.approx(4216.4)
    assert ifc.is_file() and ifc.stat().st_size > 0


def test_resolved_always_means_the_dimensions_are_there():
    """The flag the writer trusts says what it means.

    It once meant "the sheet printed a name", which is a different claim,
    and the writer extruded a section whose width was None. The invariant
    is what matters and it holds either way: a section called resolved can
    be built, and one that cannot be built is not called resolved.

    M1074 is a UB203*133*25. It was unresolved while the catalogue held
    only IPE, HEA, HEB and the AISC shapes; it resolves now the supplied
    UK section tables are loaded, which is the point of loading them.
    """
    reading, _ = _convert("M1074 - Beam.pdf")
    profile = reading.project.sheets[0].assemblies[0].parts[0].profile
    if profile.resolved:
        assert profile.depth_mm and profile.width_mm
        assert profile.web_thickness_mm and profile.flange_thickness_mm
    else:
        assert profile.width_mm is None


def test_a_plate_needs_no_catalogue_and_gets_its_geometry():
    """PLT12*151.8 carries the one thickness a flat has, and its width.

    Web and flange thickness are not set and are not missing: a B profile
    has neither. They belong to the I, U, RO and M sections that are made
    of two different thicknesses.
    """
    reading, _ = _convert("F1072 - Plate.pdf")
    part = reading.project.sheets[0].assemblies[0].parts[0]
    assert part.profile.designation == "PLT12"
    assert part.profile.resolved is True
    assert part.thickness_mm == pytest.approx(12.0)
    assert part.width_mm == pytest.approx(151.8)
    assert part.profile.web_thickness_mm is None
    assert part.profile.flange_thickness_mm is None


def test_the_viewer_opens_a_part_with_no_section_dimensions():
    """Reading it is not enough; the application has to show it too."""
    from editor.model_load import load
    from editor.viewer import build

    _reading, ifc = _convert("M1074 - Beam.pdf")
    page = build(load(ifc), None, live=False)
    assert "M1074" in page


def test_no_sheet_in_the_corpus_fails_to_convert():
    """The measure that matters: 296 drawings in, nothing raises."""
    from src.ifc_fmv_writer import FmvWriter
    from src.read_drawing import read

    out = Path(tempfile.mkdtemp()) / "model.ifc"
    failed = []
    for pdf in sorted(_pdfs().glob("*.pdf")):
        try:
            reading = read(pdf)
            if not reading.parts:
                continue
            writer = FmvWriter(reading.project, author="Part Creator")
            writer.build()
            writer.write(out)
        except Exception as exc:                      # noqa: BLE001
            failed.append(f"{pdf.name}: {type(exc).__name__}: {exc}")
    assert not failed, "sheets that failed to convert:\n" + "\n".join(failed[:10])
