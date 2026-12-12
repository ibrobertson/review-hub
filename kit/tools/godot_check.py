#!/usr/bin/env python3
"""godot_check: verify a Godot 4 project and end with ONE verdict line.

    python godot_check.py [--project .] run      # import, parse every script, smoke run
    python godot_check.py run --frames 900 --scene res://test/x.tscn
    python godot_check.py shaders                 # compile every .gdshader (needs a window)
    python godot_check.py shot --out C:/tmp/s.png [--after 3] [--scene res://...]
    python godot_check.py movie --out C:/tmp/frames --frames 150 [--fps 30] [--scene res://...]
    python godot_check.py --timeout 300 test res://test/run_tests.gd   # headless test runner script

The last line printed is always one of
    GODOT-RUN: PASS            everything ran and nothing reported an error
    GODOT-RUN: FAIL (why)      errors found (listed above the verdict)
    GODOT-RUN: UNVERIFIED (why) the check couldn't prove anything (crash, timeout, nothing ran)
(GODOT-SHADERS / GODOT-SHOT / GODOT-MOVIE for the other commands). Exit code: 0 PASS, 1 FAIL, 2 UNVERIFIED.
`test` is different: the runner script prints its own verdict (TESTS: PASS|FAIL,
or e.g. BUGNOTE-STATE: ...) and its exit code is passed on; this tool only adds
`TESTS: UNVERIFIED (why)` (exit 2) when the runner overran --timeout (killed,
with its whole process tree) or ended without printing any verdict line.

Why not just trust Godot: exit codes are 0 even when scripts error, and since
4.5 `--import` prints nothing for a script with a syntax error. So this tool
parses every .gd file explicitly, greps all output for error markers, and only
says PASS when it saw the run actually happen.

Only one Godot runs per checkout at a time (two headless Godots in one project
corrupt .godot/): a lock keyed on the project path makes later runs wait.
Godot is found from $GODOT, then PATH (godot, godot4). On Windows use the
*_console.exe build. Python 3.9+, stdlib only (Pillow optional, for `shot`).
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ERROR_RE = re.compile(
    r"SCRIPT ERROR|Parse Error|SHADER ERROR|ERROR:|Failed to load|Failed loading|"
    r"Node not found|Invalid call|Invalid access|Cannot call method|Nonexistent function|"
    r"previously freed|Attempt to call|Identifier .* not declared|Could not find type",
)
NOISE_RE = re.compile(  # known-harmless lines; extend per project via --ignore
    r"RID allocations of type .* were leaked at exit|resources still in use at exit|"
    r"Pages in use exist at exit|ObjectDB instances leaked at exit",
)
MARK = "[godot_check]"

PARSE_HARNESS = r'''extends SceneTree
# Loads every .gd under res:// (skipping addons unless asked) so parse errors print.
func _init() -> void:
	var include_addons := OS.get_cmdline_user_args().has("--addons")
	var files: Array[String] = []
	_walk("res://", files, include_addons)
	var bad := 0
	for f in files:
		var s = ResourceLoader.load(f, "", ResourceLoader.CACHE_MODE_IGNORE)
		if s == null:
			bad += 1
			printerr("[godot_check] could not load ", f)
	print("[godot_check] parsed ", files.size(), " scripts, ", bad, " failed to load")
	quit.call_deferred()

func _walk(dir: String, out: Array[String], include_addons: bool) -> void:
	for d in DirAccess.get_directories_at(dir):
		if d.begins_with(".") or (d == "addons" and dir == "res://" and not include_addons):
			continue
		if FileAccess.file_exists(dir.path_join(d).path_join(".gdignore")):
			continue
		_walk(dir.path_join(d), out, include_addons)
	for f in DirAccess.get_files_at(dir):
		if f.ends_with(".gd") and not f.begins_with("__godot_check"):
			out.append(dir.path_join(f))
'''

SHADER_HARNESS = r'''extends SceneTree
# Puts every .gdshader on a mesh in view for a few frames so the renderer compiles it.
var frames := 0
func _init() -> void:
	var files: Array[String] = []
	_walk("res://", files)
	var cam := Camera3D.new()
	root.add_child(cam)
	cam.position = Vector3(0, 0, 4)
	var i := 0
	for f in files:
		var sh = load(f)
		if sh == null:
			printerr("[godot_check] could not load shader ", f)
			continue
		var mat := ShaderMaterial.new()
		mat.shader = sh
		if sh.get_mode() == Shader.MODE_SPATIAL:
			var m := MeshInstance3D.new()
			m.mesh = QuadMesh.new()
			m.material_override = mat
			m.position = Vector3((i % 5) - 2, int(i / 5) - 1, 0) * 0.5
			root.add_child(m)
		elif sh.get_mode() == Shader.MODE_CANVAS_ITEM:
			var r := ColorRect.new()
			r.size = Vector2(32, 32)
			r.position = Vector2(i * 34, 0)
			r.material = mat
			root.add_child(r)
		i += 1
	print("[godot_check] shaders placed: ", i, " of ", files.size())

func _process(_d: float) -> bool:
	frames += 1
	return frames > 10

func _walk(dir: String, out: Array[String]) -> void:
	for d in DirAccess.get_directories_at(dir):
		if d.begins_with(".") or FileAccess.file_exists(dir.path_join(d).path_join(".gdignore")):
			continue
		_walk(dir.path_join(d), out)
	for f in DirAccess.get_files_at(dir):
		if f.ends_with(".gdshader"):
			out.append(dir.path_join(f))
'''


# ---------------------------------------------------------------- helpers

def find_godot() -> str:
    for cand in (os.environ.get("GODOT"), shutil.which("godot"), shutil.which("godot4")):
        if cand and Path(cand).exists():
            return cand
    sys.exit(f"{MARK} Godot not found: set GODOT to the executable (Windows: the _console.exe)")


class ProjectLock:
    """Exclusive per-checkout lock (stale locks from dead processes are broken)."""

    def __init__(self, project: Path):
        key = hashlib.sha1(str(project.resolve()).lower().encode()).hexdigest()[:12]
        self.path = Path(tempfile.gettempdir()) / f"godot_check-{key}.lock"

    def __enter__(self):
        waited = False
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                return self
            except FileExistsError:
                try:
                    pid = int(self.path.read_text() or 0)
                except (OSError, ValueError):
                    pid = 0
                if pid and not _alive(pid):
                    self.path.unlink(missing_ok=True)
                    continue
                if not waited:
                    print(f"{MARK} another Godot run holds this checkout (pid {pid}); waiting", flush=True)
                    waited = True
                time.sleep(1)

    def __exit__(self, *exc):
        self.path.unlink(missing_ok=True)


def _alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not h:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return code.value == 259
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def godot(args: list[str], project: Path, timeout: int, label: str) -> tuple[int | None, list[str]]:
    """Run Godot; return (exit code or None on timeout, output lines)."""
    cmd = [find_godot(), "--path", str(project)] + args
    print(f"{MARK} {label}: {' '.join(args)}", flush=True)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).splitlines()
    except subprocess.TimeoutExpired as e:
        out = ((e.stdout or b"").decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or ""))
        return None, out.splitlines()


def errors_in(lines: list[str], ignore: re.Pattern | None) -> list[str]:
    out = []
    for i, line in enumerate(lines):
        if ERROR_RE.search(line) and not NOISE_RE.search(line) and not (ignore and ignore.search(line)):
            # include the "at: ..." location line Godot prints after an error
            ctx = lines[i + 1].strip() if i + 1 < len(lines) and lines[i + 1].strip().startswith("at:") else ""
            out.append(line.strip() + (f"  [{ctx}]" if ctx else ""))
    return out


def verdict(kind: str, fails: list[str], unverified: list[str]) -> int:
    for f in fails:
        print(f"  ! {f}")
    if fails:
        print(f"GODOT-{kind}: FAIL ({len(fails)} problem{'s' if len(fails) != 1 else ''})")
        return 1
    if unverified:
        print(f"GODOT-{kind}: UNVERIFIED ({'; '.join(unverified)})")
        return 2
    print(f"GODOT-{kind}: PASS")
    return 0


def with_harness(project: Path, name: str, source: str):
    """Write a temporary harness script into the project (removed afterwards)."""
    path = project / f"__godot_check_{name}.gd"
    path.write_text(source, encoding="utf-8")
    return path


# ---------------------------------------------------------------- commands

def cmd_run(a) -> int:
    project = Path(a.project)
    ignore = re.compile(a.ignore) if a.ignore else None
    fails, unverified = [], []
    with ProjectLock(project):
        code, out = godot(["--headless", "--import"], project, a.timeout, "import")
        if code is None:
            unverified.append("import timed out")
        fails += errors_in(out, ignore)

        h = with_harness(project, "parse", PARSE_HARNESS)
        try:
            code, out = godot(["--headless", "--script", f"res://{h.name}"] +
                              (["--", "--addons"] if a.addons else []), project, a.timeout, "parse")
        finally:
            h.unlink(missing_ok=True)
            Path(str(h) + ".uid").unlink(missing_ok=True)
        fails += errors_in(out, ignore)
        summary = [l for l in out if "parsed" in l and MARK in l]
        if code is None:
            unverified.append("parse step timed out")
        elif not summary:
            unverified.append("parse harness didn't report (did it run?)")
        else:
            print(summary[-1])

        args = ["--headless", "--quit-after", str(a.frames)]
        if a.scene:
            args.append(a.scene)
        code, out = godot(args, project, a.timeout, "smoke run")
        fails += errors_in(out, ignore)
        if code is None:
            unverified.append(f"smoke run timed out after {a.timeout}s")
        elif not any("Godot Engine v" in l for l in out):
            unverified.append("smoke run printed no engine banner (did it start?)")
        elif code != 0 and not fails:
            fails.append(f"smoke run exited {code}")
    return verdict("RUN", fails, unverified)


def import_first(project: Path, a, ignore, fails: list, unverified: list) -> None:
    """Headless --import before a windowed run: a fresh checkout (or a worktree
    whose .godot/ is stale) has no global class cache, so class_name lookups fail."""
    code, out = godot(["--headless", "--import"], project, a.timeout, "import")
    if code is None:
        unverified.append("import timed out")
    fails += errors_in(out, ignore)


def cmd_shaders(a) -> int:
    project = Path(a.project)
    ignore = re.compile(a.ignore) if a.ignore else None
    fails, unverified = [], []
    with ProjectLock(project):
        import_first(project, a, ignore, fails, unverified)
        h = with_harness(project, "shaders", SHADER_HARNESS)
        try:
            code, out = godot(["--script", f"res://{h.name}", *_offscreen()], project, a.timeout, "shaders")
        finally:
            h.unlink(missing_ok=True)
            Path(str(h) + ".uid").unlink(missing_ok=True)
    fails += errors_in(out, ignore)
    placed = [l for l in out if "shaders placed" in l]
    if code is None:
        unverified.append("timed out")
    elif not placed:
        unverified.append("harness didn't report; needs a desktop session (not SSH/headless)")
    else:
        print(placed[-1])
    return verdict("SHADERS", fails, unverified)


def cmd_shot(a) -> int:
    project = Path(a.project)
    out_png = Path(a.out).resolve()
    out_png.unlink(missing_ok=True)
    ignore = re.compile(a.ignore) if a.ignore else None
    args = [*_offscreen()]
    if a.scene:
        args.append(a.scene)
    args += ["--", f"--capture={out_png.as_posix()}", f"--capture-after={a.after}"]
    fails, unverified = [], []
    with ProjectLock(project):
        import_first(project, a, ignore, fails, unverified)
        code, out = godot(args, project, a.timeout, "shot")
    fails += errors_in(out, ignore)
    if code is None:
        unverified.append("timed out")
    if not out_png.exists():
        unverified.append("no image written (ClaudeKit addon installed? desktop session?)")
    else:
        problem = blank_check(out_png)
        if problem:
            fails.append(problem)
        else:
            print(f"{MARK} image {out_png}")
    return verdict("SHOT", fails, unverified)


def cmd_movie(a) -> int:
    """Movie Maker: --write-movie <out>/f.png --fixed-fps N --quit-after <frames> (needs a window)."""
    project = Path(a.project)
    out_dir = Path(a.out).resolve()
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    ignore = re.compile(a.ignore) if a.ignore else None
    args = [*_offscreen(), "--write-movie", (out_dir / "f.png").as_posix(),
            "--fixed-fps", str(a.fps), "--quit-after", str(a.frames)]
    if a.scene:
        args.append(a.scene)
    fails, unverified = [], []
    with ProjectLock(project):
        import_first(project, a, ignore, fails, unverified)
        code, out = godot(args, project, a.timeout, "movie")
    fails += errors_in(out, ignore)
    frames = sorted(out_dir.glob("f*.png"))
    if code is None:
        unverified.append(f"timed out after {a.timeout}s")
    if not frames:
        unverified.append("no frames written (needs a desktop session, not SSH/headless)")
    else:
        if code is not None and len(frames) < a.frames - 2:
            fails.append(f"only {len(frames)} of {a.frames} frames written")
        for f in (frames[len(frames) // 2], frames[-1]):
            problem = blank_check(f)
            if problem:
                fails.append(f"{f.name}: {problem}")
        print(f"{MARK} frames {len(frames)} at {a.fps} fps in {out_dir}")
    return verdict("MOVIE", fails, unverified)


CLASS_RE = re.compile(r"^\s*class_name\s+([A-Za-z_][A-Za-z0-9_]*)", re.M)
VERDICT_RE = re.compile(r"^[A-Z][A-Z0-9_-]*: (PASS|FAIL|UNVERIFIED)\b")


def class_cache_stale(project: Path) -> str | None:
    """Why the project needs an --import before a --script run, or None.
    A fresh copy has no .godot/global_script_class_cache.cfg, and one imported
    before a new `class_name` was added doesn't list it; either way scripts
    that use those names fail to parse ("Could not find type", "Identifier
    not declared"), which looks like a test failure but isn't one."""
    cache = project / ".godot" / "global_script_class_cache.cfg"
    if not cache.exists():
        return "no class cache (fresh copy)"
    text = cache.read_text(encoding="utf-8", errors="replace")
    for gd in _gd_files(project):
        try:
            src = gd.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for name in CLASS_RE.findall(src):
            if f'&"{name}"' not in text and f'"{name}"' not in text:
                return f"class {name} not in the class cache"
    return missing_import(project)


IMPORT_DEST_RE = re.compile(r'^(?:path|path\.\w+)="res://(\.godot/imported/[^"]+)"', re.M)


def missing_import(project: Path) -> str | None:
    """An asset whose imported copy is missing (a model or texture added
    since the last import, e.g. after merging main into a worktree): scenes
    that use it fail to load in every test, which looks like test failures
    but isn't (Mend River, 2026-12-10)."""
    for dirpath, dirs, files in os.walk(project):
        dirs[:] = [d for d in dirs if not d.startswith(".")
                   and not (Path(dirpath) / d / ".gdignore").exists()]
        for f in files:
            if not f.endswith(".import"):
                continue
            try:
                text = (Path(dirpath) / f).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for dest in IMPORT_DEST_RE.findall(text):
                if not (project / dest).exists():
                    return f"{f[:-len('.import')]} not imported yet"
    return None


def _gd_files(project: Path):
    """Every .gd Godot would see: skips dot folders (.godot, .git) and .gdignore'd ones."""
    for dirpath, dirs, files in os.walk(project):
        dirs[:] = [d for d in dirs if not d.startswith(".")
                   and not (Path(dirpath) / d / ".gdignore").exists()]
        for f in files:
            if f.endswith(".gd"):
                yield Path(dirpath) / f


def _kill_tree(p: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    else:
        try:
            os.killpg(p.pid, 9)
        except OSError:
            p.kill()


def cmd_test(a) -> int:
    """Headless `--script <runner>`: import first if the class cache is missing
    or stale, stream the runner's output, stop it at --timeout."""
    import threading
    project = Path(a.project)
    with ProjectLock(project):
        why = class_cache_stale(project)
        if why:
            code, out = godot(["--headless", "--import"], project, a.timeout, f"import ({why})")
            if code is None:
                print("TESTS: UNVERIFIED (the import before the tests timed out)")
                return 2
        cmd = [find_godot(), "--headless", "--path", str(project), "--script", a.script]
        print(f"{MARK} test: --headless --script {a.script} (timeout {a.timeout}s)", flush=True)
        extra = {"start_new_session": True} if os.name != "nt" else {}
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             encoding="utf-8", errors="replace", **extra)
        lines: list[str] = []

        def pump() -> None:
            for line in p.stdout:
                line = line.rstrip("\r\n")
                lines.append(line)
                print(line, flush=True)

        t = threading.Thread(target=pump, daemon=True)
        t.start()
        try:
            code = p.wait(timeout=a.timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(p)
            p.wait()
            t.join(5)
            print(f"TESTS: UNVERIFIED (the runner did not quit within {a.timeout}s; "
                  "killed it and its process tree)")
            return 2
        t.join(10)
    if not any(VERDICT_RE.match(l) for l in lines):
        print(f"TESTS: UNVERIFIED (the runner exited {code} without printing a verdict line)")
        return 2
    return 0 if code == 0 else 1


def _offscreen() -> list[str]:
    # Keep the window out of the way (Windows and X11 honour --position).
    return ["--position", "-10000,-10000"] if os.environ.get("GODOT_CHECK_VISIBLE") != "1" else []


def blank_check(png: Path) -> str | None:
    try:
        from PIL import Image, ImageStat
    except ImportError:
        print(f"{MARK} Pillow not installed: skipped blank-frame check")
        return None
    im = Image.open(png)
    if im.width < 64 or im.height < 64:
        return f"capture is tiny ({im.width}x{im.height})"
    stat = ImageStat.Stat(im.convert("L"))
    if stat.stddev[0] < 2.0:
        return f"capture looks blank (uniform, mean {stat.mean[0]:.0f}, stddev {stat.stddev[0]:.2f})"
    return None


def main() -> int:
    p = argparse.ArgumentParser(prog="godot_check", description=__doc__.splitlines()[0])
    p.add_argument("--project", default=".")
    p.add_argument("--timeout", type=int, default=300, help="seconds per Godot invocation")
    p.add_argument("--ignore", help="extra regex of known-harmless lines for this project")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--frames", type=int, default=600)
    r.add_argument("--scene", help="res:// scene to run instead of the main scene")
    r.add_argument("--addons", action="store_true", help="also parse scripts under addons/")
    sub.add_parser("shaders")
    s = sub.add_parser("shot")
    s.add_argument("--out", required=True)
    s.add_argument("--after", type=float, default=3.0)
    s.add_argument("--scene")
    m = sub.add_parser("movie")
    m.add_argument("--out", required=True, help="folder for the numbered PNG frames (emptied first)")
    m.add_argument("--frames", type=int, default=150)
    m.add_argument("--fps", type=int, default=30)
    m.add_argument("--scene")
    t = sub.add_parser("test", help="run a headless SceneTree test runner script")
    t.add_argument("script", help="res:// path of the runner, e.g. res://test/run_tests.gd")
    a = p.parse_args()
    if not (Path(a.project) / "project.godot").exists():
        sys.exit(f"{MARK} no project.godot in {Path(a.project).resolve()}")
    return {"run": cmd_run, "shaders": cmd_shaders, "shot": cmd_shot, "movie": cmd_movie,
            "test": cmd_test}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
