"""Read the assembly drawing, then hold it against the fabricator's own IFC.

    py tools/assembly_check.py                 score every assembly drawing
    py tools/assembly_check.py --detail K323   one assembly, part by part

**The IFC is the check and never the source.** Nothing read from it is fed
back into the model - not a profile, not a length, not a placement. The
reader reads the drawing, this holds the result against what the detailer
modelled, and the gap is the score. Same rule as ``tools/nc1_compare.py``,
for the same reason: a score that reads its own answer measures nothing.

Three questions are asked, in the order they matter:

    inventory      which distinct parts the assembly is made of
    multiplicity   how many of each
    placement      where each one sits, in assembly-local millimetres

They are separate because they fail separately. A reader can name every part
on the sheet and still have no idea where any of them goes, and that reading
is worth something - a cutting list - while being useless for a model. The
old habit of quoting one number hides exactly that.

What is *not* counted, and why:

  * a child that names no section. Bolts, nuts and washers are site fixings,
    not fabricated parts, and no drawing reader is asked to produce them.

    This was keyed on ``IfcDiscreteAccessory`` and that was wrong, badly so.
    Tekla writes a *cleat* as a discrete accessory too: every one of the 183
    accessories in the Kolumns export is a "Support section" carrying a real
    designation - 96 of them ``L60/10``, the rest plate - and there is not a
    single bolt among them. Excluding the class deleted 32 angles from K323's
    reference, which is two thirds of that column's steel, and then scored a
    reader against what was left. Every figure this harness printed while it
    did that understated the reference and flattered the reading.

    So the question asked is what the child *is*, not which class it was
    written as: a part names a section or a plate, and a fixing does not.
  * the difference between where a part is inserted and where its steel
    starts. Neither model's insertion points are compared any more, because
    they are detailing conventions and not positions: Tekla inserts an
    ``L60/10`` 20 mm along itself and a ``PL15*150`` at the far end of its
    own 240 mm run, while the writer here anchors a swept thickness at its
    near face. Comparing those printed eight K324 fittings as 119 to 142 mm
    out when every one of them had been read to within two millimetres.

    So both sides report the middle of their own steel. The reference's is
    measured - its solids are tessellated, see ``_steel`` - and the
    reader's is taken from the frame the writer builds in, see
    ``mine_station``. A part whose solid will not tessellate falls back to
    its insertion point and is flagged in the report rather than mixed in.

  * instances, in the inventory count. The IFC lists six identical cleats as
    six children; the drawing schedules them once with a quantity. Those are
    the same assembly written two ways, so the inventory compares *types* and
    the multiplicity check compares the counts.

Pairing is by the drawing's own file name, never by assembly mark. Two of
these assemblies carry the tag ``K323`` - different columns, same mark - and
matching on the mark would quietly score one drawing against the other's
steel.
"""

from __future__ import annotations

import argparse
import collections
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

#: Default corpus. Both are the detailer's own output, held as evidence.
IFC = Path(r"C:\TeklaStructuresModels\VS21-0097 Nieuwbouw Engineering Center"
           r"\VS21-0097 Nieuwbouw Engineering Center\IFC"
           r"\Kolumns IFC2x3 export.ifc")
PDFS = Path(r"C:\TeklaStructuresModels\VS21-0097 Nieuwbouw Engineering Center"
            r"\VS21-0097 Nieuwbouw Engineering Center\PlotFiles")

#: How far apart two lengths may be and still be the same part. The sheets
#: print to the millimetre and a chain of printed segments carries that
#: rounding, so anything tighter measures the printing, not the reading.
LENGTH_TOL_MM = 2.0

#: How far a part may sit from where the detailer put it. Generous on
#: purpose: the question at this stage is whether a part is placed at all,
#: not whether it is placed to the tenth.
PLACE_TOL_MM = 25.0

#: Tekla writes the section into the IFC entity's Description, not its
#: ObjectType, and the part mark only onto the main piece. Fittings carry a
#: GUID in Tag, so a fitting cannot be matched by mark - only by what it is.
_PLATE = re.compile(r"^(?:PL|PLT|FL)\s*(\d+(?:\.\d+)?)\s*[*xX]\s*(\d+(?:\.\d+)?)$")


