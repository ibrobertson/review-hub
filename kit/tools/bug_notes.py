#!/usr/bin/env python3
"""bug_notes: list, fetch, mark and delete in-game bug notes (ClaudeKit F9)
on the engine machine, from the control machine. Stdlib only.

    python <kit>/tools/bug_notes.py list [--new] [--json]
    python <kit>/tools/bug_notes.py fetch [<id> ...] [--new] [--out DIR]
    python <kit>/tools/bug_notes.py mark <id> --result filed --severity S2 \\
        --backlog ENG-031 --work-order WO-061 --repro test/scenarios/repro_bn_....gd \\
        --summary "fly drifts upstream in the seam"
    python <kit>/tools/bug_notes.py mark <id> --fixed --fixed-in 1a2b3c4 --fix-summary "..."
    python <kit>/tools/bug_notes.py delete <id>          (test notes only)

Run it inside the game repo: the notes folder comes from project.godot
(`config/name`, or `custom_user_dir_name` when `use_custom_user_dir` is on),
i.e. %APPDATA%\\Godot\\app_userdata\\<name>\\bug_notes on a Windows engine
machine. `--game NAME` or `--project DIR` override that; `--notes-dir PATH`
points at another folder (relative paths are under the engine user's home;
used for testing).

Where: ENGINE_HOST (environment, else ~/.config/claude-gamedev-kit/hosts.env,
else "engine-pc"), or `--host`. The engine machine is reached the way
remote_godot.sh does it: `ssh` + `powershell -EncodedCommand` (so `$`
survives the host's PowerShell login shell) and `scp` for files.
`--host local` works on this machine's own folder (Linux, macOS or Windows).
It only runs ssh/scp; it never reads ~/.ssh or any credentials.

- list: one line per note, newest first: id, status, triage result (NEW when
  note.json has no `triage` key), severity, backlog, frame count, comment.
  Also says when index.jsonl and the note folders disagree. `--json`
  prints one JSON object per note instead of the table.
- fetch: copies note folders (note.json, screenshot.png, frames/) to
  --out (default <tmp>/bug_notes/<name>/); each folder is replaced, so a
  re-fetch is fresh. No id: every note (`--new`: only untriaged ones).
- mark: writes the `triage` key into note.json on the engine machine
  (docs: the game's BUG-TRIAGE.md) and reads it back. Every other key is
  left as it was. `--fixed` instead sets status "fixed", fixed_in and
  fix_summary (skill bug-notes, "Reproduce, fix, verify").
- delete: removes a note folder and its index.jsonl line(s), only when its
  comment starts with exactly "TEST NOTE" (upper case, first characters;
  notes are the user's evidence);
  `--force` deletes any note and is only for when the human asked for it.

Last line is the verdict: BUG-NOTES-<LIST|FETCH|MARK|DELETE>: OK (...) |
FAIL (...) | UNVERIFIED (...). Exit 0 OK, 1 FAIL, 2 UNVERIFIED (the engine
machine could not be reached: before anything ran, it says "nothing was
changed"; if the connection dropped during a mark or delete, it says the
change may or may not have happened, and `list` shows the state).
Known limits: a game name with spaces may trip scp on hosts whose scp uses
the legacy protocol (fetch/mark); --host local is tested on Linux only.
"""
from __future__ import annotations

import argparse
import base64
import datetime as _dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ID_RE = re.compile(r"^bn-[0-9A-Za-z_-]+$")
RESULTS = ("filed", "duplicate", "as-designed", "cannot-reproduce", "needs-human")
SEVERITIES = ("S1", "S2", "S3", "S4")
TEST_PREFIX = "TEST NOTE"
SSHO = ["-o", "BatchMode=yes", "-o", "ControlMaster=no", "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4"]


class Unreachable(Exception):
    """The engine machine did not answer (before anything ran there, or mid-call)."""


class Failed(Exception):
    """A clear failure with a reason for the verdict line."""


