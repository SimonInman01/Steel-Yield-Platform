"""The scale a sheet keeps repeating, against the one measured once.

The cluster median that picks the refine band is a vote, and it was counting
anchors rather than measurements. That is wrong twice over.

**Repetition is evidence.** ``ScaleAnchor.weight`` is how many independent
line pairs produced the same measurement. K324 measures the member's own
250 mm depth 490 times and gets 0.267173 every time; a stray pairing on a
120 mm flange is measured once.

**And the error is one-sided.** A mis-paired profile edge reads *wide* - it
picks up a line width, or the wrong pair of edges - and practically never
narrow. So the strays all sit above the truth, and an unweighted median walks
up into them instead of sitting in the middle of a symmetric spread.

On K324 that put the sheet at 0.268306 where eight printed hole callouts all
said 0.267173. Four tenths of one percent: nothing on a 100 mm cleat, 1.9 mm
on a 460 mm plate - past the match tolerance. The sheet's three largest
fittings matched no outline at all, and nine pieces of steel stayed on the
assembly origin for want of a figure in the fifth decimal place.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

pymupdf = pytest.importorskip("pymupdf")

from src.geometry_reconstruct import (ScaleAnchor, _solve,  # noqa: E402
                                      _weighted_median)
from src.pipeline import run  # noqa: E402

SEARCH = [
    ROOT / "drawings",
    Path(r"C:\TeklaStructuresModels\VS21-0097 Nieuwbouw Engineering Center"
         r"\VS21-0097 Nieuwbouw Engineering Center\PlotFiles"),
    Path.home() / "OneDrive - Voortman Steel Group" / "Pictures" / "PlotFiles",
]


def sheet(name: str) -> Path:
    for root in SEARCH:
        if (root / name).is_file():
            return root / name
    pytest.skip(f"{name} is not on this machine")


def anchor(kind, scale, nominal, weight=1):
    return ScaleAnchor(kind=kind, scale=scale, measured_pt=scale * nominal,
                       nominal_mm=nominal, what=f"{kind} {nominal}",
                       weight=weight)


def test_one_measurement_repeated_outweighs_many_made_once():
    heavy = [anchor("PROFILE", 0.267173, 250.0, weight=490)]
    strays = [anchor("PROFILE", 0.2683 + i * 0.00005, 120.0)
              for i in range(12)]
    assert _weighted_median(heavy + strays) == pytest.approx(0.267173)
    # Counting anchors instead would land in the strays.
    plain = sorted(a.scale for a in heavy + strays)
    assert plain[len(plain) // 2] > 0.268


def test_a_weightless_cluster_is_still_a_plain_median():
    scales = [0.2671, 0.2672, 0.2673, 0.2674, 0.2675]
    got = _weighted_median([anchor("PROFILE", v, 100.0) for v in scales])
    assert got == pytest.approx(0.2673)


def test_the_solve_follows_the_hole_callouts():
    """Eight printed callouts agreeing beat a tail of profile pairs."""
    holes = [anchor("HOLE", 0.267171, d, weight=6)
             for d in (12.0, 14.0, 18.0, 22.0, 24.0, 26.0, 30.0, 40.0)]
    tail = [anchor("PROFILE", 0.2680 + i * 0.00007, n, weight=2)
            for i, n in enumerate((70.0, 114.0, 120.0, 150.0, 250.0,
                                   300.0, 70.0, 120.0, 150.0, 250.0,
                                   300.0, 114.0))]
    sol = _solve(holes + tail)
    assert sol.resolved
    assert sol.pt_per_mm == pytest.approx(0.267171, rel=1e-4)


def test_k324_reads_the_scale_its_own_callouts_state():
    proj, diag = run(sheet("Merk K324 - KOLOM.pdf"))
    assert proj.sheets[0].scale_pt_per_mm == pytest.approx(0.267173, abs=5e-6)
    # And the three largest fittings are placed off the back of it.
    parts = {p.part_mark: p for p in proj.sheets[0].assemblies[0].parts}
    for mark, stations in (("P1319", (2850.0, 5970.0, 9090.0)),
                           ("P1320", (2910.0, 6030.0, 9150.0)),
                           ("Pr1866", (2910.0, 6030.0, 9150.0))):
        got = sorted(round(p[0], 1) for p in parts[mark].instance_placements)
        assert got == pytest.approx(sorted(stations), abs=1.5), mark