def _num(v: float) -> str:
    """A dimension as the drawing would print it - no trailing zeros."""
    return f"{v:g}"


def normalise(code: str | None) -> str:
    """One spelling for one section.

    The reader says ``PLT20*500`` where Tekla says ``PL20*500``; both name a
    20 mm plate 500 wide. Nothing else about the code is touched, because a
    normaliser that is clever enough to rewrite a section family is clever
    enough to make two different parts look alike.
    """
    if not code:
        return ""
    text = str(code).strip().upper().replace(" ", "")
    m = _PLATE.match(text)
    if m:
        return f"PL{_num(float(m.group(1)))}*{_num(float(m.group(2)))}"
    return text


# --------------------------------------------------------------------------
# the detailer's model


def _quantities(model, part) -> dict:
    out = {}
    for rel in model.get_inverse(part):
        if not rel.is_a("IfcRelDefinesByProperties"):
            continue
        if part not in rel.RelatedObjects:
            continue
        pset = rel.RelatingPropertyDefinition
        if pset.is_a("IfcPropertySet") and pset.Name == "Tekla Quantity":
            for p in pset.HasProperties:
                if p.is_a("IfcPropertySingleValue") and p.NominalValue:
                    out[p.Name] = p.NominalValue.wrappedValue
    return out


_GEOM = None


def _settings():
    """Tessellation settings, deliberately left alone.

    ``use-world-coords`` looks like exactly what is wanted here and is the
    reason this comparison did not exist for a day: with it set,
    ``create_shape`` returns an empty mesh for every child in this export,
    so the measured path silently fell back to the insertion point and the
    whole thing was reverted as unusable. Merely importing
    ``ifcopenshell.util.placement`` does the same. Neither is done; the
    transform is taken off the shape and applied here.
    """
    global _GEOM
    if _GEOM is None:
        import ifcopenshell.geom

        _GEOM = ifcopenshell.geom.settings()
    return _GEOM


def _steel(part) -> list[tuple[float, float]] | None:
    """Where the part's material actually is, per axis, in millimetres.

    The thing worth comparing. A placement origin is a detailer's convention
    and not a position: Tekla inserts a ``PL15*150`` at the far end of its
    own 240 mm run and an ``L60/10`` 20 mm along itself, and on K324 that
    made eight fittings the reader had read to within half a millimetre
    print as 119 to 142 mm out. Nothing was wrong with any of those
    readings; the ruler was wrong.

    So the solid is tessellated and its extent taken. ``create_shape``
    returns vertices in the part's own frame and in metres, and
    ``shape.transformation.matrix`` carries it into the file's frame - with
    a translation also in metres, which has to be scaled with everything
    else. Mixing millimetre vertices with a metre offset collapses every
    child onto the origin, and a model with no spread in it looks like a
    reading failure rather than a unit slip.

    Returns None where the kernel gives nothing back, and the caller falls
    back to the insertion point and says in the report that it did.
    """
    if getattr(part, "Representation", None) is None:
        return None
    try:
        import ifcopenshell.geom

        shape = ifcopenshell.geom.create_shape(_settings(), part)
        v, m = shape.geometry.verts, shape.transformation.matrix
    except Exception:                                          # noqa: BLE001
        return None
    if not v:
        return None
    lo = [float("inf")] * 3
    hi = [float("-inf")] * 3
    for i in range(0, len(v), 3):
        x, y, z = v[i] * 1000.0, v[i + 1] * 1000.0, v[i + 2] * 1000.0
        for j in range(3):
            p = m[j] * x + m[4 + j] * y + m[8 + j] * z + m[12 + j] * 1000.0
            lo[j] = min(lo[j], p)
            hi[j] = max(hi[j], p)
    return [(lo[j], hi[j]) for j in range(3)]


