#!/usr/bin/env python3
"""Make your own copy of the starter kit, and see what changed upstream later.

  python3 tools/kit_origin.py init [DEST] [--force]
      Copy this kit (the folder above tools/) to DEST (default
      ~/claude-gamedev-kit) as plain files you own, and write DEST/.kit-origin:
      where it came from, the version or commit, the date, and a hash of every
      file. Refuses a DEST that exists and isn't empty unless --force (which
      copies over it, overwriting files with the same names).

  python3 tools/kit_origin.py diff [DEST] [--full]
      Run from a NEWER upstream kit: compare it with your copy in DEST, using
      DEST/.kit-origin to tell upstream changes from your own edits. Nothing is
      changed. --full prints a unified diff for each changed file.

init.sh / init.ps1 call this. Stdlib only. Last line is a verdict:
KIT-INIT: PASS|FAIL (...) or KIT-DIFF: PASS|FAIL (...); exit 0 / 1.
"""
from __future__ import annotations

import argparse
import datetime as dt
import difflib
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
ORIGIN = ".kit-origin"
SKIP_DIRS = {".git", "__pycache__", ".lanes", "node_modules"}
SKIP_FILES = {ORIGIN}
SKIP_SUFFIX = {".pyc"}
DEFAULT_DEST = Path.home() / "claude-gamedev-kit"


def kit_files(root: Path) -> list[str]:
    out = []
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if any(part in SKIP_DIRS for part in rel.parts) or not p.is_file():
            continue
        if p.name in SKIP_FILES or p.suffix in SKIP_SUFFIX:
            continue
        out.append(rel.as_posix())
    return out


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_origin(path: Path) -> tuple[dict[str, str], dict[str, str]]:
    """(fields, {relpath: sha256}) from a .kit-origin file."""
    fields: dict[str, str] = {}
    files: dict[str, str] = {}
    in_files = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        if line.strip() == "files:":
            in_files = True
            continue
        if in_files:
            h, _, rel = line.partition("  ")
            if rel:
                files[rel] = h
        else:
            k, _, v = line.partition(":")
            fields[k.strip()] = v.strip()
    return fields, files


def upstream_identity() -> dict[str, str]:
    """Where this kit came from: its own .kit-origin (tarball), else git, else unknown."""
    own = KIT / ORIGIN
    if own.exists():
        f, _ = read_origin(own)
        return {"source": f.get("source", str(KIT)), "version": f.get("version", "unknown"),
                "commit": f.get("commit", "unknown")}
    commit, version = "unknown", "unknown"
    try:
        commit = subprocess.run(["git", "-C", str(KIT), "rev-parse", "HEAD"], capture_output=True,
                                text=True, check=True, stdin=subprocess.DEVNULL).stdout.strip()
        version = subprocess.run(["git", "-C", str(KIT), "describe", "--always", "--dirty", "--tags"],
                                 capture_output=True, text=True, check=True,
                                 stdin=subprocess.DEVNULL).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        pass
    return {"source": str(KIT), "version": version, "commit": commit}


def write_origin(dest: Path, ident: dict[str, str], files: list[str], root: Path) -> None:
    lines = [
        "# Written by the starter kit's init (tools/kit_origin.py). Keep it: `init.sh --diff`",
        "# uses it to tell upstream changes from your own. Your copy is yours; nothing",
        "# upstream ever overwrites it.",
        f"source: {ident['source']}",
        f"version: {ident['version']}",
        f"commit: {ident['commit']}",
        f"copied: {dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
        "files:",
    ] + [f"{sha(root / rel)}  {rel}" for rel in files]
    (dest / ORIGIN).write_text("\n".join(lines) + "\n", encoding="utf-8")


