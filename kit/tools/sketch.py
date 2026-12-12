#!/usr/bin/env python3
"""sketch.py: Pillow-only schematic helper for design diagrams.

Supports the designer's schematic idioms with zero dependencies beyond Pillow:
  - Sketch page: warm paper background, palette, font fallback, titles,
    sections, anchored/pill labels, callouts, arrows, dimensions, legends, tables.
  - Chart: line/scatter charts with vertical timeline bands (x_band),
    horizontal threshold bands (y_band), reference lines (vline/hline),
    clipped curves, ticks (single or dual row), and auto-legend.
  - Timeline: compact horizontal timeline band tracks with markers and ticks.
  - View2D: side-view and top-down world-coordinate drawings (y-up, optional
    equal aspect ratio for true circles/angles, bands, polylines, arrows,
    dimensions, callouts).

Use as a Python module from docs/design/img/<name>.py:
    import sys
    sys.path.insert(0, "<kit>/tools")
    import sketch

Or from the command line:
    python3 <kit>/tools/sketch.py run <script.py> [args...]
    python3 <kit>/tools/sketch.py check <out.png> [...]
    python3 <kit>/tools/sketch.py --self-test [--out DIR]

Verdict line: SKETCH: PASS | FAIL (...)
"""
from __future__ import annotations

import argparse
import functools
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable, Iterable, Sequence

try:
    from PIL import Image, ImageDraw, ImageFont, ImageStat
except ImportError:
    sys.exit("sketch.py needs Pillow: python -m pip install pillow")


# ---------------------------------------------------------------------------
# Palette & colours
# ---------------------------------------------------------------------------

BG = (250, 247, 240)
PANEL_BG = (255, 254, 250)
GRID = (228, 224, 214)
INK = (40, 40, 40)
MUTED = (120, 118, 112)
GREY = (130, 130, 130)
BLUE = (40, 90, 200)
RED = (200, 50, 40)
GREEN = (40, 140, 70)
ORANGE = (220, 130, 20)
GOLD = (230, 170, 30)
TEAL = (28, 138, 146)
PURPLE = (130, 60, 170)
BROWN = (110, 70, 30)
WATER = (176, 210, 230)
WATER_DARK = (30, 60, 90)
BANK = (202, 188, 152)
GRASS = (205, 222, 170)

BAND_RED = (245, 218, 215)
BAND_GREEN = (214, 238, 216)
BAND_AMBER = (246, 233, 200)
BAND_GREY = (228, 228, 226)
BAND_BLUE = (214, 230, 248)

PALETTE: dict[str, tuple[int, int, int]] = {
    "bg": BG,
    "panel_bg": PANEL_BG,
    "grid": GRID,
    "ink": INK,
    "muted": MUTED,
    "grey": GREY,
    "gray": GREY,
    "blue": BLUE,
    "red": RED,
    "green": GREEN,
    "orange": ORANGE,
    "gold": GOLD,
    "teal": TEAL,
    "purple": PURPLE,
    "brown": BROWN,
    "water": WATER,
    "water_dark": WATER_DARK,
    "bank": BANK,
    "grass": GRASS,
    "white": (255, 255, 255),
    "black": (0, 0, 0),
    "band_red": BAND_RED,
    "band_green": BAND_GREEN,
    "band_amber": BAND_AMBER,
    "band_grey": BAND_GREY,
    "band_blue": BAND_BLUE,
}


ColorLike = str | tuple[int, int, int] | tuple[int, int, int, int]


def color(c: ColorLike | None) -> tuple[int, ...] | None:
    """Resolve a palette name, #rrggbb hex string, or RGB/RGBA tuple."""
    if c is None:
        return None
    if isinstance(c, tuple):
        return c
    if isinstance(c, str):
        key = c.strip().lower()
        if key in PALETTE:
            return PALETTE[key]
        if key.startswith("#"):
            h = key[1:]
            if len(h) == 3:
                h = "".join(ch * 2 for ch in h)
            if len(h) == 6:
                return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
            if len(h) == 8:
                return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), int(h[6:8], 16))
    raise ValueError(f"Unknown colour: {c!r}")


# ---------------------------------------------------------------------------
# Font loading with cross-platform fallback
# ---------------------------------------------------------------------------

_FONT_CANDIDATES_REGULAR = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
)

_FONT_CANDIDATES_BOLD = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/segoeuib.ttf",
)


@functools.lru_cache(maxsize=64)
def font(size: int = 18, bold: bool = False) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    """Load a clean sans-serif TrueType font with graceful fallback."""
    candidates = _FONT_CANDIDATES_BOLD if bold else _FONT_CANDIDATES_REGULAR
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    if bold:
        for path in _FONT_CANDIDATES_REGULAR:
            if os.path.exists(path):
                try:
                    return ImageFont.truetype(path, size)
                except OSError:
                    continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


# ---------------------------------------------------------------------------
# Geometry & clipping helpers
# ---------------------------------------------------------------------------

def _validate_range(name: str, rng: tuple[float, float]) -> tuple[float, float]:
    """Ensure a numeric (lo, hi) range has finite bounds and strictly lo < hi."""
    lo, hi = float(rng[0]), float(rng[1])
    if not (math.isfinite(lo) and math.isfinite(hi)):
        raise ValueError(f"{name} bounds must be finite (got {lo!r}, {hi!r})")
    if lo == hi:
        raise ValueError(f"{name} must have non-zero span (got {lo!r} == {hi!r})")
    if lo > hi:
        raise ValueError(f"{name} must have min < max (got {lo!r} > {hi!r}; use y_up=False on View2D to flip Y)")
    return lo, hi


def _clip_segment(
    x0: float, y0: float, x1: float, y1: float,
    xmin: float, ymin: float, xmax: float, ymax: float,
) -> tuple[float, float, float, float] | None:
    """Liang-Barsky line clipping to an axis-aligned rectangle."""
    dx = x1 - x0
    dy = y1 - y0
    t0, t1 = 0.0, 1.0
    for p, q in (
        (-dx, x0 - xmin),
        (dx, xmax - x0),
        (-dy, y0 - ymin),
        (dy, ymax - y0),
    ):
        if p == 0.0:
            if q < 0.0:
                return None
        else:
            t = q / p
            if p < 0.0:
                if t > t1:
                    return None
                if t > t0:
                    t0 = t
            else:
                if t < t0:
                    return None
                if t < t1:
                    t1 = t
    return (x0 + t0 * dx, y0 + t0 * dy, x0 + t1 * dx, y0 + t1 * dy)


def _draw_dashed_polyline(
    d: ImageDraw.ImageDraw,
    pts: Sequence[tuple[float, float]],
    col: tuple[int, ...],
    width: int = 2,
    dash: float = 10.0,
    gap: float = 6.0,
) -> None:
    """Draw a polyline with uniform arc-length dashes across vertices."""
    if len(pts) < 2 or dash <= 0:
        return
    if gap <= 0:
        d.line(list(pts), fill=col, width=width)
        return
    dash_f = float(dash)
    gap_f = float(gap)
    on_dash = True
    rem = dash_f
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        seg_len = math.hypot(x1 - x0, y1 - y0)
        if seg_len < 1e-6:
            continue
        pos = 0.0
        while pos < seg_len:
            left = seg_len - pos
            if rem <= left:
                next_pos = pos + rem
                if next_pos <= pos:
                    next_pos = seg_len
                if on_dash:
                    a = pos / seg_len
                    b = min(1.0, next_pos / seg_len)
                    d.line(
                        [
                            (x0 + (x1 - x0) * a, y0 + (y1 - y0) * a),
                            (x0 + (x1 - x0) * b, y0 + (y1 - y0) * b),
                        ],
                        fill=col,
                        width=width,
                    )
                pos = next_pos
                on_dash = not on_dash
                rem = dash_f if on_dash else gap_f
            else:
                if on_dash:
                    a = pos / seg_len
                    d.line(
                        [
                            (x0 + (x1 - x0) * a, y0 + (y1 - y0) * a),
                            (x1, y1),
                        ],
                        fill=col,
                        width=width,
                    )
                rem -= left
                pos = seg_len


