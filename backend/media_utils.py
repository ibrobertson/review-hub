"""Media inspection, thumbnail generation, and server-side redline PNG compositing."""
from __future__ import annotations

import base64
import io
import math
import subprocess
import textwrap
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps

MAX_ANNOTATIONS = 500
MAX_POINTS_PER_MARK = 5000
MAX_COMMENT_CHARS = 4000
MAX_PIN_TEXT_CHARS = 500
MAX_FOOTER_LINES = 80

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
VIDEO_EXTS = {".mp4", ".webm", ".mov", ".m4v"}
AUDIO_EXTS = {".wav", ".mp3", ".ogg", ".flac", ".m4a"}
MODEL3D_EXTS = {".glb", ".gltf"}
MARKDOWN_EXTS = {".md", ".markdown"}
CODE_EXTS = {
    ".py", ".gd", ".gdshader", ".json", ".yaml", ".yml", ".toml", ".ts", ".tsx",
    ".js", ".jsx", ".css", ".html", ".sh", ".ps1", ".txt", ".cfg", ".ini", ".tres", ".tscn",
}


def classify_kind(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if ext in IMAGE_EXTS:
        return "image"
    if ext in VIDEO_EXTS:
        return "video"
    if ext in AUDIO_EXTS:
        return "audio"
    if ext in MODEL3D_EXTS:
        return "model3d"
    if ext in MARKDOWN_EXTS:
        return "markdown"
    if ext in CODE_EXTS:
        return "code"
    return "file"


def _probe_video_dimensions(path: Path) -> tuple[int, int]:
    try:
        res = subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height", "-of", "csv=s=x:p=0", str(path),
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if res.returncode == 0:
            raw = res.stdout.strip().splitlines()[0] if res.stdout.strip() else ""
            if "x" in raw:
                ws, hs = raw.split("x", 1)
                return int(ws), int(hs)
    except Exception:
        pass
    return 0, 0


def inspect_media(path: Path, kind: str, thumb_dest: Path | None = None) -> tuple[int, int, str]:
    """Return (width, height, thumb_rel_or_empty)."""
    if kind == "image":
        try:
            with Image.open(path) as raw_im:
                im = ImageOps.exif_transpose(raw_im)
                w, h = im.size
                if thumb_dest is not None:
                    thumb_dest.parent.mkdir(parents=True, exist_ok=True)
                    t = im.convert("RGB")
                    t.thumbnail((640, 640))
                    t.save(thumb_dest, "JPEG", quality=82)
                    return w, h, str(thumb_dest)
                return w, h, ""
        except Exception:
            return 0, 0, ""
    if kind == "video" and thumb_dest is not None:
        try:
            thumb_dest.parent.mkdir(parents=True, exist_ok=True)
            for seek in ("0.5", "0"):
                res = subprocess.run(
                    [
                        "ffmpeg", "-y", "-ss", seek, "-i", str(path),
                        "-vframes", "1", "-vf", "scale=640:-2", str(thumb_dest),
                    ],
                    capture_output=True,
                    timeout=15,
                )
                if res.returncode == 0 and thumb_dest.exists() and thumb_dest.stat().st_size > 0:
                    vw, vh = _probe_video_dimensions(path)
                    if vw <= 0 or vh <= 0:
                        with Image.open(thumb_dest) as im:
                            vw, vh = im.size
                    return vw, vh, str(thumb_dest)
        except Exception:
            pass
    return 0, 0, ""


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]
    for c in candidates:
        if Path(c).exists():
            try:
                return ImageFont.truetype(c, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _load_regular_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for c in candidates:
        if Path(c).exists():
            try:
                return ImageFont.truetype(c, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _parse_hex_rgba(
    color_hex: str,
    default_rgba: tuple[int, int, int, int],
    alpha_override: int | None = None,
) -> tuple[int, int, int, int]:
    s = color_hex.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) == 6:
        try:
            r = int(s[0:2], 16)
            g = int(s[2:4], 16)
            b = int(s[4:6], 16)
            a = alpha_override if alpha_override is not None else default_rgba[3]
            return (r, g, b, a)
        except ValueError:
            pass
    return default_rgba


def _decode_data_url_image(data_url: str) -> Image.Image:
    _, sep, b64 = data_url.partition(",")
    if not sep or not b64:
        raise ValueError("Invalid data URL")
    raw = base64.b64decode(b64, validate=False)
    with Image.open(io.BytesIO(raw)) as opened:
        return ImageOps.exif_transpose(opened).convert("RGBA")


def save_data_url_image(data_url: str, out_path: Path, max_edge: int = 2400) -> Path:
    """Decode a data:image/*;base64,... URL and save as PNG on disk."""
    im = _decode_data_url_image(data_url)
    if max(im.size) > max_edge:
        im.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
    bg = Image.new("RGBA", im.size, (20, 21, 23, 255))
    flat = Image.alpha_composite(bg, im).convert("RGB")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    flat.save(out_path, "PNG", optimize=True)
    return out_path


def composite_redline(
    base_image_path: Path | None,
    frame_data_url: str | None,
    annotations: list[dict[str, Any]],
    overall_comment: str,
    out_path: Path,
    timestamp_sec: float | None = None,
) -> Path:
    """Composite normalized [0..1] vector annotations + pin/overall comments onto the base image.

    Every coordinate in `annotations` is normalized to [0..1] relative to the image width/height,
    so the output PNG is rendered crisply at the original image resolution (capped at 2400px).
    """
    if frame_data_url:
        im = _decode_data_url_image(frame_data_url)
    elif base_image_path and base_image_path.exists():
        with Image.open(base_image_path) as opened:
            im = ImageOps.exif_transpose(opened).convert("RGBA")
    else:
        im = Image.new("RGBA", (1280, 720), (20, 21, 23, 255))

    # Cap huge renders at 2400px on longest edge to keep agent upload/vision crisp and fast
    max_edge = 2400
    if max(im.size) > max_edge:
        im.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)

    w, h = im.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    base_stroke = max(3, round(w / 260))
    font_size = max(16, round(w / 52))
    font_bold = _load_font(font_size)
    font_reg = _load_regular_font(max(15, round(w / 58)))
    pin_radius = max(14, round(w / 72))

    def px(pt: Any) -> tuple[float, float]:
        if not isinstance(pt, dict):
            return (0.0, 0.0)
        try:
            xv = float(pt.get("x", 0.0))
            yv = float(pt.get("y", 0.0))
        except (TypeError, ValueError):
            return (0.0, 0.0)
        if not math.isfinite(xv):
            xv = 0.0
        if not math.isfinite(yv):
            yv = 0.0
        xv = max(-0.2, min(1.2, xv))
        yv = max(-0.2, min(1.2, yv))
        return (xv * w, yv * h)

    pin_notes: list[tuple[int, str]] = []
    pin_num = 0

    for mark in (annotations or [])[:MAX_ANNOTATIONS]:
        if not isinstance(mark, dict):
            continue
        tool = str(mark.get("tool", "pen")).lower()
        raw_pts = mark.get("points") or []
        pts = raw_pts[:MAX_POINTS_PER_MARK] if isinstance(raw_pts, list) else []
        color_hex = str(mark.get("color") or "")
        size_key = str(mark.get("stroke_width") or "md").lower()
        size_mult = {"sm": 0.65, "md": 1.0, "lg": 1.65}.get(size_key, 1.0)
        stroke = max(2, round(base_stroke * size_mult))

        if tool in ("pen", "draw", "red_pen"):
            if len(pts) >= 2:
                rgba = _parse_hex_rgba(color_hex, (229, 83, 75, 255))
                coords = [px(p) for p in pts]
                draw.line(coords, fill=rgba, width=stroke, joint="curve")
        elif tool in ("highlight", "hl"):
            if len(pts) >= 2:
                rgba = _parse_hex_rgba(color_hex, (253, 216, 53, 145), alpha_override=145)
                coords = [px(p) for p in pts]
                draw.line(coords, fill=rgba, width=stroke * 4, joint="curve")
        elif tool == "box":
            if len(pts) >= 2:
                x0, y0 = px(pts[0])
                x1, y1 = px(pts[-1])
                box = [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]
                rgba = _parse_hex_rgba(color_hex, (229, 83, 75, 255))
                draw.rectangle(box, outline=rgba, width=stroke)
        elif tool in ("circle", "ellipse"):
            if len(pts) >= 2:
                x0, y0 = px(pts[0])
                x1, y1 = px(pts[-1])
                box = [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]
                rgba = _parse_hex_rgba(color_hex, (229, 83, 75, 255))
                draw.ellipse(box, outline=rgba, width=stroke)
        elif tool == "arrow":
            if len(pts) >= 2:
                x0, y0 = px(pts[0])
                x1, y1 = px(pts[-1])
                rgba = _parse_hex_rgba(color_hex, (229, 83, 75, 255))
                draw.line([(x0, y0), (x1, y1)], fill=rgba, width=stroke)
                angle = math.atan2(y1 - y0, x1 - x0)
                head = max(18, stroke * 5)
                p_left = (x1 - head * math.cos(angle - 0.45), y1 - head * math.sin(angle - 0.45))
                p_right = (x1 - head * math.cos(angle + 0.45), y1 - head * math.sin(angle + 0.45))
                draw.polygon([(x1, y1), p_left, p_right], fill=rgba)
        elif tool == "text":
            txt = str(mark.get("text") or "").strip()[:MAX_PIN_TEXT_CHARS]
            if pts and txt:
                tx, ty = px(pts[0])
                rgba = _parse_hex_rgba(color_hex, (229, 83, 75, 255))
                pad = max(6, round(font_size * 0.28))
                # Measure text anchored from top-left (tx + pad, ty + pad) so canvas & PNG align identically
                tb = draw.textbbox((0, 0), txt, font=font_bold)
                tw = tb[2] - tb[0]
                th = tb[3] - tb[1]
                draw.rectangle(
                    [tx, ty, tx + tw + pad * 2, ty + th + pad * 2],
                    fill=(255, 255, 255, 242),
                    outline=rgba,
                    width=max(2, stroke // 2),
                )
                text_fill = (26, 28, 32, 255) if rgba[0] > 210 and rgba[1] > 180 else (
                    max(0, rgba[0] - 40), max(0, rgba[1] - 40), max(0, rgba[2] - 40), 255
                )
                draw.text((tx + pad - tb[0], ty + pad - tb[1]), txt, fill=text_fill, font=font_bold)
        elif tool in ("pin", "pin_comment"):
            if pts:
                pin_num += 1
                cx, cy = px(pts[0])
                rgba = _parse_hex_rgba(color_hex, (233, 84, 32, 255))
                draw.ellipse(
                    [cx - pin_radius, cy - pin_radius, cx + pin_radius, cy + pin_radius],
                    fill=rgba,
                    outline=(255, 255, 255, 255),
                    width=max(2, base_stroke // 2),
                )
                label = str(pin_num)
                tb = draw.textbbox((0, 0), label, font=font_bold)
                tw, th = tb[2] - tb[0], tb[3] - tb[1]
                label_fill = (20, 22, 25, 255) if rgba[0] > 210 and rgba[1] > 180 else (255, 255, 255, 255)
                draw.text((cx - tw / 2 - tb[0], cy - th / 2 - tb[1]), label, fill=label_fill, font=font_bold)
                pin_text = str(mark.get("text") or "").strip()[:MAX_PIN_TEXT_CHARS]
                if pin_text:
                    pin_notes.append((pin_num, pin_text))

    merged = Image.alpha_composite(im, overlay).convert("RGB")

    # Build clean comment footer (pins + timestamp + overall comment), bounded against OOM
    footer_lines: list[str] = []
    if timestamp_sec is not None:
        safe_ts = max(0.0, float(timestamp_sec)) if math.isfinite(float(timestamp_sec)) else 0.0
        m = int(safe_ts // 60)
        s = safe_ts - m * 60
        footer_lines.append(f"Frame @ {m}:{s:04.1f}")
    max_chars = max(48, int((w - 2 * font_size) / (font_size * 0.56)))
    for num, text in pin_notes:
        wrapped = textwrap.wrap(f"[{num}] {text}", width=max_chars) or [f"[{num}] {text}"]
        footer_lines.extend(wrapped)
    cleaned_comment = (overall_comment or "").strip()[:MAX_COMMENT_CHARS]
    if cleaned_comment:
        if pin_notes:
            footer_lines.append("")
        for para in cleaned_comment.splitlines():
            if not para.strip():
                footer_lines.append("")
            else:
                footer_lines.extend(textwrap.wrap(para.strip(), width=max_chars) or [para.strip()])
    if len(footer_lines) > MAX_FOOTER_LINES:
        footer_lines = footer_lines[: MAX_FOOTER_LINES - 1] + ["… (truncated)"]

    if footer_lines:
        line_h = int(font_size * 1.38)
        pad_y = font_size
        footer_h = pad_y * 2 + len(footer_lines) * line_h
        final = Image.new("RGB", (w, h + footer_h), (24, 26, 29))
        final.paste(merged, (0, 0))
        fd = ImageDraw.Draw(final)
        fd.line([(0, h), (w, h)], fill=(233, 84, 32), width=max(2, base_stroke // 2))
        y = h + pad_y
        for ln in footer_lines:
            fd.text((font_size, y), ln, fill=(236, 236, 236), font=font_reg)
            y += line_h
        merged = final

    out_path.parent.mkdir(parents=True, exist_ok=True)
    merged.save(out_path, "PNG", optimize=True)
    return out_path
