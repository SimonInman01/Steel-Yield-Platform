"""The register: every open question across every drawing, and its history.

Two things drove it. A per-sheet file cannot answer "what is still open across
the job", which is the question a person actually has; and two decision stores
had already grown up separately in this codebase before anyone noticed.

The shape is a simple ``resolved`` column for what is open now, over an
append-only history of every answer ever given. These tests hold the thing that
makes both safe: the column is derived from the history, so the two cannot
disagree, and nothing is ever deleted.
"""

from __future__ import annotations

import pytest

from src import issue_register as reg


class _Q:
    def __init__(self, code="PLATE_OUTLINE_IS_THE_GROSS_BLANK"):
        self.code = code
        self.heading = "Is a shape drawn for this plate?"
        self.happened = "the label states BL10*330-429"
        self.costs = "the mitre is missing"
        self.raw = code + ": no plate detail matched"


class _P:
    def __init__(self, mark="576"):
        self.part_mark = mark
        self.assembly_mark = "00007662"
        self.designation = "BL10*330-429"


@pytest.fixture
def con(tmp_path):
    c = reg.connect(tmp_path / "r.sqlite")
    yield c
    c.close()


# -- what is open ---------------------------------------------------------

def test_a_question_seen_is_recorded_open(con):
    reg.see(con, "00007662", _P(), _Q())
    assert [r.part for r in reg.open_issues(con)] == ["576"]


def test_the_same_question_seen_twice_is_one_row(con):
    """The reader raises it on every run. A register that added a row each
    time would drown the real count."""
    reg.see(con, "00007662", _P(), _Q())
    reg.see(con, "00007662", _P(), _Q())
    assert len(reg.open_issues(con)) == 1


def test_seeing_it_again_does_not_reopen_an_answered_one(con):
    """The reader keeps raising a question until its answer is applied. If
    that reopened the issue, nothing would ever show as done."""
    reg.see(con, "00007662", _P(), _Q())
    reg.answer(con, "00007662", "576", _Q().code, "no_detail")
    reg.see(con, "00007662", _P(), _Q())
    assert reg.open_issues(con) == []


def test_the_same_part_mark_on_another_sheet_is_another_issue(con):
    reg.see(con, "00007662", _P(), _Q())
    reg.see(con, "00007663", _P(), _Q())
    assert len(reg.open_issues(con)) == 2
    assert len(reg.open_issues(con, "00007662")) == 1


# -- the resolved column over the history ---------------------------------

def test_answering_resolves_it_and_says_what_was_decided(con):
    reg.see(con, "00007662", _P(), _Q())
    reg.answer(con, "00007662", "576", _Q().code, "no_detail",
               teaches=True, author="fabricator")
    row = con.execute("SELECT * FROM issues").fetchone()
    assert row["resolved"] == 1
    assert row["resolution"] == "no_detail"
    assert row["resolved_by"] == "fabricator"
    assert row["teaches"] == 1


def test_changing_your_mind_keeps_both_answers(con):
    """A register that quietly forgets what it used to say is not a record."""
    reg.see(con, "00007662", _P(), _Q())
    reg.answer(con, "00007662", "576", _Q().code, "no_detail")
    reg.answer(con, "00007662", "576", _Q().code, "drawn_elsewhere")
    history = con.execute("SELECT answered FROM answers ORDER BY id").fetchall()
    assert [h["answered"] for h in history] == ["no_detail", "drawn_elsewhere"]


def test_the_column_always_agrees_with_the_latest_answer(con):
    """Maintained separately they drift, and then the simple view lies."""
    reg.see(con, "00007662", _P(), _Q())
    reg.answer(con, "00007662", "576", _Q().code, "no_detail")
    reg.answer(con, "00007662", "576", _Q().code, "drawn_elsewhere")
    row = con.execute("SELECT resolution FROM issues").fetchone()
    last = con.execute(
        "SELECT answered FROM answers ORDER BY id DESC LIMIT 1").fetchone()
    assert row["resolution"] == last["answered"]