def _text_origin_for_anchor(
    d: ImageDraw.ImageDraw,
    xy: tuple[float, float],
    text: str,
    fnt: ImageFont.ImageFont | ImageFont.FreeTypeFont,
    anchor: str = "lt",
    spacing: int = 3,
    align: str = "left",
) -> tuple[tuple[float, float], tuple[float, float, float, float]]:
    """Compute top-left draw position & final bbox for anchored multiline text.

    Pillow's native anchor parameter does not support multiline text, so we
    measure with multiline_textbbox at (0, 0) and shift by anchor.
    anchor: two chars from {l, m, r} x {t, m, b}, e.g. "lt", "mm", "rm", "mb".
    """
    if len(anchor) != 2 or anchor[0] not in "lmr" or anchor[1] not in "tmb":
        raise ValueError(f"Invalid anchor {anchor!r}: expected two chars from l/m/r and t/m/b")
    bx0, by0, bx1, by1 = d.multiline_textbbox((0, 0), text, font=fnt, spacing=spacing, align=align)
    bw = bx1 - bx0
    bh = by1 - by0
    x, y = xy
    if anchor[0] == "l":
        ox = x - bx0
    elif anchor[0] == "m":
        ox = x - bx0 - bw / 2.0
    else:
        ox = x - bx1
    if anchor[1] == "t":
        oy = y - by0
    elif anchor[1] == "m":
        oy = y - by0 - bh / 2.0
    else:
        oy = y - by1
    bbox = (ox + bx0, oy + by0, ox + bx1, oy + by1)
    return (ox, oy), bbox


def verify_png(path: str | Path) -> tuple[bool, str, tuple[int, int] | None]:
    """Verify a PNG file exists, decodes, and is not blank."""
    p = Path(path)
    if not p.exists():
        return False, "file missing", None
    if p.stat().st_size == 0:
        return False, "empty file", None
    try:
        with Image.open(p) as im:
            im.load()
            size = im.size
            if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
                rgba = im.convert("RGBA")
                backdrop = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                opaque = Image.alpha_composite(backdrop, rgba).convert("RGB")
            else:
                opaque = im.convert("RGB")
            lum = ImageStat.Stat(opaque.convert("L"))
            std = lum.stddev[0]
            if std < 2.0:
                return False, f"image looks blank (stddev {std:.2f})", size
            return True, "ok", size
    except Exception as exc:
        return False, f"decode error: {exc}", None


# ---------------------------------------------------------------------------
# Sketch root document
# ---------------------------------------------------------------------------

