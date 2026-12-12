#!/usr/bin/env python3
"""audio_check.py: numbers and a picture for a sound, because Claude can't
hear. See skills/sound-design.

    python <kit>/tools/audio_check.py <file> [<file>...] [--png out.png | --png-dir dir] [--loop]

For each file prints duration, sample rate, channels, peak dBFS, RMS dBFS,
clipped samples, DC offset, and (with --loop) the jump at the loop seam,
then a verdict line per file:
    AUDIO-CHECK: PASS | WARN (...) | FAIL (...) <file>
and writes a waveform + spectrogram PNG (Pillow) when asked.
Reads WAV directly; other formats (.ogg, .mp3, .flac) through ffmpeg.
Needs numpy (and Pillow for the PNG). Exit 1 if any file FAILs.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np


def load(path: Path) -> tuple[np.ndarray, int]:
    src = path
    tmp = None
    if path.suffix.lower() != ".wav":
        if not shutil.which("ffmpeg"):
            raise SystemExit(f"{path}: not WAV and ffmpeg isn't installed")
        tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        tmp.close()
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(path), "-c:a", "pcm_s16le", tmp.name], check=True)
        src = Path(tmp.name)
    try:
        with wave.open(str(src), "rb") as w:
            sr, ch, sw, n = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
            raw = w.readframes(n)
    finally:
        if tmp:
            Path(tmp.name).unlink(missing_ok=True)
    if sw == 1:
        x = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128) / 128
    elif sw == 2:
        x = np.frombuffer(raw, "<i2").astype(np.float32) / 32768
    elif sw == 3:
        b = np.frombuffer(raw, np.uint8).reshape(-1, 3)
        v = (b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16))
        v = np.where(v & 0x800000, v - 0x1000000, v)
        x = v.astype(np.float32) / 8388608
    elif sw == 4:
        x = np.frombuffer(raw, "<i4").astype(np.float32) / 2147483648
    else:
        raise SystemExit(f"{path}: unsupported sample width {sw}")
    return x.reshape(-1, ch), sr


def db(v: float) -> float:
    return 20 * np.log10(max(v, 1e-9))


def spectrogram_png(x: np.ndarray, sr: int, out: Path, title: str) -> None:
    from PIL import Image, ImageDraw
    mono = x.mean(axis=1)
    W, WH, SH = 1200, 160, 400
    img = Image.new("RGB", (W, WH + SH + 30), (18, 18, 22))
    d = ImageDraw.Draw(img)
    d.text((6, 4), title, fill=(220, 220, 220))
    # waveform (min/max per column)
    cols = np.array_split(mono, W) if len(mono) >= W else [mono]
    for i, c in enumerate(cols):
        if len(c):
            y0 = 30 + WH / 2 * (1 - c.max())
            y1 = 30 + WH / 2 * (1 - c.min())
            d.line([(i, y0), (i, y1)], fill=(120, 190, 255))
    d.line([(0, 30 + WH / 2), (W, 30 + WH / 2)], fill=(60, 60, 70))
    # spectrogram: STFT, log magnitude, log frequency axis
    n = 2048
    hop = max(1, (len(mono) - n) // W) if len(mono) > n else 1
    frames = [mono[i:i + n] for i in range(0, max(1, len(mono) - n), hop)][:W] or [np.pad(mono, (0, n - len(mono)))]
    win = np.hanning(n)
    S = np.array([np.abs(np.fft.rfft(np.pad(f, (0, n - len(f))) * win)) for f in frames]).T
    S = 20 * np.log10(S + 1e-9)
    S = np.clip((S - (S.max() - 90)) / 90, 0, 1)
    freqs = np.fft.rfftfreq(n, 1 / sr)
    fmin, fmax = 20, sr / 2
    ys = np.geomspace(fmin, fmax, SH)[::-1]
    idx = np.clip(np.searchsorted(freqs, ys), 0, len(freqs) - 1)
    S = S[idx]
    cols_img = np.array(Image.fromarray((S * 255).astype(np.uint8)).resize((W, SH)))
    v = cols_img.astype(np.float32) / 255
    rgb = np.stack([np.clip(v * 3 - 1, 0, 1), np.clip(v * 3 - 0.5, 0, 1) * v, np.clip(1.2 - v * 2, 0, 1) * v], -1)
    img.paste(Image.fromarray((rgb * 255).astype(np.uint8)), (0, 30 + WH))
    for f in (50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000):
        if f < fmax:
            y = 30 + WH + int(SH * (1 - np.log(f / fmin) / np.log(fmax / fmin)))
            d.line([(0, y), (8, y)], fill=(255, 255, 255))
            d.text((10, y - 6), f"{f // 1000}k" if f >= 1000 else str(f), fill=(230, 230, 230))
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)


def check(path: Path, loop: bool) -> tuple[str, list[str]]:
    x, sr = load(path)
    dur = len(x) / sr
    peak = float(np.abs(x).max()) if len(x) else 0.0
    rms = float(np.sqrt(np.mean(x ** 2))) if len(x) else 0.0
    clipped = int((np.abs(x) >= 0.999).sum())
    dc = float(np.abs(x.mean(axis=0)).max()) if len(x) else 0.0
    print(f"{path}: {dur:.2f} s, {sr} Hz, {x.shape[1]} ch, peak {db(peak):.1f} dBFS, RMS {db(rms):.1f} dBFS, "
          f"clipped {clipped}, DC {dc:.4f}")
    fail, warn = [], []
    if len(x) == 0 or rms < 1e-5:
        fail.append("silent")
    if clipped:
        fail.append(f"{clipped} clipped samples")
    elif peak > 10 ** (-1 / 20):
        warn.append(f"peak {db(peak):.1f} dBFS above -1")
    if dc > 0.01:
        warn.append(f"DC offset {dc:.3f}")
    if sr not in (44100, 48000):
        warn.append(f"sample rate {sr}")
    if loop and len(x) > 1:
        jump = float(np.abs(x[0] - x[-1]).max())
        print(f"  loop seam jump {jump:.4f} (sample-to-sample typical {float(np.abs(np.diff(x[:, 0])).mean()):.4f})")
        if jump > max(0.05, 8 * float(np.abs(np.diff(x[:, 0])).mean())):
            warn.append(f"loop seam jump {jump:.3f} (click)")
    verdict = "FAIL" if fail else "WARN" if warn else "PASS"
    return verdict, fail + warn


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("files", nargs="+")
    p.add_argument("--png", help="PNG path (one file only)")
    p.add_argument("--png-dir", help="write <name>.png per file here")
    p.add_argument("--loop", action="store_true", help="check the loop seam")
    a = p.parse_args()
    worst = 0
    for f in a.files:
        path = Path(f)
        verdict, why = check(path, a.loop)
        out = Path(a.png) if a.png and len(a.files) == 1 else (Path(a.png_dir) / (path.stem + ".png") if a.png_dir else None)
        if out:
            x, sr = load(path)
            spectrogram_png(x, sr, out, f"{path.name}  {len(x) / sr:.2f}s  {sr} Hz")
            print(f"  picture: {out}")
        print(f"AUDIO-CHECK: {verdict}{' (' + '; '.join(why) + ')' if why else ''} {path}")
        worst = max(worst, {"PASS": 0, "WARN": 0, "FAIL": 1}[verdict])
    return worst


if __name__ == "__main__":
    sys.exit(main())
