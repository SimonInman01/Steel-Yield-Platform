"""Render unnamed shapes for a reviewer to read: tight tiles, plus context.

Two strips. The tight one is clipped to each shape's own ink, because a tile
showing its neighbours is how a reviewer names the wrong character. The context
one shows the string each sits in, which is what confirms the reading.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pymupdf                                      # noqa: E402
from PIL import Image, ImageDraw                    # noqa: E402


def strip(page, boxes, out, pad=0.3, dpi=800, cap=150, mark=False):
    imgs = []
    for n, (x0, y0, x1, y1) in boxes:
        clip = pymupdf.Rect(x0 - pad, y0 - pad, x1 + pad, y1 + pad)
        pix = page.get_pixmap(clip=clip, dpi=dpi)
        im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        im.thumbnail((cap, cap))
        if mark:
            d = ImageDraw.Draw(im)
            sc = im.width / clip.width
            d.rectangle([(x0 - clip.x0) * sc, (y0 - clip.y0) * sc,
                         (x1 - clip.x0) * sc, (y1 - clip.y0) * sc],
                        outline="red", width=2)
        imgs.append((n, im))

    gap, lab = 14, 26
    W = sum(i.width + gap for _n, i in imgs) + gap
    H = max(i.height for _n, i in imgs) + lab + 2 * gap
    s = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(s)
    x = gap
    for n, im in imgs:
        s.paste(im, (x, gap + lab))
        d.text((x + im.width // 2 - 8, 5), f"#{n}", fill="red")
        x += im.width + gap
    s.save(out)
    return out


if __name__ == "__main__":
    pdf, js, tight, ctx = sys.argv[1:5]
    page = pymupdf.open(pdf)[0]
    data = json.load(open(js))
    boxes = [(n, tuple(v[0])) for n, (_k, v) in enumerate(data)]
    print(strip(page, boxes, tight))
    wide = [(n, (b[0] - 40, b[1] - 10, b[2] + 40, b[3] + 10))
            for n, b in boxes]
    print(strip(page, wide, ctx, pad=0, dpi=420, cap=330, mark=True))