class Sketch:
    """A PIL-only schematic canvas with layout, chart, timeline, and 2D view helpers."""

    def __init__(
        self,
        width: int = 1600,
        height: int = 1000,
        title: str | None = None,
        subtitle: str | None = None,
        bg: ColorLike = BG,
        title_size: int = 28,
        subtitle_size: int = 16,
    ) -> None:
        self.width = int(width)
        self.height = int(height)
        self.bg = color(bg)
        bg_rgb = self.bg[:3] if self.bg is not None else BG
        self.img = Image.new("RGB", (self.width, self.height), bg_rgb)
        self.draw = ImageDraw.Draw(self.img, "RGBA")
        self.content_top = 20.0
        if title:
            self.content_top = self.title_block(
                title, subtitle=subtitle, title_size=title_size, subtitle_size=subtitle_size
            )

    # -- typography & annotations -------------------------------------------

    def title_block(
        self,
        title: str,
        subtitle: str | None = None,
        x: float = 36,
        y: float = 16,
        title_size: int = 28,
        subtitle_size: int = 16,
        title_color: ColorLike = INK,
        subtitle_color: ColorLike = MUTED,
    ) -> float:
        bbox = self.text((x, y), title, size=title_size, bold=True, color=title_color, anchor="lt")
        bottom = bbox[3]
        if subtitle:
            sbbox = self.text(
                (x, bottom + 6), subtitle, size=subtitle_size, bold=False, color=subtitle_color, anchor="lt"
            )
            bottom = sbbox[3]
        return bottom + 14

    def section(
        self,
        x: float,
        y: float,
        text: str,
        size: int = 21,
        bold: bool = True,
        col: ColorLike = INK,
        anchor: str = "lt",
    ) -> tuple[float, float, float, float]:
        return self.text((x, y), text, size=size, bold=bold, color=col, anchor=anchor)

    def text(
        self,
        xy: tuple[float, float],
        text: str,
        size: int = 17,
        bold: bool = False,
        color: ColorLike = INK,
        anchor: str = "lt",
        align: str = "left",
        spacing: int = 3,
    ) -> tuple[float, float, float, float]:
        fnt = font(size, bold=bold)
        col = _resolve(color)
        origin, bbox = _text_origin_for_anchor(self.draw, xy, text, fnt, anchor=anchor, spacing=spacing, align=align)
        self.draw.multiline_text(origin, text, fill=col, font=fnt, spacing=spacing, align=align)
        return bbox

    def pill(
        self,
        xy: tuple[float, float],
        text: str,
        size: int = 16,
        bold: bool = False,
        color: ColorLike = INK,
        bg: ColorLike = PANEL_BG,
        outline: ColorLike | None = None,
        pad: int = 4,
        radius: int = 4,
        anchor: str = "lt",
        align: str = "left",
        spacing: int = 3,
    ) -> tuple[float, float, float, float]:
        fnt = font(size, bold=bold)
        col = _resolve(color)
        origin, bbox = _text_origin_for_anchor(self.draw, xy, text, fnt, anchor=anchor, spacing=spacing, align=align)
        pbox = (bbox[0] - pad, bbox[1] - pad, bbox[2] + pad, bbox[3] + pad)
        self.rect(pbox, fill=bg, outline=outline, width=1 if outline else 0, radius=radius)
        self.draw.multiline_text(origin, text, fill=col, font=fnt, spacing=spacing, align=align)
        return pbox

    def callout(
        self,
        target_xy: tuple[float, float],
        text_xy: tuple[float, float],
        text: str,
        color: ColorLike = INK,
        line_color: ColorLike | None = None,
        size: int = 16,
        bold: bool = False,
        bg: ColorLike | None = PANEL_BG,
        outline: ColorLike | None = None,
        pad: int = 4,
        arrow_head: float = 9.0,
        anchor: str = "lt",
        align: str = "left",
        width: int = 2,
    ) -> tuple[float, float, float, float]:
        """Draw a leader arrow from a label box to target_xy, plus the label."""
        fnt = font(size, bold=bold)
        _, tbox = _text_origin_for_anchor(self.draw, text_xy, text, fnt, anchor=anchor, align=align)
        pbox = (tbox[0] - pad, tbox[1] - pad, tbox[2] + pad, tbox[3] + pad)
        tx, ty = target_xy
        sx = min(max(tx, pbox[0]), pbox[2])
        sy = min(max(ty, pbox[1]), pbox[3])
        lcol = line_color if line_color is not None else color
        if math.hypot(tx - sx, ty - sy) > 4:
            self.arrow((sx, sy), target_xy, color=lcol, width=width, head=arrow_head)
        if bg is not None:
            return self.pill(
                text_xy, text, size=size, bold=bold, color=color, bg=bg,
                outline=outline, pad=pad, anchor=anchor, align=align,
            )
        return self.text(text_xy, text, size=size, bold=bold, color=color, anchor=anchor, align=align)

    # -- pixel-space vector primitives --------------------------------------

    def rect(
        self,
        box: Sequence[float],
        fill: ColorLike | None = None,
        outline: ColorLike | None = None,
        width: int = 2,
        radius: int = 0,
    ) -> None:
        x0, y0, x1, y1 = box
        norm = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        fcol = _resolve(fill)
        ocol = _resolve(outline)
        if radius > 0:
            self.draw.rounded_rectangle(norm, radius=radius, fill=fcol, outline=ocol, width=width if ocol else 0)
        else:
            self.draw.rectangle(norm, fill=fcol, outline=ocol, width=width if ocol else 0)

    def line(
        self,
        p0: tuple[float, float],
        p1: tuple[float, float],
        color: ColorLike = INK,
        width: int = 2,
        dashed: bool = False,
        dash: float = 10.0,
        gap: float = 6.0,
    ) -> None:
        self.polyline([p0, p1], color=color, width=width, dashed=dashed, dash=dash, gap=gap)

    def polyline(
        self,
        pts: Sequence[tuple[float, float]],
        color: ColorLike = INK,
        width: int = 3,
        dashed: bool = False,
        dash: float = 10.0,
        gap: float = 6.0,
        joint: str | None = None,
    ) -> None:
        if len(pts) < 2:
            return
        col = _resolve(color)
        if dashed:
            _draw_dashed_polyline(self.draw, pts, col, width=width, dash=dash, gap=gap)
        else:
            self.draw.line(list(pts), fill=col, width=width, joint=joint)

    def arrow(
        self,
        p0: tuple[float, float],
        p1: tuple[float, float],
        color: ColorLike = INK,
        width: int = 3,
        head: float = 11.0,
        both: bool = False,
    ) -> None:
        col = _resolve(color)
        x0, y0 = p0
        x1, y1 = p1
        dist = math.hypot(x1 - x0, y1 - y0)
        if dist < 1e-6:
            return
        ang = math.atan2(y1 - y0, x1 - x0)
        trim = min(head * 0.65, dist * 0.4)
        lx0 = x0 + (trim * math.cos(ang) if both else 0.0)
        ly0 = y0 + (trim * math.sin(ang) if both else 0.0)
        lx1 = x1 - trim * math.cos(ang)
        ly1 = y1 - trim * math.sin(ang)
        self.draw.line([(lx0, ly0), (lx1, ly1)], fill=col, width=width)
        self._arrowhead(x1, y1, ang, head, col)
        if both:
            self._arrowhead(x0, y0, ang + math.pi, head, col)

    def _arrowhead(self, x: float, y: float, ang: float, head: float, col: tuple[int, ...]) -> None:
        spread = 0.45
        p1 = (x - head * math.cos(ang - spread), y - head * math.sin(ang - spread))
        p2 = (x - head * math.cos(ang + spread), y - head * math.sin(ang + spread))
        self.draw.polygon([(x, y), p1, p2], fill=col)

    def dimension(
        self,
        p0: tuple[float, float],
        p1: tuple[float, float],
        label: str,
        color: ColorLike = INK,
        width: int = 2,
        tick: float = 6.0,
        label_offset: tuple[float, float] = (10, 0),
        size: int = 16,
        anchor: str = "lm",
        bg: ColorLike | None = None,
    ) -> None:
        """Draw a dimension bar with perpendicular end-ticks and a label."""
        col = _resolve(color)
        x0, y0 = p0
        x1, y1 = p1
        dist = math.hypot(x1 - x0, y1 - y0)
        self.draw.line([p0, p1], fill=col, width=width)
        if dist > 1e-6 and tick > 0:
            nx, ny = -(y1 - y0) / dist, (x1 - x0) / dist
            self.draw.line([(x0 - nx * tick, y0 - ny * tick), (x0 + nx * tick, y0 + ny * tick)], fill=col, width=width)
            self.draw.line([(x1 - nx * tick, y1 - ny * tick), (x1 + nx * tick, y1 + ny * tick)], fill=col, width=width)
        mx = (x0 + x1) / 2.0 + label_offset[0]
        my = (y0 + y1) / 2.0 + label_offset[1]
        if bg is not None:
            self.pill((mx, my), label, size=size, color=color, bg=bg, anchor=anchor)
        else:
            self.text((mx, my), label, size=size, color=color, anchor=anchor)

    def dot(
        self,
        xy: tuple[float, float],
        r: float = 6.0,
        color: ColorLike = INK,
        outline: ColorLike | None = None,
        outline_width: int = 2,
    ) -> None:
        x, y = xy
        self.draw.ellipse(
            [x - r, y - r, x + r, y + r],
            fill=_resolve(color),
            outline=_resolve(outline),
            width=outline_width if outline else 0,
        )

    def circle(
        self,
        xy: tuple[float, float],
        r: float,
        fill: ColorLike | None = None,
        outline: ColorLike | None = INK,
        width: int = 2,
    ) -> None:
        x, y = xy
        self.draw.ellipse(
            [x - r, y - r, x + r, y + r],
            fill=_resolve(fill),
            outline=_resolve(outline),
            width=width if outline else 0,
        )

    def ellipse(
        self,
        xy: tuple[float, float],
        rx: float,
        ry: float,
        fill: ColorLike | None = None,
        outline: ColorLike | None = None,
        width: int = 2,
    ) -> None:
        x, y = xy
        self.draw.ellipse(
            [x - rx, y - ry, x + rx, y + ry],
            fill=_resolve(fill),
            outline=_resolve(outline),
            width=width if outline else 0,
        )

    def polygon(
        self,
        pts: Sequence[tuple[float, float]],
        fill: ColorLike | None = None,
        outline: ColorLike | None = None,
        width: int = 2,
    ) -> None:
        if len(pts) < 3:
            return
        fcol = _resolve(fill)
        ocol = _resolve(outline)
        self.draw.polygon(list(pts), fill=fcol, outline=ocol, width=width if ocol else 0)

    # -- legends & tables ---------------------------------------------------

    def legend(
        self,
        x: float,
        y: float,
        items: Sequence[tuple],
        size: int = 16,
        row_height: int = 26,
        swatch_width: int = 38,
        horizontal: bool = False,
        col_gap: int = 26,
        bg: ColorLike | None = None,
        outline: ColorLike | None = None,
        pad: int = 8,
    ) -> tuple[float, float, float, float]:
        """Draw a legend.

        Each item is (label, color) or (label, color, style) where style is one
        of "line" (default), "dashed", "box", "dot".
        """
        if not items:
            return (x, y, x, y)
        fnt = font(size)
        measured = []
        for item in items:
            lbl = item[0]
            col = item[1]
            style = item[2] if len(item) > 2 else "line"
            bx0, by0, bx1, by1 = self.draw.multiline_textbbox((0, 0), lbl, font=fnt)
            measured.append((lbl, col, style, bx1 - bx0, by1 - by0))

        if horizontal:
            total_w = sum(swatch_width + 10 + w for *_, w, _ in measured) + col_gap * max(0, len(measured) - 1)
            total_h = max(row_height, max(h for *_, h in measured))
        else:
            total_w = max(swatch_width + 10 + w for *_, w, _ in measured)
            total_h = row_height * len(measured)

        box = (x - pad, y - pad, x + total_w + pad, y + total_h + pad)
        if bg is not None or outline is not None:
            self.rect(box, fill=bg, outline=outline, width=1 if outline else 0, radius=4)

        cx, cy = x, y
        for lbl, col, style, w, _ in measured:
            mid_y = cy + row_height / 2.0
            if style == "box":
                self.rect((cx, mid_y - 7, cx + swatch_width, mid_y + 7), fill=col, outline=INK, width=1)
            elif style == "dot":
                self.dot((cx + swatch_width / 2.0, mid_y), r=6, color=col)
            elif style == "dashed":
                self.line((cx, mid_y), (cx + swatch_width, mid_y), color=col, width=4, dashed=True, dash=8, gap=5)
            else:
                self.line((cx, mid_y), (cx + swatch_width, mid_y), color=col, width=4)
            self.text((cx + swatch_width + 10, mid_y), lbl, size=size, color=INK, anchor="lm")
            if horizontal:
                cx += swatch_width + 10 + w + col_gap
            else:
                cy += row_height
        return box

    def table(
        self,
        x: float,
        y: float,
        headers: Sequence[str],
        rows: Sequence[Sequence[str]],
        col_widths: Sequence[float] | None = None,
        row_height: int = 34,
        title: str | None = None,
        subtitle: str | None = None,
        footnote: str | None = None,
        header_size: int = 18,
        cell_size: int = 17,
        title_size: int = 20,
        sub_size: int = 15,
        rule_color: ColorLike = GRID,
        header_bg: ColorLike | None = None,
    ) -> float:
        """Draw a clean multi-column schematic table. Returns bottom y."""
        cy = y
        if title:
            tb = self.text((x, cy), title, size=title_size, bold=True, color=INK, anchor="lt")
            cy = tb[3] + 6
        if subtitle:
            sb = self.text((x, cy), subtitle, size=sub_size, color=MUTED, anchor="lt")
            cy = sb[3] + 14
        elif title:
            cy += 8

        ncols = len(headers)
        if col_widths is None:
            col_widths = [180.0] * ncols
        total_w = sum(col_widths)

        pad_x = 8 if header_bg is not None else 0
        if header_bg is not None:
            self.rect((x, cy - 4, x + total_w, cy + row_height - 2), fill=header_bg)
        cx = x + pad_x
        for h, cw in zip(headers, col_widths):
            self.text((cx, cy + row_height / 2.0 - 2), str(h), size=header_size, bold=True, color=INK, anchor="lm")
            cx += cw
        cy += row_height
        self.line((x, cy - 4), (x + total_w, cy - 4), color=INK, width=2)

        for r_idx, row in enumerate(rows):
            cx = x + pad_x
            for cell, cw in zip(row, col_widths):
                self.text((cx, cy + row_height / 2.0 - 2), str(cell), size=cell_size, color=INK, anchor="lm")
                cx += cw
            cy += row_height
            if r_idx < len(rows) - 1 and rule_color is not None:
                self.line((x, cy - 4), (x + total_w, cy - 4), color=rule_color, width=1)

        if footnote:
            cy += 10
            fb = self.text((x, cy), footnote, size=sub_size, color=INK, anchor="lt")
            cy = fb[3]
        return cy

    # -- sub-panel factories ------------------------------------------------

    def chart(
        self,
        box: tuple[float, float, float, float],
        x_range: tuple[float, float],
        y_range: tuple[float, float],
        title: str | None = None,
        title_offset: tuple[float, float] = (0, -34),
        x_label: str | None = None,
        y_label: str | None = None,
        bg: ColorLike | None = PANEL_BG,
        frame: str = "axes",
    ) -> Chart:
        return Chart(
            self, box, x_range, y_range, title=title, title_offset=title_offset,
            x_label=x_label, y_label=y_label, bg=bg, frame=frame,
        )

    def timeline(
        self,
        box: tuple[float, float, float, float],
        t_range: tuple[float, float],
        tracks: Sequence[str] | None = None,
        title: str | None = None,
        title_offset: tuple[float, float] = (0, -34),
        bg: ColorLike | None = PANEL_BG,
    ) -> Timeline:
        return Timeline(self, box, t_range, tracks=tracks, title=title, title_offset=title_offset, bg=bg)

    def view(
        self,
        box: tuple[float, float, float, float],
        x_range: tuple[float, float],
        y_range: tuple[float, float],
        y_up: bool = True,
        aspect: str | None = None,
        title: str | None = None,
        title_offset: tuple[float, float] = (0, -34),
        bg: ColorLike | None = None,
        border: ColorLike | None = None,
    ) -> View2D:
        return View2D(
            self, box, x_range, y_range, y_up=y_up, aspect=aspect,
            title=title, title_offset=title_offset, bg=bg, border=border,
        )

    # -- output & verdict ---------------------------------------------------

    def save(self, path: str | Path, quiet: bool = False) -> Path:
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        self.img.save(out)
        ok, reason, size = verify_png(out)
        if not quiet:
            if ok and size:
                print(f"SKETCH: PASS {out} ({size[0]}x{size[1]})")
            else:
                print(f"SKETCH: FAIL ({reason}) {out}")
        if not ok:
            raise RuntimeError(f"Sketch output failed verification ({reason}): {out}")
        return out


