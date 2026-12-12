#!/usr/bin/env python3
"""Tile a folder of PNG frames into one contact-sheet image Claude can view.

  python contact_sheet.py <frames_dir> [--every 3] [--cols 6] [--width 320] --out sheet.png

Frames are sorted by name; each tile is labelled with its frame index.
Needs Pillow (python -m pip install pillow).
"""
import argparse
import sys
from pathlib import Path

try:
    from PIL import Image, ImageDraw
except ImportError:
    sys.exit("contact_sheet needs Pillow: python -m pip install pillow")


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("frames")
    p.add_argument("--every", type=int, default=1, help="use every Nth frame")
    p.add_argument("--cols", type=int, default=6)
    p.add_argument("--width", type=int, default=320, help="tile width in px")
    p.add_argument("--max", type=int, default=48, help="max tiles")
    p.add_argument("--out", required=True)
    a = p.parse_args()
    files = sorted(Path(a.frames).glob("*.png"))[:: a.every][: a.max]
    if not files:
        sys.exit(f"no PNGs in {a.frames}")
    first = Image.open(files[0])
    h = int(first.height * a.width / first.width)
    rows = (len(files) + a.cols - 1) // a.cols
    sheet = Image.new("RGB", (a.cols * a.width, rows * h), (30, 30, 30))
    draw = ImageDraw.Draw(sheet)
    for i, f in enumerate(files):
        tile = Image.open(f).convert("RGB").resize((a.width, h))
        x, y = (i % a.cols) * a.width, (i // a.cols) * h
        sheet.paste(tile, (x, y))
        draw.rectangle([x, y, x + 64, y + 16], fill=(0, 0, 0))
        draw.text((x + 3, y + 2), f"{i * a.every}", fill=(255, 255, 0))
    sheet.save(a.out)
    print(f"[contact_sheet] {len(files)} frames -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