# ------------------------------------------------------------------ settings
def engine_host(cli: str | None) -> str:
    if cli:
        return cli
    if os.environ.get("ENGINE_HOST"):
        return os.environ["ENGINE_HOST"]
    cfg = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "claude-gamedev-kit" / "hosts.env"
    try:
        for line in cfg.read_text(encoding="utf-8").splitlines():
            m = re.match(r"\s*(?:export\s+)?ENGINE_HOST\s*=\s*['\"]?([^'\"#\s]+)", line)
            if m:
                return m.group(1)
    except OSError:
        pass
    return "engine-pc"


def find_project(cli: str | None) -> Path:
    if cli:
        return Path(cli).resolve()
    here = Path.cwd().resolve()
    for d in (here, *here.parents):
        if (d / "project.godot").is_file():
            return d
    return here


def user_dir_name(project_godot: str) -> tuple[str, bool]:
    """(folder name, custom?) from project.godot's [application] section."""
    sect, vals = "", {}
    for raw in project_godot.splitlines():
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            sect = line[1:-1]
            continue
        if sect == "application" and "=" in line:
            k, v = line.split("=", 1)
            vals[k.strip()] = v.strip()

    def s(v: str) -> str:
        return v[1:-1].replace('\\"', '"') if len(v) >= 2 and v[0] == v[-1] == '"' else v

    name = s(vals.get("config/name", ""))
    custom = s(vals.get("config/custom_user_dir_name", ""))
    if vals.get("config/use_custom_user_dir", "false") == "true":
        return (custom or name), True
    return name, False


def safe_name(n: str) -> str:
    # Godot replaces characters that are invalid in file names.
    return re.sub(r'[\\/:*?"<>|]', "-", n).strip() or "[unnamed project]"


def check_id(note_id: str) -> str:
    if not ID_RE.match(note_id):
        raise Failed(f"not a bug note id: {note_id!r} (expected bn-YYYYMMDD-HHMMSS)")
    return note_id


# ------------------------------------------------------------------ helpers
def parse_note(note_id: str, raw: bytes | None, frames: int) -> dict:
    """One note's summary; problems go in 'error'."""
    out = {"id": note_id, "frames": frames, "note": None, "error": ""}
    if raw is None:
        out["error"] = "no note.json"
        return out
    try:
        note = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as e:
        out["error"] = f"note.json unreadable: {e}"
        return out
    if isinstance(note, dict):
        out["note"] = note
    else:
        out["error"] = f"note.json is not a JSON object ({type(note).__name__})"
    return out


def load_note(note_id: str, raw: bytes) -> dict:
    """note.json as a dict, or Failed (the note is then not touched)."""
    try:
        note = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as e:
        raise Failed(f"{note_id}: note.json unreadable ({e}); not touched")
    if not isinstance(note, dict):
        raise Failed(f"{note_id}: note.json is not a JSON object ({type(note).__name__}); not touched")
    return note


def index_entry(line: str) -> dict | None:
    """One index.jsonl line as a dict, None when it isn't one."""
    try:
        o = json.loads(line)
    except ValueError:
        return None
    return o if isinstance(o, dict) else None


def text(v: object, default: str = "") -> str:
    return v if isinstance(v, str) else default


def index_ids(index_text: str) -> list[str]:
    ids = []
    for line in index_text.splitlines():
        if not line.strip():
            continue
        o = index_entry(line)
        ids.append(text(o.get("id")) if o else "")
    return ids


def drop_index_lines(index_text: str, note_id: str) -> tuple[str, int]:
    """index.jsonl without the lines for note_id (unparsable lines are kept)."""
    keep, dropped = [], 0
    for line in index_text.splitlines():
        if not line.strip():
            continue
        o = index_entry(line)
        if o is not None and o.get("id") == note_id:
            dropped += 1
            continue
        keep.append(line)
    return ("\n".join(keep) + "\n") if keep else "", dropped