def _origin(part) -> tuple[float, float, float]:
    """Where the detailer inserted the part - the fallback, not the measure.

    Used only for a child whose solid cannot be tessellated. It is a
    convention rather than a position (see ``_steel``), so a part scored
    this way is marked in the report as unmeasured rather than quietly
    mixed in with the rest.
    """
    place = getattr(part, "ObjectPlacement", None)
    if place is None or not place.is_a("IfcLocalPlacement"):
        return (0.0, 0.0, 0.0)
    x = y = z = 0.0
    while place is not None and place.is_a("IfcLocalPlacement"):
        rel = place.RelativePlacement
        if rel is not None and rel.Location is not None:
            cx, cy, cz = (list(rel.Location.Coordinates) + [0.0, 0.0, 0.0])[:3]
            x, y, z = x + cx, y + cy, z + cz
        place = place.PlacementRelTo
    return (x, y, z)


def _is_fabricated(child) -> bool:
    """Is this child a piece of steel somebody has to make?

    Answered from what it says it is, never from the class it was written as.
    Tekla writes cleats as ``IfcDiscreteAccessory`` alongside any real
    fixings, so the class says nothing: in the Kolumns export every one of
    the 183 accessories is a "Support section" naming a profile or a plate,
    and excluding the class threw 96 angles out of the reference.

    A fabricated part carries a section in its Description - ``L60/10``,
    ``PL15*185``, ``KK250/8``. A bolt does not.
    """
    return bool(normalise(getattr(child, "Description", None)))


def modelled(path: Path) -> dict[str, list[dict]]:
    """Every fabricated part of every assembly, keyed by assembly mark.

    An assembly mark can name more than one assembly - the detailer reuses a
    mark for identical steel - so the value is a list, one entry per
    assembly, and the caller decides what to do about it.
    """
    import ifcopenshell

    model = ifcopenshell.open(str(path))
    out: dict[str, list[dict]] = collections.defaultdict(list)
    for asm in model.by_type("IfcElementAssembly"):
        kids = [o for r in model.get_inverse(asm)
                if r.is_a("IfcRelAggregates") and r.RelatingObject == asm
                for o in r.RelatedObjects]
        fixings = [k for k in kids if not _is_fabricated(k)]
        parts = []
        for k in kids:
            if not _is_fabricated(k):
                continue
            q = _quantities(model, k)
            parts.append({
                "code": normalise(k.Description),
                "raw_code": k.Description,
                "role": k.Name,
                "mark": k.Tag,
                "length_mm": float(q.get("Length") or 0.0),
                "weight_kg": float(q.get("Weight") or 0.0),
                "origin": _origin(k),
                "span": _steel(k),
            })
        # The main piece is the one the detailer marked - every fitting
        # carries a GUID instead. Positions are reported against it, so a
        # part's station means the same thing on every sheet.
        main = next((p for p in parts if p["role"] == "main piece"), None)
        # The datum is where the main member's steel starts, which is also
        # where the reader's own member starts - so the two models are being
        # measured from the same physical point rather than from two
        # detailing conventions that happen to be 20 mm apart.
        if main and main.get("span"):
            datum = tuple(lo for lo, _hi in main["span"])
        else:
            datum = main["origin"] if main else (0.0, 0.0, 0.0)
        for p in parts:
            if p.get("span"):
                here = tuple((lo + hi) / 2.0 for lo, hi in p["span"])
                p["measured"] = True
            else:
                here = p["origin"]
                p["measured"] = False
            p["local"] = tuple(round(a - b, 1) for a, b in zip(here, datum))
        out[str(asm.Tag)].append({
            "id": asm.id(), "parts": parts, "fixings": len(fixings),
            "main": main["mark"] if main else None,
        })
    return dict(out)


def _types(parts: list[dict]) -> dict[tuple, list[dict]]:
    """Distinct parts, each with its instances. Length rounded to the mm."""
    out: dict[tuple, list[dict]] = collections.defaultdict(list)
    for p in parts:
        out[(p["code"], round(p["length_mm"]))].append(p)
    return dict(out)