# ---------------------------------------------------------------------------
# Chart: line/scatter charts + timeline/threshold bands + markers
# ---------------------------------------------------------------------------

class Chart:
    """2D data chart supporting timeline x-bands, threshold y-bands, and curves."""

    def __init__(
        self,
        sketch: Sketch,
        box: tuple[float, float, float, float],
        x_range: tuple[float, float],
        y_range: tuple[float, float],
        title: str | None = None,
        title_offset: tuple[float, float] = (0, -34),
        x_label: str | None = None,
        y_label: str | None = None,
        bg: ColorLike | None = PANEL_BG,
        frame: str = "axes",
    ) -> None:
        self.sketch = sketch
        self.x0, self.y0, self.x1, self.y1 = box
        self.xmin, self.xmax = _validate_range("x_range", x_range)
        self.ymin, self.ymax = _validate_range("y_range", y_range)
        self.frame = frame
        self.legend_items: list[tuple] = []

        if bg is not None:
            sketch.rect(box, fill=bg)
        if title:
            sketch.section(self.x0 + title_offset[0], self.y0 + title_offset[1], title)
        self._x_label = x_label
        self._y_label = y_label

    def px(self, x: float, y: float) -> tuple[float, float]:
        ux = (x - self.xmin) / (self.xmax - self.xmin)
        uy = (y - self.ymin) / (self.ymax - self.ymin)
        return (
            self.x0 + ux * (self.x1 - self.x0),
            self.y1 - uy * (self.y1 - self.y0),
        )

    def px_x(self, x: float) -> float:
        return self.x0 + (x - self.xmin) / (self.xmax - self.xmin) * (self.x1 - self.x0)

    def px_y(self, y: float) -> float:
        return self.y1 - (y - self.ymin) / (self.ymax - self.ymin) * (self.y1 - self.y0)

    def x_band(
        self,
        a: float,
        b: float,
        fill: ColorLike,
        label: str | None = None,
        label_color: ColorLike = INK,
        label_size: int = 16,
        label_pos: str = "top-left",
        pad: int = 8,
        label_offset: tuple[float, float] = (0, 0),
    ) -> None:
        """Vertical shaded band from x=a to x=b (ideal for timeline zones)."""
        xa = max(self.x0, min(self.x1, self.px_x(a)))
        xb = max(self.x0, min(self.x1, self.px_x(b)))
        self.sketch.rect((xa, self.y0, xb, self.y1), fill=fill)
        if label:
            lx0, lx1 = min(xa, xb), max(xa, xb)
            if label_pos == "top-center":
                pos, anc, al = ((lx0 + lx1) / 2.0, self.y0 + pad), "mt", "center"
            elif label_pos == "top-right":
                pos, anc, al = (lx1 - pad, self.y0 + pad), "rt", "right"
            elif label_pos == "bottom-left":
                pos, anc, al = (lx0 + pad, self.y1 - pad), "lb", "left"
            else:
                pos, anc, al = (lx0 + pad, self.y0 + pad), "lt", "left"
            self.sketch.text(
                (pos[0] + label_offset[0], pos[1] + label_offset[1]),
                label, size=label_size, color=label_color, anchor=anc, align=al,
            )

    def y_band(
        self,
        a: float,
        b: float,
        fill: ColorLike,
        label: str | None = None,
        label_color: ColorLike = INK,
        label_size: int = 16,
        label_pos: str = "right",
        pad: int = 12,
        label_offset: tuple[float, float] = (0, 0),
    ) -> None:
        """Horizontal shaded band from y=a to y=b (ideal for threshold zones)."""
        ya = max(self.y0, min(self.y1, self.px_y(a)))
        yb = max(self.y0, min(self.y1, self.px_y(b)))
        top, bot = min(ya, yb), max(ya, yb)
        self.sketch.rect((self.x0, top, self.x1, bot), fill=fill)
        if label:
            my = (top + bot) / 2.0
            if label_pos == "left":
                pos, anc = (self.x0 + pad, my), "lm"
            elif label_pos == "top-right":
                pos, anc = (self.x1 - pad, top + pad), "rt"
            elif label_pos == "bottom-right":
                pos, anc = (self.x1 - pad, bot - pad), "rb"
            else:
                pos, anc = (self.x1 - pad, my), "rm"
            self.sketch.text(
                (pos[0] + label_offset[0], pos[1] + label_offset[1]),
                label, size=label_size, color=label_color, anchor=anc,
            )

    def vline(
        self,
        x: float,
        color: ColorLike = RED,
        width: int = 2,
        dashed: bool = False,
        label: str | None = None,
        label_pos: str = "above",
        label_size: int = 16,
        label_bold: bool = False,
        label_bg: ColorLike | None = None,
        extend_top: float = 0.0,
        label_offset: tuple[float, float] = (0, 0),
    ) -> None:
        px = self.px_x(x)
        self.sketch.line((px, self.y0 - extend_top), (px, self.y1), color=color, width=width, dashed=dashed)
        if label:
            if label_pos == "above":
                pos, anc = (px, self.y0 - extend_top - 4), "mb"
            elif label_pos == "top-right":
                pos, anc = (px + 6, self.y0 + 6), "lt"
            elif label_pos == "top-left":
                pos, anc = (px - 6, self.y0 + 6), "rt"
            elif label_pos == "bottom-right":
                pos, anc = (px + 6, self.y1 - 6), "lb"
            else:
                pos, anc = (px + 6, self.y0 + 6), "lt"
            xy = (pos[0] + label_offset[0], pos[1] + label_offset[1])
            if label_bg is not None:
                self.sketch.pill(xy, label, size=label_size, bold=label_bold, color=color, bg=label_bg, anchor=anc)
            else:
                self.sketch.text(xy, label, size=label_size, bold=label_bold, color=color, anchor=anc)

    def hline(
        self,
        y: float,
        color: ColorLike = ORANGE,
        width: int = 1,
        dashed: bool = False,
        label: str | None = None,
        label_pos: str = "left",
        label_size: int = 15,
        label_bg: ColorLike | None = None,
        label_offset: tuple[float, float] = (0, 0),
    ) -> None:
        py = self.px_y(y)
        self.sketch.line((self.x0, py), (self.x1, py), color=color, width=width, dashed=dashed)
        if label:
            if label_pos == "right":
                pos, anc = (self.x1 - 8, py - 4), "rb"
            elif label_pos == "right-below":
                pos, anc = (self.x1 - 8, py + 4), "rt"
            elif label_pos == "left-below":
                pos, anc = (self.x0 + 8, py + 4), "lt"
            else:
                pos, anc = (self.x0 + 8, py - 4), "lb"
            xy = (pos[0] + label_offset[0], pos[1] + label_offset[1])
            if label_bg is not None:
                self.sketch.pill(xy, label, size=label_size, color=color, bg=label_bg, pad=2, anchor=anc)
            else:
                self.sketch.text(xy, label, size=label_size, color=color, anchor=anc)

    def plot(
        self,
        pts_or_xs: Sequence,
        ys: Sequence[float] | None = None,
        color: ColorLike = BLUE,
        width: int = 3,
        dashed: bool = False,
        dash: float = 10.0,
        gap: float = 6.0,
        label: str | None = None,
        clip: bool = True,
    ) -> None:
        """Plot a line series given [(x, y), ...] or (xs, ys)."""
        if ys is not None:
            pts = list(zip(pts_or_xs, ys))
        else:
            pts = list(pts_or_xs)
        if len(pts) < 2:
            return
        if label:
            self.legend_items.append((label, color, "dashed" if dashed else "line"))

        if not clip:
            px_pts = [self.px(x, y) for x, y in pts]
            self.sketch.polyline(px_pts, color=color, width=width, dashed=dashed, dash=dash, gap=gap)
            return

        run: list[tuple[float, float]] = []
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            clipped = _clip_segment(x0, y0, x1, y1, self.xmin, self.ymin, self.xmax, self.ymax)
            if clipped is None:
                if len(run) >= 2:
                    self.sketch.polyline(run, color=color, width=width, dashed=dashed, dash=dash, gap=gap)
                run = []
                continue
            cx0, cy0, cx1, cy1 = clipped
            p0 = self.px(cx0, cy0)
            p1 = self.px(cx1, cy1)
            if not run:
                run = [p0, p1]
            elif math.hypot(p0[0] - run[-1][0], p0[1] - run[-1][1]) < 0.5:
                run.append(p1)
            else:
                if len(run) >= 2:
                    self.sketch.polyline(run, color=color, width=width, dashed=dashed, dash=dash, gap=gap)
                run = [p0, p1]
        if len(run) >= 2:
            self.sketch.polyline(run, color=color, width=width, dashed=dashed, dash=dash, gap=gap)

    def scatter(
        self,
        pts: Sequence[tuple[float, float]],
        color: ColorLike = BLUE,
        r: float = 6.0,
        outline: ColorLike | None = None,
        label: str | None = None,
    ) -> None:
        if label:
            self.legend_items.append((label, color, "dot"))
        for x, y in pts:
            if self.xmin <= x <= self.xmax and self.ymin <= y <= self.ymax:
                self.sketch.dot(self.px(x, y), r=r, color=color, outline=outline)

    def x_ticks(
        self,
        values: Iterable[float],
        fmt: str | Callable[[float], str] = "{:g}",
        secondary: Callable[[float], str] | None = None,
        tick_len: int = 6,
        size: int = 16,
        grid: bool = False,
        grid_color: ColorLike = GRID,
    ) -> None:
        for v in values:
            px = self.px_x(v)
            if grid and self.xmin < v < self.xmax:
                self.sketch.line((px, self.y0), (px, self.y1), color=grid_color, width=1)
            self.sketch.line((px, self.y1), (px, self.y1 + tick_len), color=INK, width=2)
            txt = fmt(v) if callable(fmt) else fmt.format(v)
            tb = self.sketch.text((px, self.y1 + tick_len + 4), txt, size=size, color=INK, anchor="mt")
            if secondary is not None:
                self.sketch.text((px, tb[3] + 4), secondary(v), size=size - 1, color=MUTED, anchor="mt")

    def y_ticks(
        self,
        values: Iterable[float],
        fmt: str | Callable[[float], str] = "{:g}",
        tick_len: int = 6,
        size: int = 16,
        grid: bool = False,
        grid_color: ColorLike = GRID,
    ) -> None:
        for v in values:
            py = self.px_y(v)
            if grid and self.ymin < v < self.ymax:
                self.sketch.line((self.x0, py), (self.x1, py), color=grid_color, width=1)
            self.sketch.line((self.x0 - tick_len, py), (self.x0, py), color=INK, width=2)
            txt = fmt(v) if callable(fmt) else fmt.format(v)
            self.sketch.text((self.x0 - tick_len - 6, py), txt, size=size, color=INK, anchor="rm")

    def draw_frame(
        self,
        color: ColorLike = INK,
        width: int = 2,
        x_label_offset: tuple[float, float] = (0, 34),
        y_label_offset: tuple[float, float] = (-62, 0),
        y_label_pos: str = "middle",
        label_size: int = 16,
    ) -> None:
        """Draw the axes/box border and axis labels cleanly on top of bands/curves."""
        if self.frame == "box":
            self.sketch.rect((self.x0, self.y0, self.x1, self.y1), outline=color, width=width)
        else:
            self.sketch.line((self.x0, self.y0), (self.x0, self.y1), color=color, width=width)
            self.sketch.line((self.x0, self.y1), (self.x1, self.y1), color=color, width=width)
        if self._x_label:
            cx = (self.x0 + self.x1) / 2.0 + x_label_offset[0]
            cy = self.y1 + x_label_offset[1]
            self.sketch.text((cx, cy), self._x_label, size=label_size, color=INK, anchor="mt")
        if self._y_label:
            if y_label_pos == "top":
                self.sketch.text(
                    (self.x0 + y_label_offset[0], self.y0 + y_label_offset[1]),
                    self._y_label, size=label_size, color=INK, anchor="rb",
                )
            else:
                self.sketch.text(
                    (self.x0 + y_label_offset[0], (self.y0 + self.y1) / 2.0 + y_label_offset[1]),
                    self._y_label, size=label_size, color=INK, anchor="mm", align="center",
                )

    def text(
        self,
        x: float,
        y: float,
        text: str,
        size: int = 16,
        bold: bool = False,
        color: ColorLike = INK,
        anchor: str = "lt",
        dx_px: float = 0.0,
        dy_px: float = 0.0,
        align: str = "left",
    ) -> tuple[float, float, float, float]:
        px, py = self.px(x, y)
        return self.sketch.text(
            (px + dx_px, py + dy_px), text, size=size, bold=bold, color=color, anchor=anchor, align=align
        )

    def pill(
        self,
        x: float,
        y: float,
        text: str,
        size: int = 15,
        bold: bool = False,
        color: ColorLike = INK,
        bg: ColorLike = PANEL_BG,
        outline: ColorLike | None = None,
        pad: int = 3,
        anchor: str = "lt",
        dx_px: float = 0.0,
        dy_px: float = 0.0,
        align: str = "left",
    ) -> tuple[float, float, float, float]:
        px, py = self.px(x, y)
        return self.sketch.pill(
            (px + dx_px, py + dy_px), text, size=size, bold=bold, color=color,
            bg=bg, outline=outline, pad=pad, anchor=anchor, align=align,
        )

    def legend(
        self,
        x: float | None = None,
        y: float | None = None,
        items: Sequence[tuple] | None = None,
        **kwargs,
    ) -> tuple[float, float, float, float]:
        lx = self.x0 if x is None else x
        ly = self.y1 + 66 if y is None else y
        return self.sketch.legend(lx, ly, self.legend_items if items is None else items, **kwargs)


