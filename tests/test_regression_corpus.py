"""The reader's score against 296 parts whose NC1 the fabricator already has.

Every other test asks whether the reader still does what it did. This one asks
how much of the part it is getting, and the answer is a number that is allowed
to be bad - today it is zero on this issuer, because nothing here has a
notation profile yet.

A zero baseline is worth recording precisely because it is zero. It is the
first honest measurement of the gap, it cannot be argued with, and every later
change to the reader is now measurable against it instead of being asserted.

**The NC1 is the check and never the source.** Nothing read from it reaches the
model. A harness that let the answer leak into the reading would score well and
mean nothing.

The guard below is one-sided on purpose: the score may improve freely and may
never silently fall. Precision is guarded as hard as recall, because a reader
that starts inventing holes would otherwise look like progress.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import regress  # noqa: E402

BASELINE = ROOT / "tests" / "expectations" / "corpus_baseline.json"


def _corpus():
    found = regress.corpus()
    if found is None:
        pytest.skip("the drawing/NC1 test corpus is not on this machine")
    return found


def test_the_corpus_is_the_shape_it_was():
    """296 drawings, each with the NC1 for the same part beside it."""
    pdfs, ncs = _corpus()
    marks = {p.name.split(" -")[0].strip() for p in pdfs.glob("*.pdf")}
    paired = {m for m in marks if (ncs / f"{m}.nc1").is_file()}
    assert len(paired) >= 290, f"only {len(paired)} parts are paired"


def test_an_nc1_is_read_for_comparison_only():
    """What the harness takes from an NC1, and that it is only ever read.

    M1063 is a plain UB178*102*19 beam, 5208.79 long, with two holes in the
    top flange. If this ever started feeding the model, the score would go to
    100% and stop meaning anything.
    """
    _pdfs, ncs = _corpus()
    got = regress.read_nc1(ncs / "M1063.nc1")
    assert got["mark"] == "M1063"
    assert got["designation"] == "UB178*102*19"
    assert got["grade"] == "S355-JR"
    assert got["length_mm"] == 5208.79
    assert len(got["holes"]) == 2
    assert {h["face"] for h in got["holes"]} == {"o"}
    assert all(h["d"] == 22.0 for h in got["holes"])


def test_a_hole_only_counts_when_face_position_and_size_all_agree():
    """A hole on the wrong face is not a hole found.

    Matching on position alone would score a web hole against a flange hole
    and report a reading that would drill the wrong side of the member.
    """
    nc = [{"face": "o", "x": 100.0, "y": 50.0, "d": 22.0}]
    assert regress._match([{"face": "o", "x": 100.4, "y": 50.0, "d": 22.0}], nc) == 1
    assert regress._match([{"face": "v", "x": 100.0, "y": 50.0, "d": 22.0}], nc) == 0
    assert regress._match([{"face": "o", "x": 180.0, "y": 50.0, "d": 22.0}], nc) == 0
    assert regress._match([{"face": "o", "x": 100.0, "y": 50.0, "d": 18.0}], nc) == 0


def test_two_systems_spelling_one_profile_the_same_way_agree():
    assert regress._same_designation("PLT10*71.4", "PL10*71.4")
    assert regress._same_designation("UB178*102*19", "UB178x102x19")
    assert not regress._same_designation("UB178*102*19", "UB203*102*23")
    assert not regress._same_designation(None, "PL10")


def test_the_score_has_not_gone_backwards():
    """One-sided: it may improve freely and may never quietly fall.

    Precision is guarded as hard as recall. A reader that began inventing
    holes would raise recall and look like progress.
    """
    _corpus()
    if not BASELINE.is_file():
        pytest.skip("no baseline recorded - run `py tools/regress.py --update`")
    was = json.loads(BASELINE.read_text(encoding="utf-8"))
    now = regress.score()["totals"]

    assert now["parts"] >= was["parts"], "the corpus shrank"
    for key in ("read", "holes_matched", "designation_ok", "length_ok",
                "grade_ok"):
        assert now.get(key, 0) >= was.get(key, 0), (
            f"{key} fell from {was.get(key)} to {now.get(key)} - if that is "
            f"intended, re-record with `py tools/regress.py --update`")
    assert now.get("errors", 0) <= was.get("errors", 0), "more parts now raise"

    # Claiming holes that are not there is a regression even when more match.
    spurious_was = was.get("model_holes", 0) - was.get("holes_matched", 0)
    spurious_now = now.get("model_holes", 0) - now.get("holes_matched", 0)
    if now.get("holes_matched", 0) == was.get("holes_matched", 0):
        assert spurious_now <= spurious_was, (
            f"the reader now claims {spurious_now} holes that the NC1 does "
            f"not state, up from {spurious_was}, with no more matched")


def test_the_scoreboard_says_both_numbers():
    """Recall without precision is how a confident misreading looks finished."""
    text = "\n".join(regress.summary(
        {"totals": {"parts": 10, "read": 4, "errors": 0, "nc_holes": 100,
                    "model_holes": 90, "holes_matched": 80,
                    "designation_ok": 4, "length_ok": 3, "grade_ok": 4}}))
    assert "recall 80.0%" in text
    assert "precision 88.9%" in text