def cmd_init(a) -> int:
    dest = Path(a.dest).expanduser().resolve()
    if dest == KIT or KIT in dest.parents:
        print(f"KIT-INIT: FAIL (destination {dest} is inside the kit itself)")
        return 1
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())) and not a.force:
        print(f"{dest} already exists and is not empty; nothing copied.")
        print("Use --force to copy over it (files with the same names are overwritten),")
        print("or `--diff` to see what changed upstream since you copied it.")
        print(f"KIT-INIT: FAIL ({dest} exists; pass --force to overwrite)")
        return 1
    files = kit_files(KIT)
    for rel in files:
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(KIT / rel, target)
    for sh in dest.rglob("*.sh"):
        sh.chmod(sh.stat().st_mode | 0o111)
    ident = upstream_identity()
    write_origin(dest, ident, files, dest)
    print(f"Copied {len(files)} files to {dest}")
    print(f"Origin: {ident['source']} (version {ident['version']}, commit {ident['commit']})")
    print()
    print("Next:")
    if sys.platform.startswith("win"):
        print(f"  powershell -ExecutionPolicy Bypass -File {dest}\\tools\\install.ps1")
    else:
        print(f"  bash {dest}/tools/install.sh     # link its agents and skills into Claude Code")
    print("  Then edit the copy freely: agents/, skills/, STUDIO.md and WORKFLOW.md are")
    print("  your studio's custom instructions now. Consider `git init` inside it.")
    print(f"KIT-INIT: PASS ({len(files)} files -> {dest})")
    return 0


def cmd_diff(a) -> int:
    dest = Path(a.dest).expanduser().resolve()
    origin = dest / ORIGIN
    if not origin.exists():
        print(f"KIT-DIFF: FAIL (no {ORIGIN} in {dest}; was it made with init.sh?)")
        return 1
    fields, base = read_origin(origin)
    up = {rel: sha(KIT / rel) for rel in kit_files(KIT)}
    take, both, new, gone, mine = [], [], [], [], []
    for rel, h in sorted(up.items()):
        if rel not in base:
            local = dest / rel
            if not local.exists():
                new.append(rel)
            elif sha(local) != h:
                both.append(rel)      # you made a file of the same name
            continue
        if h == base[rel]:
            continue
        local = dest / rel
        if not local.exists():
            both.append(rel)          # you deleted it; upstream changed it
        elif sha(local) == base[rel]:
            take.append(rel)          # only upstream changed it
        elif sha(local) != h:
            both.append(rel)          # you and upstream both changed it
    for rel in sorted(base):
        if rel not in up:
            gone.append(rel)
    for rel, h in base.items():
        local = dest / rel
        if rel in up and up[rel] == h and local.exists() and sha(local) != h:
            mine.append(rel)

    print(f"Your copy: {dest}")
    print(f"  copied from {fields.get('source', '?')} (version {fields.get('version', '?')}, "
          f"commit {fields.get('commit', '?')}) on {fields.get('copied', '?')}")
    print(f"Upstream now: {KIT}")
    sections = [
        ("Changed upstream, untouched in your copy (safe to copy over)", take),
        ("Changed upstream AND in your copy (merge by hand)", both),
        ("New upstream", new),
        ("Removed upstream (still in your copy; delete if you don't use it)", gone),
    ]
    for title, items in sections:
        if items:
            print(f"\n{title}:")
            for rel in items:
                print(f"  {rel}")
    if mine:
        print(f"\n({len(mine)} files you changed that upstream didn't: kept as they are.)")
    if a.full:
        for rel in take + both + new:
            old = (dest / rel).read_text(encoding="utf-8", errors="replace").splitlines(keepends=True) \
                if (dest / rel).exists() else []
            cur = (KIT / rel).read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
            sys.stdout.writelines(difflib.unified_diff(old, cur, f"yours/{rel}", f"upstream/{rel}"))
    print("\nNothing was changed. To take an upstream file: copy it from the upstream kit over yours.")
    n = len(take) + len(both) + len(new) + len(gone)
    print(f"KIT-DIFF: PASS ({n} upstream changes: {len(take)} safe, {len(both)} to merge, "
          f"{len(new)} new, {len(gone)} removed)")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("init", help="copy the kit to DEST and write .kit-origin")
    s.add_argument("dest", nargs="?", default=str(DEFAULT_DEST))
    s.add_argument("--force", action="store_true", help="copy over an existing, non-empty DEST")
    s = sub.add_parser("diff", help="show what changed upstream since DEST was copied")
    s.add_argument("dest", nargs="?", default=str(DEFAULT_DEST))
    s.add_argument("--full", action="store_true", help="also print unified diffs")
    a = ap.parse_args()
    return cmd_init(a) if a.cmd == "init" else cmd_diff(a)


if __name__ == "__main__":
    sys.exit(main())