# ---------------------------------------------------------------------------
# Timeline: horizontal band strips with markers and ticks
# ---------------------------------------------------------------------------

class Timeline:
    """Horizontal timeline strip (single or multi-track) with labelled bands and markers."""

    def __init__(
        self,
        sketch: Sketch,
        box: tuple[float, float, float, float],
        t_range: tuple[float, float],
        tracks: Sequence[str] | None = None,
        title: str | None = None,
        title_offset: tuple[float, float] = (0, -34),
        bg: ColorLike | None = PANEL_BG,
        track_gap: int = 8,
    ) -> None:
        self.sketch = sketch
        self.x0, self.y0, self.x1, self.y1 = box
        self.tmin, self.tmax = _validate_range("t_range", t_range)
        self.tracks = list(tracks) if tracks else [""]
        self.track_gap = track_gap
        if bg is not None:
            sketch.rect(box, fill=bg)
        if title:
            sketch.section(self.x0 + title_offset[0], self.y0 + title_offset[1], title)
        if tracks:
            for i, name in enumerate(self.tracks):
                ty0, ty1 = self._track_y(i)
                sketch.text((self.x0 - 10, (ty0 + ty1) / 2.0), name, size=16, bold=True, color=INK, anchor="rm")

    def px_t(self, t: float) -> float:
        return self.x0 + (t - self.tmin) / (self.tmax - self.tmin) * (self.x1 - self.x0)

    def _track_y(self, track: int | str) -> tuple[float, float]:
        idx = self.tracks.index(track) if isinstance(track, str) else int(track)
        n = len(self.tracks)
        total_h = self.y1 - self.y0 - self.track_gap * (n - 1)
        h = total_h / n
        ty0 = self.y0 + idx * (h + self.track_gap)
        return ty0, ty0 + h

    def band(
        self,
        t0: float,
        t1: float,
        fill: ColorLike,
        label: str | None = None,
        track: int | str = 0,
        outline: ColorLike | None = None,
        label_color: ColorLike = INK,
        label_size: int = 16,
        radius: int = 4,
    ) -> None:
        xa, xb = self.px_t(t0), self.px_t(t1)
        ty0, ty1 = self._track_y(track)
        self.sketch.rect((xa, ty0, xb, ty1), fill=fill, outline=outline, width=1 if outline else 0, radius=radius)
        if label:
            self.sketch.text(
                ((xa + xb) / 2.0, (ty0 + ty1) / 2.0),
                label, size=label_size, color=label_color, anchor="mm", align="center",
            )

    def marker(
        self,
        t: float,
        label: str | None = None,
        color: ColorLike = RED,
        width: int = 3,
        dashed: bool = False,
        label_size: int = 16,
        label_bold: bool = True,
    ) -> None:
        px = self.px_t(t)
        self.sketch.line((px, self.y0 - 6), (px, self.y1 + 4), color=color, width=width, dashed=dashed)
        if label:
            self.sketch.text((px, self.y0 - 10), label, size=label_size, bold=label_bold, color=color, anchor="mb")

    def ticks(
        self,
        values: Iterable[float],
        fmt: str | Callable[[float], str] = "{:g}",
        label: str | None = None,
        size: int = 15,
    ) -> None:
        self.sketch.line((self.x0, self.y1), (self.x1, self.y1), color=INK, width=2)
        for v in values:
            px = self.px_t(v)
            self.sketch.line((px, self.y1), (px, self.y1 + 6), color=INK, width=2)
            txt = fmt(v) if callable(fmt) else fmt.format(v)
            self.sketch.text((px, self.y1 + 10), txt, size=size, color=INK, anchor="mt")
        if label:
            self.sketch.text(((self.x0 + self.x1) / 2.0, self.y1 + 34), label, size=size, color=INK, anchor="mt")


