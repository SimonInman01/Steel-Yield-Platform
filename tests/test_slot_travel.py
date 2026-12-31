"""One meaning of slot_length_mm, held by every writer.

The model stores a slot's travel - centre to centre of its end arcs - so a
22 x 52 slot is diameter 22, slot_length 30. Two copies of this code once
disagreed: one reader stored the overall length, one writer took the field as
travel, and the slot came out 74 mm long in one file and 30 in the other.
These pin the overall length and direction each writer cuts.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.fabrication_schema import Hole
from src.nc1_writer import _obround as nc_obround


def _extent(pts):
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return max(xs) - min(xs), max(ys) - min(ys)


def _slot(axis: str) -> Hole:
    return Hole(feature_id="H1", kind="SLOT", diameter_mm=22.0,
                slot_length_mm=30.0, slot_axis=axis, x_mm=100.0, y_mm=50.0)


def test_schema_keeps_the_slot_direction():
    assert _slot("WIDTH").slot_axis == "WIDTH"


@pytest.mark.parametrize("axis, expect", [("LENGTH", (52.0, 22.0)),
                                          ("WIDTH", (22.0, 52.0))])
def test_nc1_cuts_the_overall_length(axis, expect):
    assert _extent(nc_obround(_slot(axis))) == pytest.approx(expect, abs=0.01)


@pytest.mark.parametrize("axis, expect", [("LENGTH", (22.0, 52.0)),
                                          ("WIDTH", (52.0, 22.0))])
def test_ifc_cuts_the_overall_length(axis, expect):
    ifcopenshell = pytest.importorskip("ifcopenshell")
    from src.ifc_fmv_writer import FmvWriter

    stub = SimpleNamespace(f=ifcopenshell.file(schema="IFC4"))
    line = FmvWriter._obround(stub, 0.0, 0.0, 11.0, 30.0, axis)
    pts = [p.Coordinates for p in line.Points]
    # IFC plate profiles carry the plate's length on profile Y, so a slot along
    # the length is tall here where the NC outline above is wide.
    assert _extent(pts) == pytest.approx(expect, abs=0.01)
