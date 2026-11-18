"""Which face of a section a view is looking at.

DSTV records a part's features per face, and a machine reads them that way, so
the face is the thing a detail has to land on. Which faces exist at all is a
property of the **profile code** - the fabricator's six, B, I, U, RO, M and RU -
not of the designation a drawing happens to print.

Getting this from the code rather than assuming an I-section is what lets an
angle be read. Until it was, the mapping was written out twice as "a top view is
the top flange", which is true of an I and a U and a hollow section and false of
everything else: an angle has two legs and no flange, so AN1's views mapped onto
faces the section does not have and its four holes - every station of which is
printed on the sheet - went nowhere.

Faces, in DSTV's letters:

``v``   the front, looking at the web or the standing leg
``o``   the top flange
``u``   the bottom flange, or an angle's lying leg
``h``   the rear, behind the web
"""

from __future__ import annotations

#: The faces each profile code carries.
#:
#: L is not among the six the fabricator listed. L70/7 and L90/9 are on this
#: drawing set and were confirmed as RSA 70x70x7 and 90x90x9, so they are
#: modelled here as the two legs an angle has - flagged in the catalogue for
#: confirmation of which code they are released under.
FACES_BY_CODE: dict[str, tuple[str, ...]] = {
    "I": ("v", "o", "u", "h"),
    "U": ("v", "o", "u"),
    "M": ("v", "o", "u", "h"),
    "L": ("v", "u"),
    "B": ("v",),
    "RO": ("v",),
    "RU": ("v",),
}

#: Which face each kind of view looks at, per code. A view of a face the section
#: does not have is not a mapping error to be papered over - it is the reason to
#: stop and say so.
_VIEW_FACE: dict[str, dict[str, str]] = {
    "I": {"FRONT": "v", "TOP": "o", "BOTTOM": "u", "REAR": "h"},
    "U": {"FRONT": "v", "TOP": "o", "BOTTOM": "u"},
    "M": {"FRONT": "v", "TOP": "o", "BOTTOM": "u", "REAR": "h"},
    # An angle has no flange. Seen from above or below it is the same lying leg.
    "L": {"FRONT": "v", "TOP": "u", "BOTTOM": "u"},
    "B": {"FRONT": "v", "TOP": "v", "BOTTOM": "v"},
    "RO": {"FRONT": "v", "TOP": "v", "BOTTOM": "v"},
    "RU": {"FRONT": "v", "TOP": "v", "BOTTOM": "v"},
}

#: A plan view is a top view by another name.
_VIEW_ALIASES = {"PLAN": "TOP", "ELEVATION": "FRONT"}


def faces_of(code: str | None) -> tuple[str, ...]:
    """The DSTV faces this profile code carries."""
    return FACES_BY_CODE.get((code or "").upper(), ())


def face_for_view(code: str | None, view_kind: str | None) -> str | None:
    """The face a view of this section is looking at, or None if it says nothing.

    A section view carries a cut through the member rather than a face of it, and
    an unknown view kind is exactly that - unknown. Both return None so the
    caller reads nothing into them.
    """
    kind = _VIEW_ALIASES.get((view_kind or "").upper(), (view_kind or "").upper())
    return _VIEW_FACE.get((code or "").upper(), {}).get(kind)


def across_span_mm(code: str | None, face: str | None, profile) -> float | None:
    """What a hole's cross-position on this face is measured against.

    On a web or a standing leg that is the section depth; on a flange or a lying
    leg it is the width. Without it a printed edge distance cannot be turned into
    a position, and AN1's 35 is meaningless until it is known to be half of a
    70 mm leg.
    """
    if not profile or not face:
        return None
    if face in ("v", "h"):
        return profile.depth_mm
    if face in ("o", "u"):
        return profile.width_mm
    return None


def wall_thickness_mm(code: str | None, face: str | None, profile) -> float | None:
    """How deep a hole in this face has to be cut to clear it and no more.

    Running the void the whole section depth is the easy thing to do and it
    silently drills the far side too. An I's flange has its own thickness; an
    angle's leg and a hollow section's wall are the profile thickness.
    """
    if not profile or not face:
        return None
    c = (code or "").upper()
    if c in ("I", "U"):
        return (profile.flange_thickness_mm if face in ("o", "u")
                else profile.web_thickness_mm)
    if c in ("L", "M"):
        return profile.thickness_mm
    return profile.thickness_mm or profile.web_thickness_mm


def describe(code: str | None) -> str:
    """One line for a report or a block reason."""
    faces = faces_of(code)
    if not faces:
        return f"profile code {code!r} has no face model"
    return f"code {code} carries faces {', '.join(faces)}"