# ---------------------------------------------------------------------------
# View2D: side-view and top-down world-coordinate drawings
# ---------------------------------------------------------------------------

class View2D:
    """World-coordinate 2D drawing panel for side-view and top-down schematics."""

    def __init__(
        self,
        sketch: Sketch,
        box: tuple[float, float, float, float],
        x_range: tuple[float, float],
        y_range: tuple[float, float],
        y_up: bool = True,
        aspect: str | None = None,
        title: str | None = None,
        title_offset: tuple[float, float] = (0, -34),
        bg: ColorLike | None = None,
        border: ColorLike | None = None,
    ) -> None:
        self.sketch = sketch
        self.box = box
        bx0, by0, bx1, by1 = box
        self.xmin, self.xmax = _validate_range("x_range", x_range)
        self.ymin, self.ymax = _validate_range("y_range", y_range)
        self.y_up = y_up

        bw = bx1 - bx0
        bh = by1 - by0
        wx = self.xmax - self.xmin
        wy = self.ymax - self.ymin

        if aspect == "equal":
            scale = min(bw / wx, bh / wy)
            self.scale_x = scale
            self.scale_y = scale
            used_w = wx * scale
            used_h = wy * scale
            self.x0 = bx0 + (bw - used_w) / 2.0
            self.y0 = by0 + (bh - used_h) / 2.0
            self.x1 = self.x0 + used_w
            self.y1 = self.y0 + used_h
        else:
            self.x0, self.y0, self.x1, self.y1 = bx0, by0, bx1, by1
            self.scale_x = bw / wx
            self.scale_y = bh / wy

        if bg is not None:
            sketch.rect((self.x0, self.y0, self.x1, self.y1), fill=bg)
        if border is not None:
            sketch.rect((self.x0, self.y0, self.x1, self.y1), outline=border, width=2)
        if title:
            sketch.section(bx0 + title_offset[0], by0 + title_offset[1], title)

    def px(self, x: float, y: float) -> tuple[float, float]:
        px = self.x0 + (x - self.xmin) * self.scale_x
        if self.y_up:
            py = self.y1 - (y - self.ymin) * self.scale_y
        else:
            py = self.y0 + (y - self.ymin) * self.scale_y
        return (px, py)

    def rect(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        fill: ColorLike | None = None,
        outline: ColorLike | None = None,
        width: int = 2,
    ) -> None:
        p0 = self.px(x0, y0)
        p1 = self.px(x1, y1)
        self.sketch.rect((p0[0], p0[1], p1[0], p1[1]), fill=fill, outline=outline, width=width)

    def band_y(
        self,
        y0: float,
        y1: float,
        fill: ColorLike,
        label: str | None = None,
        label_x: float | None = None,
        label_color: ColorLike = INK,
        label_size: int = 16,
        anchor: str = "rm",
        pad_px: int = 14,
    ) -> None:
        """Full-width horizontal band from world y0 to y1 (water, current lane, bank)."""
        self.rect(self.xmin, y0, self.xmax, y1, fill=fill)
        if label:
            ym = (y0 + y1) / 2.0
            if label_x is not None:
                self.text((label_x, ym), label, size=label_size, color=label_color, anchor=anchor)
            else:
                _, py = self.px(self.xmax, ym)
                if anchor.startswith("l"):
                    self.sketch.text((self.x0 + pad_px, py), label, size=label_size, color=label_color, anchor=anchor)
                elif anchor.startswith("m"):
                    self.sketch.text(((self.x0 + self.x1) / 2.0, py), label, size=label_size, color=label_color, anchor=anchor)
                else:
                    self.sketch.text((self.x1 - pad_px, py), label, size=label_size, color=label_color, anchor=anchor)

    def band_x(
        self,
        x0: float,
        x1: float,
        fill: ColorLike,
        label: str | None = None,
        label_color: ColorLike = INK,
        label_size: int = 16,
    ) -> None:
        self.rect(x0, self.ymin, x1, self.ymax, fill=fill)
        if label:
            xm = (x0 + x1) / 2.0
            px, _ = self.px(xm, self.ymax)
            self.sketch.text((px, self.y0 + 10), label, size=label_size, color=label_color, anchor="mt")

    def line(
        self,
        p0: tuple[float, float],
        p1: tuple[float, float],
        color: ColorLike = INK,
        width: int = 3,
        dashed: bool = False,
        dash: float = 10.0,
        gap: float = 6.0,
    ) -> None:
        self.sketch.line(self.px(*p0), self.px(*p1), color=color, width=width, dashed=dashed, dash=dash, gap=gap)

    def polyline(
        self,
        pts: Sequence[tuple[float, float]],
        color: ColorLike = INK,
        width: int = 3,
        dashed: bool = False,
        dash: float = 10.0,
        gap: float = 6.0,
        joint: str | None = None,
    ) -> None:
        self.sketch.polyline(
            [self.px(x, y) for x, y in pts], color=color, width=width, dashed=dashed, dash=dash, gap=gap, joint=joint
        )

    def arrow(
        self,
        p0: tuple[float, float],
        p1: tuple[float, float],
        color: ColorLike = INK,
        width: int = 3,
        head: float = 11.0,
        both: bool = False,
    ) -> None:
        self.sketch.arrow(self.px(*p0), self.px(*p1), color=color, width=width, head=head, both=both)

    def circle(
        self,
        center: tuple[float, float],
        radius: float,
        fill: ColorLike | None = None,
        outline: ColorLike | None = INK,
        width: int = 2,
    ) -> None:
        cx, cy = self.px(*center)
        self.sketch.ellipse(
            (cx, cy), radius * self.scale_x, radius * self.scale_y, fill=fill, outline=outline, width=width
        )

    def ellipse(
        self,
        center: tuple[float, float],
        rx: float,
        ry: float,
        fill: ColorLike | None = None,
        outline: ColorLike | None = None,
        width: int = 2,
    ) -> None:
        cx, cy = self.px(*center)
        self.sketch.ellipse(
            (cx, cy), rx * self.scale_x, ry * self.scale_y, fill=fill, outline=outline, width=width
        )

    def polygon(
        self,
        pts: Sequence[tuple[float, float]],
        fill: ColorLike | None = None,
        outline: ColorLike | None = None,
        width: int = 2,
    ) -> None:
        if len(pts) < 3:
            return
        self.sketch.polygon([self.px(x, y) for x, y in pts], fill=fill, outline=outline, width=width)

    def dot(
        self,
        xy: tuple[float, float],
        r_px: float = 7.0,
        color: ColorLike = INK,
        outline: ColorLike | None = None,
    ) -> tuple[float, float]:
        p = self.px(*xy)
        self.sketch.dot(p, r=r_px, color=color, outline=outline)
        return p

    def text(
        self,
        xy: tuple[float, float],
        text: str,
        size: int = 16,
        bold: bool = False,
        color: ColorLike = INK,
        anchor: str = "lt",
        dx_px: float = 0.0,
        dy_px: float = 0.0,
        align: str = "left",
    ) -> tuple[float, float, float, float]:
        px, py = self.px(*xy)
        return self.sketch.text(
            (px + dx_px, py + dy_px), text, size=size, bold=bold, color=color, anchor=anchor, align=align
        )

    def pill(
        self,
        xy: tuple[float, float],
        text: str,
        size: int = 15,
        bold: bool = False,
        color: ColorLike = INK,
        bg: ColorLike = PANEL_BG,
        outline: ColorLike | None = None,
        pad: int = 4,
        anchor: str = "lt",
        dx_px: float = 0.0,
        dy_px: float = 0.0,
        align: str = "left",
    ) -> tuple[float, float, float, float]:
        px, py = self.px(*xy)
        return self.sketch.pill(
            (px + dx_px, py + dy_px), text, size=size, bold=bold, color=color,
            bg=bg, outline=outline, pad=pad, anchor=anchor, align=align,
        )

    def callout(
        self,
        target_xy: tuple[float, float],
        text_xy: tuple[float, float],
        text: str,
        color: ColorLike = INK,
        line_color: ColorLike | None = None,
        size: int = 15,
        bold: bool = False,
        bg: ColorLike | None = PANEL_BG,
        outline: ColorLike | None = None,
        pad: int = 4,
        arrow_head: float = 9.0,
        anchor: str = "lt",
        align: str = "left",
    ) -> tuple[float, float, float, float]:
        return self.sketch.callout(
            self.px(*target_xy), self.px(*text_xy), text, color=color, line_color=line_color,
            size=size, bold=bold, bg=bg, outline=outline, pad=pad, arrow_head=arrow_head,
            anchor=anchor, align=align,
        )

    def dimension(
        self,
        p0: tuple[float, float],
        p1: tuple[float, float],
        label: str,
        color: ColorLike = INK,
        width: int = 2,
        tick_px: float = 6.0,
        label_offset_px: tuple[float, float] = (10, 0),
        size: int = 16,
        anchor: str = "lm",
        bg: ColorLike | None = None,
    ) -> None:
        self.sketch.dimension(
            self.px(*p0), self.px(*p1), label, color=color, width=width,
            tick=tick_px, label_offset=label_offset_px, size=size, anchor=anchor, bg=bg,
        )

    def border(self, color: ColorLike = INK, width: int = 2) -> None:
        self.sketch.rect((self.x0, self.y0, self.x1, self.y1), outline=color, width=width)


