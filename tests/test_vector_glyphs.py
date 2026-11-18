"""Reading text that was exported as geometry.

Drawing 00007662 carries no font: ``get_text`` returns nothing while
``get_drawings`` returns eleven thousand paths, because every character has been
converted to the strokes that draw it. The saving grace is that a plotter emits
the same character as the same strokes every time, so two instances differ by
their origin and nothing else - which makes grouping exact rather than
statistical.

Two things bit during development and both are pinned here. Rounding: at two
decimal places export jitter split one character into 2,410 shapes instead of
351. And rotation: folding the four quarter-turns into one canonical form looks
like it saves naming ``5`` four times, and silently merges ``6`` with ``9``,
which are the same strokes turned through 180 degrees. That was caught only
because one shape read ``6`` in 526 and ``9`` in 692 on the same chain.
"""

from __future__ import annotations

import pytest

pymupdf = pytest.importorskip("pymupdf")

from src.vector_glyphs import (NOT_TEXT, Glyph, VectorGlyphBook,  # noqa: E402
                               drop_wipeouts, find_glyphs, group_shapes,
                               path_points, read_run, runs, shape_key)


def _key(n: int) -> tuple:
    """A stand-in shape. Keys are point tuples, so the book can store them."""
    return ((0.0, 0.0), (float(n), 5.0), (3.0, float(n)))


def _g(key, x0, y0, x1=None, y1=None):
    return Glyph(key=key, turns=0, x0=x0, y0=y0,
                 x1=x1 if x1 is not None else x0 + 5,
                 y1=y1 if y1 is not None else y0 + 7)


# -- the shape of a character ---------------------------------------------

def test_the_same_strokes_in_two_places_are_one_shape():
    """The whole basis. Subtract the origin and two instances are identical."""
    pts = [(0.0, 0.0), (3.0, 0.0), (3.0, 5.0)]
    assert shape_key(pts, 3.0, 5.0)[0] == shape_key(pts, 3.0, 5.0)[0]


def test_export_jitter_below_a_point_is_rounded_away():
    """Coordinates carry sub-point noise. At two decimal places the same
    character split into 2,410 shapes instead of 351."""
    a = [(0.0, 0.0), (3.02, 0.01), (2.98, 5.03)]
    b = [(0.0, 0.0), (2.97, 0.02), (3.01, 4.98)]
    assert shape_key(a, 3.0, 5.0)[0] == shape_key(b, 3.0, 5.0)[0]


def test_a_character_and_the_same_character_upside_down_are_different_shapes():
    """``9`` is ``6`` turned through 180 degrees in this font. Normalising over
    rotation merges them, and a merged 6/9 reaches the model as a wrong
    dimension with nothing to show it went wrong."""
    six = [(0.0, 0.0), (0.0, 5.0), (3.0, 5.0), (3.0, 3.0), (0.0, 3.0)]
    nine = [(3.0 - x, 5.0 - y) for x, y in six]
    assert shape_key(six, 3.0, 5.0)[0] != shape_key(nine, 3.0, 5.0)[0]


def test_two_different_characters_are_different_shapes():
    assert (shape_key([(0.0, 0.0), (3.0, 0.0), (3.0, 5.0)], 3.0, 5.0)[0]
            != shape_key([(0.0, 5.0), (3.0, 5.0), (3.0, 0.0)], 3.0, 5.0)[0])


# -- blanking boxes -------------------------------------------------------

def test_a_box_drawn_behind_a_number_is_not_a_character():
    """CAD masks its own dimension line behind the figures. Tested by shape it
    is missed - the text is oblique, so the box is a parallelogram - and the two
    commonest shapes on the whole sheet turned out to be wipeouts, one per text
    size. Between them they made every ``50`` a three-character string."""
    number = (10.0, 10.0, 22.0, 17.0)
    five = (11.0, 10.2, 16.0, 17.0)
    zero = (16.2, 10.2, 20.5, 17.0)
    assert drop_wipeouts([number, five, zero]) == [0]


def test_a_character_is_not_dropped_for_sitting_beside_another():
    assert drop_wipeouts([(0.0, 0.0, 5.0, 7.0), (5.2, 0.0, 10.0, 7.0)]) == []


def test_nothing_to_test_drops_nothing():
    assert drop_wipeouts([]) == []


# -- strings --------------------------------------------------------------

def test_characters_side_by_side_are_one_string():
    out = runs([_g(_key(1), 10.0, 20.0), _g(_key(2), 15.4, 20.0),
                _g(_key(3), 20.8, 20.0)])
    assert [len(r) for r in out] == [3]


def test_a_gap_ends_a_string():
    out = runs([_g(_key(1), 10.0, 20.0), _g(_key(2), 15.4, 20.0),
                _g(_key(3), 60.0, 20.0)])
    assert sorted(len(r) for r in out) == [1, 2]


def test_a_different_baseline_is_a_different_string():
    out = runs([_g(_key(1), 10.0, 20.0), _g(_key(2), 15.4, 20.0),
                _g(_key(3), 10.0, 40.0), _g(_key(4), 15.4, 40.0)])
    assert sorted(len(r) for r in out) == [2, 2]


def test_a_string_set_on_its_side_is_gathered_down_the_column():
    """Stacked on a shared column, one character advance apart."""
    out = runs([_g(_key(1), 10.0, 20.0, 15.0, 25.0),
                _g(_key(2), 10.0, 25.4, 15.0, 30.4),
                _g(_key(3), 10.0, 30.8, 15.0, 35.8)])
    assert [len(r) for r in out] == [3]


