#!/usr/bin/env python3
"""make_clip.py: turn frames or a raw recording into a short review clip.

Input: a folder of numbered frames (Godot Movie Maker PNGs, Blender animation
renders, --capture sequences) or a video file (.avi from Movie Maker, .mov,
.mkv...). Output: an H.264 .mp4 that plays in any browser (the review site
embeds it), plus a contact sheet PNG of evenly spaced frames, so the agent can
check the clip itself (Claude can't watch video) and the review can show it.

    python make_clip.py frames/ -o cast.mp4 --fps 30
    python make_clip.py frames/ -o cast_slow.mp4 --fps 30 --speed 0.5 --label "cast, half speed"
    python make_clip.py movie.avi -o strike.mp4 --start 2 --seconds 6 --audio strike.wav

A hard cut in the first 3 s (a frame from before the camera reached its shot)
is dropped automatically; --no-trim keeps it.

Prints one verdict line: CLIP: OK <file> <seconds>s <MB>MB <w>x<h> (sheet: <png>)
or CLIP: FAIL <reason>. Needs ffmpeg (control machine). Part of the game dev
kit; skill: skills/video-capture.
"""
import argparse, json, re, shutil, subprocess, sys, tempfile
from pathlib import Path

MAX_SECONDS = 20     # review clips are short: one mechanic, one moment
MAX_MB = 25


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True)


def probe(path: Path) -> dict:
    r = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=width,height:format=duration", "-of", "json", str(path)])
    j = json.loads(r.stdout or "{}")
    s = (j.get("streams") or [{}])[0]
    return {"w": s.get("width", 0), "h": s.get("height", 0), "dur": float(j.get("format", {}).get("duration", 0) or 0)}


def frame_input(folder: Path, fps: float, tmp: Path) -> list[str]:
    frames = sorted(p for p in folder.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".exr"))
    if not frames:
        sys.exit(f"CLIP: FAIL no frames in {folder}")
    # numbered names vary (f0000.png, out00000001.png, 0001.png): link them into one pattern
    for i, f in enumerate(frames):
        dst = tmp / f"f{i:06d}{f.suffix.lower()}"
        try:
            dst.symlink_to(f.resolve())
        except OSError:
            shutil.copy2(f, dst)
    return ["-framerate", str(fps), "-i", str(tmp / f"f%06d{frames[0].suffix.lower()}")]


def opening_cut(inp: list[str], window: float = 3.0, thresh: float = 0.3) -> float:
    """Seconds of a wrong opening to drop: the time just after the last hard cut
    (scene score > thresh) in the first `window` seconds, else 0. Recordings
    often open on a frame from before the camera reached its shot (found in
    a Mend River review).."""
    r = run(["ffmpeg", "-hide_banner", "-loglevel", "info", *inp, "-t", str(window), "-an",
             "-vf", f"select='gt(scene,{thresh})',showinfo", "-f", "null", "-"])
    times = [float(m) for m in re.findall(r"pts_time:([0-9.]+)", r.stderr)]
    return round(times[-1] + 1 / 30, 3) if times else 0.0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("src", help="folder of frames, or a video file")
    p.add_argument("-o", "--out", required=True, help="output .mp4")
    p.add_argument("--fps", type=float, default=30, help="frame rate of a frame folder (default 30)")
    p.add_argument("--speed", type=float, default=1.0, help="0.5 = half speed (slow motion), 2 = double")
    p.add_argument("--start", type=float, default=0, help="seconds to skip at the start")
    p.add_argument("--seconds", type=float, help="length to keep (default all, at most %d)" % MAX_SECONDS)
    p.add_argument("--width", type=int, default=1280, help="scale down to this width (default 1280)")
    p.add_argument("--label", help="text burned into the corner (e.g. 'half speed', 'before')")
    p.add_argument("--audio", help="a sound file to mux in (default: silent)")
    p.add_argument("--no-trim", action="store_true",
                   help="keep the opening even if it starts on a different shot (default: drop it)")
    p.add_argument("--sheet", type=int, default=8, help="frames in the contact sheet (0 = none)")
    a = p.parse_args()
    if not shutil.which("ffmpeg"):
        print("CLIP: FAIL ffmpeg not found (run on the control machine)")
        return 1
    src, out = Path(a.src), Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp())
    try:
        inp = frame_input(src, a.fps, tmp) if src.is_dir() else ["-i", str(src)]
        if a.start:
            inp = ["-ss", str(a.start)] + inp
        trimmed = 0.0 if a.no_trim else opening_cut(inp)
        if trimmed:
            base = [x for x in inp]
            if base[0] == "-ss":
                base[1] = str(float(base[1]) + trimmed)
            else:
                base = ["-ss", str(trimmed)] + base
            inp = base
        keep = min(a.seconds or MAX_SECONDS * a.speed, MAX_SECONDS * a.speed)  # source seconds
        vf = [f"setpts=PTS/{a.speed}", f"scale='min({a.width},iw)':-2", "fps=30"]
        if a.label:
            lab = re.sub(r"[^\w .,()+-]", "", a.label)
            vf.append(f"drawtext=text='{lab}':x=12:y=12:fontsize=h/24:fontcolor=white:box=1:boxcolor=black@0.55:boxborderw=6")
        cmd = ["ffmpeg", "-y", "-loglevel", "error", *inp]
        if a.audio:
            cmd += ["-i", a.audio]
        cmd += ["-t", str(keep), "-vf", ",".join(vf), "-c:v", "libx264", "-preset", "medium", "-crf", "23",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
        cmd += (["-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "128k", "-af", f"atempo={max(0.5, min(2, a.speed))}",
                 "-shortest"] if a.audio else ["-an"])
        r = run(cmd + [str(out)])
        if r.returncode or not out.exists():
            print("CLIP: FAIL ffmpeg: " + (r.stderr.strip().splitlines() or ["?"])[-1])
            return 1
        info = probe(out)
        mb = out.stat().st_size / 1e6
        sheet = ""
        if a.sheet and info["dur"] > 0:
            sp = out.with_suffix(".sheet.png")
            cols = min(4, a.sheet)
            rows = -(-a.sheet // cols)
            step = max(info["dur"] / a.sheet, 1 / 30)
            r = run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(out), "-vf",
                     f"fps=1/{step:.4f},scale=480:-2,drawtext=text='%{{pts\\:hms}}':x=6:y=h-th-6:fontsize=18:fontcolor=white:box=1:boxcolor=black@0.6,"
                     f"tile={cols}x{rows}:padding=4:color=white", "-frames:v", "1", str(sp)])
            sheet = f" (sheet: {sp})" if sp.exists() else " (no sheet: " + r.stderr.strip()[-120:] + ")"
        warn = []
        if mb > MAX_MB:
            warn.append(f"over {MAX_MB}MB: shorten it or lower --width")
        if info["dur"] < 0.5:
            warn.append("shorter than half a second: check the frames")
        if trimmed:
            warn_note = f" (dropped a {trimmed:.2f}s wrong opening; check the sheet's first frame)"
        else:
            warn_note = ""
        print(f"CLIP: {'WARN' if warn else 'OK'} {out} {info['dur']:.1f}s {mb:.1f}MB {info['w']}x{info['h']}{sheet}{warn_note}"
              + ("; " + "; ".join(warn) if warn else ""))
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
