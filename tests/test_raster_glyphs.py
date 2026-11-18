"""Reading numerals off a drawing that arrived as pixels.

Nothing here recognises a digit. It groups ink that renders identically, so a
reviewer can say once what each group reads and every later sheet from that
issuer inherits the answer. The tests are therefore about the two things that
have to hold for that to be safe: ink that reads the same must group together,
and ink nobody has named must come back unnamed rather than guessed.

Measured on drawing 00007662 (ELTEL, ~1.7 px/mm): registering each patch on its
intensity centroid took the largest group from seven members to twenty-six, and
the six largest groups came out pure - 50, 25, 80, 90, 40, 20.
"""

from __future__ import annotations

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")

from src.raster_glyphs import (BOX, GlyphBook, cluster, find_glyphs,  # noqa: E402
                               signature, strip_rules)


def _sheet(w=200, h=60):
    return np.full((h, w), 255, np.uint8)


def _numeral(img, x, y, text="50", scale=0.3):
    cv2.putText(img, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale, 0, 1,
                cv2.LINE_AA)
    return img


# -- parting the lettering from the rules ---------------------------------

def test_a_numeral_sitting_on_its_dimension_line_is_parted_from_it():
    """The numerals a chain prints on the line share ink with it, and a
    component search returns the two as one blob a hundred pixels wide."""
    img = _sheet()
    cv2.line(img, (5, 30), (195, 30), 0, 1)          # the dimension line
    _numeral(img, 40, 33)

    # Before: one component 190 px wide - the line, with the numeral absorbed
    # into it and no longer separable from it.
    _n, _l, stats, _c = cv2.connectedComponentsWithStats(
        cv2.threshold(255 - img, 45, 255, cv2.THRESH_BINARY)[1], 8)
    assert max(int(s[cv2.CC_STAT_WIDTH]) for s in stats[1:]) > 150

    # After: the numeral, at a numeral's size.
    glyphs = find_glyphs(strip_rules(img))
    assert glyphs
    assert max(g.w for g in glyphs) < 40


def test_the_rules_themselves_are_not_glyphs():
    img = _sheet()
    cv2.line(img, (5, 20), (195, 20), 0, 1)
    cv2.line(img, (100, 5), (100, 55), 0, 1)
    assert find_glyphs(strip_rules(img)) == []


def test_a_blank_sheet_has_no_glyphs():
    assert find_glyphs(strip_rules(_sheet())) == []


def test_a_mark_too_small_to_have_a_shape_is_not_a_glyph():
    """Stray specks carry no shape to match on, and admitting them fills the
    book with groups that mean nothing."""
    img = _sheet()
    img[30, 40] = 0
    img[31, 41] = 0
    assert find_glyphs(strip_rules(img)) == []


# -- the signature --------------------------------------------------------

def test_a_signature_is_registered_so_sub_pixel_placement_does_not_matter():
    """The same number at x=99.2 antialiases differently from the same number at
    x=253.7. Registering on the intensity centroid is what makes the two
    comparable, and without it identical numerals cluster apart."""
    a = np.zeros((6, 8), np.uint8); a[2:5, 2:6] = 200
    b = np.zeros((6, 8), np.uint8); b[2:5, 3:7] = 200      # shifted one pixel
    sa, sb = signature(a), signature(b)
    assert float((sa * sb).mean()) > 0.95


def test_a_signature_has_the_registration_shape():
    sig = signature(np.full((6, 8), 180, np.uint8) * (np.eye(6, 8) > 0))
    assert sig.shape == (BOX[1], BOX[0])
    assert sig.mean() == pytest.approx(0.0, abs=1e-4)
    assert sig.std() == pytest.approx(1.0, abs=1e-3)


def test_ink_with_no_variation_has_no_signature():
    assert signature(np.zeros((6, 8), np.uint8)) is None
    assert signature(np.array([[]], np.uint8)) is None


def test_a_numeral_on_its_side_is_turned_upright_before_it_is_compared():
    """Hole callouts and cross dimensions are set on their side. A numeral
    rotated a quarter turn is a different picture of the same thing."""
    patch = np.zeros((6, 10), np.uint8); patch[1:5, 1:4] = 220
    upright = signature(patch)
    turned = signature(cv2.rotate(patch, cv2.ROTATE_90_COUNTERCLOCKWISE),
                       vertical=True)
    assert float((upright * turned).mean()) > 0.9


# -- grouping -------------------------------------------------------------

class _G:
    def __init__(self, sig):
        self.signature = sig


def _sig(seed, n=1):
    rng = np.random.default_rng(seed)
    base = rng.normal(size=(BOX[1], BOX[0])).astype(np.float32)
    base = (base - base.mean()) / base.std()
    return [_G(base) for _ in range(n)]


def test_ink_that_renders_the_same_groups_together():
    groups = cluster(_sig(1, 3) + _sig(2, 2))
    assert sorted(len(m) for _r, m in groups) == [2, 3]


def test_ink_that_renders_differently_does_not():
    groups = cluster(_sig(1) + _sig(2) + _sig(3))
    assert len(groups) == 3


def test_the_exemplar_is_a_real_piece_of_ink_off_the_sheet():
    """Not an average of the group - nothing on the sheet looks like an average,
    and a reviewer is being asked to read something real."""
    glyphs = _sig(7, 4)
    (rep, members), = cluster(glyphs)
    assert rep is glyphs[members[0]].signature


def test_nothing_to_group_gives_nothing():
    assert cluster([]) == []


# -- what a reviewer has said it reads ------------------------------------

def test_a_book_returns_what_it_was_taught():
    book = GlyphBook("test")
    sig = _sig(11)[0].signature
    book.teach(sig, "50")
    assert book.read(sig) == ("50", pytest.approx(1.0, abs=1e-4))


def test_ink_nobody_has_named_comes_back_unnamed():
    """The whole point. A near miss is not a weak answer to use cautiously - it
    is an unread numeral, and a misread station puts a hole where the detailer
    did not ask for one."""
    book = GlyphBook("test")
    book.teach(_sig(11)[0].signature, "50")
    reads, score = book.read(_sig(12)[0].signature)
    assert reads is None
    assert score < 0.9


def test_an_empty_book_reads_nothing_rather_than_failing():
    assert GlyphBook("test").read(_sig(1)[0].signature) == (None, 0.0)


def test_a_book_survives_being_written_and_read_back(tmp_path, monkeypatch):
    import src.raster_glyphs as rg

    monkeypatch.setattr(rg, "_DIR", tmp_path)
    book = rg.GlyphBook("eltel_pl")
    sig = _sig(21)[0].signature
    book.teach(sig, "Ø22")
    book.save()

    again = rg.GlyphBook.load("eltel_pl")
    assert len(again) == 1
    assert again.read(sig)[0] == "Ø22"


def test_an_issuer_with_no_book_yet_reads_nothing(tmp_path, monkeypatch):
    """Detached, like the notation profiles and the decision store: no book on
    disk means nothing is read, not that something is invented."""
    import src.raster_glyphs as rg

    monkeypatch.setattr(rg, "_DIR", tmp_path)
    assert len(rg.GlyphBook.load("nobody")) == 0


def test_two_shapes_can_read_the_same_thing():
    """The sheet sets the same callout at more than one size, so several groups
    legitimately carry one reading."""
    book = GlyphBook("test")
    a, b = _sig(31)[0].signature, _sig(32)[0].signature
    book.teach(a, "Ø22")
    book.teach(b, "Ø22")
    assert book.read(a)[0] == book.read(b)[0] == "Ø22"
