"""The reader still reads these sheets the way it was last agreed to.

Every other test here pins one behaviour in isolation. This one pins the whole
reading of a real drawing - every part, its designation and quantity, every
hole with its face and its position, the shape of each contour, each corner cut
with both its legs, each end cut, and where every instance of a plate ended up -
so a rule change that quietly moves a hole, drops an outline or collapses a
plate's instances onto the datum fails here instead of reaching a model.

Both drawing families are covered: the Polish SC34 sheets through
``src.eltel_sheet`` and the Tekla MERK sheets through ``src.pipeline.run``.

The figures live in ``tests/expectations/*.json`` and are written by
``tools/expectations.py``, never by hand. That matters: if the numbers were
typed into this file as well they would be maintained twice and would drift, and
the test would end up defending a stale copy of what the reader used to do. When
a change here is intended, regenerate with ``--update`` and review the diff -
the diff is the point.

These are regression expectations, not an oracle: they record what the reader
produced and that somebody looked at it. Two sheets carry a stronger claim,
written into the file as ``corroborated`` - B22's sixteen member holes against
its NC1 export, and C1's envelope and raked end against the printed chain - and
the angle clips on the ELTEL sheets against the figures printed beside them.
Where a reading is known to be wrong the file says so in ``known_open``, and
``test_the_known_faults_are_described_accurately`` below keeps that prose
honest rather than letting it rot into fiction.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pymupdf = pytest.importorskip("pymupdf")

import sys  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import expectations as exp  # noqa: E402

CASES = sorted(exp.SHEETS)


def _recorded(sheet_id: str) -> dict:
    path = exp.DIR / f"{sheet_id}.json"
    if not path.is_file():
        pytest.skip(f"no expectations recorded for {sheet_id}")
    return json.loads(path.read_text(encoding="utf-8"))


def _available(sheet_id: str):
    want = _recorded(sheet_id)
    pdf = exp.drawing_for(exp.SHEETS[sheet_id].pattern)
    if pdf is None:
        pytest.skip(f"the drawing for {sheet_id} is not available")
    return want, pdf


@pytest.mark.parametrize("sheet_id", CASES)
def test_sheet_reads_as_recorded(sheet_id):
    want, pdf = _available(sheet_id)
    got = exp.read(sheet_id, pdf, exp.SHEETS[sheet_id])
    diffs = exp.differences(want, got)
    assert not diffs, (
        f"{sheet_id} no longer reads as recorded:\n  "
        + "\n  ".join(diffs)
        + "\n\nIf this change is intended, run "
          "`py tools/expectations.py --update` and review the diff."
    )


@pytest.mark.parametrize("sheet_id", CASES)
def test_the_corner_cuts_are_still_there(sheet_id):
    """The cuts specifically, because they are the newest and least settled.

    A general comparison can pass while every cut quietly disappears, if the
    expectations were regenerated at the same moment the reading broke. Naming a
    floor here means that cannot happen silently. Only the ELTEL sheets detail
    their angles, so only they carry the floor.
    """
    want = _recorded(sheet_id)
    cuts = [(mark, c) for mark, p in want["parts"].items()
            for c in p["corner_cuts"]]
    if want["family"] == "eltel":
        assert len(cuts) >= 7, f"{sheet_id} records only {len(cuts)} corner cuts"
    for mark, c in cuts:
        assert c["end"] in ("START", "FINISH"), mark
        assert c["corner"] in ("HEEL", "TOE", "TOP", "BOTTOM"), mark
        # A clip is dimensioned on the sheet in round tens; anything tiny is an
        # arrowhead that got through, which is exactly how this went wrong once.
        assert 5.0 <= c["along_mm"] <= 200.0, f"{mark}: {c}"
        assert 5.0 <= c["across_mm"] <= 200.0, f"{mark}: {c}"


@pytest.mark.parametrize("sheet_id", CASES)
def test_every_placed_instance_has_its_own_place(sheet_id):
    """Two plates cannot occupy the same millimetre of the same member.

    When the reader cannot place an instance it pads it at the datum, and a
    pad may of course repeat - several unplaced instances of one plate are all
    at nought. What may not repeat is a *station*: two plates at one real
    millimetre of the member mean a placement pass matched one rectangle
    several times over, which is how seven F46 instances once collapsed onto
    one.

    This used to be keyed on the status instead, admitting repeats only under
    UNRESOLVED. That held while a part was either placed or not; it stopped
    holding when a pass could place some of a part's instances and pad the
    rest, because the part is then PARTIAL and its pads are legitimate. The
    pad is what is tested for now, which is the thing the paragraph above
    was always describing.
    """
    want = _recorded(sheet_id)
    for mark, part in want["parts"].items():
        inst = [tuple(i) for i in part["instances"]]
        # The schedule says how many there are; the placement pass must not
        # quietly lose or invent one.
        if part["quantity"] is not None:
            assert len(inst) == part["quantity"], (
                f"{sheet_id} {mark}: schedule says {part['quantity']}, "
                f"{len(inst)} instances placed")
        placed = [i for i in inst if i and abs(float(i[0])) > 1e-9]
        assert len(set(placed)) == len(placed), (
            f"{sheet_id} {mark} is {part['placement_status']} yet has "
            f"instances sharing a point: {inst}")


@pytest.mark.parametrize("sheet_id", CASES)
def test_the_known_faults_are_described_accurately(sheet_id):
    """A note saying what is broken has to still be true.

    ``known_open`` is prose inside test data, which is the kind of thing that
    rots quietly: somebody fixes the placement pass, regenerates, and the file
    goes on claiming a defect that is gone. Tying the placement note to the
    recorded count means the note is falsifiable - fix the fault and this test
    tells you to delete the sentence.
    """
    want = _recorded(sheet_id)
    unresolved = want["totals"]["unresolved_placements"]
    declared = "placement" in (want.get("known_open") or {})
    if declared:
        assert unresolved > 0, (
            f"{sheet_id} still declares a placement fault but every part is "
            f"now placed - delete the known_open note in tools/expectations.py")
    else:
        assert unresolved == 0, (
            f"{sheet_id} has {unresolved} unresolved placement(s) and no "
            f"known_open note saying so - record it in tools/expectations.py")