def one_truth(entries: list[dict]) -> tuple[dict, str | None]:
    """One assembly's worth of steel, and a note if the mark is shared.

    Where a mark names several assemblies they are compared before anything
    is scored. Identical steel is one truth and worth saying so; different
    steel under one mark is not something to average, so the first is used
    and the difference is reported rather than buried.
    """
    if len(entries) == 1:
        return entries[0], None
    shapes = {tuple(sorted(collections.Counter(
        (p["code"], round(p["length_mm"])) for p in e["parts"]).items()))
        for e in entries}
    ids = ", ".join(f"#{e['id']}" for e in entries)
    if len(shapes) == 1:
        return entries[0], (f"the mark names {len(entries)} assemblies "
                            f"({ids}) and they hold the same steel")
    return entries[0], (f"the mark names {len(entries)} assemblies ({ids}) "
                        f"holding DIFFERENT steel - scored against the first")


# --------------------------------------------------------------------------
# what the reader got


def reading_of(pdf: Path) -> tuple[list[dict], str | None]:
    """Every part the reader found on the sheet, flattened."""
    from src.read_drawing import read

    try:
        got = read(pdf)
    except Exception as exc:                                # noqa: BLE001
        return [], f"{type(exc).__name__}: {exc}"
    parts = []
    for sheet in got.project.sheets:
        for asm in sheet.assemblies:
            for p in asm.parts:
                code = p.profile.designation if p.profile else None
                parts.append({
                    "code": normalise(code),
                    "raw_code": code,
                    "mark": p.part_mark,
                    "length_mm": float(p.manufacturing_length_mm or 0.0),
                    "placements": list(p.instance_placements),
                    "placement_status": p.placement_status,
                    "part_type": p.part_type,
                    # What the writer sweeps to make the solid, and the frame
                    # it sweeps it in. Both are needed to turn a placement
                    # point into the middle of a piece of steel - see
                    # ``mine_station``.
                    "swept_mm": float(
                        (p.thickness_mm if p.part_type == "PLATE"
                         else p.manufacturing_length_mm) or 0.0),
                    "axes": list(p.instance_axes or []),
                })
    return parts, None


# --------------------------------------------------------------------------
# the score


def _placed(xyz) -> bool:
    """Whether the reader said where along the member this part goes.

    Every fitting on a column is somewhere other than the column's own
    origin, so an exact zero is the reader saying it does not know rather
    than the reader saying nought.

    The reader works member-local with **x along the length**, and only that
    coordinate places a fitting. The other two say where it sits across the
    section: a plate centred on a web is the same unknown with a crossways
    offset written on it. Scoring the triple counted fourteen of those as
    answers and reported them as fourteen wrong positions - which read as a
    reader that had got worse, when what it had actually learnt was the shape
    of the column it was reading them off.
    """
    return abs(float(xyz[0])) > 1e-6


def member_axis(parts: list[dict]) -> int:
    """Which of the model's axes runs along the member.

    The reader works in member-local millimetres with x along the length;
    the detailer works in the building's frame, where a column's length runs
    up z and a beam's along x or y. Comparing the two as raw triples asks
    whether a column is a beam, and answers no every time - which is how a
    placement that was right to ten millimetres scored as a miss.

    The axis is taken from the steel rather than assumed: fittings are
    distributed along the member and barely at all across it, so the axis
    their positions spread furthest along is the one the member runs down.
    """
    spreads = []
    for i in range(3):
        values = [p["local"][i] for p in parts]
        spreads.append(max(values) - min(values) if values else 0.0)
    return spreads.index(max(spreads))


def station_of(part: dict, axis: int) -> float:
    """The middle of the reference part's steel, along the member."""
    return float(part["local"][axis])


def mine_station(part: dict, i: int, xyz) -> float:
    """The middle of the reader's steel, along the member.

    The writer does not anchor every part the same way, and it has a reason
    not to: it sweeps the solid *from* the placement point along one axis and
    centres the profile *on* it across the other two. So where the swept
    dimension runs along the member - an end plate, a base plate, a cap, a
    plate placed at a section station - the placement is the near face and
    half the sweep still has to be added. Where it does not, the placement is
    already the middle.

    That is the whole of the correction, and it is the writer's own rule
    rather than a fudge: it is read off the instance's frame, which the
    writer uses to build the solid, not guessed from the part's kind.
    """
    x = float(xyz[0])
    axes = part.get("axes") or []
    frame = axes[i] if i < len(axes) else ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
    swept_along_member = abs(float(frame[0][0])) > 0.5
    return x + float(part.get("swept_mm") or 0.0) / 2.0 if swept_along_member else x


