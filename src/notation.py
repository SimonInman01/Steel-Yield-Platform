"""The vocabulary a sheet is written in.

Every fabricator writes the same facts with different words. A plate is ``PLT``
on one issuer's sheets and ``BL`` on another's; a piece mark is ``Merk`` here and
``Poz`` there. None of that is a detailing difference - it is spelling - and
spelling does not belong hard-coded in a reader, because the next issuer spells
it differently again and the reader is the last place anyone thinks to look.

So the words live in ``rules/notation/*.yaml``, one file per issuer, each
extending the default rather than replacing it: a Polish sheet is not a
different kind of drawing for being written in Polish, it just has more names for
the same things.

What this deliberately does **not** do is guess. An unrecognised word is reported
as an unrecognised word, so it can be confirmed once and stored, the same way a
reviewer's answer to any other question is. A vocabulary quietly widened until
something matches would read `Poz` as a profile on the day some other issuer uses
it for something else.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

_DIR = Path(__file__).resolve().parent.parent / "rules" / "notation"
DEFAULT = "default"


@dataclass
class Notation:
    """One issuer's words for the things a fabrication sheet states."""

    name: str
    description: str = ""
    plate_prefixes: tuple[str, ...] = ()
    columns: dict[str, tuple[str, ...]] = field(default_factory=dict)
    total_markers: tuple[str, ...] = ()
    view_labels: dict[str, str] = field(default_factory=dict)
    #: What this issuer puts between the figures of a plate designation. Kept per
    #: profile rather than shared, because a hyphen is a separator on ELTEL's
    #: sheets and could be a range or a minus on somebody else's.
    separators: tuple[str, ...] = ("*", "x", "×", "X", "•")
    sources: tuple[str, ...] = ()
    #: The words this profile adds, before anything is inherited. Scoring on the
    #: merged vocabulary made every child score its parent's words too, and a
    #: Dutch sheet detected as Polish with a score of thirteen.
    own_words: frozenset[str] = frozenset()

    # -- reading ----------------------------------------------------------

    def column_of(self, heading: str) -> str | None:
        """Which schedule column a heading names."""
        low = (heading or "").strip().lower().strip(":")
        for col, spellings in self.columns.items():
            if low in spellings:
                return col
        return None

    def view_kind(self, label: str) -> str | None:
        """Which view a title names."""
        return self.view_labels.get((label or "").strip().lower().strip(": "))

    def is_total_row(self, text: str) -> bool:
        low = (text or "").strip().lower()
        return any(m in low for m in self.total_markers)

    @property
    def plate_pattern(self) -> re.Pattern:
        """Matches this issuer's plate notation, e.g. PLT10*150 or BL20*180."""
        alts = "|".join(sorted((re.escape(p) for p in self.plate_prefixes),
                               key=len, reverse=True))
        sep = "[" + "".join(re.escape(c) for c in self.separators) + "]"
        return re.compile(
            rf"^(?:{alts})\s*"
            rf"(?P<t>\d+(?:[.,]\d+)?)\s*{sep}\s*"
            r"(?P<w>\d+(?:[.,]\d+)?)"
            rf"(?:\s*{sep}\s*(?P<l>\d+(?:[.,]\d+)?))?$",
            re.IGNORECASE,
        )

    def score(self, texts) -> int:
        """How much of this vocabulary a sheet actually uses.

        Only the words this profile adds count. Scoring on the inherited ones
        would make every profile look equally good on every sheet.
        """
        own = self.own_words
        if not own:
            return 0
        prefixes = tuple(w for w in own if len(w) <= 5)
        seen = 0
        for t in texts:
            low = (getattr(t, "text", "") or "").strip().lower().strip(": ")
            if low in own:
                seen += 1
            elif any(low.startswith(p) and len(low) > len(p) and low[len(p)].isdigit()
                     for p in prefixes):
                seen += 1                      # e.g. BL20*180 against "bl"
        return seen


def _merge(base: dict, over: dict) -> dict:
    """A profile extends its parent; it never silently drops what it inherits."""
    out = dict(base)
    for key, value in over.items():
        if key in ("extends", "name", "description", "notes"):
            continue
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            merged = dict(out[key])
            for k, v in value.items():
                if isinstance(v, list) and isinstance(merged.get(k), list):
                    merged[k] = list(dict.fromkeys([*merged[k], *v]))
                else:
                    merged[k] = v
            out[key] = merged
        elif isinstance(value, list) and isinstance(out.get(key), list):
            out[key] = list(dict.fromkeys([*out[key], *value]))
        else:
            out[key] = value
    return out


def _raw(name: str, seen: tuple[str, ...] = ()) -> tuple[dict, tuple[str, ...]]:
    path = _DIR / f"{name}.yaml"
    if not path.is_file():
        raise ValueError(f"no notation profile named {name!r} in {_DIR}")
    if name in seen:
        raise ValueError(f"notation profile {name!r} extends itself")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    seen = (*seen, name)
    parent = data.get("extends")
    if parent:
        base, seen = _raw(parent, seen)
        return _merge(base, data), seen
    return data, seen


def _own_words(name: str) -> frozenset[str]:
    """Only what this file itself says, with nothing inherited."""
    raw = yaml.safe_load((_DIR / f"{name}.yaml").read_text(encoding="utf-8")) or {}
    words = {str(p).lower() for p in (raw.get("plate_prefixes") or ())}
    words |= {str(k).lower() for k in (raw.get("view_labels") or {})}
    for spellings in (raw.get("columns") or {}).values():
        words |= {str(x).lower() for x in spellings}
    words |= {str(x).lower() for x in (raw.get("total_markers") or ())}
    return frozenset(words)