def with_triage(note: dict, triage: dict) -> dict:
    out = dict(note)
    out["triage"] = triage
    return out


def with_fix(note: dict, fixed_in: str, summary: str) -> dict:
    out = dict(note)
    out["status"] = "fixed"
    out["fixed_in"] = fixed_in
    out["fix_summary"] = summary
    return out


def dump_note(note: dict) -> bytes:
    return (json.dumps(note, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def is_test_note(comment: object) -> bool:
    """Only a comment that begins exactly with "TEST NOTE" (case and position
    matter: a user's "Test note: ..." is the user's evidence)."""
    return isinstance(comment, str) and comment.startswith(TEST_PREFIX)


# ------------------------------------------------------------------ backends
class LocalBackend:
    """Notes on this machine (ENGINE_HOST=local)."""

    def __init__(self, name: str, custom: bool, notes_dir: str | None) -> None:
        self.host = "local"
        if notes_dir:
            p = Path(notes_dir).expanduser()
            self.dir = p if p.is_absolute() else Path.home() / p
        else:
            if sys.platform == "win32":
                base = Path(os.environ["APPDATA"])
            elif sys.platform == "darwin":
                base = Path.home() / "Library" / "Application Support"
            else:
                base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
            godot = "godot" if sys.platform.startswith("linux") else "Godot"
            user = base / name if custom else base / godot / "app_userdata" / name
            self.dir = user / "bug_notes"

    def where(self) -> str:
        return str(self.dir)

    def read_all(self) -> tuple[bool, str | None, list[dict]]:
        if not self.dir.is_dir():
            return False, None, []
        idx = self.dir / "index.jsonl"
        index = idx.read_text(encoding="utf-8-sig") if idx.is_file() else None
        notes = []
        for d in sorted(self.dir.glob("bn-*")):
            if not d.is_dir():
                continue
            nj = d / "note.json"
            frames = len([f for f in (d / "frames").glob("*") if f.is_file()]) if (d / "frames").is_dir() else 0
            notes.append(parse_note(d.name, nj.read_bytes() if nj.is_file() else None, frames))
        return True, index, notes

    def read_note(self, note_id: str) -> bytes | None:
        nj = self.dir / note_id / "note.json"
        return nj.read_bytes() if nj.is_file() else None

    def write_note(self, note_id: str, data: bytes) -> bytes:
        nj = self.dir / note_id / "note.json"
        tmp = nj.with_name("note.json.new")
        self.mutation_started = True
        try:
            tmp.write_bytes(data)
            os.replace(tmp, nj)
        finally:
            if tmp.exists():
                tmp.unlink()
        return nj.read_bytes()

    def fetch(self, note_id: str, dest: Path) -> None:
        shutil.copytree(self.dir / note_id, dest)

    def delete(self, note_id: str) -> tuple[int, int, int]:
        self.mutation_started = True
        d = self.dir / note_id
        removed = 0
        if d.is_dir():
            shutil.rmtree(d)
            removed = 1
        idx = self.dir / "index.jsonl"
        dropped = 0
        if idx.is_file():
            text, dropped = drop_index_lines(idx.read_text(encoding="utf-8-sig"), note_id)
            idx.write_text(text, encoding="utf-8", newline="\n")
        left = len([p for p in self.dir.glob("bn-*") if p.is_dir()])
        return removed, dropped, left


def psq(s: str) -> str:
    """PowerShell single-quoted literal."""
    return "'" + s.replace("'", "''") + "'"


class RemoteBackend:
    """Notes on a Windows engine machine over ssh (as remote_godot.sh)."""

    def __init__(self, host: str, name: str, custom: bool, notes_dir: str | None) -> None:
        self.host = host
        if notes_dir:
            if re.match(r"^[A-Za-z]:[\\/]", notes_dir):
                self.dir_expr = psq(notes_dir)
            else:
                self.dir_expr = f"(Join-Path $env:USERPROFILE {psq(notes_dir)})"
        elif custom:
            self.dir_expr = f"(Join-Path $env:APPDATA {psq(name + '/bug_notes')})"
        else:
            self.dir_expr = f"(Join-Path $env:APPDATA {psq('Godot/app_userdata/' + name + '/bug_notes')})"
        self.dir = None        # resolved on the host by the first call
        self.home = None
        self._checked = False
        self.mutation_started = False   # a mark/delete call was sent: a drop leaves the state unknown

    # -- transport
    def ps(self, script: str, timeout: int = 120) -> list[str]:
        if not self._checked:
            try:
                r = subprocess.run(["ssh", *SSHO, self.host, "exit"], stdin=subprocess.DEVNULL, capture_output=True, timeout=25)
            except subprocess.TimeoutExpired:
                raise Unreachable(f"engine machine {self.host} did not answer over ssh within 25s; nothing was changed")
            if r.returncode != 0:
                raise Unreachable(f"engine machine {self.host} unreachable over ssh; nothing was changed")
            self._checked = True
        head = ("$ErrorActionPreference = 'Stop'\n"
                f"$d = [IO.Path]::GetFullPath({self.dir_expr})\n"
                "\"DIR`t$d`t$env:USERPROFILE\"\n")
        enc = base64.b64encode((head + script).encode("utf-16-le")).decode("ascii")
        cmd = f"powershell -NoProfile -NonInteractive -EncodedCommand {enc}; exit $LASTEXITCODE"
        try:
            r = subprocess.run(["ssh", *SSHO, self.host, cmd], stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise Unreachable(f"no answer from {self.host} within {timeout}s{self._after()}")
        if r.returncode == 255:
            raise Unreachable(f"the ssh connection to {self.host} dropped{self._after()}")
        lines = [l.rstrip("\r") for l in r.stdout.decode("utf-8", "replace").splitlines()
                 if not l.startswith("#< CLIXML") and not l.startswith("<Objs")]
        if r.returncode != 0:
            err = (r.stderr.decode("utf-8", "replace") + "\n".join(lines)).strip()
            err = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", err))[:300]
            raise Failed(f"PowerShell on {self.host} failed (exit {r.returncode}): {err}")
        body = []
        for l in lines:
            if l.startswith("DIR\t"):
                _, self.dir, self.home = l.split("\t", 2)
            else:
                body.append(l)
        return body

    def _after(self) -> str:
        if self.mutation_started:
            return f"; the change may or may not have happened on {self.host}: re-run `list` to see the state"
        return "; nothing was changed"

    def scp_path(self, *parts: str) -> str:
        """host:path for scp: home-relative when under the user profile."""
        full = "\\".join([self.dir, *parts])
        home = (self.home or "").rstrip("\\") + "\\"
        if self.home and full.lower().startswith(home.lower()):
            rel = full[len(home):].replace("\\", "/")
        else:
            rel = "/" + full.replace("\\", "/")
        return f"{self.host}:{rel}"

    def scp(self, *args: str) -> None:
        r = subprocess.run(["scp", *SSHO, "-q", *args], stdin=subprocess.DEVNULL, capture_output=True, timeout=600)
        if r.returncode != 0:
            raise Failed("scp failed: " + re.sub(r"\s+", " ", r.stderr.decode("utf-8", "replace")).strip()[:300])

    # -- operations
    def where(self) -> str:
        return f"{self.dir or self.dir_expr} on {self.host}"

    def read_all(self) -> tuple[bool, str | None, list[dict]]:
        out = self.ps(r"""
if (-not (Test-Path -LiteralPath $d -PathType Container)) { "NODIR"; exit 0 }
$idx = Join-Path $d 'index.jsonl'
if (Test-Path -LiteralPath $idx) { "INDEX`t" + [Convert]::ToBase64String([IO.File]::ReadAllBytes($idx)) }
Get-ChildItem -LiteralPath $d -Directory -Filter 'bn-*' | ForEach-Object {
  $n = Join-Path $_.FullName 'note.json'
  $fd = Join-Path $_.FullName 'frames'
  $fr = 0
  if (Test-Path -LiteralPath $fd) { $fr = @(Get-ChildItem -LiteralPath $fd -File).Count }
  $b = ''
  if (Test-Path -LiteralPath $n) { $b = [Convert]::ToBase64String([IO.File]::ReadAllBytes($n)) } else { $b = '-' }
  "NOTE`t$($_.Name)`t$fr`t$b"
}
"END"
""")
        if "NODIR" in out:
            return False, None, []
        if "END" not in out:
            raise Failed(f"incomplete listing from {self.host}")
        index, notes = None, []
        try:
            for l in out:
                if l.startswith("INDEX\t"):
                    index = base64.b64decode(l.split("\t", 1)[1], validate=True).decode("utf-8-sig", "replace")
                elif l.startswith("NOTE\t"):
                    _, nid, fr, b = l.split("\t", 3)
                    notes.append(parse_note(nid, None if b == "-" else base64.b64decode(b, validate=True), int(fr)))
        except ValueError as e:
            raise Failed(f"garbled listing from {self.host}: {e}")
        return True, index, notes

    def _b64_line(self, out: list[str], tag: str) -> bytes | None:
        for l in out:
            if l.startswith(tag + "\t"):
                try:
                    return base64.b64decode(l.split("\t", 1)[1], validate=True)
                except ValueError as e:
                    raise Failed(f"garbled answer from {self.host}: {e}")
        return None

    def read_note(self, note_id: str) -> bytes | None:
        out = self.ps(f"""
$n = Join-Path $d {psq(note_id + '/note.json')}
if (Test-Path -LiteralPath $n) {{ "NOTE`t" + [Convert]::ToBase64String([IO.File]::ReadAllBytes($n)) }} else {{ "NONOTE" }}
""")
        return self._b64_line(out, "NOTE")

    def write_note(self, note_id: str, data: bytes) -> bytes:
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "note.json.new"
            p.write_bytes(data)
            self.mutation_started = True
            self.scp(str(p), self.scp_path(note_id, "note.json.new"))
        # On any failure the uploaded note.json.new is removed, so the note
        # folder is left as the game wrote it.
        out = self.ps(f"""
$n = Join-Path $d {psq(note_id + '/note.json')}
try {{
  Move-Item -LiteralPath ($n + '.new') -Destination $n -Force
}} catch {{
  Remove-Item -LiteralPath ($n + '.new') -Force -ErrorAction SilentlyContinue
  throw
}}
"NOTE`t" + [Convert]::ToBase64String([IO.File]::ReadAllBytes($n))
""")
        back = self._b64_line(out, "NOTE")
        if back is None:
            raise Failed("note.json could not be read back after writing")
        return back

    def fetch(self, note_id: str, dest: Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest.parent) as t:
            self.scp("-r", self.scp_path(note_id), t + "/")
            got = Path(t) / note_id
            if not got.is_dir():
                raise Failed(f"scp of {note_id} brought nothing back")
            os.replace(got, dest)

    def delete(self, note_id: str) -> tuple[int, int, int]:
        self.mutation_started = True
        out = self.ps(f"""
$id = {psq(note_id)}
$f = Join-Path $d $id
$removed = 0
if (Test-Path -LiteralPath $f) {{ Remove-Item -LiteralPath $f -Recurse -Force; $removed = 1 }}
$idx = Join-Path $d 'index.jsonl'
$dropped = 0
if (Test-Path -LiteralPath $idx) {{
  $keep = New-Object System.Collections.Generic.List[string]
  foreach ($line in ([IO.File]::ReadAllText($idx, [Text.Encoding]::UTF8) -split "`r?`n")) {{
    if ($line.Trim() -eq '') {{ continue }}
    $lid = $null
    try {{ $lid = ($line | ConvertFrom-Json).id }} catch {{ }}
    if ($lid -eq $id) {{ $dropped++ }} else {{ $keep.Add($line) }}
  }}
  $text = ''
  if ($keep.Count -gt 0) {{ $text = ($keep -join "`n") + "`n" }}
  [IO.File]::WriteAllText($idx, $text, (New-Object Text.UTF8Encoding($false)))
}}
$left = @(Get-ChildItem -LiteralPath $d -Directory -Filter 'bn-*').Count
"DELETED`t$removed`t$dropped`t$left"
""")
        for l in out:
            if l.startswith("DELETED\t"):
                try:
                    _, a, b, c = l.split("\t")
                    return int(a), int(b), int(c)
                except ValueError:
                    raise Failed(f"garbled answer from the delete on {self.host}: {l[:80]!r}; re-run `list`")
        raise Failed(f"no answer from the delete on {self.host}")


# ------------------------------------------------------------------ commands
def summary_row(n: dict) -> dict:
    note = n["note"] if isinstance(n["note"], dict) else {}
    t = note.get("triage")
    if "triage" not in note or t is None:
        result, t = "NEW", {}
    elif isinstance(t, dict):
        result = text(t.get("result"), "?")
    else:
        result, t = "?", {}
    return {
        "id": n["id"],
        "created": text(note.get("created")),
        "status": text(note.get("status"), "?"),
        "triage": result,
        "severity": text(t.get("severity")),
        "backlog": text(t.get("backlog")),
        "frames": n["frames"],
        "screenshot": bool(note.get("screenshot")),
        "scene": text(note.get("scene")),
        "comment": text(note.get("comment")),
        "error": n["error"],
    }


def cmd_list(be, args) -> str:
    exists, index, notes = be.read_all()
    if not exists:
        return f"OK (0 notes; no bug_notes folder yet at {be.where()})"
    rows = sorted((summary_row(n) for n in notes), key=lambda r: r["id"], reverse=True)
    if args.new:
        rows = [r for r in rows if r["triage"] == "NEW"]
    if args.json:
        for r in rows:
            print(json.dumps(r, ensure_ascii=False))
    else:
        for r in rows:
            extra = f" [{r['error']}]" if r["error"] else ""
            print(f"{r['id']}  {r['status']:<6} {r['triage']:<16} {r['severity']:<2} {r['backlog']:<8} "
                  f"{r['frames']:>3}f  {r['comment'][:70]}{extra}")
    # index.jsonl and the folders should agree.
    folders = {n["id"] for n in notes}
    in_index = [i for i in index_ids(index or "") if i]
    problems = []
    for i in sorted(set(in_index) - folders):
        problems.append(f"{i} is in index.jsonl but has no folder")
    for i in sorted(folders - set(in_index)):
        problems.append(f"{i} has a folder but no index.jsonl line")
    for n in notes:
        if n["error"]:
            problems.append(f"{n['id']}: {n['error']}")
    for p in problems:
        print(f"bug_notes: warning: {p}")
    new = sum(1 for n in notes if summary_row(n)["triage"] == "NEW")
    shown = f"; {len(rows)} shown" if args.new else ""
    warn = f"; {len(problems)} warning(s)" if problems else ""
    return f"OK ({len(notes)} notes, {new} new{shown}{warn}; {be.where()})"


def cmd_fetch(be, args) -> str:
    exists, _index, notes = be.read_all()
    if not exists:
        if args.ids:
            raise Failed(f"no bug_notes folder at {be.where()}")
        return f"OK (0 notes; no bug_notes folder yet at {be.where()})"
    have = {n["id"]: n for n in notes}
    if args.ids:
        ids = [check_id(i) for i in args.ids]
        missing = [i for i in ids if i not in have]
        if missing:
            raise Failed(f"no such note: {', '.join(missing)} (in {be.where()})")
    else:
        ids = sorted(have, reverse=True)
        if args.new:
            ids = [i for i in ids if summary_row(have[i])["triage"] == "NEW"]
    out = Path(args.out).expanduser() if args.out else Path(tempfile.gettempdir()) / "bug_notes" / safe_name(args.name)
    out.mkdir(parents=True, exist_ok=True)
    for i in ids:
        dest = out / i
        if dest.exists():
            shutil.rmtree(dest)
        be.fetch(i, dest)
        if not (dest / "note.json").is_file():
            raise Failed(f"{i}: fetched folder has no note.json ({dest})")
        files = sum(1 for f in dest.rglob("*") if f.is_file())
        shot = "screenshot" if (dest / "screenshot.png").is_file() else "no screenshot"
        frames = len(list((dest / "frames").glob("*.png"))) if (dest / "frames").is_dir() else 0
        print(f"{i}: {dest} ({files} files; {shot}; {frames} frames)")
    return f"OK ({len(ids)} note(s) in {out})"


def cmd_mark(be, args) -> str:
    nid = check_id(args.id)
    raw = be.read_note(nid)
    if raw is None:
        raise Failed(f"no note.json for {nid} in {be.where()}")
    note = load_note(nid, raw)
    triage_opts = [f"--{k.replace('_', '-')}" for k in ("result", "severity", "backlog", "repro", "summary", "work_order", "date")
                   if getattr(args, k) is not None]
    if args.fixed and triage_opts:
        raise Failed(f"--fixed sets status/fixed_in/fix_summary only; it can't be combined with {', '.join(triage_opts)} "
                     "(mark the triage in a separate call)")
    if not args.fixed and (args.fixed_in or args.fix_summary):
        raise Failed("--fixed-in/--fix-summary need --fixed")
    if args.fixed:
        if not args.fixed_in or not args.fix_summary:
            raise Failed("--fixed needs --fixed-in <commit> and --fix-summary <text>")
        new = with_fix(note, args.fixed_in, args.fix_summary)
        what = f"status fixed in {args.fixed_in}"
    else:
        if not args.result:
            raise Failed(f"mark needs --result ({' | '.join(RESULTS)}) or --fixed")
        triage = {"by": args.by, "date": args.date or _dt.date.today().isoformat()}
        for k, v in (("work_order", args.work_order), ("result", args.result), ("severity", args.severity),
                     ("backlog", args.backlog), ("repro", args.repro), ("summary", args.summary)):
            if v is not None:
                triage[k] = v
        old = note.get("triage")
        if isinstance(old, dict):
            print(f"bug_notes: replacing the earlier triage of {nid}: {json.dumps(old, ensure_ascii=False)}")
        new = with_triage(note, triage)
        what = f"triage {args.result}" + (f" {args.severity}" if args.severity else "") + \
            (f" {args.backlog}" if args.backlog else "")
    back = be.write_note(nid, dump_note(new))
    try:
        got = json.loads(back.decode("utf-8-sig"))
    except ValueError:
        raise Failed(f"{nid}: note.json read back unparsable after writing")
    if got != new:
        raise Failed(f"{nid}: note.json read back differs from what was written")
    print(json.dumps({k: got[k] for k in ("id", "status", "triage", "fixed_in", "fix_summary") if k in got},
                     ensure_ascii=False))
    return f"OK ({nid}: {what}; read back from {be.where()})"


def cmd_delete(be, args) -> str:
    nid = check_id(args.id)
    raw = be.read_note(nid)
    comment: object = None
    found = raw is not None
    if raw is not None:
        try:
            comment = load_note(nid, raw).get("comment")
        except Failed:
            comment = None      # unreadable: not provably a test note, so refused below
    else:
        _exists, index, _notes = be.read_all()
        for line in (index or "").splitlines():
            o = index_entry(line)
            if o is not None and o.get("id") == nid:
                found, comment = True, o.get("comment")
        if not found:
            raise Failed(f"no note {nid} in {be.where()} (no folder, no index line)")
    if not args.force and not is_test_note(comment):
        raise Failed(f"{nid} is not a test note (its comment doesn't start with '{TEST_PREFIX}'); "
                     "the user's notes are evidence and are never deleted (--force only on the user's word)")
    removed, dropped, left = be.delete(nid)
    if not removed and not dropped:
        raise Failed(f"{nid}: nothing was removed")
    return f"OK ({nid}: folder {'removed' if removed else 'was already gone'}, {dropped} index line(s) removed; {left} note(s) left in {be.where()})"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("--host", help="engine machine ssh name, or 'local' (default: ENGINE_HOST / hosts.env / engine-pc)")
    ap.add_argument("--project", help="Godot project folder (default: the one containing the current dir)")
    ap.add_argument("--game", help="user-data folder name (default: project.godot config/name)")
    ap.add_argument("--notes-dir", help="notes folder instead of the game's (relative: under the engine user's home)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list", help="list notes (NEW = not triaged)")
    p.add_argument("--new", action="store_true", help="only untriaged notes")
    p.add_argument("--json", action="store_true", help="one JSON object per note")
    p = sub.add_parser("fetch", help="copy notes here")
    p.add_argument("ids", nargs="*")
    p.add_argument("--new", action="store_true", help="with no id: only untriaged notes")
    p.add_argument("--out", help="local folder (default <tmp>/bug_notes/<name>)")
    p = sub.add_parser("mark", help="write the triage key (or --fixed)")
    p.add_argument("id")
    p.add_argument("--result", choices=RESULTS)
    p.add_argument("--severity", choices=SEVERITIES)
    p.add_argument("--backlog")
    p.add_argument("--repro")
    p.add_argument("--summary")
    p.add_argument("--work-order")
    p.add_argument("--by", default="qa")
    p.add_argument("--date", help="default today")
    p.add_argument("--fixed", action="store_true", help="set status fixed instead of triage")
    p.add_argument("--fixed-in")
    p.add_argument("--fix-summary")
    p = sub.add_parser("delete", help="delete a TEST NOTE and its index line")
    p.add_argument("id")
    p.add_argument("--force", action="store_true", help="delete even a non-test note (only on the user's word)")
    args = ap.parse_args(argv)

    verdict = f"BUG-NOTES-{args.cmd.upper()}"
    be = None
    try:
        if args.game:
            name, custom = args.game, False
        else:
            proj = find_project(args.project)
            pg = proj / "project.godot"
            if not pg.is_file() and not args.notes_dir:
                raise Failed(f"no project.godot in {proj} or above; run inside the game repo or pass --game/--project")
            name, custom = user_dir_name(pg.read_text(encoding="utf-8")) if pg.is_file() else ("", False)
            if not name and not args.notes_dir:
                raise Failed(f"{pg} has no config/name; pass --game")
        args.name = name or "notes"
        host = engine_host(args.host)
        be = (LocalBackend(safe_name(name), custom, args.notes_dir) if host == "local"
              else RemoteBackend(host, safe_name(name), custom, args.notes_dir))
        fn = {"list": cmd_list, "fetch": cmd_fetch, "mark": cmd_mark, "delete": cmd_delete}[args.cmd]
        msg = fn(be, args)
    except Unreachable as e:
        print(f"{verdict}: UNVERIFIED ({e})")
        return 2
    except Failed as e:
        print(f"{verdict}: FAIL ({e})")
        return 1
    except Exception as e:  # never end without a verdict line
        maybe = ""
        if getattr(be, "mutation_started", False):
            maybe = "; the change may or may not have happened: re-run `list` to see the state"
        print(f"{verdict}: FAIL ({type(e).__name__}: {e}{maybe})")
        return 1
    print(f"{verdict}: {msg}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
