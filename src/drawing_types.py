"""What is already known about a kind of drawing, before this one is read.

A fabricator issues the same sheet over and over. The column sheets in a job are
laid out the same way, dimension the same way, use the same words and the same
inks; so are the beam sheets, and so are the Polish ones from another issuer.
Every one of those facts had to be worked out the first time and none of it was
kept, so the reader learned the same things again on the next sheet and, worse,
sometimes learned them differently.

A drawing type is where they are kept. It holds two separate kinds of thing and
the distinction matters:

**How the type is recognised.** The view labels it uses, the pattern its marks
follow, what the title block says it is, how big the sheet is. These are written
by hand once and are the only part that decides which profile a sheet gets.

**What reading one taught us.** The relationship between the drawn scale and the
printed one, which transverse axis each view shows, the ink a part mark's leader
is drawn in, how far a chain numeral sits from its own extension line, the words
the callouts use. These are observed, and a profile grows them as sheets go
through — but only by agreement: a value seen twice the same way is kept, a
value that disagrees with what is stored is recorded as a disagreement rather
than quietly replacing it. A parameter file that rewrites itself on every sheet
is not knowledge, it is the last sheet.

Nothing here is ever used to *override* what a sheet states. A profile says what
to expect; the sheet always says what is so. Where the two differ the sheet wins
and the difference is reported, because a profile that silently corrects a
drawing is how a reader comes to describe steel nobody is making.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml

_DIR = Path(__file__).resolve().parent.parent / "rules" / "drawing_types"

#: How much of the identifying evidence has to agree before a sheet is called
#: one of these. Below it the sheet is read with no profile at all, which is
#: what every sheet did before profiles existed and is never worse than a wrong
#: profile.
MATCH_FLOOR = 0.45

#: How far apart two readings of the same parameter may be and still be the same
#: reading. Per parameter, because a scale and a point offset are not measured
#: to the same precision.
AGREE = {
    "label_offset_pt": 0.4,
    "scale_pt_per_mm": 0.0005,
    "steel_chroma_max": 0.02,
    "steel_pen_pt": 0.02,          # pen weights: 0.72 is not 0.96
}
AGREE_DEFAULT = 0.5


@dataclass
class DrawingType:
    """One kind of sheet: how to know it, and what reading them has taught."""

    name: str
    title: str = ""
    description: str = ""
    notation: str = "default"
    identify: dict = field(default_factory=dict)
    sheet: dict = field(default_factory=dict)
    reading: dict = field(default_factory=dict)
    learned: dict = field(default_factory=dict)
    #: Which reader takes a sheet of this type. Sources differ in everything a
    #: reader depends on - units, bill layout, how a hole is drawn - so the type
    #: names its reader rather than every reader guessing whether a sheet is its.
    reader: str | None = None
    path: Path | None = None

    # -- recognition ----------------------------------------------------
    def score(self, ev: dict) -> tuple[float, list[str]]:
        """How much of this profile's identifying evidence the sheet shows.

        Returned with the reasons, because a match a reviewer cannot see the
        grounds for is a guess with a number on it.
        """
        tests, hits, why = 0, 0.0, []
        # Some sheets are known by what they have not got. A Tekla drawing
        # issued with no template carries no title block at all, and that
        # absence is as decisive as any field: a profile asking for it must
        # refuse every sheet that has one, and every profile that names a
        # title-block field already refuses this sheet by the rule below.
        want_bare = self.identify.get("no_title_block")
        if want_bare is not None:
            got_block = bool(ev.get("title_block"))
            if bool(want_bare) == got_block:
                return 0.0, ["the sheet has a title block" if got_block
                             else "the sheet has no title block"]
            why.append("the sheet carries no title block")
        # What the sheet says it is, where it says it. A title block field that
        # names the kind of drawing is not evidence to be weighed against other
        # evidence - it is the answer, and a profile that claims a sheet whose
        # own title block names something else is not a near miss, it is wrong.
        for key, want in (self.identify.get("must") or {}).items():
            got = str(ev.get("title_block", {}).get(key, ""))
            # An empty expectation means the field has to be there at all: a
            # Dutch sheet has no Rysunek and a Polish one has no Onderwerp, and
            # which fields a title block even has is half of what names an
            # issuer. Left as a substring test, an empty expectation matches
            # every sheet ever drawn.
            if not want:
                if not got.strip():
                    return 0.0, [f"the title block has no {key}"]
            elif want.casefold() not in got.casefold():
                return 0.0, [f"the title block's {key} says "
                             f"{got.strip() or 'nothing'}, not {want}"]
            why.append(f"title block {key} says {got.strip()}")
        # What the page says anywhere on it. A phrase the issuer prints on every
        # sheet of the kind (a template's table heading, the software's stamp)
        # is as decisive as a title-block field, and needs no title-block
        # parser to find. Each phrase may be a list of alternatives.
        text = str(ev.get("text", "")).casefold()
        for want in self.identify.get("text_must") or []:
            alts = want if isinstance(want, list) else [want]
            hit = next((a for a in alts if str(a).casefold() in text), None)
            if hit is None:
                return 0.0, [f"the page never says {alts[0]!r}"]
            why.append(f"the page says {hit!r}")
        for want in self.identify.get("text_any") or []:
            tests += 1
            alts = want if isinstance(want, list) else [want]
            hit = next((a for a in alts if str(a).casefold() in text), None)
            if hit is not None:
                hits += 1
                why.append(f"the page says {hit!r}")
        if self.identify.get("text_must") and not tests:
            return 1.0, why
        want_labels = [s.casefold() for s in self.identify.get("view_labels", [])]
        if want_labels:
            tests += 1
            got = {str(s).casefold() for s in ev.get("view_labels", [])}
            found = [w for w in want_labels if w in got]
            share = len(found) / len(want_labels)
            hits += share
            if found:
                why.append(f"view labels {', '.join(found)}")
        note = self.identify.get("member_note")
        if note:
            tests += 1
            hit = next((t for t in ev.get("member_notes", [])
                        if re.match(note, str(t))), None)
            if hit:
                hits += 1
                why.append(f"member annotation {hit}")
        water = self.identify.get("watermark")
        if water:
            tests += 1
            if any(water.casefold() in str(t).casefold()
                   for t in ev.get("stamps", [])):
                hits += 1
                why.append(f"stamped {water}")
        pat = self.identify.get("mark_pattern")
        if pat:
            tests += 1
            marks = [m for m in ev.get("marks", []) if re.match(pat, str(m))]
            if marks:
                hits += 1
                why.append(f"mark {marks[0]} matches {pat}")
        for key, want in (self.identify.get("title_block") or {}).items():
            tests += 1
            got = str(ev.get("title_block", {}).get(key, ""))
            if want.casefold() in got.casefold():
                hits += 1
                why.append(f"title block {key} says {got.strip()}")
        size = self.identify.get("sheet_mm")
        if size:
            tests += 1
            page = ev.get("sheet_mm")
            if page and all(abs(a - b) <= 6.0 for a, b in zip(sorted(size), sorted(page))):
                hits += 1
                why.append(f"sheet {page[0]:.0f} x {page[1]:.0f} mm")
        if not tests:
            return 0.0, why
        if self.identify.get("text_must"):
            # Every required phrase was found, which already names the source;
            # the optional evidence only says how typical the sheet is.
            return MATCH_FLOOR + (1.0 - MATCH_FLOOR) * hits / tests, why
        return hits / tests, why

    # -- what a reading taught ------------------------------------------
    def observe(self, seen: dict) -> list[str]:
        """Fold one sheet's observations into the profile, by agreement only.

        Returns what changed, in words. A value not stored yet is taken; one
        that agrees is confirmed; one that disagrees is recorded beside the
        stored value and the stored value left alone.
        """
        notes: list[str] = []
        store = self.learned.setdefault("parameters", {})
        for key, value in seen.items():
            if value is None or key.startswith("_"):
                continue
            row = store.get(key)
            if row is None:
                store[key] = {"value": value, "agreed": 1, "from": seen.get("_sheet")}
                notes.append(f"{key} taken as {value}")
                continue
            kept = row.get("value")
            if _same(kept, value, AGREE.get(key, AGREE_DEFAULT)):
                row["agreed"] = int(row.get("agreed", 1)) + 1
                continue
            row.setdefault("disagreed", []).append(
                {"value": value, "on": seen.get("_sheet")})
            notes.append(f"{key} read as {value} against a stored {kept}")
        return notes

    def to_yaml(self) -> str:
        body = {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "notation": self.notation,
            "identify": self.identify,
            "sheet": self.sheet,
            "reading": self.reading,
            "learned": self.learned,
        }
        if self.reader:
            body["reader"] = self.reader
        return yaml.safe_dump(body, sort_keys=False, allow_unicode=True,
                              default_flow_style=False)

    def save(self) -> Path:
        if self.path is None:
            self.path = _DIR / f"{self.name}.yaml"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(self.to_yaml(), encoding="utf-8")
        return self.path


def _same(a, b, tol: float) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= tol
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_same(x, y, tol) for x, y in zip(a, b))
    return a == b


#: Profile texts carried inside a packed single-file build, by file name. When
#: set (and no directory is asked for) they stand in for rules/drawing_types.
PACKED: dict[str, str] | None = None


def working_directory(path: Path) -> Path:
    """A folder of profiles a converter may record into.

    Seeded, the first time, from the profiles this build carries (the repo's
    rules/drawing_types, or the copies packed into the one-file converter), so
    what a workspace learns stays in that workspace and never edits the
    shipped profiles behind anyone's back. Returns the folder.
    """
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    have = {f.name for f in path.glob("*.yaml")}
    if PACKED is not None:
        for name, text in PACKED.items():
            if Path(name).name not in have:
                (path / Path(name).name).write_text(text, encoding="utf-8")
    elif _DIR.is_dir():
        for f in _DIR.glob("*.yaml"):
            if f.name not in have:
                (path / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
    return path


def load(directory: Path | None = None) -> list[DrawingType]:
    """Every profile on disk, in no particular order."""
    if directory is None and PACKED is not None:
        files = [(Path(n), t) for n, t in sorted(PACKED.items())]
    else:
        d = Path(directory) if directory else _DIR
        if not d.is_dir():
            return []
        files = [(f, None) for f in sorted(d.glob("*.yaml"))]
    out = []
    for f, text in files:
        try:
            raw = yaml.safe_load(text if text is not None else f.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError:
            continue
        out.append(DrawingType(
            name=raw.get("name") or f.stem,
            title=raw.get("title", ""),
            description=raw.get("description", ""),
            notation=raw.get("notation", "default"),
            identify=raw.get("identify") or {},
            sheet=raw.get("sheet") or {},
            reading=raw.get("reading") or {},
            learned=raw.get("learned") or {},
            reader=raw.get("reader"),
            path=f,
        ))
    return out


def evidence(layout, page_rect, marks, member_notes=None, stamps=None) -> dict:
    """What a sheet shows that a profile can be recognised by.

    ``member_notes`` and ``stamps`` carry what a sheet with no title block has
    instead: Tekla's "8881 (CHS219.1*10.0 x 8855)" against a member, and the
    watermark printed across the page. Both are optional, so a caller that does
    not have them gets the same evidence it always did.
    """
    x0, y0, x1, y1 = page_rect
    mm = 25.4 / 72.0
    return {
        "view_labels": [v.label for v in layout.views if v.label],
        "title_block": dict(layout.key_values or {}),
        "marks": list(marks),
        "member_notes": list(member_notes or []),
        "stamps": list(stamps or []),
        "sheet_mm": [round((x1 - x0) * mm, 1), round((y1 - y0) * mm, 1)],
    }


def identify(layout, page_rect, marks, directory: Path | None = None,
             member_notes=None, stamps=None) -> dict:
    """Which kind of drawing this is, and on what grounds.

    Always answers, and says how sure it is. A sheet that matches nothing is
    read exactly as it would have been with no profiles at all - the profile is
    a head start, never a requirement.
    """
    ev = evidence(layout, page_rect, marks, member_notes, stamps)
    ranked = []
    for t in load(directory):
        share, why = t.score(ev)
        ranked.append((share, t, why))
    ranked.sort(key=lambda r: -r[0])
    out = {
        "evidence": ev,
        "candidates": [{"name": t.name, "share": round(s, 3), "because": w}
                       for s, t, w in ranked[:4]],
    }
    if ranked and ranked[0][0] >= MATCH_FLOOR:
        share, t, why = ranked[0]
        out["matched"] = t.name
        out["title"] = t.title
        out["share"] = round(share, 3)
        out["because"] = why
        out["expect"] = t.reading
        out["notation"] = t.notation
    else:
        out["matched"] = None
        out["why_not"] = (
            "no stored drawing type shows enough of itself on this sheet; it is "
            "read from the sheet alone")
    return out


def observe(name: str, seen: dict, directory: Path | None = None, tally: dict | None = None) -> dict:
    """Record what reading one sheet of a known type taught, and save it.

    `seen` holds what should be the same on every sheet of the type: stored by
    agreement, a disagreement kept beside the stored value and returned as a
    flag for a person. `tally` holds what legitimately varies from sheet to
    sheet (which layout a weldment was read from, the scale the views were
    drawn at against the title block's): only counted, never flagged.
    """
    types = {t.name: t for t in load(directory)}
    t = types.get(name)
    if t is None:
        return {"stored": False, "why": f"no drawing type named {name}"}
    if directory is None and PACKED is not None:
        return {"stored": False, "why": "no working folder to record into"}
    sheet = seen.get("_sheet")
    if sheet and sheet in (t.learned.get("sheets") or []):
        # converted again: compare, flag, but count each sheet once
        flags = []
        for key, value in seen.items():
            row = (t.learned.get("parameters") or {}).get(key)
            if key.startswith("_") or value is None or row is None:
                continue
            if not _same(row.get("value"), value, AGREE.get(key, AGREE_DEFAULT)):
                flags.append(f"{key} read as {value} against a stored {row.get('value')}")
        return {"stored": False, "why": "this sheet is already recorded", "changed": [], "flags": flags,
                "sheets": len(t.learned.get("sheets") or [])}
    notes = t.observe(dict(seen))
    counts = t.learned.setdefault("seen", {})
    for key, value in (tally or {}).items():
        if value is None:
            continue
        row = counts.setdefault(key, {})
        row[str(value)] = int(row.get(str(value), 0)) + 1
    hist = t.learned.setdefault("sheets", [])
    sheet = seen.get("_sheet")
    if sheet and sheet not in hist:
        hist.append(sheet)
    t.learned["last_seen"] = date.today().isoformat()
    path = t.save()
    return {"stored": True, "file": str(path), "changed": notes,
            "flags": [n for n in notes if " against a stored " in n],
            "sheets": len(hist)}


def page_evidence(page, types: list[DrawingType] | None = None) -> dict:
    """What a PDF page shows that a profile can be recognised by, from its text.

    The pipeline builds its evidence from a full layout; a converter choosing a
    reader has only the page. Title-block fields are taken as the rest of the
    line after any field name a profile asks for, which is enough to tell
    issuers apart - the reader then reads the title block properly.
    """
    text = page.get_text()
    keys = set()
    for t in types if types is not None else load():
        keys |= set((t.identify.get("must") or {}).keys())
        keys |= set((t.identify.get("title_block") or {}).keys())
    block = {}
    for line in text.splitlines():
        for k in keys:
            if k and k.casefold() in line.casefold() and k not in block:
                rest = line[line.casefold().index(k.casefold()) + len(k):].strip(" :")
                block[k] = rest or "(present)"
    words = [w[4] for w in page.get_text("words")]
    r = page.rect
    mm = 25.4 / 72.0
    return {
        "text": text,
        "view_labels": [],
        "title_block": block,
        "marks": words,
        "member_notes": [ln.strip() for ln in text.splitlines()
                         if re.match(r"^\s*\w+\s*\(.+[x×]\s*\d+\s*\)\s*$", ln)],
        "stamps": [ln for ln in text.splitlines() if "tekla" in ln.casefold()],
        "sheet_mm": [round(r.width * mm, 1), round(r.height * mm, 1)],
    }


def identify_page(page, directory: Path | None = None) -> dict:
    """Rank every stored drawing type against one PDF page.

    Returns the ranked candidates with their readers and grounds, best first,
    so a caller can hand the sheet to the best reader and, if that reader
    refuses it, to the next. Never raises: a page that matches nothing gets an
    empty ``matched`` and the full ranking.
    """
    types = load(directory)
    ev = page_evidence(page, types)
    ranked = []
    for t in types:
        share, why = t.score(ev)
        ranked.append((share, t, why))
    ranked.sort(key=lambda r: -r[0])
    cands = [{"name": t.name, "title": t.title, "reader": t.reader,
              "share": round(s, 3), "because": w} for s, t, w in ranked]
    best = cands[0] if cands and cands[0]["share"] >= MATCH_FLOOR else None
    return {"matched": best["name"] if best else None,
            "title": best["title"] if best else None,
            "reader": best["reader"] if best else None,
            "share": best["share"] if best else 0.0,
            "because": best["because"] if best else [],
            "candidates": cands}
