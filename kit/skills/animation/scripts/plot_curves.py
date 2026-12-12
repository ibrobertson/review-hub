#!/usr/bin/env python3
"""Plot per-frame values from a JSON-lines log as a PNG Claude can view.

Each line is a JSON object, e.g. {"frame": 12, "tail_x": 0.04, "yaw": 3.1}.
  python plot_curves.py log.jsonl [--x frame] [--keys tail_x,yaw] --out curves.png
Also prints, per key: min, max, peak count and largest frame-to-frame jump
(pops show up as big jumps). Needs only Pillow.
"""
import argparse
import json
import sys

try:
    from PIL import Image, ImageDraw
except ImportError:
    sys.exit("plot_curves needs Pillow: python -m pip install pillow")

W, H, PAD = 1000, 180, 40


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("log")
    p.add_argument("--x", default="frame")
    p.add_argument("--keys", help="comma list; default all numeric keys")
    p.add_argument("--out", required=True)
    a = p.parse_args()
    rows = []
    with open(a.log, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line.startswith("{"):
                rows.append(json.loads(line))
    if not rows:
        sys.exit("no JSON lines found")
    keys = a.keys.split(",") if a.keys else [
        k for k, v in rows[0].items() if k != a.x and isinstance(v, (int, float))]
    xs = [float(r.get(a.x, i)) for i, r in enumerate(rows)]
    x0, x1 = min(xs), max(xs) or 1.0
    img = Image.new("RGB", (W, H * len(keys)), (255, 255, 255))
    d = ImageDraw.Draw(img)
    for n, k in enumerate(keys):
        top = n * H
        pts = [(x, r.get(k)) for x, r in zip(xs, rows) if isinstance(r.get(k), (int, float))]
        if not pts:
            continue
        vals = [v for _, v in pts]
        lo, hi = min(vals), max(vals)
        span = (hi - lo) or 1.0
        sx = lambda x: PAD + (x - x0) / ((x1 - x0) or 1.0) * (W - 2 * PAD)
        sy = lambda v: top + H - PAD / 2 - (v - lo) / span * (H - PAD)
        d.rectangle([PAD, top + PAD / 2, W - PAD, top + H - PAD / 2], outline=(200, 200, 200))
        if lo < 0 < hi:
            d.line([(PAD, sy(0)), (W - PAD, sy(0))], fill=(220, 220, 220))
        d.line([(sx(x), sy(v)) for x, v in pts], fill=(30, 90, 200), width=2)
        peaks = sum(1 for i in range(1, len(vals) - 1) if vals[i - 1] < vals[i] >= vals[i + 1])
        jump = max((abs(vals[i] - vals[i - 1]) for i in range(1, len(vals))), default=0)
        label = f"{k}  min {lo:.4g}  max {hi:.4g}  peaks {peaks}  max jump {jump:.4g}"
        d.text((PAD, top + 4), label, fill=(0, 0, 0))
        print(label)
    d.text((W - PAD - 120, H * len(keys) - 14), f"x: {a.x} {x0:g}..{x1:g}", fill=(90, 90, 90))
    img.save(a.out)
    print(f"[plot_curves] -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
