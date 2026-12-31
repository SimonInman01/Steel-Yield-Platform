"""The review page's own JavaScript parses.

Every other test of the page checks the HTML it produces as a string, and a
string test cannot tell working code from a syntax error - the markup is
identical either way. So a stray apostrophe inside a single-quoted JS string
took the whole page down while the tests stayed green: the header rendered,
because the header is an f-string, and nothing else ever ran. No part list, no
drawing, no tables, no answers.

That is the worst shape a failure can take here, because the page still looks
like a page. ``node --check`` is the cheapest thing that would have caught it.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from editor.model_load import CornerCut, EndCut, Hole, Part, Sheet
from editor.viewer import build

NODE = shutil.which("node")

SCRIPT = re.compile(r"<script[^>]*>(.*?)</script>", re.S)


def _page() -> str:
    """A sheet exercising every branch that writes JavaScript.

    A part of each kind, because the script is assembled from the payload and
    an empty list hides whatever the non-empty branch would have emitted.
    """
    member = Part(
        part_mark="C1", assembly_mark="C1", parent_mark=None,
        part_type="MAIN_MEMBER", designation="HEA240", length_mm=5785.0,
        thickness_mm=None, width_mm=None, quantity=1, profile_width_mm=240.0,
        profile_depth_mm=230.0, profile_family="I",
        holes=[Hole(feature_id="H001", diameter_mm=22.0, x_mm=70.0, y_mm=40.0,
                    face="v", coordinate_status="READ", raw_value="70, 40")],
        end_cuts=[EndCut(cut_id="C1-END-FINISH-1", end="FINISH",
                         angle_deg=9.382, x_at_centre=5766.0,
                         normal=(0.986625, 0.0, -0.163008),
                         raw_value="end ordinates 5747 and 5785",
                         note="two readings agree to 0.118 deg")])
    angle = Part(
        part_mark="L90*6..3444", assembly_mark="560", parent_mark=None,
        part_type="SECONDARY_MEMBER", designation="L90*6..3444",
        length_mm=3444.0, thickness_mm=6.0, width_mm=None, quantity=2,
        profile_width_mm=90.0, profile_depth_mm=90.0, profile_family="L",
        corner_cuts=[
            CornerCut(cut_id="a", end="FINISH", corner="TOE", along_mm=19.9,
                      across_mm=19.9, face="DRILLED_LEG",
                      raw_value="diagonal at the finish end"),
            CornerCut(cut_id="b", end="FINISH", corner="HEEL", along_mm=49.9,
                      across_mm=49.9, face="SECOND_LEG",
                      raw_value="diagonal at the finish end")],
        messages=["PLATE_OUTLINE_IS_THE_GROSS_BLANK: no detail matched"])
    plain = Part(
        part_mark="F1", assembly_mark="C1", parent_mark="C1", part_type="PLATE",
        designation="PLT10*140", length_mm=123.0, thickness_mm=10.0,
        width_mm=140.0, quantity=1)
    return build(Sheet(sheet_id="T", source_path="", parts=[member, angle, plain]))


def test_the_page_carries_its_data_and_its_code():
    """The parts as data, the script that draws them, and the solid.

    Named rather than assumed. Checking only the first block is how the first
    version of this test passed while the block that was actually broken went
    unexamined - the data block parses whatever the code does.
    """
    blocks = SCRIPT.findall(_page())
    assert len(blocks) == 3, f"expected data, code and solid, found {len(blocks)}"
    assert "__PARTS__" in blocks[0] and "__MESH__" in blocks[0]
    assert "function draw" in blocks[1]
    assert "gl_FragColor" in blocks[2], "the 3D view's shader is not on the page"


def _block_count():
    try:
        return len(SCRIPT.findall(_page()))
    except Exception:                                      # noqa: BLE001
        return 3


@pytest.mark.skipif(NODE is None, reason="node is not installed here")
@pytest.mark.parametrize("n", range(_block_count()))
def test_every_script_on_the_page_parses(n):
    """Every block the page actually carries, counted from the page itself.

    Parametrised over a hard-coded ``[0, 1]`` this checked two blocks while
    the page grew a third, and the 3D view's code - the longest script on
    the page - went unparsed. The same fault the docstring above warns
    about, made again one function lower down. The range is taken from the
    page now, so a block cannot be added without being checked.
    """
    blocks = SCRIPT.findall(_page())
    out = subprocess.run([NODE, "--input-type=module", "--check"],
                         input=blocks[n], text=True, encoding="utf-8",
                         capture_output=True)
    assert out.returncode == 0, (
        f"script block {n} does not parse, so the page renders its header and "
        f"then does nothing at all:\n" + (out.stderr or out.stdout))


@pytest.mark.skipif(NODE is None, reason="node is not installed here")
def test_the_check_would_notice_a_broken_string():
    """The guard has to be able to fail, or it is decoration.

    A bare apostrophe inside a single-quoted string is the exact fault this
    exists for, so it is the one used to prove the check works.
    """
    broken = "const s = 'the model's convention';"
    out = subprocess.run([NODE, "--input-type=module", "--check"],
                         input=broken, text=True, encoding="utf-8",
                         capture_output=True)
    assert out.returncode != 0