def test_reopening_withdraws_the_answer_without_deleting_it(con):
    reg.see(con, "00007662", _P(), _Q())
    reg.answer(con, "00007662", "576", _Q().code, "no_detail")
    issue_id = con.execute("SELECT id FROM issues").fetchone()["id"]
    reg.reopen(con, issue_id)
    assert len(reg.open_issues(con)) == 1
    assert con.execute("SELECT COUNT(*) c FROM answers").fetchone()["c"] == 2


def test_a_withdrawn_answer_is_not_handed_back_to_the_reader(con):
    """Withdrawal has to be honoured where the answers are read, or it does
    nothing. This test previously asserted the opposite of its own name and
    locked the bug in: an answer withdrawn from 576 went on being applied on
    every build while the register showed the issue as open."""
    reg.see(con, "00007662", _P(), _Q())
    reg.answer(con, "00007662", "576", _Q().code, "no_detail")
    reg.reopen(con, con.execute("SELECT id FROM issues").fetchone()["id"])
    assert reg.answers_for(con, "00007662") == []


def test_answering_again_after_withdrawing_stands(con):
    reg.see(con, "00007662", _P(), _Q())
    reg.answer(con, "00007662", "576", _Q().code, "no_detail")
    reg.reopen(con, con.execute("SELECT id FROM issues").fetchone()["id"])
    reg.answer(con, "00007662", "576", _Q().code, "drawn_elsewhere")
    assert [a["answered"] for a in reg.answers_for(con, "00007662")] ==         ["drawn_elsewhere"]


# -- answers handed back to the reader ------------------------------------

def test_answers_come_back_oldest_first(con):
    reg.see(con, "00007662", _P(), _Q())
    reg.answer(con, "00007662", "576", _Q().code, "no_detail")
    reg.answer(con, "00007662", "576", _Q().code, "drawn_elsewhere")
    got = [a["answered"] for a in reg.answers_for(con, "00007662")]
    assert got == ["no_detail", "drawn_elsewhere"]


def test_an_answer_to_a_question_never_seen_is_kept_not_refused(con):
    """The reader may have changed since. It is still a thing a person said."""
    reg.answer(con, "00007662", "999", "SOME_CODE", "whatever")
    assert reg.answers_for(con, "00007662")


# -- across the job -------------------------------------------------------

def test_the_summary_counts_across_every_sheet(con):
    reg.see(con, "00007662", _P("576"), _Q())
    reg.see(con, "00007663", _P("577"), _Q())
    reg.answer(con, "00007662", "576", _Q().code, "no_detail", teaches=True)
    s = reg.summary(con)
    assert s == {"issues": 2, "resolved": 1, "answered": 1,
                 "no_longer_raised": 0, "open": 1, "sheets": 2,
                 "rules_taught": 1}


def test_it_exports_as_a_spreadsheet(con, tmp_path):
    reg.see(con, "00007662", _P(), _Q())
    out = reg.to_csv(con, tmp_path / "reg.csv")
    text = out.read_text(encoding="utf-8-sig")
    assert "resolved" in text.splitlines()[0]
    assert "576" in text


def test_an_empty_register_summarises_to_zero(con):
    assert reg.summary(con)["issues"] == 0


# -- one answer covering several sheets -----------------------------------
#
# 579 on 00007662 is BL20*50-50 and 628 on 00007663 is BL18*50-50: the same
# 50 x 50 square packer, the same question, a different thickness. Asked twice
# it can be answered two different ways, which is worse than asking twice.
#
# Linking is always a person's act. The register suggests candidates; it never
# joins two issues because they look alike, because only a person knows whether
# the same answer really applies.

def _seen(con, sheet, mark, designation, code="MARK_MAY_BE_AN_ASSEMBLY"):
    p, q = _P(mark), _Q(code)
    p.designation = designation
    q.heading = f"Does {mark} hold other parts?"
    return reg.see(con, sheet, p, q)


def test_thickness_is_what_two_plates_of_a_kind_differ_by():
    assert reg.kind_of("BL20*50-50") == reg.kind_of("BL18*50-50")