def load(name: str = DEFAULT) -> Notation:
    """One profile, with everything it inherits already folded in."""
    data, sources = _raw(name)
    mine = yaml.safe_load((_DIR / f"{name}.yaml").read_text(encoding="utf-8")) or {}
    return Notation(
        name=name,
        description=mine.get("description") or data.get("description", ""),
        own_words=_own_words(name),
        plate_prefixes=tuple(data.get("plate_prefixes") or ()),
        columns={k: tuple(str(x).lower() for x in v)
                 for k, v in (data.get("columns") or {}).items()},
        total_markers=tuple(str(x).lower() for x in (data.get("total_markers") or ())),
        separators=tuple(str(x) for x in (data.get("separators") or ()))
                   or Notation.separators,
        view_labels={str(k).lower(): str(v).upper()
                     for k, v in (data.get("view_labels") or {}).items()},
        sources=tuple(reversed(sources)),
    )


def available() -> list[str]:
    return sorted(p.stem for p in _DIR.glob("*.yaml"))


def detect(texts, prefer: str | None = None) -> tuple[Notation, dict]:
    """Which issuer's vocabulary this sheet is written in.

    Scored on the words each profile *adds*, so a sheet that says ``Poz`` and
    ``BL`` outscores the default on its own terms. A tie, or nothing scoring at
    all, settles on the default and says so - the caller can then ask rather than
    a wrong vocabulary being adopted in silence.
    """
    if prefer:
        return load(prefer), {"profile": prefer, "basis": "STATED"}
    scores = {}
    for name in available():
        if name == DEFAULT:
            continue
        scores[name] = load(name).score(texts)
    best = max(scores, key=scores.get) if scores else None
    report = {"scores": scores, "profile": DEFAULT, "basis": "DEFAULT"}
    if best and scores[best] >= 2:
        rivals = [n for n, s in scores.items() if n != best and s >= scores[best]]
        if rivals:
            report["basis"] = "AMBIGUOUS"
            report["rivals"] = [best, *rivals]
            return load(DEFAULT), report
        report.update(profile=best, basis="DETECTED")
        return load(best), report
    return load(DEFAULT), report


# -- the profile in force ---------------------------------------------------
#
# Set once per conversion, read by the three places that need words: the view
# labels, the schedule headings and the plate notation. Module state rather than
# a parameter threaded through twenty call sites - deliberately small, and reset
# to the default at the start of every conversion so one drawing's vocabulary
# can never leak into the next one in a batch.

_ACTIVE: Notation | None = None


def active() -> Notation:
    global _ACTIVE
    if _ACTIVE is None:
        _ACTIVE = load(DEFAULT)
    return _ACTIVE


def use(profile: Notation | str | None) -> Notation:
    """Put a profile in force, or go back to the default when given nothing."""
    global _ACTIVE
    _ACTIVE = (profile if isinstance(profile, Notation)
               else load(profile or DEFAULT))
    return _ACTIVE


def extend(base: Notation, words: dict[str, dict[str, str]]) -> Notation:
    """A profile with a reviewer's confirmed spellings folded in.

    The answers arrive as ``{"column": {"ilosc": "qty"}, "plate_prefix":
    {"bl": "plate"}, "view": {"widok": "FRONT"}}`` - exactly what the decision
    store holds - and are applied before the sheet is read, because an
    unrecognised word is what stopped it being read.
    """
    if not words or not any(words.values()):
        return base
    columns = {k: tuple(v) for k, v in base.columns.items()}
    for word, col in (words.get("column") or {}).items():
        columns.setdefault(col, ())
        if word not in columns[col]:
            columns[col] = (*columns[col], word)
    plates = tuple(base.plate_prefixes)
    for word, what in (words.get("plate_prefix") or {}).items():
        if what == "plate" and word.upper() not in {p.upper() for p in plates}:
            plates = (*plates, word.upper())
    views = dict(base.view_labels)
    views.update({w: k.upper() for w, k in (words.get("view") or {}).items()})
    return Notation(
        name=f"{base.name}+reviewed",
        description=f"{base.description} (extended by reviewer decisions)",
        plate_prefixes=plates,
        columns=columns,
        total_markers=base.total_markers,
        separators=base.separators,
        view_labels=views,
        sources=(*base.sources, "reviewer"),
        own_words=base.own_words,
    )


def questions_from(schedule, project_marks=()) -> list[dict]:
    """The words on a sheet nobody recognised, as questions a reviewer can answer.

    Only asked where not knowing them cost something. A near-miss header row is
    exactly that case: a header needs three known column names, so an unfamiliar
    vocabulary means no schedule at all, and no schedule means no parts.
    """
    near = getattr(schedule, "near_miss", None) or {}
    out = []
    for word in near.get("unrecognised") or []:
        if not word or word.isdigit():
            continue
        out.append({
            "key": f"column:{word}",
            "asks": (f"The schedule header was not recognised. What does the "
                     f"column headed “{word}” hold? "
                     f"({near.get('why', '')})"),
            "options": [{"authority": "NOTATION", "value": c}
                        for c in ("pos", "profile", "material",
                                  "qty", "length", "weight")],
            "sheet_says": word,
        })
    return out
