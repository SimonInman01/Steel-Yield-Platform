"""Every open question across every drawing, and what was decided about it.

Two things drove this. A per-sheet YAML file cannot answer "what is still
open across the job", which is the question a person actually has; and two
decision stores had already grown up separately in this codebase before anyone
noticed. One register, one place.

SQLite because it grows, because it is queryable, because it is a single file
that copies like any other, and because it is in the standard library - a
register nobody has to install anything to read.

The shape is two tables, and the split is the point:

* **issues** - one row per question, with a ``resolved`` column. What is open
  now.
* **answers** - append-only, every answer ever given. What was decided, by
  whom, when, and what it replaced.

An answer is never edited and never deleted. Changing your mind writes another
row and moves ``resolved`` on; the previous answer stays, because a register
that quietly forgets what it used to say is not a record. ``issues.resolved``
is derived from the latest answer, so the simple column and the full history
can never disagree.

Nothing in here decides anything. It stores what a person decided, and keeps
the reader's own account of what it could not read beside it so the two can be
compared later.
"""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().parent.parent / "rules" / "register.sqlite"

SCHEMA = """
CREATE TABLE IF NOT EXISTS issues (
    id           INTEGER PRIMARY KEY,
    sheet        TEXT NOT NULL,
    part         TEXT NOT NULL,
    code         TEXT NOT NULL,
    assembly     TEXT,
    designation  TEXT,
    heading      TEXT,
    happened     TEXT,
    costs        TEXT,
    raw          TEXT,
    first_seen   TEXT NOT NULL,
    last_seen    TEXT NOT NULL,
    -- the simple column: 0 while it needs a person, 1 once one has answered
    resolved     INTEGER NOT NULL DEFAULT 0,
    resolution   TEXT,
    resolved_by  TEXT,
    resolved_at  TEXT,
    teaches      INTEGER NOT NULL DEFAULT 0,
    -- Issues a reviewer has said are one question. Answering any member
    -- answers them all, so the same thing is not decided twice and cannot be
    -- decided two different ways.
    class_id     TEXT,
    UNIQUE (sheet, part, code)
);

CREATE TABLE IF NOT EXISTS answers (
    id        INTEGER PRIMARY KEY,
    issue_id  INTEGER NOT NULL REFERENCES issues(id),
    answered  TEXT NOT NULL,
    value     TEXT,
    teaches   INTEGER NOT NULL DEFAULT 0,
    author    TEXT NOT NULL,
    at        TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS issues_open ON issues (resolved, sheet);
CREATE INDEX IF NOT EXISTS answers_issue ON answers (issue_id);
"""

#: Columns added after the register was first used. A reviewer should not have
#: to start a new register to get a new feature, so a live one is migrated in
#: place - and the index on a new column is created after it exists, not in the
#: schema script, which otherwise fails on the older table.
MIGRATIONS = (
    ("class_id", "ALTER TABLE issues ADD COLUMN class_id TEXT"),
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db: str | Path | None = None) -> sqlite3.Connection:
    path = Path(db or DEFAULT_DB)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    have = {r["name"] for r in con.execute("PRAGMA table_info(issues)")}
    for column, sql in MIGRATIONS:
        if column not in have:
            con.execute(sql)
    con.execute("CREATE INDEX IF NOT EXISTS issues_class ON issues (class_id)")
    con.commit()
    return con


@dataclass
class Row:
    """One issue as the register holds it."""

    id: int
    sheet: str
    part: str
    code: str
    heading: str | None
    resolved: bool
    resolution: str | None
    resolved_by: str | None
    resolved_at: str | None


def _row(r) -> Row:
    return Row(id=r["id"], sheet=r["sheet"], part=r["part"], code=r["code"],
               heading=r["heading"], resolved=bool(r["resolved"]),
               resolution=r["resolution"], resolved_by=r["resolved_by"],
               resolved_at=r["resolved_at"])


