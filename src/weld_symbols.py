"""Read ISO 2553 weld symbols from the drawing's vector geometry.

A weld symbol is not one shape but an assembly of them, and each piece has to be
found before the size means anything:

    arrowhead ──leader──> reference line ──> fillet triangle(s) + size numeral

The filled black triangle is the *arrowhead*, sitting on the joint; the weld
symbol proper is an unfilled right triangle standing on the reference line at the
far end of the leader. Reading the filled one as the weld symbol would put the
size against the wrong thing entirely.

A triangle above and below the reference line means a double-sided fillet. The
numeral to the left of a triangle is that side's size, and it overrides the
general note ("a=4 unless otherwise stated") for this joint only.
"""

from __future__ import annotations

import math
import re

from .pdf_vector import LineObj, SourceIndex

#: ISO 2553 writes a fillet's size with the letter that says which dimension
#: it is: ``a`` is the design throat, ``z`` the leg. They differ by root two
#: on an equal-leg fillet, and the throat is the one that carries the load.
#:
#: This was read backwards. The sheets say "Lassen a=4" - a 4 mm throat - and
#: the reader stored leg 4 and throat 2.83, specifying a weld about 30 per
#: cent under on the dimension that matters. Worse, the size pattern accepted
#: only a bare numeral, so a properly written "a4" beside a symbol matched
#: nothing and was dropped in silence.
SIZE_RE = re.compile(r"^(?:([az])\s*)?(\d+(?:[.,]\d+)?)(?:\s*([az]))?$",
                     re.IGNORECASE)

#: What a bare numeral means when the drawing does not say. ISO sheets in this
#: set write ``a``; AWS A2.4 would be ``z``. Taken from the sheet's own
#: general note where there is one, so the drawing decides rather than us.
DEFAULT_SIZE_KIND = "a"

ARROWHEAD_MAX_PT = 30.0
JOIN_TOL_PT = 2.5
SIZE_SEARCH_PT = 45.0
_NUM_RE = re.compile(r"^\d+(?:[.,]\d+)?$")


def read_size(text: str, default_kind: str = DEFAULT_SIZE_KIND):
    """A fillet size written the ISO way, as ``(kind, value)``.

    ``a4``, ``4a``, ``z6`` and a bare ``4`` are all read; the bare one takes
    the convention the sheet itself uses.
    """
    m = SIZE_RE.match((text or "").strip())
    if not m:
        return None
    kind = (m.group(1) or m.group(3) or default_kind).lower()
    try:
        return kind, float(m.group(2).replace(",", "."))
    except ValueError:
        return None


def fillet_sizes(kind: str, value: float) -> tuple[float, float]:
    """``(throat_a_mm, leg_z_mm)`` for an equal-leg fillet.

    a = z / root two. Which way round that is applied is the whole of this
    fix: a 4 mm throat needs a 5.66 mm leg, and a 4 mm leg is only a 2.83 mm
    throat.
    """
    if (kind or "a").lower() == "z":
        return round(value / math.sqrt(2.0), 2), round(value, 2)
    return round(value, 2), round(value * math.sqrt(2.0), 2)


def _pt_eq(a, b, tol=JOIN_TOL_PT) -> bool:
    return abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol


def find_arrowheads(page_drawings) -> list[dict]:
    """Filled black triangles: the leader tips that land on a joint."""
    out = []
    for i, d in enumerate(page_drawings):
        segs = [it for it in d["items"] if it[0] == "l"]
        if not (3 <= len(segs) <= 4):
            continue
        if d.get("fill") != (0.0, 0.0, 0.0):
            continue
        r = d["rect"]
        if r.width > ARROWHEAD_MAX_PT or r.height > ARROWHEAD_MAX_PT:
            continue
        pts = [(s[1].x, s[1].y) for s in segs] + [(s[2].x, s[2].y) for s in segs]
        out.append({"index": i, "points": pts,
                    "bbox": (r.x0, r.y0, r.x1, r.y1)})
    return out


