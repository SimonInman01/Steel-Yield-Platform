"""Batch mode: a folder of drawings converted in one process.

Start-up costs roughly eight times what converting a drawing does, so the batch
path exists to pay it once. These tests hold it to the two things that makes it
worth having: the same output as converting each sheet on its own, and a run
that survives a bad sheet instead of stopping on it.
"""

from __future__ import annotations

import csv
import re
import shutil

import pytest

from src.cli import main

from .conftest import B50_PDF

pytestmark = pytest.mark.skipif(not B50_PDF.is_file(),
                                reason="B50 reference PDF not available")

_STAMP = re.compile(r"FILE_NAME|IFCOWNERHISTORY|NCValidationTimestamp|FILE_DESCRIPTION")
_GUID = re.compile(r"'[0-9A-Za-z_$]{22}'")
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[^\"']*")


def _without_timestamps(path):
    """File content with the generation moment taken out."""
    return _TIME.sub("<T>", path.read_text(encoding="utf-8", errors="replace"))


def _ifc_body(path):
    """The IFC with the parts that change on every run taken out."""
    return [_GUID.sub("'G'", line)
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines()
            if not _STAMP.search(line)]


@pytest.fixture
def folder_of_two(tmp_path):
    """Two drawings, so the batch has more than one thing to do."""
    src = tmp_path / "drawings"
    src.mkdir()
    shutil.copy(B50_PDF, src / "sheet_one.pdf")
    shutil.copy(B50_PDF, src / "sheet_two.pdf")
    return src


def test_a_folder_converts_every_drawing_into_its_own_sub_folder(folder_of_two, tmp_path):
    out = tmp_path / "out"
    assert main([str(folder_of_two), "--out", str(out)]) == 0

    for stem in ("sheet_one", "sheet_two"):
        assert (out / stem).is_dir()
        assert list((out / stem).glob("*.ifc"))
        assert list((out / stem).glob("*_Fabrication_Features.json"))
        assert list((out / stem).glob("*_NC_Release_Register.csv"))


def test_batch_writes_a_summary_row_per_drawing(folder_of_two, tmp_path):
    out = tmp_path / "out"
    main([str(folder_of_two), "--out", str(out)])

    with (out / "batch_summary.csv").open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh, delimiter=";"))

    assert [r["drawing"] for r in rows] == ["sheet_one", "sheet_two"]
    for r in rows:
        assert r["error"] == ""
        assert int(r["parts"]) == 2          # B50: the member and one plate mark
        assert int(r["holes"]) == 4
        assert r["scale"] == "ok"


def test_batch_gives_the_same_model_as_converting_the_sheet_alone(folder_of_two, tmp_path):
    """The saving must come from start-up, never from doing less work."""
    single = tmp_path / "single"
    batch = tmp_path / "batch"
    assert main([str(folder_of_two / "sheet_one.pdf"), "--out", str(single)]) == 0
    assert main([str(folder_of_two), "--out", str(batch)]) == 0

    a = next(single.glob("*.ifc"))
    b = next((batch / "sheet_one").glob("*.ifc"))
    assert _ifc_body(a) == _ifc_body(b)

    for pattern in ("*_Fabrication_Features.json", "*_NC_Release_Register.csv"):
        # Every bundle records the moment it was generated, so comparing raw
        # bytes only passed while both runs happened to land in the same
        # second - a test that fails on the clock, not on the model.
        assert _without_timestamps(next(single.glob(pattern))) == \
               _without_timestamps(next((batch / "sheet_one").glob(pattern)))


def test_workers_give_the_same_answer_as_one_process(folder_of_two, tmp_path):
    one = tmp_path / "one"
    many = tmp_path / "many"
    assert main([str(folder_of_two), "--out", str(one), "--jobs", "1"]) == 0
    assert main([str(folder_of_two), "--out", str(many), "--jobs", "2"]) == 0

    for stem in ("sheet_one", "sheet_two"):
        assert _ifc_body(next((one / stem).glob("*.ifc"))) == \
               _ifc_body(next((many / stem).glob("*.ifc")))


def test_a_bad_sheet_does_not_stop_the_run(folder_of_two, tmp_path):
    """One unreadable drawing is reported and the rest still convert."""
    (folder_of_two / "aaa_broken.pdf").write_text("not a pdf at all", encoding="utf-8")
    out = tmp_path / "out"

    assert main([str(folder_of_two), "--out", str(out)]) == 1     # non-zero: something failed

    with (out / "batch_summary.csv").open(encoding="utf-8") as fh:
        rows = {r["drawing"]: r for r in csv.DictReader(fh, delimiter=";")}

    assert rows["aaa_broken"]["error"]                            # says why
    assert rows["sheet_one"]["error"] == ""                       # and the good ones ran
    assert rows["sheet_two"]["error"] == ""
    assert (out / "sheet_two").is_dir()