def see(con: sqlite3.Connection, sheet: str, part, question) -> int:
    """Record that a question is open on this sheet, and return its id.

    Seeing the same question again updates ``last_seen`` and leaves everything
    else alone. In particular it does **not** reopen a resolved issue: the
    reader raises the same question on every run until its answer is applied,
    and a register that reopened each time would never show progress.
    """
    now = _now()
    cur = con.execute(
        "SELECT id, resolved FROM issues WHERE sheet=? AND part=? AND code=?",
        (sheet, part.part_mark, question.code))
    hit = cur.fetchone()
    if hit:
        con.execute("UPDATE issues SET last_seen=? WHERE id=?", (now, hit["id"]))
        con.commit()
        return hit["id"]

    cur = con.execute(
        "INSERT INTO issues (sheet, part, code, assembly, designation, heading,"
        " happened, costs, raw, first_seen, last_seen, resolved)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,0)",
        (sheet, part.part_mark, question.code, part.assembly_mark,
         part.designation, question.heading, question.happened, question.costs,
         question.raw, now, now))
    con.commit()
    return cur.lastrowid


def answer(con: sqlite3.Connection, sheet: str, part_mark: str, code: str,
           answered: str, value: str | None = None, teaches: bool = False,
           author: str = "reviewer") -> int:
    """Record an answer, and mark the issue resolved.

    The answer row is appended. ``issues.resolved`` is then set from it, so
    the simple column always agrees with the latest history row rather than
    being maintained separately and drifting.
    """
    now = _now()
    cur = con.execute(
        "SELECT id FROM issues WHERE sheet=? AND part=? AND code=?",
        (sheet, part_mark, code))
    hit = cur.fetchone()
    if hit is None:
        # Answering something the register has not seen - a question raised by
        # a reader version that has since changed, say. Kept rather than
        # refused, because the answer is still a thing a person said.
        cur = con.execute(
            "INSERT INTO issues (sheet, part, code, first_seen, last_seen,"
            " resolved) VALUES (?,?,?,?,?,0)",
            (sheet, part_mark, code, now, now))
        issue_id = cur.lastrowid
    else:
        issue_id = hit["id"]

    con.execute(
        "INSERT INTO answers (issue_id, answered, value, teaches, author, at)"
        " VALUES (?,?,?,?,?,?)",
        (issue_id, answered, value, int(bool(teaches)), author, now))
    con.execute(
        "UPDATE issues SET resolved=1, resolution=?, resolved_by=?,"
        " resolved_at=?, teaches=? WHERE id=?",
        (answered, author, now, int(bool(teaches)), issue_id))
    con.commit()

    # One answer covers every issue a reviewer has said is the same question.
    row = con.execute("SELECT class_id FROM issues WHERE id=?",
                      (issue_id,)).fetchone()
    if row and row["class_id"]:
        _spread(con, row["class_id"], answered, value, teaches, author,
                exclude=issue_id)
    return issue_id


#: Two designations are the same *kind* of part when they differ only in
#: thickness. BL20*50-50 and BL18*50-50 are both a 50 x 50 square plate, and
#: "does this mark hold other parts" has the same answer for both. Thickness is
#: what a designer picks per location; the shape is what the piece is for.
#:
#: Which field carries the thickness depends on the family, and getting that
#: wrong groups the wrong things: a plate reads BL<thickness>*<width>-<length>
#: while an angle reads L<leg>*<thickness>..<length>, so the number to drop is
#: the first for one and the second for the other.
_PLATE_KIND = re.compile(r"^BL\s*\d+\s*\*\s*(\d+)\s*-\s*(\d+)$")
_ANGLE_KIND = re.compile(r"^L\s*(\d+)\s*\*\s*\d+\s*\.\.\s*(\d+)$")


def kind_of(designation: str | None) -> str | None:
    """A designation with its thickness removed, or None if it has no shape.

    Deliberately crude, and only ever used to *suggest* a link. Two issues are
    never joined because they look alike - a reviewer says they are one
    question, because only a person knows whether the same answer applies.
    """
    if not designation:
        return None
    d = designation.strip()
    m = _PLATE_KIND.match(d)
    if m:
        return f"BL*{m.group(1)}-{m.group(2)}"
    m = _ANGLE_KIND.match(d)
    if m:
        return f"L{m.group(1)}*..{m.group(2)}"
    return d


def similar(con: sqlite3.Connection, issue_id: int) -> list[Row]:
    """Other issues that look like the same question, for a reviewer to confirm.

    Same question, same kind of part, not already joined to this one. Offered,
    never applied: the register proposes and a person decides.
    """
    me = con.execute("SELECT * FROM issues WHERE id=?", (issue_id,)).fetchone()
    if me is None:
        return []
    mine = kind_of(me["designation"])
    if mine is None:
        return []
    rows = con.execute(
        "SELECT * FROM issues WHERE code=? AND id!=?"
        " AND (class_id IS NULL OR class_id IS NOT ?)",
        (me["code"], issue_id, me["class_id"])).fetchall()
    return [_row(r) for r in rows if kind_of(r["designation"]) == mine]