def _triangles(segments: list[LineObj]) -> list[dict]:
    """Closed 3-segment loops standing on a horizontal leg - the fillet symbol.

    Only a triple holding exactly one horizontal and one vertical segment can
    qualify, and in a closed loop every pair shares a vertex, so the candidates
    are grown from each horizontal leg outwards through an endpoint hash rather
    than by walking all C(n,3) triples.
    """
    n = len(segments)
    is_h = [abs(s.y0 - s.y1) < 0.6 for s in segments]
    is_v = [abs(s.x0 - s.x1) < 0.6 for s in segments]

    cell = JOIN_TOL_PT
    ends: dict[tuple[int, int], list[tuple[int, tuple[float, float]]]] = {}
    for i, s in enumerate(segments):
        for p in ((s.x0, s.y0), (s.x1, s.y1)):
            ends.setdefault((int(p[0] // cell), int(p[1] // cell)), []).append((i, p))

    def touching(p) -> list[int]:
        """Segments with an endpoint within JOIN_TOL_PT of p."""
        cx, cy = int(p[0] // cell), int(p[1] // cell)
        hits = []
        for gx in (cx - 1, cx, cx + 1):
            for gy in (cy - 1, cy, cy + 1):
                for i, q in ends.get((gx, gy), ()):
                    if _pt_eq(p, q):
                        hits.append(i)
        return hits

    cands: set[tuple[int, int, int]] = set()
    for i, s in enumerate(segments):
        if not is_h[i] or is_v[i]:
            continue
        for a, b in (((s.x0, s.y0), (s.x1, s.y1)), ((s.x1, s.y1), (s.x0, s.y0))):
            for j in touching(a):
                if j == i or not is_v[j] or is_h[j]:
                    continue
                t = segments[j]
                free = (t.x1, t.y1) if _pt_eq((t.x0, t.y0), a) else (t.x0, t.y0)
                for k in touching(free):
                    if k == i or k == j or is_h[k] or is_v[k]:
                        continue
                    u = segments[k]
                    far = (u.x1, u.y1) if _pt_eq((u.x0, u.y0), free) else (u.x0, u.y0)
                    if _pt_eq(far, b):
                        cands.add(tuple(sorted((i, j, k))))

    # A zero-length segment reads as both horizontal and vertical. That is rare
    # enough that the few remaining combinations are taken the plain way.
    degen = [i for i in range(n) if is_h[i] and is_v[i]]
    if degen:
        rest = [i for i in range(n) if not is_h[i] and not is_v[i]]
        for d in degen:
            for x in range(len(rest)):
                for y in range(x + 1, len(rest)):
                    cands.add(tuple(sorted((d, rest[x], rest[y]))))

    found = []
    for tri_idx in sorted(cands):
        tri = [segments[i] for i in tri_idx]
        ends_ = [((s.x0, s.y0), (s.x1, s.y1)) for s in tri]
        # Every vertex must be shared by exactly two segments.
        verts: list[tuple[float, float]] = []
        for a, b in ends_:
            for p in (a, b):
                if not any(_pt_eq(p, q) for q in verts):
                    verts.append(p)
        if len(verts) != 3:
            continue
        horiz = [s for s in tri if abs(s.y0 - s.y1) < 0.6]
        vert = [s for s in tri if abs(s.x0 - s.x1) < 0.6]
        if len(horiz) != 1 or len(vert) != 1:
            continue
        base = horiz[0]
        apex = next(v for v in verts
                    if not _pt_eq(v, (base.x0, base.y0))
                    and not _pt_eq(v, (base.x1, base.y1)))
        found.append({
            "base_y": base.y0,
            "x0": min(base.x0, base.x1),
            "x1": max(base.x0, base.x1),
            "apex": apex,
            "above": apex[1] < base.y0,      # page y grows downward
            "size_pt": abs(apex[1] - base.y0),
            "ids": [s.id for s in tri],
        })
    return found


def extract_symbols(idx: SourceIndex, page_drawings,
                    default_kind: str = DEFAULT_SIZE_KIND) -> list[dict]:
    """Every readable weld symbol on the sheet."""
    lines = idx.lines
    symbols: list[dict] = []

    for head in find_arrowheads(page_drawings):
        bx0, by0, bx1, by1 = head["bbox"]
        # The leader shares an endpoint with the arrowhead and runs away from it.
        # It must be *diagonal*: member outlines, dimension lines and extension
        # lines also touch the arrowhead, and taking the first match picks one of
        # those instead of the leader.
        leader = None
        for l in lines:
            if l.length < 8.0 or l.length > 250.0:
                continue
            if abs(l.x1 - l.x0) < 2.0 or abs(l.y1 - l.y0) < 2.0:
                continue                       # axis-aligned: not a leader
            for p, q in (((l.x0, l.y0), (l.x1, l.y1)), ((l.x1, l.y1), (l.x0, l.y0))):
                if bx0 - JOIN_TOL_PT <= p[0] <= bx1 + JOIN_TOL_PT and \
                   by0 - JOIN_TOL_PT <= p[1] <= by1 + JOIN_TOL_PT and \
                   not (bx0 <= q[0] <= bx1 and by0 <= q[1] <= by1):
                    leader = (p, q, l.id)
                    break
            if leader:
                break
        if leader is None:
            continue
        tip, tail, leader_id = leader

        # The reference line is horizontal and starts at the leader's far end.
        ref = None
        for l in lines:
            if not l.horizontal or l.length < 15.0:
                continue
            if _pt_eq((l.x0, l.y0), tail) or _pt_eq((l.x1, l.y1), tail):
                ref = l
                break
        if ref is None:
            continue
        rx0, rx1 = sorted((ref.x0, ref.x1))
        ry = ref.y0

        near = [
            l for l in lines
            if rx0 - 10 <= min(l.x0, l.x1) and max(l.x0, l.x1) <= rx1 + 10
            and abs((l.y0 + l.y1) / 2 - ry) <= 60.0 and l.length < 60.0
        ]
        # The sheet draws each symbol twice, so identical triangles are collapsed.
        seen: set = set()
        tris = []
        for t in _triangles(near):
            if abs(t["base_y"] - ry) > JOIN_TOL_PT:
                continue
            key = (round(t["x0"], 1), round(t["x1"], 1),
                   round(t["apex"][0], 1), round(t["apex"][1], 1))
            if key in seen:
                continue
            seen.add(key)
            tris.append(t)
        if not tris:
            continue

        sides = []
        for t in tris:
            # The size numeral sits just left of its own triangle, on its side.
            best, best_d, best_kind = None, SIZE_SEARCH_PT, None
            for txt in idx.texts:
                got = read_size(txt.text, default_kind)
                if got is None:
                    continue
                if txt.cx > t["x0"] + 2.0:
                    continue
                same_side = (txt.cy < ry) if t["above"] else (txt.cy > ry)
                if not same_side and abs(txt.cy - ry) > 6.0:
                    continue
                d = math.hypot(t["x0"] - txt.cx, ry - txt.cy)
                if d < best_d:
                    best, best_d, best_kind = txt, d, got[0]
            sides.append({
                "side": "arrow" if not t["above"] else "other",
                # The letter travels with the number. Dropping it here is what
                # forced every reader downstream to assume one convention.
                "size_kind": best_kind,
                "size_mm": read_size(best.text, default_kind)[1] if best else None,
                "size_text_id": best.id if best else None,
                "triangle_ids": t["ids"],
            })

        symbols.append({
            "arrow_tip_pt": (round(tip[0], 2), round(tip[1], 2)),
            "leader_id": leader_id,
            "reference_line_id": ref.id,
            "double_sided": len(tris) >= 2,
            "sides": sides,
            "sizes_mm": sorted({s["size_mm"] for s in sides if s["size_mm"]}),
            # Which dimension those numbers are. One symbol cannot mix the
            # two, so the first side that says carries it for the symbol.
            "size_kind": next((s["size_kind"] for s in sides
                               if s["size_kind"]), None),
        })
    return symbols


def dedupe(symbols: list[dict]) -> list[dict]:
    """Collapse symbols drawn more than once at the same arrow point."""
    seen: dict[tuple, dict] = {}
    for s in symbols:
        key = (round(s["arrow_tip_pt"][0], 1), round(s["arrow_tip_pt"][1], 1))
        seen.setdefault(key, s)
    return list(seen.values())


def find_plate_glyphs(idx, scale: float, thickness_mm: float, length_mm: float,
                      tol_mm: float = 1.5) -> list[float]:
    """Page x of every place a plate of this size is drawn edge-on.

    A plate seen edge-on in the elevation is a pair of verticals a thickness
    apart, spanning its length. Finding these is what makes the mapping work on a
    compressed elevation: the drawn glyphs and the model instances are the same
    set in the same order, so they can be paired by position rather than measured.
    """
    t_pt = thickness_mm * scale
    l_pt = length_mm * scale
    tol = tol_mm * scale
    verts = [l for l in idx.lines if l.vertical and abs(l.length - l_pt) <= tol]
    out: list[float] = []
    for i, a in enumerate(verts):
        for b in verts[i + 1:]:
            if abs(abs(b.x0 - a.x0) - t_pt) > tol:
                continue
            if abs(min(a.y0, a.y1) - min(b.y0, b.y1)) > tol:
                continue
            out.append((a.x0 + b.x0) / 2.0)
    # Collapse duplicates: the sheet draws each glyph more than once.
    out.sort()
    merged: list[float] = []
    for x in out:
        if not merged or x - merged[-1] > max(t_pt * 2.0, 4.0):
            merged.append(x)
    return merged


def _size_class(part) -> tuple:
    return (round(float(part.thickness_mm or 0.0), 2),
            round(float(part.manufacturing_length_mm or 0.0), 1))


def repeated_group(assembly, label: str) -> list[str]:
    """Every instance sharing a size class with this one.

    A repeated detail is usually drawn and dimensioned once: B35 carries a single
    a=5 symbol against one stiffener, while the model welds all six at a=5. So a
    lone symbol landing on a repeated part is read as the typical detail for that
    group rather than as applying to that one instance.
    """
    owner = None
    for part in assembly.parts:
        if label in (part.instance_labels or []):
            owner = part
            break
    if owner is None:
        return [label]
    cls = _size_class(owner)
    out: list[str] = []
    for part in assembly.parts:
        if part.part_type != "PLATE" or _size_class(part) != cls:
            continue
        out.extend(part.instance_labels or [])
    return out or [label]


def map_by_glyph(idx, assembly, scale: float) -> list[tuple[float, str]]:
    """Pair drawn plate glyphs with model instances, in order along the member.

    Returns [(page_x, instance_label)]. Only size groups whose drawn count matches
    the model count are paired - an unequal count means the pairing would be a
    guess, so it is dropped rather than risked.
    """
    pairs: list[tuple[float, str]] = []
    groups: dict[tuple, list[tuple[float, str]]] = {}
    for part in assembly.parts:
        if part.part_type != "PLATE" or not part.thickness_mm:
            continue
        key = (round(float(part.thickness_mm), 2),
               round(float(part.manufacturing_length_mm or 0.0), 1))
        for i, loc in enumerate(part.instance_placements or []):
            label = (part.instance_labels or [part.part_mark])[i]                 if i < len(part.instance_labels or []) else part.part_mark
            groups.setdefault(key, []).append((float(loc[0]), label))

    for (t, L), instances in groups.items():
        if not L:
            continue
        glyphs = find_plate_glyphs(idx, scale, t, L)
        if len(glyphs) != len(instances):
            continue                       # ambiguous: do not guess
        for gx, (_x, label) in zip(sorted(glyphs), sorted(instances)):
            pairs.append((gx, label))
    return pairs


def apply_to_welds(assembly, symbols: list[dict], idx, layout, view_scales,
                   member_band=None, elevation_scale: float | None = None) -> dict:
    """Apply symbol sizes to the generated welds as per-joint exceptions.

    The general note sets the default ("a=4 unless otherwise stated"); a symbol
    overrides it for the joint its arrow lands on. The arrow is mapped to a
    connection by position along the member, then every weld of that connection
    takes the symbol's size - which is how a detailer reads it, the symbol
    applying to the joint rather than to one run.
    """
    member = assembly.main_part
    if not member or not member.manufacturing_length_mm or not symbols:
        return {"symbols": len(symbols), "applied": 0, "unmapped": len(symbols)}

    length = float(member.manufacturing_length_mm)

    # Preferred route: match the arrow to the plate glyph it lands on. This is
    # immune to the elevation's length compression, which makes any proportional
    # mapping wrong - on B35 that put the arrow 1.3 m from the joint it points at.
    glyphs = map_by_glyph(idx, assembly, elevation_scale) if elevation_scale else []
    if glyphs:
        applied, details, unmapped = 0, [], 0
        for sym in symbols:
            size = next((v for v in sym["sizes_mm"] if v), None)
            kind = sym.get("size_kind") or DEFAULT_SIZE_KIND
            if size is None:
                unmapped += 1
                continue
            gx, label = min(glyphs, key=lambda g: abs(g[0] - sym["arrow_tip_pt"][0]))
            if abs(gx - sym["arrow_tip_pt"][0]) > 40.0:
                unmapped += 1
                continue
            group = repeated_group(assembly, label)
            # One symbol against a repeated part is the typical detail for the
            # whole group; more than one means each was dimensioned individually.
            symbols_here = sum(
                1 for other in symbols
                if any(abs(g[0] - other["arrow_tip_pt"][0]) <= 40.0
                       and g[1] in group for g in glyphs)
            )
            typical = len(group) > 1 and symbols_here <= 1
            targets = group if typical else [label]
            hit = 0
            for weld in assembly.welds:
                if any(weld.weld_id.startswith(f"{t}-W") for t in targets):
                    weld.throat_a_mm, weld.leg_z_mm = fillet_sizes(kind, size)
                    weld.source = "DRAWING_SYMBOL"
                    weld.evidence.note = (
                        f"size {size:g} mm from the weld symbol at page "
                        f"{sym['arrow_tip_pt']}, overriding the general note"
                    )
                    hit += 1
            applied += hit
            details.append({
                "arrow_pt": sym["arrow_tip_pt"], "size_mm": size,
                "double_sided": sym["double_sided"], "connection": label,
                "glyph_page_x": round(gx, 2), "welds_overridden": hit,
                "mapped_by": "PLATE_GLYPH",
                "applied_as_typical": typical,
                "group": sorted(targets) if typical else [label],
            })
            if not hit:
                unmapped += 1
        return {"symbols": len(symbols), "applied": applied, "unmapped": unmapped,
                "details": details, "glyphs_matched": len(glyphs),
                "mapping_note": "arrow matched to the plate glyph it lands on"}

    if not member_band:
        # Without the member's own page extent an arrow cannot be placed along it;
        # the sheet frame is not a usable substitute.
        return {"symbols": len(symbols), "applied": 0, "unmapped": len(symbols),
                "reason": "MEMBER_PAGE_EXTENT_UNKNOWN"}
    x0, x1 = member_band[0], member_band[2]
    span = (x1 - x0) or 1.0

    # Every weld belongs to a plate instance; index them by that instance's
    # position along the member.
    targets: list[tuple[float, str]] = []
    for part in assembly.parts:
        if part.part_type != "PLATE":
            continue
        for i, loc in enumerate(part.instance_placements or []):
            label = (part.instance_labels or [part.part_mark])[i] \
                if i < len(part.instance_labels or []) else part.part_mark
            targets.append((float(loc[0]), label))
    if not targets:
        return {"symbols": len(symbols), "applied": 0, "unmapped": len(symbols)}

    applied, details, unmapped = 0, [], 0
    for s in symbols:
        size = next((v for v in s["sizes_mm"] if v), None)
        kind = s.get("size_kind") or DEFAULT_SIZE_KIND
        if size is None:
            unmapped += 1
            continue
        frac = (s["arrow_tip_pt"][0] - x0) / span
        along = max(0.0, min(1.0, frac)) * length
        pos, label = min(targets, key=lambda t: abs(t[0] - along))
        hit = 0
        for w in assembly.welds:
            if w.weld_id.startswith(f"{label}-W"):
                w.throat_a_mm, w.leg_z_mm = fillet_sizes(kind, size)
                w.source = "DRAWING_SYMBOL"
                w.evidence.note = (
                    f"size {size:g} mm from the weld symbol at page "
                    f"{s['arrow_tip_pt']}, overriding the general note"
                )
                hit += 1
        applied += hit
        details.append({
            "arrow_pt": s["arrow_tip_pt"], "size_mm": size,
            "double_sided": s["double_sided"],
            "along_member_mm": round(along, 1),
            "connection": label, "welds_overridden": hit,
        })
        if not hit:
            unmapped += 1
    return {"symbols": len(symbols), "applied": applied,
            "unmapped": unmapped, "details": details,
            "member_page_extent": [round(x0, 2), round(x1, 2)],
            "mapping_note": ("along-member position is approximate: the elevation "
                             "is length-compressed, so the arrow is matched to the "
                             "nearest connection rather than measured")}