def score(pdf: Path, truth: dict) -> dict:
    mine, error = reading_of(pdf)
    if error:
        return {"error": error}
    theirs = _types(truth["parts"])
    ours = _types(mine)

    matched, missed, invented = [], [], []
    taken = set()
    for key, group in sorted(ours.items(), key=lambda kv: -kv[1][0]["length_mm"]):
        hit = None
        if key in theirs:
            hit = key
        else:                       # same section, length within the rounding
            for other in theirs:
                if other in taken or other[0] != key[0]:
                    continue
                if abs(other[1] - key[1]) <= LENGTH_TOL_MM:
                    hit = other
                    break
        if hit is None:
            invented.append((key, group))
            continue
        taken.add(hit)
        matched.append((key, group, theirs[hit]))
    for key, group in theirs.items():
        if key not in taken:
            missed.append((key, group))

    axis = member_axis(truth["parts"])
    main_mark = truth.get("main")
    instances_right = instances_seen = 0
    placed_right = placed_seen = unplaced = wrong = 0
    stations: list[dict] = []
    for key, group, truth_group in matched:
        ours_n = sum(max(len(p["placements"]), 0) for p in group) or 0
        # The main piece IS the datum: it sits at nought in both models by
        # definition, so scoring it would be marking the reader's own origin
        # against itself. Counted in the inventory, left out of placement.
        is_main = any(t["mark"] == main_mark for t in truth_group)
        instances_seen += len(truth_group)
        instances_right += min(ours_n, len(truth_group))
        if is_main:
            continue
        for p in group:
            for i, xyz in enumerate(p["placements"]):
                placed_seen += 1
                if not _placed(xyz):
                    unplaced += 1
                    continue
                # Along the member only. Across it and through it are a
                # separate question, and the drawings answer them from the
                # sections rather than from the length chain.
                mine = mine_station(p, i, xyz)
                off, near = min(
                    ((abs(mine - station_of(t, axis)), station_of(t, axis))
                     for t in truth_group), default=(float("inf"), None))
                hit = off <= PLACE_TOL_MM
                placed_right += int(hit)
                wrong += int(not hit)
                stations.append({"code": key[0], "mark": p["mark"],
                                 "mine": round(mine, 1),
                                 "theirs": near, "off": round(off, 1),
                                 "hit": hit})

    return {
        "matched": matched, "missed": missed, "invented": invented,
        "types_theirs": len(theirs), "types_mine": len(ours),
        "parts_theirs": len(truth["parts"]), "fixings": truth["fixings"],
        "instances_right": instances_right, "instances_seen": instances_seen,
        "placed_right": placed_right, "placed_seen": placed_seen,
        "unplaced": unplaced, "wrong": wrong, "stations": stations,
        "axis": "xyz"[axis],
    }


def mark_of(pdf: Path) -> str:
    return pdf.stem.replace("Merk", "").split("-")[0].strip().upper()


