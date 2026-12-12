#!/usr/bin/env python3
"""review_image: numbers to go with looking, for renders and screenshots.

    python review_image.py silhouette RENDER.png REFERENCE.png [--bg auto|#rrggbb] [--tol 40]
        Masks the object in each image (alpha, or everything that differs from the
        background colour) and reports IoU, aspect ratios and a 10-band width
        profile (top to bottom). Use for "does the model match the reference view".
        Verdict: REVIEW-SILHOUETTE: PASS if IoU >= --min-iou (0.85) and every band
        within --band-tol (0.05) of the reference.

    python review_image.py palette IMAGE.png --palette docs/art/palette.json [--tol 28]
        Shares of pixels near each palette colour, and the biggest off-palette colour
        clusters. Verdict PASS if on-palette share >= --min-share (0.80).
        palette.json: {"bark": "#5a3b28", "moss": "#6f8a3a", ...}

    python review_image.py stats IMAGE.png
        Size, mean/stddev brightness, blank check, mean colour (warm/cool).

Needs only Pillow. The verdict line is always last.
"""
from __future__ import annotations

import argparse
import json
import sys

try:
    from PIL import Image, ImageStat
except ImportError:
    sys.exit("review_image needs Pillow: python -m pip install pillow")

SIZE = 256  # images are compared at this size (longest side)


def hex_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def load(path: str) -> Image.Image:
    im = Image.open(path).convert("RGBA")
    im.thumbnail((SIZE, SIZE))
    return im


def mask(im: Image.Image, bg: str, tol: int) -> list[list[bool]]:
    w, h = im.size
    px = im.load()
    if bg == "auto":
        corners = [px[0, 0], px[w - 1, 0], px[0, h - 1], px[w - 1, h - 1]]
        bgc = tuple(sorted(c[i] for c in corners)[1] for i in range(3))
    else:
        bgc = hex_rgb(bg)
    has_alpha = any(px[x, y][3] < 250 for x in range(0, w, 8) for y in range(0, h, 8))
    out = []
    for y in range(h):
        row = []
        for x in range(w):
            r, g, b, a = px[x, y]
            if has_alpha:
                row.append(a > 128)
            else:
                row.append(abs(r - bgc[0]) + abs(g - bgc[1]) + abs(b - bgc[2]) > tol)
        out.append(row)
    return out


def bbox(m):
    ys = [y for y, row in enumerate(m) if any(row)]
    xs = [x for x in range(len(m[0])) if any(row[x] for row in m)]
    if not ys:
        return None
    return min(xs), min(ys), max(xs) + 1, max(ys) + 1


def normalise(m, box, n=128):
    """Crop to bbox and resample to n x n (keeps silhouettes comparable)."""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    side = max(w, h)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    out = []
    for j in range(n):
        row = []
        for i in range(n):
            x = int(cx - side / 2 + (i + 0.5) * side / n)
            y = int(cy - side / 2 + (j + 0.5) * side / n)
            row.append(0 <= y < len(m) and 0 <= x < len(m[0]) and m[y][x])
        out.append(row)
    return out