def link(con: sqlite3.Connection, issue_ids, author: str = "reviewer") -> str:
    """Say that these issues are one question, and return the class they share.

    Joining an issue that is already in a class pulls the whole class in, so a
    reviewer never ends up with two half-linked groups that can be answered
    differently.

    If any member is already answered, the rest are brought into line with it
    immediately - the point of linking is that one answer covers them all, and
    that has to be true of an answer already given as well as the next one.
    """
    ids = list(dict.fromkeys(int(i) for i in issue_ids))
    if len(ids) < 2:
        raise ValueError("linking needs at least two issues")
    marks = ",".join("?" * len(ids))
    existing = [r["class_id"] for r in con.execute(
        f"SELECT DISTINCT class_id FROM issues WHERE id IN ({marks})", ids)
        if r["class_id"]]
    class_id = existing[0] if existing else f"k-{min(ids):04d}"

    con.execute(f"UPDATE issues SET class_id=? WHERE id IN ({marks})",
                [class_id] + ids)
    for old in existing[1:]:
        con.execute("UPDATE issues SET class_id=? WHERE class_id=?",
                    (class_id, old))
    con.commit()

    done = con.execute(
        "SELECT * FROM issues WHERE class_id=? AND resolved=1"
        " ORDER BY resolved_at DESC LIMIT 1", (class_id,)).fetchone()
    if done:
        _spread(con, class_id, done["resolution"], None,
                bool(done["teaches"]), author, exclude=done["id"])
    return class_id


def members(con: sqlite3.Connection, class_id: str) -> list[Row]:
    return [_row(r) for r in con.execute(
        "SELECT * FROM issues WHERE class_id=? ORDER BY sheet, part",
        (class_id,))]


def _spread(con: sqlite3.Connection, class_id: str, answered: str,
            value: str | None, teaches: bool, author: str,
            exclude: int | None = None) -> int:
    """Give the same answer to every other member of a class."""
    rows = con.execute(
        "SELECT id FROM issues WHERE class_id=? AND id IS NOT ?",
        (class_id, exclude)).fetchall()
    now = _now()
    n = 0
    for r in rows:
        con.execute(
            "INSERT INTO answers (issue_id, answered, value, teaches, author, at)"
            " VALUES (?,?,?,?,?,?)",
            (r["id"], answered, value, int(bool(teaches)),
             f"{author} (via class {class_id})", now))
        con.execute(
            "UPDATE issues SET resolved=1, resolution=?, resolved_by=?,"
            " resolved_at=?, teaches=? WHERE id=?",
            (answered, f"{author} (via class {class_id})", now,
             int(bool(teaches)), r["id"]))
        n += 1
    con.commit()
    return n


def reopen(con: sqlite3.Connection, issue_id: int, author: str = "reviewer") -> None:
    """Withdraw an answer without deleting it."""
    con.execute(
        "INSERT INTO answers (issue_id, answered, value, teaches, author, at)"
        " VALUES (?,?,?,?,?,?)",
        (issue_id, "__reopened__", None, 0, author, _now()))
    con.execute(
        "UPDATE issues SET resolved=0, resolution=NULL, resolved_by=NULL,"
        " resolved_at=NULL WHERE id=?", (issue_id,))
    con.commit()


def open_issues(con: sqlite3.Connection, sheet: str | None = None) -> list[Row]:
    sql = ("SELECT * FROM issues WHERE resolved=0"
           + (" AND sheet=?" if sheet else "")
           + " ORDER BY sheet, part, code")
    return [_row(r) for r in con.execute(sql, (sheet,) if sheet else ())]