def report(mark: str, got: dict, note: str | None, verbose: bool) -> None:
    if "error" in got:
        print(f"\n{mark:<8} the reader raised {got['error']}")
        return
    print(f"\n{mark:<8} {got['types_theirs']} distinct parts modelled "
          f"({got['parts_theirs']} pieces"
          + (f", {got['fixings']} fixings not counted" if got["fixings"] else "") + ")")
    if note:
        print(f"         note: {note}")
    found = len(got["matched"])
    print(f"         inventory     {found}/{got['types_theirs']} found"
          + (f", {len(got['invented'])} claimed that are not there"
             if got["invented"] else ""))
    if got["instances_seen"]:
        print(f"         multiplicity  {got['instances_right']}/"
              f"{got['instances_seen']} pieces accounted for")
    print(f"         placement     {got['placed_right']}/{got['placed_seen']}"
          f" put within {PLACE_TOL_MM:g} mm along the member"
          + (f"  ({got['unplaced']} still on the origin"
             + (f", {got['wrong']} elsewhere" if got["wrong"] else "") + ")"
             if got["unplaced"] or got["wrong"] else ""))
    if verbose:
        for s in got.get("stations", []):
            flag = "ok  " if s["hit"] else "OFF "
            print(f"            {flag} {s['mark']:<8} {s['code']:<14} "
                  f"read {s['mine']:>9} mm, modelled {s['theirs']:>9} mm"
                  f"   ({s['off']:g} mm out)")
    if verbose:
        for key, group, truth_group in got["matched"]:
            marks = "/".join(p["mark"] for p in group)
            n_ours = sum(len(p["placements"]) for p in group)
            print(f"            ok   {key[0]:<16} {key[1]:>6} mm   "
                  f"x{n_ours} read / x{len(truth_group)} modelled   {marks}")
        for key, group in got["missed"]:
            print(f"            MISS {key[0]:<16} {key[1]:>6} mm   "
                  f"x{len(group)} modelled, the reader never named it")
        for key, group in got["invented"]:
            marks = "/".join(p["mark"] for p in group)
            print(f"            ??   {key[0]:<16} {key[1]:>6} mm   "
                  f"read as {marks}, no such part in the model")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ifc", type=Path, default=IFC)
    ap.add_argument("--pdfs", type=Path, default=PDFS)
    ap.add_argument("--detail", help="one assembly mark, part by part")
    args = ap.parse_args(argv)

    if not args.ifc.exists():
        print(f"no IFC at {args.ifc}")
        return 2
    truths = modelled(args.ifc)

    sheets = sorted(args.pdfs.glob("*.pdf"))
    if args.detail:
        sheets = [p for p in sheets if mark_of(p) == args.detail.upper()]
        if not sheets:
            print(f"no drawing for {args.detail}")
            return 2

    print("Assembly drawings read, against the detailer's own IFC")
    print(f"  {args.ifc.name}\n")
    totals = collections.Counter()
    scored = 0
    for pdf in sheets:
        mark = mark_of(pdf)
        entries = truths.get(mark)
        if not entries:
            print(f"\n{mark:<8} no assembly of this mark in the IFC - not scored")
            continue
        truth, note = one_truth(entries)
        got = score(pdf, truth)
        report(mark, got, note, verbose=bool(args.detail))
        if "error" in got:
            continue
        scored += 1
        totals["types_theirs"] += got["types_theirs"]
        totals["found"] += len(got["matched"])
        totals["invented"] += len(got["invented"])
        totals["instances_seen"] += got["instances_seen"]
        totals["instances_right"] += got["instances_right"]
        totals["placed_right"] += got["placed_right"]
        totals["placed_seen"] += got["placed_seen"]
        totals["unplaced"] += got["unplaced"]
        totals["wrong"] += got["wrong"]

    if scored and not args.detail:
        print(f"\n\n{scored} assemblies scored")
        print(f"  inventory     {totals['found']}/{totals['types_theirs']} "
              f"distinct parts found "
              f"({100 * totals['found'] / max(totals['types_theirs'], 1):.1f}%)"
              f", {totals['invented']} claimed that are not modelled")
        print(f"  multiplicity  {totals['instances_right']}/"
              f"{totals['instances_seen']} pieces accounted for "
              f"({100 * totals['instances_right'] / max(totals['instances_seen'], 1):.1f}%)")
        # Of the pieces the reader built, how many it put in the right place.
        # The denominator is what it had to place, not what the model holds -
        # a piece never built cannot be mis-placed, and counting it here would
        # charge the same gap to two different scores.
        print(f"  placement     {totals['placed_right']}/"
              f"{totals['placed_seen']} placed within {PLACE_TOL_MM:g} mm "
              f"({100 * totals['placed_right'] / max(totals['placed_seen'], 1):.1f}%)"
              f", {totals['unplaced']} left on the assembly origin"
              + (f", {totals['wrong']} put somewhere else"
                 if totals["wrong"] else ""))
    print("\nNothing was written, and nothing was taken from the IFC.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
