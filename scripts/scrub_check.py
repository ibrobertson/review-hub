#!/usr/bin/env python3
"""Fail if the published starter kit (kit/) or the hub's public text leaks
private details: home paths, IPs, emails, VPN/tailnet names, local-model
services, quoted words of a named person, or any term in a private denylist.

  python3 scripts/scrub_check.py                 # check kit/ (+ README, app.py)
  python3 scripts/scrub_check.py --denylist FILE # add private terms (one regex per line)

The private denylist (machine names, usernames...) is NOT committed: keep it
in scripts/scrub-denylist.local.txt (git-ignored) or pass --denylist. Without
one the check still runs the generic patterns and says so.

Last line: SCRUB-CHECK: PASS (...) | FAIL (<n> hits); exit 0 / 1.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Generic patterns, safe to publish. (pattern, why)
GENERIC = [
    (r"/home/[a-z_][a-z0-9_-]*", "home path"),
    (r"/Users/[A-Za-z][A-Za-z0-9_-]*/", "macOS home path"),
    (r"C:\\\\?Users\\\\?(?!<user>|dev\b|art\b|R\b|\.\.\.|<)[A-Za-z]", "Windows home path"),
    (r"\b(?:10\.\d{1,3}|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d{1,3}\.\d{1,3}\b", "private/CGNAT IP"),
    (r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}", "email address"),
    (r"(?i)tailscale|tailnet|\.ts\.net\b", "VPN/tailnet"),
    (r"(?i)llama[-_.]?(swap|cpp|gamewatch)|gamewatch|local-llm", "local-model service"),
    (r"(?i)home[- ]server", "home server"),
    (r"(?i)\(user[^)\n]{0,40}\b20\d\d-\d\d", "dated user attribution"),
    (r"(?i)\buser,\s*20\d\d-\d\d", "dated user attribution"),
    (r"(?i)\buser (?:redline|decision)\b[^\n]{0,15}20\d\d", "dated user attribution"),
    (r"(?i)\buser:\s*\"", "quoted user words"),
    (r"(?i)\bthe (?:human|user) said\b", "quoted user words"),
    (r"(?i)\b(?:api[_-]?key|token|password|secret)\s*[=:]\s*[\"']?(?!\$|<|\.\.\.|\"\"|''|os\.|getattr|cfg|None|\{)[A-Za-z0-9_\-]{12,}",
     "credential-looking value"),
]
# Allowed exact matches (tests use obvious fakes).
ALLOW = {"rhk_secret_test_key"}
# Lines allowed OUTSIDE kit/ only: this repo's own public clone URL, and
# Tailscale named as one of several generic reverse proxies.
ALLOW_LINES_OUTSIDE_KIT = [re.compile(r"github\.com/[A-Za-z0-9-]+/review-hub\b"), re.compile(r"Tailscale Funnel"), re.compile(r"REVIEW_HUB_TRUSTED_NETWORKS")]

TEXT_EXT = {
    ".md", ".py", ".sh", ".ps1", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs",
    ".css", ".svg", ".json", ".gd", ".gdshader", ".tscn", ".tres",
    ".cfg", ".ini", ".sql", ".txt", ".html", ".toml", ".yaml", ".yml", "",
}
SKIP_DIRS = {"__pycache__", "node_modules", "dist", ".git", ".venv", "venv"}


def load_private(path: Path | None) -> list[tuple[str, str]]:
    if path is None:
        cand = ROOT / "scripts" / "scrub-denylist.local.txt"
        path = cand if cand.exists() else None
    if path is None:
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out.append((line if line.startswith("(?") else "(?i)" + line, "private denylist"))
    return out


def scan(files: list[Path], patterns: list[tuple[str, str]]) -> list[str]:
    hits = []
    comp = [(re.compile(p), why) for p, why in patterns]
    for f in files:
        if f.suffix.lower() not in TEXT_EXT:
            continue
        try:
            text = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        in_kit = (ROOT / "kit") in f.parents
        for n, line in enumerate(text.splitlines(), 1):
            if not in_kit and any(rx.search(line) for rx in ALLOW_LINES_OUTSIDE_KIT):
                continue
            for rx, why in comp:
                for m in rx.finditer(line):
                    if m.group(0) in ALLOW:
                        continue
                    try:
                        disp = f.relative_to(ROOT)
                    except ValueError:
                        disp = f
                    hits.append(f"{disp}:{n}: [{why}] {m.group(0)!r}  | {line.strip()[:120]}")
    return hits


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--denylist", type=Path, help="private terms, one regex per line")
    ap.add_argument("paths", nargs="*", help="files/folders to check (default: kit/, README.md, backend/app.py, backend/agent_guide.md)")
    a = ap.parse_args()
    private = load_private(a.denylist)
    if a.paths:
        targets = [Path(p).resolve() for p in a.paths]
        missing = [t for t in targets if not t.exists()]
        if missing:
            for m in missing:
                print(f"SCRUB-CHECK: path not found: {m}", file=sys.stderr)
            return 2
    else:
        targets = [
            p for p in (ROOT / "kit", ROOT / "README.md", ROOT / "backend" / "app.py", ROOT / "backend" / "agent_guide.md")
            if p.exists()
        ]
    files: list[Path] = []
    for t in targets:
        if t.is_dir():
            files += sorted(
                p for p in t.rglob("*")
                if p.is_file() and not (SKIP_DIRS & set(p.parts))
            )
        elif t.is_file():
            files.append(t)
    me = Path(__file__).resolve()
    files = [f for f in files if f != me]
    hits = scan(files, GENERIC + private)
    for h in hits:
        print(h)
    note = f"{len(private)} private terms" if private else "NO private denylist: generic patterns only"
    if hits:
        print(f"SCRUB-CHECK: FAIL ({len(hits)} hits in {len(files)} files; {note})")
        return 1
    print(f"SCRUB-CHECK: PASS (0 hits in {len(files)} files; {len(GENERIC)} generic patterns, {note})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