def bands(m, box, k=10):
    x0, y0, x1, y1 = box
    h, w = y1 - y0, x1 - x0
    out = []
    for b in range(k):
        ys = range(y0 + b * h // k, max(y0 + (b + 1) * h // k, y0 + b * h // k + 1))
        widths = []
        for y in ys:
            xs = [x for x in range(x0, x1) if m[y][x]]
            widths.append((max(xs) - min(xs) + 1) / w if xs else 0.0)
        out.append(sum(widths) / len(widths))
    return out


def cmd_silhouette(a) -> int:
    r, f = load(a.render), load(a.reference)
    mr, mf = mask(r, a.bg, a.tol), mask(f, a.bg, a.tol)
    br, bf = bbox(mr), bbox(mf)
    if not br or not bf:
        print("REVIEW-SILHOUETTE: UNVERIFIED (no object found in "
              f"{'render' if not br else 'reference'}; try --bg or --tol)")
        return 2
    nr, nf = normalise(mr, br), normalise(mf, bf)
    inter = sum(a_ and b_ for ra, fa in zip(nr, nf) for a_, b_ in zip(ra, fa))
    union = sum(a_ or b_ for ra, fa in zip(nr, nf) for a_, b_ in zip(ra, fa))
    iou = inter / union if union else 0.0
    ar = (br[2] - br[0]) / (br[3] - br[1])
    af = (bf[2] - bf[0]) / (bf[3] - bf[1])
    pr, pf = bands(mr, br), bands(mf, bf)
    print(f"IoU {iou:.3f}   aspect render {ar:.3f} vs reference {af:.3f}")
    print("band  render  reference  diff   (top to bottom, width as share of bbox)")
    worst = 0.0
    for i, (x, y) in enumerate(zip(pr, pf)):
        d = x - y
        worst = max(worst, abs(d))
        flag = "  <" if abs(d) > a.band_tol else ""
        print(f"{i:>4}  {x:6.3f}  {y:9.3f}  {d:+.3f}{flag}")
    ok = iou >= a.min_iou and worst <= a.band_tol
    print(f"REVIEW-SILHOUETTE: {'PASS' if ok else 'FAIL'} (IoU {iou:.3f} vs {a.min_iou}, "
          f"worst band {worst:.3f} vs {a.band_tol})")
    return 0 if ok else 1


def cmd_palette(a) -> int:
    with open(a.palette, encoding="utf-8") as fh:
        pal = {k: hex_rgb(v) for k, v in json.load(fh).items()}
    im = load(a.image).convert("RGB")
    px = list(im.get_flattened_data() if hasattr(im, "get_flattened_data") else im.getdata())
    counts = {k: 0 for k in pal}
    off = {}
    for p in px:
        best, dist = None, 10 ** 9
        for k, c in pal.items():
            d = abs(p[0] - c[0]) + abs(p[1] - c[1]) + abs(p[2] - c[2])
            if d < dist:
                best, dist = k, d
        if dist <= a.tol * 3:
            counts[best] += 1
        else:
            key = tuple(v // 32 * 32 + 16 for v in p)
            off[key] = off.get(key, 0) + 1
    n = len(px)
    share = sum(counts.values()) / n
    for k, c in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"{k:<16} {c / n:6.1%}")
    print("largest off-palette clusters:")
    for c, k in sorted(off.items(), key=lambda kv: -kv[1])[:5]:
        print(f"  #{c[0]:02x}{c[1]:02x}{c[2]:02x}  {k / n:6.1%}")
    ok = share >= a.min_share
    print(f"REVIEW-PALETTE: {'PASS' if ok else 'FAIL'} (on-palette {share:.1%} vs {a.min_share:.0%})")
    return 0 if ok else 1


def cmd_stats(a) -> int:
    full = Image.open(a.image).convert("RGB")
    st = ImageStat.Stat(full)
    lum = ImageStat.Stat(full.convert("L"))
    r, g, b = st.mean
    print(f"size {full.width}x{full.height}  brightness mean {lum.mean[0]:.1f} stddev {lum.stddev[0]:.1f}")
    print(f"mean colour #{int(r):02x}{int(g):02x}{int(b):02x}  warmth (R-B) {r - b:+.1f}")
    blank = lum.stddev[0] < 2.0
    print(f"REVIEW-STATS: {'FAIL (looks blank)' if blank else 'PASS'}")
    return 1 if blank else 0


def main() -> int:
    p = argparse.ArgumentParser(prog="review_image", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("silhouette")
    s.add_argument("render")
    s.add_argument("reference")
    s.add_argument("--bg", default="auto")
    s.add_argument("--tol", type=int, default=40)
    s.add_argument("--min-iou", type=float, default=0.85)
    s.add_argument("--band-tol", type=float, default=0.05)
    pa = sub.add_parser("palette")
    pa.add_argument("image")
    pa.add_argument("--palette", required=True)
    pa.add_argument("--tol", type=int, default=28, help="per-channel distance counted as on-palette")
    pa.add_argument("--min-share", type=float, default=0.80)
    st = sub.add_parser("stats")
    st.add_argument("image")
    a = p.parse_args()
    return {"silhouette": cmd_silhouette, "palette": cmd_palette, "stats": cmd_stats}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