def _resolve(c: ColorLike | None) -> tuple[int, ...] | None:
    return color(c)


# ---------------------------------------------------------------------------
# Built-in self-test & CLI
# ---------------------------------------------------------------------------

def self_test(out_dir: Path | None = None) -> int:
    """Exercise every core idiom and verify non-blank PNG output."""
    tmp_ctx = tempfile.TemporaryDirectory(prefix="sketch-selftest-") if out_dir is None else None
    target_dir = Path(tmp_ctx.name) if tmp_ctx is not None else Path(out_dir)
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        s = Sketch(1400, 960, title="sketch.py self-test", subtitle="Timeline, line chart, 2D view, callouts and table")

        # 1. Timeline strip
        tl = s.timeline((110, 120, 1340, 210), (0.0, 4.0), tracks=("rod", "line"), title="A. Timeline tracks")
        tl.band(0.0, 1.0, BAND_BLUE, "backcast", track="rod")
        tl.band(1.0, 2.2, BAND_GREEN, "forward", track="rod")
        tl.band(2.2, 4.0, BAND_GREY, "follow", track="rod")
        tl.band(2.0, 3.0, BAND_AMBER, "shoot window", track="line")
        tl.marker(2.2, "STOP", color=RED)
        tl.ticks([0, 1, 2, 3, 4], fmt="{:.1f} s")

        # 2. Line chart with threshold bands + clipped curve + legend
        ch = s.chart((100, 310, 700, 620), (0.0, 6.0), (0.0, 1.0), title="B. Line chart", x_label="time (s)", y_label="m/s", frame="box")
        ch.y_band(0.0, 0.25, BAND_GREEN, "safe", label_color=GREEN)
        ch.y_band(0.25, 1.0, BAND_RED, "alert", label_color=RED)
        xs = [i * 0.1 for i in range(61)]
        ch.plot(xs, [0.1 + 0.18 * x for x in xs], color=RED, width=3, label="clipped ramp")
        ch.plot(xs, [0.05 + 0.35 * math.sin(x * 0.7) ** 2 for x in xs], color=BLUE, width=3, dashed=True, label="wave")
        ch.hline(0.25, color=RED, dashed=True, label="threshold 0.25", label_pos="right", label_bg=PANEL_BG)
        ch.vline(2.0, color=GREEN, label="event", label_pos="top-right", label_bg=PANEL_BG)
        ch.x_ticks([0, 1, 2, 3, 4, 5, 6])
        ch.y_ticks([0.0, 0.25, 0.5, 0.75, 1.0], fmt="{:.2f}")
        ch.draw_frame(y_label_pos="top", y_label_offset=(-8, -10))
        ch.legend(y=690, horizontal=True)

        # 3. 2D view with equal aspect ratio + callout + dimension
        v = s.view((780, 310, 1340, 620), (-3.0, 3.0), (-2.0, 2.0), aspect="equal", title="C. Equal-aspect 2D view", bg=PANEL_BG)
        v.band_y(-2.0, -1.2, WATER, label="water", label_color=WATER_DARK, anchor="lm")
        v.circle((0.0, 0.2), 1.2, fill=BAND_RED, outline=RED, width=2)
        v.arrow((-2.2, 0.2), (-0.8, 0.2), color=BLUE, width=3)
        v.dot((0.0, 0.2), r_px=6, color=INK)
        v.callout((0.0, 0.2), (1.4, 1.3), "origin", color=INK, anchor="lm")
        v.dimension((1.5, -1.2), (1.5, 0.2), "1.4 m", color=INK)
        v.border(INK)

        # 4. Table
        s.table(
            100, 760,
            headers=("case", "value", "note"),
            rows=[("A", "0.12 m/s", "inside safe band"), ("B", "0.45 m/s", "triggers alert")],
            col_widths=(160, 180, 320),
            title="D. Summary table",
            header_bg=BAND_GREY,
        )

        out = target_dir / "selftest.png"
        s.save(out, quiet=True)
        ok, reason, size = verify_png(out)
        if not ok or size != (1400, 960):
            print(f"SKETCH: FAIL (self-test verification failed: {reason}, size={size})")
            return 1
        print(f"SKETCH: PASS self-test ({size[0]}x{size[1]}) -> {out}")
        return 0
    except Exception as exc:
        print(f"SKETCH: FAIL ({exc})")
        return 1
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="sketch.py", description="Pillow-only design schematic helper.")
    p.add_argument("--self-test", action="store_true", help="run built-in smoke test and emit verdict")
    p.add_argument("--out", help="optional output folder for --self-test")
    sub = p.add_subparsers(dest="cmd")

    r = sub.add_parser("run", help="run a diagram script with tools/ on PYTHONPATH")
    r.add_argument("script", help="path to Python diagram script")
    r.add_argument("script_args", nargs=argparse.REMAINDER, help="arguments forwarded to the script")

    c = sub.add_parser("check", help="verify one or more generated PNGs are valid and non-blank")
    c.add_argument("images", nargs="+", help="PNG paths to verify")

    a = p.parse_args(argv)
    if a.self_test:
        return self_test(Path(a.out) if a.out else None)

    if a.cmd == "run":
        script_path = Path(a.script)
        if not script_path.exists():
            print(f"SKETCH: FAIL (script not found: {script_path})")
            return 1
        env = os.environ.copy()
        tools_dir = str(Path(__file__).resolve().parent)
        prev = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{tools_dir}{os.pathsep}{prev}" if prev else tools_dir
        res = subprocess.run([sys.executable, str(script_path), *a.script_args], env=env)
        if res.returncode != 0:
            print(f"SKETCH: FAIL (script exited {res.returncode}) {script_path}")
            return res.returncode
        return 0

    if a.cmd == "check":
        failed = 0
        for img_path in a.images:
            ok, reason, size = verify_png(img_path)
            if ok and size:
                print(f"SKETCH: PASS {img_path} ({size[0]}x{size[1]})")
            else:
                print(f"SKETCH: FAIL ({reason}) {img_path}")
                failed += 1
        return 1 if failed else 0

    p.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