def test_a_narrow_character_does_not_end_a_number():
    """``1`` is narrow and leaves a wide ink gap after it. Measured on the ink,
    every Poz balloon on the sheet came apart there - 1554 read as 1 then 554 -
    and so did the length in L65*5..3472. Origin to origin it holds together."""
    one = _g(_key(1), 100.0, 20.0, 101.9, 27.0)      # 1.9 wide, 7 tall
    five = _g(_key(2), 105.5, 20.0, 110.7, 27.0)     # 3.6 pt of clear air after it
    assert [len(r) for r in runs([one, five])] == [2]


def test_a_real_gap_between_two_values_still_separates_them():
    """Chain values sit a long way apart - the median between strings was 3.2
    character heights against 1.1 within one."""
    a = _g(_key(1), 100.0, 20.0, 105.0, 27.0)
    b = _g(_key(2), 130.0, 20.0, 135.0, 27.0)
    assert sorted(len(r) for r in runs([a, b])) == [1, 1]


def test_strings_are_grouped_on_where_they_sit_not_on_their_shape():
    """``turns`` says which quarter-turn made a shape canonical, which is a fact
    about the shape and not about the page. Splitting the page on it put every
    character in a string of its own."""
    a = Glyph(key=_key(1), turns=0, x0=10.0, y0=20.0, x1=15.0, y1=27.0)
    b = Glyph(key=_key(2), turns=3, x0=15.4, y0=20.0, x1=20.4, y1=27.0)
    assert [len(r) for r in runs([a, b])] == [2]


# -- what a reviewer has said it reads ------------------------------------

def test_a_book_returns_what_it_was_taught():
    book = VectorGlyphBook("test")
    book.teach(((0.0, 0.0), (3.0, 5.0)), "7")
    assert book.read(((0.0, 0.0), (3.0, 5.0))) == "7"


def test_a_shape_nobody_has_named_reads_nothing():
    assert VectorGlyphBook("test").read(((1.0, 1.0),)) is None


def test_a_string_with_one_unnamed_character_is_not_half_read():
    """Half a dimension is not a dimension. A partial reading is exactly the
    kind of thing that looks usable and puts a hole in the wrong place."""
    book = VectorGlyphBook("test")
    book.teach(_key(1), "1")
    book.teach(_key(2), "9")
    text, missing = read_run([_g(_key(1), 0, 0), _g(_key(2), 6, 0),
                              _g(_key(3), 12, 0)], book)
    assert text is None
    assert missing == 1


def test_a_fully_named_string_reads():
    book = VectorGlyphBook("test")
    for k, ch in ((_key(1), "1"), (_key(2), "9"), (_key(3), "8")):
        book.teach(k, ch)
    assert read_run([_g(_key(1), 0, 0), _g(_key(2), 6, 0), _g(_key(3), 12, 0)],
                    book) == ("198", 0)


def test_a_string_on_its_side_reads_bottom_to_top():
    book = VectorGlyphBook("test")
    for k, ch in ((_key(1), "2"), (_key(2), "2"), (_key(3), "\u00d8")):
        book.teach(k, ch)
    run = [_g(_key(1), 10, 10, 15, 15), _g(_key(2), 10, 17, 15, 22),
           _g(_key(3), 10, 24, 15, 29)]
    assert read_run(run, book)[0] == "\u00d822"


def test_a_centre_mark_caught_in_a_text_lane_does_not_become_a_digit():
    """The hole centre marks are glyph-sized and sit among the dimensions.
    Named as not-text they are refused; left unnamed they would be too, but then
    a reviewer would keep being asked to name them."""
    book = VectorGlyphBook("test")
    book.teach(_key(1), "5")
    book.teach(_key(2), NOT_TEXT)
    assert read_run([_g(_key(1), 0, 0), _g(_key(2), 6, 0)], book)[0] is None


def test_a_book_survives_being_written_and_read_back(tmp_path, monkeypatch):
    import src.vector_glyphs as vg

    monkeypatch.setattr(vg, "_DIR", tmp_path)
    book = vg.VectorGlyphBook("eltel_pl")
    book.teach(((0.0, 0.0), (3.0, 5.0)), "\u00d822")
    book.save()
    again = vg.VectorGlyphBook.load("eltel_pl")
    assert again.read(((0.0, 0.0), (3.0, 5.0))) == "\u00d822"


def test_an_issuer_with_no_book_reads_nothing(tmp_path, monkeypatch):
    import src.vector_glyphs as vg

    monkeypatch.setattr(vg, "_DIR", tmp_path)
    assert len(vg.VectorGlyphBook.load("nobody")) == 0


# -- drawing-backed -------------------------------------------------------

from pathlib import Path  # noqa: E402

from src.drawings import find as _find_drawing  # noqa: E402

ELTEL = _find_drawing("00007662")


@pytest.mark.skipif(ELTEL is None, reason="ELTEL reference PDF not available")
def test_the_eltel_sheet_groups_into_a_nameable_number_of_shapes():
    """4,400 characters on the sheet, and 95% of them are covered by shapes seen
    three times or more - which is what makes naming them once affordable."""
    glyphs = find_glyphs(pymupdf.open(ELTEL)[0])
    shapes = group_shapes(glyphs)
    assert len(glyphs) > 4000
    assert len(shapes) < 500
    covered = sum(len(v) for v in shapes.values() if len(v) >= 3)
    assert covered / len(glyphs) > 0.9
