"""Which numbers on a sheet are marks, and which are assemblies.

A drawing office's marking is a convention, not a fact of the trade. The
fabricator said so plainly about this one - three digits for an assembly, four
for a part, a part being its assembly with a leading ``1`` - and added that it
is a trend they follow rather than a rule to rely on.

So the convention is **stated by a reviewer and validated against the sheet**.
It lives in ``rules/marks/<issuer>.yaml`` where it can be read, and nothing here
applies it until :func:`validate` has checked it holds. A convention that does
not hold is reported and refused; applied anyway it would rename every part on
the sheet with confident nonsense.

The alternative - deriving it from the balloon geometry - was tried and does not
work on this issuer: every mark, assembly and part alike, is enclosed by a plain
rectangle, so the enclosure discriminates nothing. What does discriminate is the
text size, and that is in the rule file as the first filter.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

_DIR = Path(__file__).resolve().parent.parent / "rules" / "marks"


@dataclass
class MarkConvention:
    """What a reviewer said, and nothing more."""

    issuer: str
    assembly_digits: int
    assembly_height: tuple[float, float]
    part_digits: int
    part_height: tuple[float, float]
    prefix: str | None = None
    example: dict = field(default_factory=dict)
    min_width_over_height: float = 1.5

    @classmethod
    def load(cls, issuer: str) -> "MarkConvention | None":
        path = _DIR / f"{issuer}.yaml"
        if not path.is_file():
            return None
        d = yaml.safe_load(path.read_text(encoding="utf-8"))
        rel = d.get("related") or {}
        return cls(
            issuer=d.get("issuer", issuer),
            assembly_digits=int(d["assembly_mark"]["digits"]),
            assembly_height=tuple(d["assembly_mark"]["text_height_pt"]),
            part_digits=int(d["part_mark"]["digits"]),
            part_height=tuple(d["part_mark"]["text_height_pt"]),
            prefix=rel.get("prefix"),
            example=rel.get("example") or {},
            min_width_over_height=float(d.get("min_width_over_height", 1.5)),
        )

    def kind_of(self, text: str, height_pt: float,
                width_pt: float | None = None) -> str | None:
        """``"ASSEMBLY"``, ``"PART"``, or None for something that is neither.

        Every test must pass. Digit count alone reads a three-figure dimension
        as an assembly mark, and there are 318 of those on drawing 00007662
        against 29 real marks.

        The size band is not enough either. This sheet sets its vertical
        dimensions on their side at the same size and the same digit count -
        200, 230, 330 - and they were read as assemblies until the reading
        direction was tested. A mark is set to be read left to right: measured
        here, every real one runs 2.25 to 2.47 wide for its height and every
        sideways value 0.47, with nothing between.
        """
        if not text.isdigit():
            return None
        if width_pt is not None and height_pt > 0:
            if width_pt / height_pt < self.min_width_over_height:
                return None
        lo, hi = self.assembly_height
        if len(text) == self.assembly_digits and lo <= height_pt <= hi:
            return "ASSEMBLY"
        lo, hi = self.part_height
        if len(text) == self.part_digits and lo <= height_pt <= hi:
            return "PART"
        return None

    def assembly_of(self, part_mark: str) -> str | None:
        """The assembly a part mark belongs to, by the stated relation."""
        if not self.prefix or not part_mark.startswith(self.prefix):
            return None
        return part_mark[len(self.prefix):]


@dataclass
class Check:
    """Whether the stated convention survives contact with the sheet."""

    assemblies: list[str] = field(default_factory=list)
    parts: list[str] = field(default_factory=list)
    orphans: list[str] = field(default_factory=list)
    holds: bool = False
    notes: list[str] = field(default_factory=list)


def find_marks(runs, conv: MarkConvention) -> list[dict]:
    """Every run on the sheet the convention classifies as a mark.

    ``runs`` is an iterable of ``(text, x0, y0, x1, y1)``.
    """
    out = []
    for text, x0, y0, x1, y1 in runs:
        kind = conv.kind_of(text, y1 - y0, x1 - x0)
        if kind:
            out.append({"mark": text, "kind": kind,
                        "ink": (x0, y0, x1, y1)})
    return out


def validate(marks, conv: MarkConvention) -> Check:
    """Check the stated convention against what is actually on the sheet.

    The test that earns its keep: every part mark must resolve to an assembly
    mark that is also on this sheet. If a reviewer states the wrong relation -
    or the marks were misread - this is where it shows, before anything is
    renamed.
    """
    chk = Check()
    chk.assemblies = sorted({m["mark"] for m in marks if m["kind"] == "ASSEMBLY"})
    chk.parts = sorted({m["mark"] for m in marks if m["kind"] == "PART"})

    if not chk.assemblies or not chk.parts:
        chk.notes.append(
            "NOT_ENOUGH_MARKS_TO_CHECK: the convention needs both kinds present "
            "on the sheet before it can be said to hold")
        return chk

    for part in chk.parts:
        owner = conv.assembly_of(part)
        if owner is None:
            chk.orphans.append(part)
            chk.notes.append(
                f"PART_DOES_NOT_FOLLOW_THE_STATED_RELATION: {part} is not an "
                f"assembly mark carrying the prefix {conv.prefix!r}")
        elif owner not in chk.assemblies:
            chk.orphans.append(part)
            chk.notes.append(
                f"PART_RESOLVES_TO_AN_ASSEMBLY_THAT_IS_NOT_HERE: {part} implies "
                f"{owner}, which is not marked on this sheet")

    chk.holds = not chk.orphans
    if chk.holds:
        chk.notes.append(
            f"CONVENTION_HOLDS: {len(chk.parts)} part marks all resolve to "
            f"assemblies on this sheet ({len(chk.assemblies)} of them)")
    return chk
