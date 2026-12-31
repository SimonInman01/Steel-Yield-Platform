"""Feet-inches-fractions, as a US detailing sheet writes them.

    27-3 11/16   ->  27 ft 3 11/16 in
    5 1/2        ->  5 1/2 in
    3/4          ->  3/4 in
    27-113/16    ->  27 ft 1 13/16 in

The last form is the awkward one. A fraction set as a separate, raised path can
come back joined to the inches before it, and "27-113/16" then reads just as
plausibly as 27 ft 11 3/16 in - a difference of 4 3/4 inches that nothing
downstream could catch. It is resolved by the one rule a vulgar fraction always
obeys: the numerator is smaller than the denominator. 113 over 16 is not a
fraction, so the split can only be 1 and 13/16.
"""

from __future__ import annotations

import re

MM_PER_INCH = 25.4

_PATTERN = re.compile(
    r"""^\s*
    (?:(?P<feet>\d+)\s*-\s*)?          # feet, then a hyphen
    # Whole inches end at a space or at the end. Without the lookahead the
    # engine backtracks into the digits of a bare fraction, so 13/16 read as
    # 1 3/16 and 27-113/16 as 27 ft 11 3/16 - never reaching the numerator
    # rule below that exists to split it properly.
    (?:(?P<inches>\d+)(?=\s|$)\s*)?    # whole inches
    (?:(?P<num>\d+)\s*/\s*(?P<den>\d+))?   # and a vulgar fraction
    \s*$""",
    re.VERBOSE,
)


class ImperialError(ValueError):
    """The text is not a dimension this sheet could have meant."""


def parse_inches(text: str) -> float:
    """Inches from a detailing dimension. Raises rather than guess."""
    raw = text.strip().replace("–", "-").replace("—", "-")
    # Some issuers write the marks and some do not: SDS2 exports 24-8 7/16,
    # the ACY9 beams print 24'-8 7/16". They mean the same thing, and a
    # reader that takes only one of them reads half the sheets it is given.
    for mark in ("'", "′", "’", '"', "″", "”"):
        raw = raw.replace(mark, " ")
    raw = " ".join(raw.split()).replace(" -", "-").replace("- ", "-")
    if not raw:
        raise ImperialError("empty dimension")
    m = _PATTERN.match(raw)
    if not m:
        raise ImperialError(f"not a dimension: {text!r}")

    feet = int(m.group("feet") or 0)
    inches = m.group("inches")
    num, den = m.group("num"), m.group("den")

    total = feet * 12.0
    if num is not None:
        den_v = int(den)
        if den_v <= 0:
            raise ImperialError(f"zero denominator in {text!r}")
        num_v = int(num)
        if num_v >= den_v:
            # The inches ran into the numerator. Peel digits off the front of
            # the numerator until what is left is a proper fraction; whatever
            # came off belongs to the inches.
            digits = num
            for cut in range(1, len(digits)):
                head, tail = digits[:cut], digits[cut:]
                if tail and int(tail) < den_v:
                    inches = (inches or "") + head
                    num_v = int(tail)
                    break
            else:
                raise ImperialError(
                    f"{num}/{den} is not a proper fraction and will not split: {text!r}")
        total += num_v / den_v
    if inches:
        total += float(inches)
    if m.group("feet") is None and inches is None and num is None:
        raise ImperialError(f"no value in {text!r}")
    return total


def parse_mm(text: str) -> float:
    return parse_inches(text) * MM_PER_INCH


def format_imperial(inches: float) -> str:
    """Back to sheet notation, for reporting what was read."""
    feet = int(inches // 12)
    rest = inches - feet * 12
    whole = int(rest)
    frac = rest - whole
    sixteenths = round(frac * 16)
    if sixteenths == 16:
        whole += 1
        sixteenths = 0
    out = f"{feet}-{whole}" if feet else f"{whole}"
    if sixteenths:
        num, den = sixteenths, 16
        while num % 2 == 0 and den > 1:
            num //= 2
            den //= 2
        out += f" {num}/{den}"
    return out