def answers_for(con: sqlite3.Connection, sheet: str) -> list[dict]:
    """The answers that still stand on a sheet, oldest first, ready to apply.

    Shaped the way the reader wants them, so the register can replace the
    per-sheet file without the reader knowing where they came from.

    Withdrawal has to be honoured here or it does nothing. Reopening writes a
    marker and clears the ``resolved`` column, but the earlier answer is still
    in the history - and handed back regardless, a withdrawn answer goes on
    being applied on every build while the register shows the issue as open.
    So only answers given *after* the last withdrawal count.
    """
    rows = con.execute(
        "SELECT a.id, i.part, i.code, a.answered, a.value, a.teaches,"
        " a.author, a.at FROM answers a JOIN issues i ON i.id = a.issue_id"
        " WHERE i.sheet=? ORDER BY a.id", (sheet,)).fetchall()

    withdrawn: dict[tuple[str, str], int] = {}
    for r in rows:
        if r["answered"] == "__reopened__":
            withdrawn[(r["part"], r["code"])] = r["id"]

    return [{"part": r["part"], "question": r["code"], "answered": r["answered"],
             "value": r["value"], "teaches": bool(r["teaches"]),
             "author": r["author"], "at": r["at"]}
            for r in rows
            if r["answered"] not in ("__reopened__", FIXED_ITSELF)
            and r["id"] > withdrawn.get((r["part"], r["code"]), 0)]


#: Recorded as the resolution when the reader simply stopped raising a
#: question. Kept distinct from a person's answer on purpose: "nobody needs to
#: decide this any more" and "somebody decided it" are different facts, and
#: counting them together would let a fixed bug look like review progress.
FIXED_ITSELF = "__no_longer_raised__"


def sweep(con: sqlite3.Connection, sheet: str, still_open: set[int],
          note: str = "the reader no longer raises it") -> int:
    """Close the issues on a sheet that this run did not raise.

    Without this the register only ever grows. Fixing the extractor so that
    576, 577 and 578 read their own outlines left all three sitting in the
    list as open questions, which is the register telling a reviewer to go
    and answer something nobody is asking.
    """
    rows = con.execute(
        "SELECT id FROM issues WHERE sheet=? AND resolved=0", (sheet,)).fetchall()
    gone = [r["id"] for r in rows if r["id"] not in still_open]
    now = _now()
    for issue_id in gone:
        con.execute(
            "INSERT INTO answers (issue_id, answered, value, teaches, author, at)"
            " VALUES (?,?,?,0,?,?)",
            (issue_id, FIXED_ITSELF, note, "the reader", now))
        con.execute(
            "UPDATE issues SET resolved=1, resolution=?, resolved_by=?,"
            " resolved_at=? WHERE id=?",
            (FIXED_ITSELF, "the reader", now, issue_id))
    con.commit()
    return len(gone)


def summary(con: sqlite3.Connection) -> dict:
    r = con.execute(
        "SELECT COUNT(*) n, SUM(resolved) done, COUNT(DISTINCT sheet) sheets,"
        " SUM(teaches) taught,"
        " SUM(resolution = ?) selffixed FROM issues", (FIXED_ITSELF,)).fetchone()
    answered = (r["done"] or 0) - (r["selffixed"] or 0)
    return {"issues": r["n"] or 0, "resolved": r["done"] or 0,
            "answered": answered, "no_longer_raised": r["selffixed"] or 0,
            "open": (r["n"] or 0) - (r["done"] or 0),
            "sheets": r["sheets"] or 0, "rules_taught": r["taught"] or 0}


def to_csv(con: sqlite3.Connection, out: str | Path) -> Path:
    """The register as a spreadsheet, for reading away from the tool."""
    import csv
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = con.execute(
        "SELECT sheet, part, assembly, designation, code, heading, costs,"
        " resolved, resolution, resolved_by, resolved_at, teaches,"
        " first_seen, last_seen FROM issues ORDER BY resolved, sheet, part"
    ).fetchall()
    with out.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow([d[0] for d in con.execute(
            "SELECT sheet, part, assembly, designation, code, heading, costs,"
            " resolved, resolution, resolved_by, resolved_at, teaches,"
            " first_seen, last_seen FROM issues LIMIT 0").description])
        for r in rows:
            w.writerow(list(r))
    return out


def import_yaml(con: sqlite3.Connection, sheet: str, path: str | Path) -> int:
    """Bring a per-sheet YAML decision file into the register.

    The file format this replaces. Kept so nothing anyone already answered is
    lost in the move.
    """
    import yaml
    path = Path(path)
    if not path.is_file():
        return 0
    rows = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    for r in rows:
        answer(con, sheet, str(r.get("part")), r.get("question") or "",
               r.get("answered") or "", r.get("value"),
               bool(r.get("teaches")), r.get("author") or "reviewer")
    return len(rows)


def close(con: sqlite3.Connection) -> None:
    with closing(con):
        pass
