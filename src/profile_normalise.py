"""Stage 3 - text, schedule and notation normalisation.

Resolves profile strings against the trusted catalogue. An unresolved profile is
returned with ``resolved=False`` and a block reason; it is never promoted to a
parametric IFC profile.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .fabrication_schema import MaterialDef, ProfileDef, SourceEvidence

_CAT_DIR = Path(__file__).resolve().parent.parent / "catalogues"

# Glyph repairs: Tekla/PDFsharp often emits a non-Unicode Ø and the replacement char.
GLYPH_FIXES = {
    "�": "Ø",   # replacement char used for diameter sign
    "Ø": "Ø",
    "∅": "Ø",
    "Φ": "Ø",
    "ø": "Ø",
}

_PLATE_RE = re.compile(
    r"^(?:PL|PLT|PLATE|FL)\s*"
    r"(?P<t>\d+(?:[.,]\d+)?)\s*[*x×X]\s*"
    r"(?P<w>\d+(?:[.,]\d+)?)"
    r"(?:\s*[*x×X]\s*(?P<l>\d+(?:[.,]\d+)?))?$",
    re.IGNORECASE,
)
_ISECTION_RE = re.compile(r"^(?P<fam>IPE|HEA|HEB|HEM|HE)\s*(?P<size>\d+)(?P<suffix>[AB]?)$", re.IGNORECASE)
_GRADE_RE = re.compile(r"^S\s?(\d{3})\s?([A-Z0-9]{0,3})$", re.IGNORECASE)

# Hole notation: 4xØ22, 4 No. Ø22, 4Ø22, Ø22
HOLE_NOTATION_RE = re.compile(
    r"(?:(?P<count>\d+)\s*(?:x|×|No\.?|st\.?)?\s*)?"
    r"Ø\s*(?P<dia>\d+(?:[.,]\d+)?)",
    re.IGNORECASE,
)


def repair_glyphs(text: str) -> str:
    for bad, good in GLYPH_FIXES.items():
        text = text.replace(bad, good)
    return text


def to_float(raw: str | None) -> float | None:
    """Parse a drawing number honouring decimal comma or point."""
    if raw is None:
        return None
    s = str(raw).strip().replace(" ", "")
    if not s:
        return None
    # 1.234,5 -> 1234.5   |   1,234.5 -> 1234.5
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


class Catalogues:
    """Trusted section and material data.

    Every profile catalogue in ``catalogues/profiles`` is loaded and merged, so a
    sheet detailed to one standard resolves against that standard without the
    caller choosing: EN designations (IPE, HEA, HEB) and AISC ones (W, S, M, HP)
    never collide. A family present in two files is merged section by section
    rather than replaced, and each file keeps its own ``_meta`` provenance.
    """

    def __init__(self, base: Path | None = None) -> None:
        base = base or _CAT_DIR
        self.profiles: dict = {"_meta": {}}
        for path in sorted((base / "profiles").glob("*.json")):
            block = json.loads(path.read_text(encoding="utf-8"))
            self.profiles["_meta"][path.stem] = block.get("_meta", {})
            for family, data in block.items():
                if family.startswith("_"):
                    continue
                existing = self.profiles.setdefault(
                    family, {"ifc_profile_class": data.get("ifc_profile_class"),
                             "sections": {}})
                # The DSTV code travels with the family, not with each section.
                # Dropping it here left every catalogued profile without the one
                # field a machine actually reads.
                if data.get("dstv_code"):
                    existing["dstv_code"] = data["dstv_code"]
                existing["sections"].update(data.get("sections", {}))
        self.materials = json.loads((base / "materials" / "en_materials.json").read_text(encoding="utf-8"))

    # -- profiles ---------------------------------------------------------
    def lookup_section(self, designation: str) -> tuple[str, str, dict] | None:
        key = designation.upper().replace(" ", "")
        for family, block in self.profiles.items():
            if family.startswith("_"):
                continue
            sections = block.get("sections", {})
            if key in sections:
                return family, block["ifc_profile_class"], sections[key]
        return None

    def resolve_profile(self, raw: str, evidence: SourceEvidence) -> ProfileDef:
        text = repair_glyphs(raw).strip()
        norm = text.upper().replace(" ", "")

        from .notation import active

        m = active().plate_pattern.match(norm) or _PLATE_RE.match(norm)
        if m:
            t = to_float(m.group("t"))
            w = to_float(m.group("w"))
            return ProfileDef(
                designation=f"PLT{m.group('t')}*{m.group('w')}",
                raw_text=raw,
                catalogue_id=None,
                family="PLT",
                ifc_profile_class="IfcArbitraryClosedProfileDef",
                dstv_code="B",
                resolved=t is not None and w is not None,
                thickness_mm=t,
                width_mm=w,
                block_reason=None if (t and w) else "PLATE_NOTATION_UNPARSED",
                evidence=evidence,
            )

        hit = self.lookup_section(norm)
        if hit and "h" not in hit[2]:
            # An angle or a hollow section, not an I. Both are catalogued by the
            # notation the drawings use - L70/7 is a rolled steel angle 70 x 70
            # x 7, KW80/4 a koker 80 x 80 x 4 - and both carry a leg or a face
            # rather than a web and a flange, so neither fits the I-section read
            # below. Each entry's mass is cross-checked against this drawing
            # set's own schedule, which is what makes the reading of the
            # notation a fact rather than a guess.
            family, ifc_class, d = hit
            return ProfileDef(
                designation=norm,
                raw_text=raw,
                catalogue_id=f"{'EN10056' if family == 'L' else 'EN10219'}:{norm}",
                family=family,
                ifc_profile_class=ifc_class,
                dstv_code=self.profiles.get(family, {}).get("dstv_code"),
                resolved=True,
                depth_mm=float(d["a"]),
                width_mm=float(d["b"]),
                thickness_mm=float(d["t"]),
                fillet_radius_mm=float(d.get("r1") or d.get("r") or 0.0) or None,
                mass_per_m=float(d["mass_per_m"]),
                evidence=evidence,
            )

        if hit:
            family, ifc_class, d = hit
            return ProfileDef(
                designation=norm,
                raw_text=raw,
                catalogue_id=f"EN10365:{norm}",
                family=family,
                ifc_profile_class=ifc_class,
                dstv_code=self.profiles.get(family, {}).get("dstv_code"),
                resolved=True,
                depth_mm=float(d["h"]),
                width_mm=float(d["b"]),
                web_thickness_mm=float(d["tw"]),
                flange_thickness_mm=float(d["tf"]),
                fillet_radius_mm=float(d["r"]),
                mass_per_m=float(d["mass_per_m"]),
                evidence=evidence,
            )

        family = None
        ms = _ISECTION_RE.match(norm)
        if ms:
            family = ms.group("fam").upper()
        return ProfileDef(
            designation=norm,
            raw_text=raw,
            family=family,
            resolved=False,
            block_reason="PROFILE_NOT_IN_CATALOGUE",
            evidence=evidence,
        )

    # -- materials --------------------------------------------------------
    def resolve_material(self, raw: str, evidence: SourceEvidence) -> MaterialDef:
        norm = raw.strip().upper().replace(" ", "")
        grades = self.materials["grades"]
        if norm in grades:
            g = grades[norm]
            return MaterialDef(
                grade=norm, raw_text=raw, standard=g["standard"],
                density_kg_m3=g["density_kg_m3"], resolved=True, evidence=evidence,
            )
        if _GRADE_RE.match(norm):
            # Structurally a grade but not in the catalogue: keep it, flag it.
            return MaterialDef(
                grade=norm, raw_text=raw, standard=None, resolved=False,
                evidence=SourceEvidence(**{**evidence.model_dump(), "note": "GRADE_NOT_IN_CATALOGUE"}),
            )
        return MaterialDef(grade=norm or "UNKNOWN", raw_text=raw, resolved=False, evidence=evidence)


def parse_hole_notation(text: str) -> list[tuple[int | None, float]]:
    """Return [(count, diameter_mm)] found in a note such as '4 x Ø22'."""
    out: list[tuple[int | None, float]] = []
    for m in HOLE_NOTATION_RE.finditer(repair_glyphs(text)):
        dia = to_float(m.group("dia"))
        if dia is None:
            continue
        count = int(m.group("count")) if m.group("count") else None
        out.append((count, dia))
    return out