def test_a_different_shape_is_a_different_kind():
    assert reg.kind_of("BL20*50-50") != reg.kind_of("BL10*330-429")


def test_an_angle_s_thickness_is_its_second_field_not_its_first():
    """Plates read BL<thickness>*<width>-<length> and angles
    L<leg>*<thickness>..<length>. Dropping the first number for both groups
    every leg size together, which is not the same part at all."""
    assert reg.kind_of("L100*8..8264") == reg.kind_of("L100*7..8264")
    assert reg.kind_of("L100*8..8264") != reg.kind_of("L250*8..8264")


def test_the_register_offers_the_match_but_does_not_make_it(con):
    a = _seen(con, "00007662", "579", "BL20*50-50")
    _seen(con, "00007663", "628", "BL18*50-50")
    assert [r.part for r in reg.similar(con, a)] == ["628"]
    # offered only - nothing has been joined
    assert con.execute("SELECT COUNT(*) c FROM issues WHERE class_id IS NOT NULL"
                       ).fetchone()["c"] == 0


def test_a_different_question_on_a_matching_part_is_not_offered(con):
    a = _seen(con, "00007662", "579", "BL20*50-50")
    _seen(con, "00007663", "628", "BL18*50-50", code="PLATE_OUTLINE_IS_THE_GROSS_BLANK")
    assert reg.similar(con, a) == []


def test_answering_one_answers_the_whole_class(con):
    a = _seen(con, "00007662", "579", "BL20*50-50")
    b = _seen(con, "00007663", "628", "BL18*50-50")
    reg.link(con, [a, b])
    reg.answer(con, "00007662", "579", "MARK_MAY_BE_AN_ASSEMBLY",
               "standalone_plate", teaches=True, author="fabricator")
    other = con.execute("SELECT * FROM issues WHERE id=?", (b,)).fetchone()
    assert other["resolved"] == 1
    assert other["resolution"] == "standalone_plate"


def test_the_answer_says_it_came_from_the_link(con):
    """A reviewer looking at 628 must be able to see they never answered it -
    it followed 579. Recorded as their own answer it would look like two
    independent confirmations of the same thing."""
    a = _seen(con, "00007662", "579", "BL20*50-50")
    b = _seen(con, "00007663", "628", "BL18*50-50")
    reg.link(con, [a, b])
    reg.answer(con, "00007662", "579", "MARK_MAY_BE_AN_ASSEMBLY",
               "standalone_plate", author="fabricator")
    row = con.execute("SELECT resolved_by FROM issues WHERE id=?", (b,)).fetchone()
    assert "via class" in row["resolved_by"]


def test_the_reader_on_the_other_sheet_inherits_the_answer(con):
    a = _seen(con, "00007662", "579", "BL20*50-50")
    b = _seen(con, "00007663", "628", "BL18*50-50")
    reg.link(con, [a, b])
    reg.answer(con, "00007662", "579", "MARK_MAY_BE_AN_ASSEMBLY",
               "standalone_plate")
    got = reg.answers_for(con, "00007663")
    assert [x["part"] for x in got] == ["628"]
    assert got[0]["answered"] == "standalone_plate"


def test_linking_to_an_already_answered_issue_settles_the_new_one(con):
    """The point of a link is that one answer covers them all, and that has to
    hold for an answer already given as well as the next one."""
    a = _seen(con, "00007662", "579", "BL20*50-50")
    reg.answer(con, "00007662", "579", "MARK_MAY_BE_AN_ASSEMBLY",
               "standalone_plate")
    b = _seen(con, "00007663", "628", "BL18*50-50")
    reg.link(con, [a, b])
    assert con.execute("SELECT resolved FROM issues WHERE id=?",
                       (b,)).fetchone()["resolved"] == 1


def test_joining_a_class_pulls_the_whole_class_in(con):
    """Otherwise a reviewer ends up with two half-linked groups that can be
    answered differently - the thing linking exists to prevent."""
    a = _seen(con, "00007662", "579", "BL20*50-50")
    b = _seen(con, "00007663", "628", "BL18*50-50")
    c = _seen(con, "00007664", "728", "BL16*50-50")
    first = reg.link(con, [a, b])
    reg.link(con, [b, c])
    assert len({r.id for r in reg.members(con, first)}) == 3


