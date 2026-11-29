"""Who the product says it is, in one place.

The review page is meant to be shipped under someone else's name, so nothing
in it should hard-code ours. Everything a white-label deployment needs to
change lives here and in ``rules/brand.json`` beside it - a name, a short
descriptor, an accent colour, and optionally a logo.

Kept deliberately small. A brand file that can set arbitrary CSS is a brand
file that can break the layout on someone else's site, and the one thing a
reviewer must be able to trust is that the drawing is drawn correctly.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

RULES = Path(__file__).resolve().parent.parent / "rules" / "brand.json"

#: A colour we are willing to put in a stylesheet. Anything else is dropped
#: rather than sanitised, because a half-understood value in a theme is how a
#: page ends up with text the same colour as its background.
_COLOUR = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


@dataclass(frozen=True)
class Brand:
    """The name over the door."""

    product: str = "Part Creator"
    #: One short line under the name. Not a slogan; it says what this is.
    descriptor: str = "drawing-derived model review"
    #: Whose product this is. Separate from the product name because a
    #: white-label deployment changes one without the other: the tool keeps
    #: its name and the company over the door is whoever is shipping it.
    company: str | None = None
    #: The one colour the page takes from the brand: selection and emphasis.
    accent: str | None = None
    #: A data: URI. A URL would make the page fetch from somewhere at open,
    #: which a review copy handed to a fabricator must never do.
    logo_data_uri: str | None = None

    @property
    def css(self) -> str:
        if not self.accent:
            return ""
        return f":root{{--pick:{self.accent}}}"


def load(path: Path | None = None) -> Brand:
    """The deployment's brand, or ours if it has not set one."""
    path = path or RULES
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Brand()
    if not isinstance(raw, dict):
        return Brand()

    accent = raw.get("accent")
    if not (isinstance(accent, str) and _COLOUR.match(accent.strip())):
        accent = None
    logo = raw.get("logo_data_uri")
    if not (isinstance(logo, str) and logo.startswith("data:image/")):
        logo = None

    def text(key, fallback, limit=60):
        v = raw.get(key)
        return v.strip()[:limit] if isinstance(v, str) and v.strip() else fallback

    base = Brand()
    return Brand(product=text("product", base.product),
                 descriptor=text("descriptor", base.descriptor, 80),
                 company=text("company", base.company, 80) if raw.get("company")
                 else base.company,
                 accent=accent.strip() if accent else None,
                 logo_data_uri=logo)
