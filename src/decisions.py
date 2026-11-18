"""Reviewer decisions, recorded so the next run inherits them.

The engine reads a drawing and proves what it can. What is left is not a
weakness in the reading - it is the handful of things the sheet genuinely does
not say, and the same handful every time the drawing is converted. On the MERK
set that is 60 drawings x 3 title-block unknowns plus 15 open length conflicts,
and without somewhere to put the answers a reviewer is asked all of them again
on every run.

Three rules hold this apart from the drawing-derived model, and none of them is
negotiable:

**A decision is never evidence.** It is recorded as its own authority, with who
answered and when, and it never overwrites the source value - the sheet still
says `XXX`, and the file still says so. Anything a decision unblocks carries the
decision's id, so the trail from a released part back to the person who signed
for it is unbroken.

**A decision goes stale when what it answered changes.** Each one records what
the engine said at the time, and it is refused - loudly, not silently - if that
no longer matches. A decision made against revision A must not govern revision B.

**No file, no change.** The store is a sidecar. Without one the engine behaves
exactly as it did before, which is what keeps the interface optional.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = "fabrication-decisions/1"

#: Where a decision may speak. A reviewer's answer to "what is the execution
#: class" is true of the whole issue, not of one sheet, which is why the store
#: is one file for a job rather than one per drawing.
SUBJECTS = ("TITLE_BLOCK", "CONFLICT", "NOTATION")

#: What a NOTATION answer may say a word means. The key carries the kind and the
#: word - ``column:Ilosc``, ``plate_prefix:BL``, ``view:Widok`` - and the value
#: says which of these it is. Confirmed once, it is stored and inherited, which
#: is the whole point: a reader should learn an issuer's spelling, not be
#: rewritten for it.
NOTATION_KINDS = {
    "column": ("pos", "profile", "material", "qty", "length", "weight"),
    "plate_prefix": ("plate",),
    "view": ("TOP", "FRONT", "BOTTOM", "SIDE", "REAR", "SECTION"),
}


#: Title-block fields a decision may answer, and the blocker each one clears.
TITLE_BLOCK_FIELDS = {
    "drawing_status": "DRAWING_STATUS_UNKNOWN",
    "drawing_revision": "DRAWING_REVISION_UNKNOWN",
    "execution_class": "EXECUTION_CLASS_UNRESOLVED",
}


@dataclass
class Decision:
    """One answer, and everything needed to audit or retire it."""

    id: str
    subject: str
    key: str
    value: Any
    answered_by: str
    answered_utc: str
    scope: str = "*"                  # drawing stem, or "*" for the whole job
    because: str | None = None
    #: What the engine said when this was answered. The decision is refused if
    #: the engine no longer says it.
    asserted_over: Any = None

    def applies_to(self, drawing: str) -> bool:
        return self.scope in ("*", drawing)

    def as_dict(self) -> dict:
        return {
            "id": self.id, "subject": self.subject, "key": self.key,
            "value": self.value, "answered_by": self.answered_by,
            "answered_utc": self.answered_utc, "scope": self.scope,
            "because": self.because, "asserted_over": self.asserted_over,
        }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class DecisionStore:
    """The decisions for a job, and a record of what each one did."""

    def __init__(self, decisions: list[Decision] | None = None,
                 path: Path | None = None):
        self.decisions = list(decisions or [])
        self.path = path
        self.applied: list[dict] = []
        self.stale: list[dict] = []

    # -- reading and writing ------------------------------------------------

    @classmethod
    def load(cls, path: str | Path | None) -> DecisionStore:
        """Read a store, or return an empty one when there is no file.

        A missing file is the normal case, not an error: the engine has to run
        with no interface attached at all.
        """
        if path is None:
            return cls()
        p = Path(path)
        if not p.is_file():
            return cls(path=p)
        raw = json.loads(p.read_text(encoding="utf-8"))
        if raw.get("schema") != SCHEMA:
            raise ValueError(
                f"{p}: unknown decision schema {raw.get('schema')!r}, expected {SCHEMA!r}"
            )
        out = []
        for i, d in enumerate(raw.get("decisions", [])):
            missing = [k for k in ("id", "subject", "key", "value", "answered_by")
                       if not d.get(k)]
            if missing:
                raise ValueError(f"{p}: decision {i} is missing {', '.join(missing)}")
            if d["subject"] not in SUBJECTS:
                raise ValueError(f"{p}: decision {d['id']} has unknown subject "
                                 f"{d['subject']!r}")
            out.append(Decision(
                id=d["id"], subject=d["subject"], key=d["key"], value=d["value"],
                answered_by=d["answered_by"], answered_utc=d.get("answered_utc") or _now(),
                scope=d.get("scope", "*"), because=d.get("because"),
                asserted_over=d.get("asserted_over"),
            ))
        ids = [d.id for d in out]
        if len(set(ids)) != len(ids):
            raise ValueError(f"{p}: duplicate decision ids")
        return cls(out, path=p)

    def save(self, path: str | Path | None = None) -> Path:
        p = Path(path or self.path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(
            {"schema": SCHEMA, "written_utc": _now(),
             "decisions": [d.as_dict() for d in self.decisions]},
            indent=2, ensure_ascii=False), encoding="utf-8")
        return p

    def record(self, subject: str, key: str, value: Any, answered_by: str,
               scope: str = "*", because: str | None = None,
               asserted_over: Any = None) -> Decision:
        """Add a decision. Answering the same question again replaces the answer
        rather than stacking a second one beside it."""
        if subject not in SUBJECTS:
            raise ValueError(f"unknown subject {subject!r}")
        self.decisions = [d for d in self.decisions
                          if not (d.subject == subject and d.key == key
                                  and d.scope == scope)]
        d = Decision(id=f"d-{len(self.decisions) + 1:04d}", subject=subject, key=key,
                     value=value, answered_by=answered_by, answered_utc=_now(),
                     scope=scope, because=because, asserted_over=asserted_over)
        self.decisions.append(d)
        return d

    # -- applying -----------------------------------------------------------

    def _use(self, d: Decision, what: str, saw: Any) -> bool:
        """Accept a decision, or set it aside as stale and say what changed."""
        if d.asserted_over is not None and d.asserted_over != saw:
            self.stale.append({
                "id": d.id, "subject": d.subject, "key": d.key,
                "answered_over": d.asserted_over, "drawing_now_says": saw,
                "effect": "NOT APPLIED - the drawing changed under the answer",
            })
            return False
        self.applied.append({
            "id": d.id, "subject": d.subject, "key": d.key, "value": d.value,
            "answered_by": d.answered_by, "answered_utc": d.answered_utc,
            "because": d.because, "what": what,
        })
        return True

    def apply_to_title_block(self, project, drawing: str) -> int:
        """Answer title-block unknowns.

        The sheet's own value is left exactly as it was - a reviewer saying the
        status is approved does not make the title block stop reading ``XXX``.
        What the decision does is clear the blocker that unknown raised, and the
        evidence file then carries both the sheet's value and the answer.
        """
        used = 0
        for d in self.decisions:
            if d.subject != "TITLE_BLOCK" or not d.applies_to(drawing):
                continue
            if d.key not in TITLE_BLOCK_FIELDS:
                continue
            marker = TITLE_BLOCK_FIELDS[d.key]
            saw = _title_block_value(project, d.key)
            if not self._use(d, f"cleared {marker}", saw):
                continue
            project.blockers = [b for b in project.blockers
                                if not b.startswith(marker)]
            project.reviewer_answers = getattr(project, "reviewer_answers", {})
            project.reviewer_answers[d.key] = {
                "value": d.value, "by": d.answered_by, "utc": d.answered_utc,
                "decision": d.id, "sheet_still_says": saw,
            }
            used += 1
        return used

    def apply_to_conflicts(self, project, drawing: str) -> int:
        """Settle open conflicts a reviewer has answered.

        Only conflicts still open are touched. One the engine resolved by rule is
        not a question anybody was asked, and a decision must not quietly reverse
        a rule without that showing up as an argument.
        """
        from .fabrication_schema import Resolution

        used = 0
        for d in self.decisions:
            if d.subject != "CONFLICT" or not d.applies_to(drawing):
                continue
            hit = next((c for c in project.conflicts if c.conflict_id == d.key), None)
            if hit is None:
                continue
            if hit.resolution is not Resolution.REQUIRES_REVIEW:
                self.stale.append({
                    "id": d.id, "subject": d.subject, "key": d.key,
                    "effect": f"NOT APPLIED - conflict is {hit.resolution.value}, "
                              "not open for review",
                })
                continue
            if not self._use(d, f"settled {hit.conflict_id}", hit.description):
                continue
            hit.resolution = Resolution.RESOLVED_BY_REVIEWER
            hit.resolved_value = d.value
            hit.reviewer = d.answered_by
            hit.timestamp = d.answered_utc
            hit.rule_applied = f"REVIEWER_DECISION:{d.id}"
            hit.blocks_nc = False
            used += 1
        return used

    def notation_words(self, drawing: str) -> dict[str, dict[str, str]]:
        """The spellings a reviewer has confirmed, ready to extend a profile.

        Applied before the sheet is read rather than after, because a word
        nobody recognised is what stopped it being read in the first place.
        """
        out: dict[str, dict[str, str]] = {k: {} for k in NOTATION_KINDS}
        for d in self.decisions:
            if d.subject != "NOTATION" or not d.applies_to(drawing):
                continue
            kind, _, word = str(d.key).partition(":")
            if kind not in NOTATION_KINDS or not word:
                continue
            if str(d.value) not in NOTATION_KINDS[kind]:
                self.stale.append({
                    "id": d.id, "subject": d.subject, "key": d.key,
                    "effect": f"NOT APPLIED - {d.value!r} is not one of "
                              f"{', '.join(NOTATION_KINDS[kind])}",
                })
                continue
            out[kind][word.strip().lower()] = str(d.value)
            self.applied.append({
                "id": d.id, "subject": d.subject, "key": d.key, "value": d.value,
                "answered_by": d.answered_by, "answered_utc": d.answered_utc,
                "because": d.because,
                "what": f"{word.strip()} reads as {d.value}",
            })
        return out

    def apply(self, project, drawing: str) -> dict:
        n_tb = self.apply_to_title_block(project, drawing)
        n_cf = self.apply_to_conflicts(project, drawing)
        return self.report(drawing, n_tb, n_cf)

    # -- reporting ----------------------------------------------------------

    def open_questions(self, project, drawing: str) -> list[dict]:
        """What is still unanswered, in the shape an interface can ask it."""
        out: list[dict] = []
        answered = {(d.subject, d.key) for d in self.decisions
                    if d.applies_to(drawing)}
        for key, marker in TITLE_BLOCK_FIELDS.items():
            if ("TITLE_BLOCK", key) in answered:
                continue
            blocker = next((b for b in project.blockers if b.startswith(marker)), None)
            if blocker:
                out.append({"subject": "TITLE_BLOCK", "key": key,
                            "asks": blocker, "scope_hint": "*",
                            "sheet_says": _title_block_value(project, key)})
        for q in getattr(project, "notation_questions", None) or []:
            if ("NOTATION", q["key"]) in answered:
                continue
            out.append({**q, "subject": "NOTATION", "scope_hint": "*"})

        from .fabrication_schema import Resolution
        for c in project.conflicts:
            if c.resolution is not Resolution.REQUIRES_REVIEW:
                continue
            if ("CONFLICT", c.conflict_id) in answered:
                continue
            out.append({
                "subject": "CONFLICT", "key": c.conflict_id, "asks": c.description,
                "scope_hint": drawing,
                "options": [{"authority": k.get("authority"), "value": k.get("value")}
                            for k in c.candidates],
            })
        return out

    def report(self, drawing: str, n_tb: int = 0, n_cf: int = 0) -> dict:
        unused = [d.id for d in self.decisions
                  if d.applies_to(drawing)
                  and d.id not in {a["id"] for a in self.applied}
                  and d.id not in {s["id"] for s in self.stale}]
        return {
            "store": str(self.path) if self.path else None,
            "decisions_in_store": len(self.decisions),
            "applied": self.applied,
            "stale": self.stale,
            "not_relevant_to_this_drawing": unused,
            "title_block_answers_used": n_tb,
            "conflicts_settled": n_cf,
        }


def _title_block_value(project, key: str) -> Any:
    """What the sheet itself says, which a decision never changes."""
    if not project.sheets:
        return None
    prov = project.sheets[0].provenance
    if key == "execution_class":
        # Not a provenance field; it is read straight off the title block and
        # only ever surfaces as its blocker.
        hit = next((b for b in project.blockers
                    if b.startswith("EXECUTION_CLASS_UNRESOLVED")), None)
        m = re.search(r"states '([^']*)'", hit or "")
        return m.group(1) if m else None
    return getattr(prov, key, None)