def test_per_drawing_overrides_are_refused_on_a_folder(folder_of_two, tmp_path, capsys):
    """One sheet's stations must never be applied to every other sheet."""
    rc = main([str(folder_of_two), "--out", str(tmp_path / "out"),
               "--stations", "F42=-10,4340"])
    assert rc == 2
    assert "--stations" in capsys.readouterr().err


def test_an_empty_folder_is_an_error_not_an_empty_success(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert main([str(empty), "--out", str(tmp_path / "out")]) == 2


def test_a_single_pdf_still_converts_the_old_way(tmp_path):
    """Adding the folder path must not disturb the single-drawing call."""
    out = tmp_path / "out"
    assert main([str(B50_PDF), "--out", str(out)]) == 0
    assert list(out.glob("*.ifc"))
    assert not (out / "batch_summary.csv").exists()


# ---------------------------------------------------------------------------
# The summary's scale column reads the release blocker, not the per-view
# calibration flag. On the 60-drawing MERK set the two disagreed: the
# calibration flag called B12-B16, B27, B36 and B37 resolved while the blocker
# still held them, so a batch driven off the flag under-reported by eight.
# ---------------------------------------------------------------------------

class _StubPart:
    def __init__(self):
        self.geometry_status = type("S", (), {"value": "BASE_SOLID_ONLY"})()
        self.features = type("F", (), {"holes": []})()


class _StubProject:
    def __init__(self, blockers):
        self.blockers = blockers
        self.conflicts = []

    def all_parts(self):
        return [(None, _StubPart())]


def _row_for(blockers):
    from src.cli import _batch_row
    result = {"project": _StubProject(blockers),
              "diag": {"scale": {"resolved": True}},   # says resolved either way
              "ifc_check": {"issues": []}}
    return _batch_row("stub", result, 0.1)


def test_scale_column_follows_the_blocker_not_the_calibration_flag():
    assert _row_for(["SCALE_UNRESOLVED: no anchor found"])["scale"] == "UNRESOLVED"


def test_scale_column_is_ok_when_nothing_blocks_it():
    assert _row_for(["DRAWING_REVISION_UNKNOWN: none in title block"])["scale"] == "ok"


# ---------------------------------------------------------------------------
# Welds are optional. The parts, holes, copes and cuts do not depend on them, so
# a run that only wants to know what the parts are should not pay for them.
# A skipped run has to say so: reporting zero welds is what a genuinely unwelded
# assembly reports, and the two must not look alike.
# ---------------------------------------------------------------------------

def test_no_welds_leaves_the_parts_and_holes_untouched(tmp_path):
    import json

    from src.cli import convert

    with_welds = convert(B50_PDF, tmp_path / "w", schema="IFC2X3", author="pytest")
    without = convert(B50_PDF, tmp_path / "n", schema="IFC2X3", author="pytest",
                      skip_welds=True)

    def parts(result):
        model = json.load(open(result["outputs"]["Features JSON"], encoding="utf-8"))
        return [(p["part_mark"], p["manufacturing_length_mm"],
                 len(p["features"]["holes"]), len(p["features"]["cope_features"]))
                for p in model["assemblies"][0]["parts"]]

    assert parts(with_welds) == parts(without)
    assert parts(without) != []


def test_a_skipped_weld_run_says_so_rather_than_reporting_none(tmp_path):
    import json

    from src.cli import convert

    result = convert(B50_PDF, tmp_path / "n", schema="IFC2X3", author="pytest",
                     skip_welds=True)
    evidence = json.load(open(result["outputs"]["Evidence JSON"], encoding="utf-8"))

    assert evidence["welds_skipped"]["reason"] == "WELDS_NOT_REQUESTED"
    assert evidence["weld_rules"] == {}          # a map, still a map
    assert "IFCFASTENER" not in open(result["outputs"]["IFC draft"],
                                     encoding="utf-8").read()


def test_a_welded_run_carries_no_skip_marker(tmp_path):
    import json

    from src.cli import convert

    result = convert(B50_PDF, tmp_path / "w", schema="IFC2X3", author="pytest")
    evidence = json.load(open(result["outputs"]["Evidence JSON"], encoding="utf-8"))
    assert not evidence.get("welds_skipped")
    assert evidence["weld_rules"]["B50"]["welds"] == 16


def test_the_batch_marks_the_skipped_column_rather_than_zero(folder_of_two, tmp_path):
    """A zero in the welds column is a finding. A dash is an absence of one."""
    out = tmp_path / "out"
    assert main([str(folder_of_two), "--out", str(out), "--no-welds"]) == 0

    with (out / "batch_summary.csv").open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh, delimiter=";"))
    assert rows and all(r["welds"] == "-" for r in rows)
    assert all(int(r["holes"]) == 4 for r in rows)      # holes still read
    assert all(r["error"] == "" for r in rows)