def test_a_link_needs_two_issues(con):
    with pytest.raises(ValueError):
        reg.link(con, [_seen(con, "00007662", "579", "BL20*50-50")])


def test_a_register_from_before_the_feature_still_opens(tmp_path):
    """A reviewer should not have to start a new register to get a new column."""
    import sqlite3
    path = tmp_path / "old.sqlite"
    old = sqlite3.connect(str(path))
    old.execute("CREATE TABLE issues (id INTEGER PRIMARY KEY, sheet TEXT,"
                " part TEXT, code TEXT, designation TEXT, heading TEXT,"
                " first_seen TEXT, last_seen TEXT, resolved INTEGER DEFAULT 0,"
                " resolution TEXT, resolved_by TEXT, resolved_at TEXT,"
                " teaches INTEGER DEFAULT 0)")
    old.execute("INSERT INTO issues (sheet, part, code, first_seen, last_seen)"
                " VALUES ('s','579','C','t','t')")
    old.commit()
    old.close()
    c = reg.connect(path)
    assert "class_id" in {r["name"] for r in c.execute("PRAGMA table_info(issues)")}
    assert len(reg.open_issues(c)) == 1
    c.close()


# -- questions the reader stops asking ------------------------------------
#
# Fixing the extractor so 576, 577 and 578 read their own outlines left all
# three sitting in the register as open questions. That is the register
# telling a reviewer to go and answer something nobody is asking.
#
# Closed, but not as an answer. "Nobody needs to decide this any more" and
# "somebody decided it" are different facts, and counting them together lets a
# fixed bug look like review progress.

def test_an_issue_the_run_did_not_raise_is_closed(con):
    a = _seen(con, "00007662", "576", "BL10*330-429")
    reg.sweep(con, "00007662", still_open=set())
    assert reg.open_issues(con) == []
    assert con.execute("SELECT resolution FROM issues WHERE id=?",
                       (a,)).fetchone()["resolution"] == reg.FIXED_ITSELF


def test_one_still_raised_stays_open(con):
    a = _seen(con, "00007662", "576", "BL10*330-429")
    b = _seen(con, "00007662", "577", "BL10*287-372")
    reg.sweep(con, "00007662", still_open={b})
    assert [r.id for r in reg.open_issues(con)] == [b]


def test_another_sheet_is_not_touched(con):
    _seen(con, "00007663", "624", "BL10*315-454")
    reg.sweep(con, "00007662", still_open=set())
    assert [r.sheet for r in reg.open_issues(con)] == ["00007663"]


def test_a_reviewer_s_answer_is_not_overwritten_by_a_sweep(con):
    a = _seen(con, "00007662", "576", "BL10*330-429")
    reg.answer(con, "00007662", "576", "MARK_MAY_BE_AN_ASSEMBLY",
               "standalone_plate", author="fabricator")
    reg.sweep(con, "00007662", still_open=set())
    row = con.execute("SELECT * FROM issues WHERE id=?", (a,)).fetchone()
    assert row["resolution"] == "standalone_plate"
    assert row["resolved_by"] == "fabricator"


def test_a_self_fix_is_counted_apart_from_an_answer(con):
    _seen(con, "00007662", "576", "BL10*330-429")
    b = _seen(con, "00007662", "577", "BL10*287-372")
    reg.answer(con, "00007662", "577", "MARK_MAY_BE_AN_ASSEMBLY",
               "standalone_plate")
    reg.sweep(con, "00007662", still_open=set())
    s = reg.summary(con)
    assert s["answered"] == 1 and s["no_longer_raised"] == 1
    assert s["open"] == 0


def test_a_swept_issue_hands_nothing_to_the_reader(con):
    """It was never an answer. Fed back it would be applied as one."""
    _seen(con, "00007662", "576", "BL10*330-429")
    reg.sweep(con, "00007662", still_open=set())
    assert reg.answers_for(con, "00007662") == []
