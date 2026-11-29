"""Record what the reader makes of a sheet, so a change to it becomes visible.

    py tools/expectations.py --check      compare, exit non-zero on a difference
    py tools/expectations.py --update     rewrite the files
    py tools/expectations.py --check B22 C1      just those sheets

These are *regression* expectations, not an oracle. They say "this is what the
reader produced on this drawing, and somebody looked at it", which is a weaker
claim than "this is correct" and a far stronger one than nothing: a rule change
that quietly moves a hole, drops an outline or collapses a plate's instances
onto the datum stops being invisible.

Two drawing families are covered, read by the two different front doors:

  eltel   the Polish SC34 sheets, read by ``src.eltel_sheet``
  merk    the Tekla MERK sheets, read by ``src.pipeline.run``

They are recorded in one format because the part model is the same once read -
and the format is the point of comparison, so a sheet family that quietly
stopped filling a field shows up as a difference rather than as a convention.

Where a value has been checked against something outside the reader the sheet's
entry says so in ``corroborated``, and those are the ones worth defending
hardest: B22's holes against its NC1 export, C1's envelope and raked end against
the printed chain, the angle clips against the figures printed beside them.
Where a reading is *known to be wrong* the entry says that too, in
``known_open``. Recording a defect is deliberate - it is how the eventual fix
arrives as a reviewable diff instead of silently.

The expectations are written by this tool and only by this tool. Hand-editing a
figure here to make a test pass removes the only thing the file is for, and
typing the same numbers into a test as well guarantees the two drift apart.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DIR = ROOT / "tests" / "expectations"
SCHEMA = "fabrication-expectations/2"

# Where the drawings live. The ELTEL sheets are in the repo; the MERK set is a
# Tekla plot directory that is not, so it is looked for in the places it is
# actually kept and can be pointed somewhere else with PLOTFILES. A sheet whose
# drawing is not on this machine is skipped, not failed - the expectations are
# still readable, they just cannot be checked here.
SEARCH = [ROOT / "drawings"]
if os.environ.get("PLOTFILES"):
    SEARCH.append(Path(os.environ["PLOTFILES"]))
SEARCH += [
    Path(r"C:\TeklaStructuresModels\Reference DIGI-STEEL TEKLA-EXTEND-V11.0 1"
         r"\Reference DIGI-STEEL TEKLA-EXTEND-V11.0\PlotFiles"),
    Path.home() / "OneDrive - Voortman Steel Group" / "Pictures" / "PlotFiles",
    # The VS21-0097 columns. These are the only sheets in reach that draw a
    # third long view, and they are the ones the IFC reference in
    # tools/assembly_check.py scores, so a reading of them is worth pinning
    # here as well: that harness measures distance from the detailer's model
    # and this one records what the reader actually said.
    Path(r"C:\TeklaStructuresModels\VS21-0097 Nieuwbouw Engineering Center"
         r"\VS21-0097 Nieuwbouw Engineering Center\PlotFiles"),
]


@dataclass
class Sheet:
    """One drawing, how to read it, and what is known about the reading."""

    family: str                      # "eltel" | "merk"
    pattern: str                     # glob, so a Polish filename need not be spelt out
    corroborated: dict = field(default_factory=dict)
    known_open: dict = field(default_factory=dict)


SHEETS: dict[str, Sheet] = {
    # -- the Polish SC34 sheets -------------------------------------------
    "00007662": Sheet(
        "eltel", "*C18*00007662*.pdf",
        corroborated={
            "corner_cuts": "each clip matches the dimension printed beside it "
                           "on the sheet (20, 45, 50 and 75 mm)",
        },
        known_open={
            "placement": "the ELTEL reader does not place parts along the "
                         "member at all - every part is UNRESOLVED_ON_THIS_"
                         "SHEET and its instances are padded at the datum, so "
                         "the zeros here are a count, not a position",
        }),
    "00007663": Sheet(
        "eltel", "*C21*00007663*.pdf",
        corroborated={
            "corner_cuts": "each clip matches the dimension printed beside it "
                           "on the sheet (20, 45, 50 and 75 mm)",
        },
        known_open={
            "placement": "the ELTEL reader does not place parts along the "
                         "member at all - every part is UNRESOLVED_ON_THIS_"
                         "SHEET and its instances are padded at the datum, so "
                         "the zeros here are a count, not a position",
        }),

    # -- the Tekla MERK set ------------------------------------------------
    # B22 and C1 are the two that have been checked against something outside
    # the reader, so they are the ones a change here has to answer to first.
    "B22": Sheet(
        "merk", "Merk B22 - MERK.pdf",
        corroborated={
            "holes": "all 16 member holes agree with the NC1 export on both "
                     "face and position",
        }),
    "C1": Sheet(
        "merk", "Merk C1 - MERK.pdf",
        corroborated={
            "length": "the parts close the printed 5817 mm envelope to 5817.34",
            "end_cuts": "the raked end is read twice over - from the offset "
                        "height and from the printed 80.5 degrees - and the "
                        "cap plate seats on it to 0.004 mm",
        }),
    # Plate-heavy sheets. These are here for the instance placements: a plate
    # that loses an instance, or keeps the count and leaves one sitting at the
    # datum, is the failure this format exists to catch.
    "B48": Sheet("merk", "Merk B48 - MERK.pdf"),
    # The only radiused corners in the set, and the only part drawings. SP7 is
    # here as the control: same family, same two views, no radius - so a rule
    # that starts inventing arcs fails on it.
    "SP6": Sheet(
        "merk", "Merk SP6 - MERK.pdf",
        corroborated={
            "corner_cuts": "both corners read 15 mm against the R 15 printed "
                           "beside each of them",
            "outline": "the traced outline measures 279 x 71.4, the size the "
                       "schedule states, at one scale on both sides",
        }),
    "SP7": Sheet("merk", "Merk SP7 - MERK.pdf"),
    "B50": Sheet("merk", "Merk B50 - MERK.pdf"),
    "B34": Sheet("merk", "Merk B34 - MERK.pdf"),
    # The sheets where plates are still not placed along the member. Each of
    # these keeps the right number of instances and pads the ones it cannot
    # place at the datum, which is why the status matters more than the
    # coordinates: UNRESOLVED_ALONG_MEMBER is the reader saying so, not a
    # reading of (0, 0, 0). Recorded as they stand, defect included, so that
    # fixing them arrives here as a reviewable diff.
    "B35": Sheet(
        "merk", "Merk B35 - MERK.pdf",
        known_open={"placement": "F46 is one instance short of its 7 - six "
                                 "outlines are drawn and the seventh is not"}),
    "C11": Sheet(
        "merk", "Merk C11 - MERK.pdf",
        corroborated={
            "end_plates": "F17 at -20 and the raked F23 reach 5817 mm over a "
                          "5785 mm member, which is the printed envelope",
            # Both were on the assembly origin. Each is drawn only inside a
            # section - F50 in D - D, P16 in B - B - and each is drawn there
            # *hatched*, which is the sheet saying the cutting plane passes
            # through it rather than showing it beyond the cut.
            #
            # Three faults had to go first. D - D's station was being read off
            # the arrow rather than the cutting line, 20 pt and 52 mm away;
            # then off an ordinate row whose nearest tick was a shortened span
            # distant, 918 mm of extrapolation; and P16, which measures like a
            # cap at 216 x 206 on a 240 x 230 section, was being posted to an
            # end of the member by that resemblance while B - B cuts it at
            # 3439, out in the member.
            "from_sections": "F50 at 4765 and P16 at 3439, both hatched in "
                             "their own section so the plane cuts them there; "
                             "4765 is the sheet's own printed ordinate, 13 pt "
                             "from the cutting line",
            # F16 moved from 3337 to 3414, and the move is a correction.
            # 3337 came off one 10 x 100 strip in the plan, read as the plan
            # outline of a 240-deep stiffener - in a section 230 deep. The
            # plate is 10 x 240 x 100 lying on the flange, whose width is
            # exactly 240, and once an edge is followed through its change of
            # ink all three long views draw it at one x: 100 x 240 in the
            # plan and in the underside, 100 x 10 on edge in the elevation.
            # Its offsets are read now instead of assumed.
            "f16_in_three_views": "F16 reads 3414 from three outlines at one "
                                  "page x, its 240 mm matching the flange "
                                  "width; the old 3337 came from a single "
                                  "strip and a turn the section cannot hold",
        },
        known_open={
            # The honest limit of a station taken off a cutting plane. Not a
            # "placement" note: every part on this sheet is now placed, and
            # that key is tied to the unresolved count.
            # P16 came off this note. Its own 10 x 206 elevation outline is
            # read now - it is drawn solid for part of its run and dashed
            # where the member covers it - and it gives 3337, a printed
            # ordinate, with the cutting plane at 3439 falling 102 mm into a
            # 216 mm piece. The outline gives the origin; the cut only ever
            # said the piece spans that station.
            "section_station": "a cut says the piece spans that station, not "
                               "where it starts: F50 is 116 long, so its "
                               "origin carries that much uncertainty",
        }),
    "B32": Sheet(
        "merk", "Merk B32 - MERK.pdf",
        corroborated={
            "end_plates": "15 + 5615 + 10 = 5640, the printed envelope: F4 "
                          "sits at -15 and F62 at 5615, both found from their "
                          "own outlines rather than from the length chain",
            # Was 230 mm, which is off a 150 mm wide beam altogether. The
            # plan's member band had been built from the lower flange edge
            # and an ordinate chain row one width below it, so every offset
            # measured in that view came out a width adrift. See B26.
            "across_member": "F59 sits 80 mm off the centreline, 5 mm clear "
                             "of a 150 mm flange - a 10 mm plate against its "
                             "outside face",
        },
        # F59's second instance was found once the member's own face was
        # allowed to close an outline: 755 and 4755, each 5 mm past one of the
        # chain's two interior ticks at 750 and 4750.
        known_open={"placement": "F3, F60 and F64 are "
                                 "UNRESOLVED_ALONG_MEMBER"}),
    "B38": Sheet(
        "merk", "Merk B38 - MERK.pdf",
        corroborated={
            "end_plates": "15 + 5615 + 10 = 5640, the printed envelope, with "
                          "F4 at -15 and F58 at 5615",
            "across_member": "F46 sits 80 mm off the centreline, the same "
                             "reading as B32's F59 on the same detail",
        },
        # Both F46 instances now read, 755 and 4755, the same pair as B32's
        # F59 on the same detail.
        known_open={"placement": "F3 is UNRESOLVED_ALONG_MEMBER"}),
    "C10": Sheet(
        "merk", "Merk C10 - MERK.pdf",
        corroborated={
            "end_plates": "20 + 6668 + 12 = 6700, the printed envelope, with "
                          "F17 at -20 and F29 at 6668",
            "ordinate_rows": "F7's three read 1325, 2325 and 3325 and F19's "
                             "pair 2330 and 3330 - every one of them a "
                             "printed ordinate with its own tick at the "
                             "plate",
        },
        # F7 used to have one of its three placed, at 2825. All three read
        # now, at 1325, 2325 and 3325, and each of those is a printed
        # ordinate with its own tick at the plate. 2825 was what reading all
        # three off one row gives: that row runs 1325 straight to 3325 over a
        # shortened stretch and the middle plate is 500 mm back from the far
        # tick *across the break*. The row that dimensions it is a row of its
        # own and prints 2325. Same for F19's pair, now 2330 and 3330, five
        # millimetres past their own ticks the way every cleat on this sheet
        # sits five past its own.
        known_open={}),
    "B26": Sheet(
        "merk", "Merk B26 - MERK.pdf",
        corroborated={
            # Recorded here as -70 until an Onderaanzicht on the column
            # sheets forced the member band to be resolved properly. The
            # plan's best pair of parallels 150 mm apart was the beam's
            # lower flange edge and an ordinate chain row 150 mm below it,
            # which put the centreline a whole flange width low; every F46
            # then read 70 mm the wrong side of it. The sheet draws its own
            # plan centreline at page y 571, and the corrected band centre
            # is 571.0.
            "across_member": "F46's four read 80 mm off the centreline, 5 mm "
                             "clear of a 150 mm flange, which is a 10 mm "
                             "plate lying against its outside face - and the "
                             "band they are measured from lands on the "
                             "centreline the sheet itself draws",
        },
        known_open={
            # F13's six come out 780, 2780, 4780, 6780, 7165, 10780. Five
            # of those are a 2000 mm grid and B35 draws the same plate on the
            # same grid, so 7165 is the odd one and 8780 is the station it
            # most likely belongs at. Recorded rather than corrected: there
            # is no reference for this sheet, and a grid is a pattern, not
            # evidence.
            #
            # F59 came off this list once the member's own face was allowed to
            # close an outline: both its instances now read, at 7170 and
            # 10785, and 7170 sits 5 mm past F13's 7165 the way every other
            # cleat on the sheet sits 5 mm past its own tick.
            #
            # And F13's odd one is closed. It now reads 8780 - the station
            # this note predicted from the grid - because it is read from the
            # row that has a tick at it instead of from the first row on the
            # sheet. F59's companion moved with it, 7170 to 8785, keeping the
            # same 5 mm. A prediction that the sheet then confirms is worth
            # more than the prediction was.
            "placement": "F46 is one instance short of its 5; F60 and SP4 "
                         "are UNRESOLVED_ALONG_MEMBER",
            # Found by recording this sheet. The schedule reader takes two rows
            # that are not parts: the column heading Pos, whose "designation"
            # is the heading PROFIEL, and the finish note "conservering:",
            # whose designation is the heading FINISH. Both come out typed
            # SECONDARY_MEMBER with no quantity and no length, and no other
            # sheet in this set does it - so it is a B26 reading fault, not a
            # convention.
            #
            # It used to drag the real member, B26 itself, out of MAIN_MEMBER
            # and into SECONDARY_MEMBER as well. That half is closed: the main
            # part is now identified from the envelope and the lengths and the
            # answer is recorded on the part, so the 11,570 mm IPE300 is typed
            # MAIN_MEMBER whatever the heading rows do. The phantom rows are
            # still read, and are still what this entry is for.
            "schedule": "two schedule heading rows are read as parts - 'Pos' "
                        "(PROFIEL) and 'conservering:' (FINISH)",
        }),

    # -- the VS21-0097 columns --------------------------------------------
    # The only sheets in reach that draw a third long view. Everything the
    # beam sheets above exercise happens on two views; these are where an
    # Onderaanzicht decides whether 28 of a column's 30 lugs are read at all.
    # Recorded here as well as scored in tools/assembly_check.py, because the
    # two ask different questions: that one measures how far the reading is
    # from the detailer's model, this one pins what the reader said so a
    # change arrives as a reviewable diff.
    "K324": Sheet(
        "merk", "Merk K324 - KOLOM.pdf",
        corroborated={
            # This sheet is here because it found the scale fault. Its solve
            # answered 0.268306 pt/mm where eight printed hole callouts and
            # the member's own 250 mm depth - measured 490 times over - all
            # say 0.267173. Four tenths of one percent, invisible on a 100 mm
            # cleat and 1.9 mm on a 460 mm plate, which is past the match
            # tolerance: P1319, P1320 and Pr1866, the three largest fittings
            # on the sheet, matched no outline at all and nine pieces sat on
            # the origin for want of a number in the fifth decimal place.
            "scale": "0.267173 pt/mm, which is what the hole callouts, the "
                     "member band and K352's own solve all say",
            "stubs": "P1317, P1318, P1320 and Pr1866 read 2910, 6030 and "
                     "9150 and P1319 2850, 5970 and 9090 - the same stations "
                     "K352 carries, every one of them within a millimetre of "
                     "the detailer's model",
            # The P1463 pair came off the known-open list with the view
            # box. Both angles are drawn in full in the Bovenaanzicht and in
            # the Onderaanzicht, as their own L cross-section, 70 x 70 - but
            # they hang 3 mm over the end of the column and the plan's box
            # stops 0.03 pt short of them, so every stroke of both was
            # thrown out of the pool before anything could be walked. The
            # elevation draws the pair on top of one another and sees one.
            "overhanging_angles": "P1463's two read 11618 at 160 mm either "
                                  "side of the column, which is where the "
                                  "detailer's own model has them",
            "every_piece": "all 62 of K324's pieces are placed within 25 mm "
                           "of the detailer's own model",
        },
        known_open={}),
    "K352": Sheet(
        "merk", "Merk K352 - KOLOM.pdf",
        corroborated={
            "underside": "P1468's 28 read stations are every one of them "
                         "exact against the detailer's model, in pairs 162.5 "
                         "mm either side of the column and 132.5 under it - "
                         "a 15 mm plate on the underside of a 250 section. "
                         "The Onderaanzicht draws all 28 and the elevation "
                         "shows 12 of them edge-on.",
            "cap": "P1323 seats on the member end at 11650, which is the "
                   "printed 11690 read from under the 20 mm base plate",
            # Pr1866's three and P1319's third came off the known-open list
            # with the hidden outlines: the elevation draws them dashed,
            # behind the stub detail in front of them, and nothing here
            # walked a dashed stroke. All seven new stations agree with the
            # detailer's model.
            "drawn_behind": "Pr1866 reads 2910, 6030 and 9150 and P1319's "
                            "third reads 2850, every one of them exact "
                            "against the detailer's model",
            # P1320's three and the last two P1468 came with the ink-change
            # walk: they are drawn partly behind the stub detail in front of
            # them, so neither the solid strokes nor the dashed ones close
            # their outline on their own.
            "across_an_ink_change": "P1320 reads 2910, 6030 and 9150 and all "
                                    "30 P1468 are now stationed",
            # And the rest came with the backtracking walk: P1322's pair,
            # P1253's six, P1318's third and P1454's second. P1322 is the
            # case that needed it - 262 mm of its side lies along the 310 mm
            # edge of the IPE300 bracket beside it, so the corner has two
            # ways out and a greedy chain takes the wrong one.
            "ambiguous_corners": "P1322 reads 5748 and 8892 and P1253 "
                                 "all six at 3320, 6440 and 9560",
            # The last two. P1463's pair is drawn in full in both of the
            # views that count pieces, as its own L cross-section, and hangs
            # 3 mm over the end of the column where the view's box stops.
            # P1321 is drawn against the side of the IPE300 bracket and
            # shares an edge with it: the walk went down the bracket's own
            # 310 mm edge, turned back up the plate's, round three sides of
            # the plate and on round the bracket, so the bracket closed with
            # the plate's edges spliced into it and the plate closed
            # nothing. An outline does not pass through the same corner
            # twice.
            "angles_over_the_end": "P1463's two read 11618 at 160 mm either "
                                   "side of the column, exact against the "
                                   "detailer's model",
            "shares_an_edge": "P1321 reads 2653.4 against a modelled 2653.4",
            "every_piece": "all 62 of K352's pieces are placed within 25 mm "
                           "of the detailer's own model",
        },
        known_open={}),
    "K323": Sheet(
        "merk", "Merk K323 - KOLOM.pdf",
        corroborated={
            "cleats": "27 of P1496's 29 and all 3 of P1497 are exact against "
                      "the detailer's model. The Bovenaanzicht and the "
                      "Onderaanzicht draw the same cleats - the sheet is one "
                      "picture seen twice - and the elevation's two rows are "
                      "what tells the top-face ones from the bottom-face "
                      "ones.",
            # P1308 was on the known-open list. It is drawn in full in the
            # elevation at the column base - 200 x 205 mm - but with three
            # sides only, the member's own top face closing the fourth, and
            # its near side split in two where the base plate lands on it.
            # Neither a rectangle of four matching edges nor two sides of
            # equal span could see it. Its mark could not rescue it either:
            # the box sits 33 pt left of where the elevation's geometry
            # begins, so it was in no view at all, though its leader lands on
            # the member.
            "base_plate_stiffener": "P1308 reads 100 mm, which is where the "
                                    "detailer's own model has it",
            # P1324 was on the known-open list, said to be drawn only in the
            # sections. It is not: the Bovenaanzicht and the Onderaanzicht
            # each draw three of them in full, and the elevation draws all
            # six on edge - every one of them dashed, because the plate is
            # packed under a UNP240 bracket and the member is in front of it.
            # The solid copy of its far edge stops either side of where the
            # bracket crosses; only the hidden outline runs the whole way
            # round. Nothing here walked a dashed stroke, so six pieces of
            # steel read as none.
            "packers_under_the_brackets": "P1324's six read 2880, 6000 and "
                                          "9120, two at each station, one on "
                                          "the upper face and one on the "
                                          "lower, within 0.1 mm of the "
                                          "detailer's own model",
            # The three stub plates were said here to be drawn only in the
            # sections. They are not: the elevation draws each in full, every
            # edge solid-dashed-solid, the ink changing where the plate goes
            # behind the column's faces and behind the bracket's flanges.
            # Neither pool closes such an outline alone. The third UNP240
            # stub came with them - its outline was said to be drawn over by
            # the zinkuitloop detail, and it closes too.
            "stub_plates": "P1328 reads 2886.2 against a modelled 2886.2, "
                           "P1329 6000.4 against 6000.0 and P1330 9075.8 "
                           "against 9075.4; all three UNP240 stubs now read, "
                           "at 2880, 6000 and 9120",
            "every_piece": "all 47 of K323's pieces are placed within 25 mm "
                           "of the detailer's own model - the 29 P1496 are "
                           "15 on the upper face and 14 on the lower, the "
                           "fifteenth lower position being a P1497",
        },
        # Nothing is left on the origin. The last P1496 was the one at 5760
        # on the lower row: P1329 covers the top 10 mm of its far side, so
        # that side is drawn solid for 50 mm and dashed again for 10, which
        # leaves a short run inside a long one both starting at the same
        # corner. The walk met two ways out and took the short one.
        known_open={}),
    "K345": Sheet(
        "merk", "Merk K345 - KOLOM.pdf",
        corroborated={
            # Three of the six UNP220 brackets were on the origin. The
            # elevation draws the pair at a station on top of one another
            # and can only count one; the two views that *do* count them
            # each draw both, 220 mm along the member by the channel's 80 mm
            # flange - and a 199 x 175.5 stiffener stands across the inner
            # edge of each, which the exporter deals with by not drawing
            # that edge. Three sides and two 9 mm stubs close nothing. The
            # stiffener's own outline is on the sheet, dashed, so the gap is
            # measured rather than assumed.
            "brackets": "Pr1904's six read 2905, 6008 and 9145, two at each "
                        "station, 175.5 mm either side of the column - "
                        "every one of them within 0.2 mm of the detailer's "
                        "own model except the middle pair, 17.3 mm short "
                        "where the sheet's own ordinate is",
            # And the band they are measured from. The Onderaanzicht prints
            # its last ordinate along the member's own near face, so the
            # veto that keeps a chain row out of a member band took the face
            # with it and the band came back 339 mm up the page. The two
            # views then disagreed about which face each bracket was on.
            "underside_band": "the Onderaanzicht's member band is the black "
                              "contour at its own faces, not the row the "
                              "navy ordinate line shares with one of them",
            "every_piece": "all 24 of K345's pieces are placed within 25 mm "
                           "of the detailer's own model",
        },
        known_open={}),
}


def dumps(obj) -> str:
    """JSON with every list of scalars kept on one line.

    The diff is what this file is for, and ``json.dumps(indent=2)`` spreads one
    hole's four numbers over six lines - so a sheet with two hundred holes
    becomes twelve hundred lines of brackets that nobody will read. One row per
    hole, per instance, per cut is the form a reviewer can actually scan.
    """
    def render(v, pad: str) -> str:
        inner = pad + "  "
        if isinstance(v, dict):
            if not v:
                return "{}"
            body = ",\n".join(f'{inner}{json.dumps(k, ensure_ascii=False)}: '
                              f'{render(x, inner)}' for k, x in v.items())
            return "{\n" + body + "\n" + pad + "}"
        if isinstance(v, (list, tuple)):
            if not v:
                return "[]"
            if all(x is None or isinstance(x, (str, int, float, bool)) for x in v):
                return json.dumps(list(v), ensure_ascii=False)
            body = ",\n".join(inner + render(x, inner) for x in v)
            return "[\n" + body + "\n" + pad + "]"
        return json.dumps(v, ensure_ascii=False)

    return render(obj, "") + "\n"


def drawing_for(pattern: str) -> Path | None:
    for root in SEARCH:
        try:
            hits = sorted(root.glob(pattern))
        except OSError:
            continue
        if hits:
            return hits[0]
    return None


def _r(v, places: int = 1):
    return None if v is None else round(float(v), places)


def _part_entry(part) -> dict:
    """One part, in the terms a reviewer would check it in."""
    f = part.features

    cuts = [
        {"end": c.end, "corner": c.corner, "face": c.face,
         # A chamfer and a radius are different operations in the shop, so a
         # reading that swaps one for the other has to fail here.
         "kind": c.kind, "radius_mm": _r(c.radius_mm),
         "along_mm": _r(c.along_mm), "across_mm": _r(c.across_mm)}
        for c in (f.corner_cuts or [])
    ]
    cuts.sort(key=lambda c: (c["face"] or "", c["end"], c["corner"],
                             c["along_mm"] or 0.0))

    # Position and face, not just a count. A count alone passes while every
    # hole slides down the member together, which is precisely the failure the
    # NC1 cross-check caught on B22.
    # An unplaced hole has no coordinate at all, and a null does not sort
    # against a float - so order on a key that treats "not read" as its own
    # value. Keeping those rows rather than dropping them is the point: a hole
    # the reader found but could not place is a fact about the sheet.
    holes = sorted(
        ([h.face or "?", _r(h.x_mm), _r(h.y_mm), _r(h.diameter_mm)]
         for h in (f.holes or [])),
        key=lambda h: (h[0], *(float("-inf") if v is None else v for v in h[1:])),
    )
    faces: dict[str, int] = {}
    for h in f.holes or []:
        faces[h.face or "?"] = faces.get(h.face or "?", 0) + 1

    ends = sorted(
        ({"end": e.end, "angle_deg": _r(e.angle_deg, 2),
          "x_at_centre": _r(e.x_at_centre)}
         for e in (f.end_cuts or [])),
        key=lambda e: (e["end"], e["x_at_centre"] or 0.0),
    )

    return {
        # The designation is the profile's, not the part's - it is what the
        # sheet prints beside the mark, and it is the field that says a
        # reading has changed shape rather than just moved.
        "designation": part.profile.designation if part.profile else None,
        "part_type": part.part_type,
        "quantity": part.quantity_per_assembly,
        "length_mm": _r(part.manufacturing_length_mm, 2),
        "holes": len(f.holes or []),
        "hole_faces": sorted(faces.items()),
        "hole_positions": holes,
        "contours": sorted(
            {c.contour_id.rsplit("-", 1)[-1]: len(c.points or [])
             for c in (f.contours or [])}.items()),
        "corner_cuts": cuts,
        "end_cuts": ends,
        "copes": len(f.cope_features or []),
        "notches": sorted(
            [n.edge, _r(n.start_mm), _r(n.length_mm), _r(n.depth_mm)]
            for n in (f.notch_features or [])),
        # Where each physical instance of this schedule row ended up. A plate
        # left at the origin reads as (0, 0, 0) here, which is what a collapsed
        # instance looks like and why the figures are recorded rather than the
        # count alone.
        "placement_status": part.placement_status,
        "instances": sorted(
            [_r(x), _r(y), _r(z)] for (x, y, z) in (part.instance_placements or [])
        ),
    }


def _assemblies(sheet_id: str, pdf: Path, family: str):
    """The assemblies on the sheet, whichever front door reads this family."""
    import pymupdf

    if family == "eltel":
        from src import eltel_sheet

        assembly, _report = eltel_sheet.build(pymupdf.open(pdf)[0], sheet_id)
        return [assembly]

    if family == "merk":
        from src.pipeline import run

        project, _diag = run(pdf, schema="IFC2X3")
        return [a for sh in project.sheets for a in sh.assemblies]

    raise ValueError(f"unknown drawing family {family!r}")


def read(sheet_id: str, pdf: Path, sheet: Sheet | None = None) -> dict:
    sheet = sheet or SHEETS[sheet_id]
    assemblies = _assemblies(sheet_id, pdf, sheet.family)

    parts: dict[str, dict] = {}
    for assembly in assemblies:
        for part in assembly.parts:
            entry = _part_entry(part)
            # A mark can appear twice on one sheet; keep the richer reading
            # rather than letting the second overwrite the first.
            prev = parts.get(part.part_mark)
            if prev is None or _richness(entry) > _richness(prev):
                parts[part.part_mark] = entry

    out = {
        "schema": SCHEMA,
        "sheet": sheet_id,
        "family": sheet.family,
        "source": pdf.name,
        "source_sha256": hashlib.sha256(pdf.read_bytes()).hexdigest(),
        "totals": {
            "parts": len(parts),
            "holes": sum(p["holes"] for p in parts.values()),
            "outlines": sum(1 for p in parts.values() if p["contours"]),
            "corner_cuts": sum(len(p["corner_cuts"]) for p in parts.values()),
            "end_cuts": sum(len(p["end_cuts"]) for p in parts.values()),
            "notches": sum(len(p["notches"]) for p in parts.values()),
            "instances": sum(len(p["instances"]) for p in parts.values()),
            # Instances with nowhere to go, not parts with an unresolved
            # status. Those were the same number until a pass could place
            # some of a part's instances and not the rest: a PARTIAL plate
            # has real gaps in it and counting the status recorded none of
            # them, so C10 read "every part is now placed" while two of
            # F7's three were still sitting on the datum.
            # An instance with nowhere to go - which is not the same as an
            # instance at nought. The main member sits at nought because it
            # IS the datum, and so does a lone plate on a sheet of its own:
            # both are the reader asserting a position, and counting them
            # made every single-part sheet declare a fault it does not have.
            # So a zero counts only where the reader has not claimed it.
            #
            # Counting the *status* instead, as this did, stopped working
            # when a pass could place some of a part's instances and pad the
            # rest: the part is then PARTIAL and its gaps went unrecorded,
            # so C10 read "every part is now placed" while two of F7's three
            # were still on the datum.
            "unresolved_placements": sum(
                1 for p in parts.values()
                if p["part_type"] != "MAIN_MEMBER"
                and not str(p["placement_status"]).startswith("VALIDATED")
                for i in p["instances"] if not i or abs(float(i[0])) <= 1e-9),
        },
        # The envelope the sheet itself states, kept beside the parts that have
        # to add up to it.
        "assemblies": sorted(
            {a.assembly_mark: {"quantity": a.quantity,
                               "overall_length_mm": _r(a.overall_length_mm, 2),
                               "parts": len(a.parts)}
             for a in assemblies}.items()),
        "parts": dict(sorted(parts.items())),
    }
    if sheet.corroborated:
        out["corroborated"] = sheet.corroborated
    if sheet.known_open:
        out["known_open"] = sheet.known_open
    return out


def _richness(entry: dict) -> tuple:
    return (len(entry["corner_cuts"]), entry["holes"], len(entry["contours"]),
            len(entry["instances"]))


def _near(a, b, tol: float) -> bool:
    if a is None or b is None:
        return a is b
    return abs(float(a) - float(b)) <= tol


def _coords(label: str, want: list, got: list, tol: float, cap: int = 3) -> list[str]:
    """Compare two lists of rounded coordinates, reporting at most ``cap``.

    A rule change that shifts a datum moves every hole on the sheet at once.
    Printing two hundred near-identical lines buries the one fact a reviewer
    needs, which is how many moved and by roughly how much.
    """
    if len(want) != len(got):
        return [f"{label}: expected {len(want)}, read {len(got)}"]
    bad = [(w, g) for w, g in zip(want, got)
           if not all(_near(a, b, tol) if isinstance(a, (int, float)) or a is None
                      else a == b
                      for a, b in zip(w, g))]
    if not bad:
        return []
    out = [f"{label}: {len(bad)} of {len(want)} differ by more than {tol} mm"]
    for w, g in bad[:cap]:
        out.append(f"    expected {w}, read {g}")
    if len(bad) > cap:
        out.append(f"    ... and {len(bad) - cap} more")
    return out


def differences(want: dict, got: dict, tol_mm: float = 0.3) -> list[str]:
    """Where the two readings part company, in words a reviewer can act on."""
    out: list[str] = []
    if want.get("source_sha256") != got.get("source_sha256"):
        return ["the drawing itself has changed, so the expectations do not "
                "apply to it - regenerate them and review the diff"]
    if want.get("schema") != got.get("schema"):
        return [f"recorded in {want.get('schema')}, this tool writes "
                f"{got.get('schema')} - regenerate them"]

    for key, a in want["totals"].items():
        b = got["totals"].get(key)
        if a != b:
            out.append(f"totals.{key}: expected {a}, read {b}")

    wa = {m: v for m, v in want.get("assemblies") or []}
    ga = {m: v for m, v in got.get("assemblies") or []}
    for mark, a in wa.items():
        b = ga.get(mark)
        if b is None:
            out.append(f"assembly {mark}: the reader no longer finds it")
            continue
        if a.get("quantity") != b.get("quantity") or a.get("parts") != b.get("parts"):
            out.append(f"assembly {mark}: expected {a}, read {b}")
        elif not _near(a.get("overall_length_mm"), b.get("overall_length_mm"), tol_mm):
            out.append(f"assembly {mark}.overall_length_mm: expected "
                       f"{a['overall_length_mm']}, read {b['overall_length_mm']}")

    for mark, a in want["parts"].items():
        b = got["parts"].get(mark)
        if b is None:
            out.append(f"{mark}: the reader no longer finds this part")
            continue
        for key in ("designation", "part_type", "quantity", "holes", "copes",
                    "placement_status"):
            if a.get(key) != b.get(key):
                out.append(f"{mark}.{key}: expected {a.get(key)!r}, read {b.get(key)!r}")
        for key in ("contours", "hole_faces", "notches"):
            av = [list(x) for x in a.get(key) or []]
            bv = [list(x) for x in b.get(key) or []]
            if av != bv:
                out.append(f"{mark}.{key}: expected {av!r}, read {bv!r}")
        if not _near(a.get("length_mm"), b.get("length_mm"), tol_mm):
            out.append(f"{mark}.length_mm: expected {a.get('length_mm')}, "
                       f"read {b.get('length_mm')} (over {tol_mm} mm)")

        out += _coords(f"{mark}.hole_positions",
                       a.get("hole_positions") or [], b.get("hole_positions") or [],
                       tol_mm)
        out += _coords(f"{mark}.instances",
                       a.get("instances") or [], b.get("instances") or [], tol_mm)

        ca, cb = a.get("corner_cuts") or [], b.get("corner_cuts") or []
        if len(ca) != len(cb):
            out.append(f"{mark}: expected {len(ca)} corner cuts, read {len(cb)}")
        else:
            for x, y in zip(ca, cb):
                for key in ("end", "corner", "face", "kind"):
                    if x[key] != y[key]:
                        out.append(f"{mark} cut {key}: expected {x[key]}, read {y[key]}")
                for key in ("along_mm", "across_mm", "radius_mm"):
                    if not _near(x[key], y[key], tol_mm):
                        out.append(f"{mark} cut {key}: expected {x[key]}, "
                                   f"read {y[key]} (over {tol_mm} mm)")

        ea, eb = a.get("end_cuts") or [], b.get("end_cuts") or []
        if len(ea) != len(eb):
            out.append(f"{mark}: expected {len(ea)} end cuts, read {len(eb)}")
        else:
            for x, y in zip(ea, eb):
                if x["end"] != y["end"]:
                    out.append(f"{mark} end cut: expected {x['end']}, read {y['end']}")
                if not _near(x["angle_deg"], y["angle_deg"], 0.05):
                    out.append(f"{mark} end cut angle_deg: expected "
                               f"{x['angle_deg']}, read {y['angle_deg']}")
                if not _near(x["x_at_centre"], y["x_at_centre"], tol_mm):
                    out.append(f"{mark} end cut x_at_centre: expected "
                               f"{x['x_at_centre']}, read {y['x_at_centre']}")

    for mark in got["parts"]:
        if mark not in want["parts"]:
            out.append(f"{mark}: a part the expectations do not know about")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("sheets", nargs="*", metavar="SHEET",
                    help="sheet ids to act on (default: all of them)")
    ap.add_argument("--update", action="store_true",
                    help="rewrite the expectation files from the current reader")
    ap.add_argument("--check", action="store_true", help="compare and report")
    args = ap.parse_args(argv)
    if not (args.update or args.check):
        args.check = True

    wanted = args.sheets or list(SHEETS)
    unknown = [s for s in wanted if s not in SHEETS]
    if unknown:
        print(f"unknown sheet(s): {', '.join(unknown)}")
        print(f"known: {', '.join(SHEETS)}")
        return 2

    DIR.mkdir(parents=True, exist_ok=True)
    bad = 0
    for sheet_id in wanted:
        sheet = SHEETS[sheet_id]
        pdf = drawing_for(sheet.pattern)
        if pdf is None:
            print(f"{sheet_id}: drawing not found ({sheet.pattern}) - skipped")
            continue
        got = read(sheet_id, pdf, sheet)
        path = DIR / f"{sheet_id}.json"
        if args.update:
            path.write_text(dumps(got), encoding="utf-8")
            t = got["totals"]
            print(f"{sheet_id:9} wrote {path.name:16} {t['parts']:3} parts, "
                  f"{t['holes']:4} holes, {t['outlines']:3} outlines, "
                  f"{t['instances']:3} instances, {t['corner_cuts']} corner cuts, "
                  f"{t['end_cuts']} end cuts")
            continue
        if not path.is_file():
            print(f"{sheet_id}: no expectations yet - run with --update")
            bad += 1
            continue
        want = json.loads(path.read_text(encoding="utf-8"))
        diffs = differences(want, got)
        if diffs:
            bad += 1
            print(f"{sheet_id}: {len(diffs)} difference(s)")
            for d in diffs:
                print(f"    {d}")
        else:
            print(f"{sheet_id}: matches")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
