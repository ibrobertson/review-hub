"""Automatic backups with retention (v1.5.0).

Each backup is a folder `<BACKUP_DIR>/<YYYYMMDD-HHMMSS>/` holding:
- `review_hub.db`: a consistent copy made with SQLite's online backup API (safe while running)
- `uploads/`, `redlines/`, `tickets/`: media. A file unchanged since the previous backup
  (same size and modification time) is hard-linked to it instead of copied, so each
  backup is a full browsable copy that only costs the space of what changed.

Retention keeps the newest REVIEW_HUB_BACKUP_KEEP_DAILY backups (one per day) and the
newest of each of the last REVIEW_HUB_BACKUP_KEEP_WEEKLY ISO weeks. Backups made with
"Back up now" follow the same rules.

Settings:
- REVIEW_HUB_BACKUP_DIR: where backups go. Unset = automatic backups off.
- REVIEW_HUB_BACKUP_HOUR: local hour (0-23) for the nightly run, default 3.
- REVIEW_HUB_BACKUP_KEEP_DAILY (default 7), REVIEW_HUB_BACKUP_KEEP_WEEKLY (default 4).
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from db import DATA_DIR, DB_PATH

MEDIA_DIRS = ("uploads", "redlines", "tickets", "community")
STATUS_FILE = "last_backup.json"
NAME_FMT = "%Y%m%d-%H%M%S"

_lock = threading.Lock()


def backup_dir() -> Path | None:
    raw = os.environ.get("REVIEW_HUB_BACKUP_DIR", "").strip()
    return Path(raw) if raw else None


def _int_env(name: str, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(os.environ.get(name, str(default)))))
    except ValueError:
        return default


def _snapshots(root: Path) -> list[Path]:
    out = []
    for p in root.iterdir() if root.exists() else []:
        if p.is_dir() and not p.name.startswith("."):
            try:
                datetime.strptime(p.name, NAME_FMT)
                out.append(p)
            except ValueError:
                pass
    return sorted(out, key=lambda p: p.name)


def _copy_media(src_root: Path, dest_root: Path, prev_root: Path | None) -> tuple[int, int, int]:
    """Returns (files, linked, bytes_copied)."""
    files = linked = copied_bytes = 0
    for sub in MEDIA_DIRS:
        src_dir = src_root / sub
        if not src_dir.exists():
            continue
        for dirpath, _dirnames, filenames in os.walk(src_dir):
            rel_dir = Path(dirpath).relative_to(src_root)
            (dest_root / rel_dir).mkdir(parents=True, exist_ok=True)
            for name in filenames:
                src = Path(dirpath) / name
                rel = rel_dir / name
                dest = dest_root / rel
                try:
                    st = src.stat()
                except FileNotFoundError:
                    continue  # deleted mid-backup
                files += 1
                if prev_root is not None:
                    prev = prev_root / rel
                    try:
                        pst = prev.stat()
                        if pst.st_size == st.st_size and int(pst.st_mtime) == int(st.st_mtime):
                            os.link(prev, dest)
                            linked += 1
                            continue
                    except (FileNotFoundError, OSError):
                        pass
                try:
                    shutil.copy2(src, dest)
                    copied_bytes += st.st_size
                except FileNotFoundError:
                    files -= 1
    return files, linked, copied_bytes


def _prune(root: Path) -> list[str]:
    keep_daily = _int_env("REVIEW_HUB_BACKUP_KEEP_DAILY", 7, 1, 365)
    keep_weekly = _int_env("REVIEW_HUB_BACKUP_KEEP_WEEKLY", 4, 0, 520)
    snaps = _snapshots(root)
    keep: set[str] = set()
    days_seen: list[str] = []
    weeks_seen: list[tuple[int, int]] = []
    for p in reversed(snaps):  # newest first
        dt = datetime.strptime(p.name, NAME_FMT)
        day = dt.strftime("%Y%m%d")
        if day not in days_seen and len(days_seen) < keep_daily:
            days_seen.append(day)
            keep.add(p.name)
        wk = dt.isocalendar()[:2]
        if wk not in weeks_seen and len(weeks_seen) < keep_weekly:
            weeks_seen.append(wk)
            keep.add(p.name)
    removed = []
    for p in snaps:
        if p.name not in keep:
            shutil.rmtree(p, ignore_errors=True)
            removed.append(p.name)
    return removed


def _dir_size(path: Path) -> int:
    """Disk use counting each hard-linked file once."""
    seen: set[tuple[int, int]] = set()
    total = 0
    for dirpath, _d, files in os.walk(path):
        for f in files:
            try:
                st = os.lstat(os.path.join(dirpath, f))
            except FileNotFoundError:
                continue
            key = (st.st_dev, st.st_ino)
            if key not in seen:
                seen.add(key)
                total += st.st_size
    return total


def run_backup(reason: str = "manual") -> dict[str, Any]:
    root = backup_dir()
    if root is None:
        raise RuntimeError("Backups are off: set REVIEW_HUB_BACKUP_DIR.")
    if not _lock.acquire(blocking=False):
        raise RuntimeError("A backup is already running.")
    started = time.time()
    status: dict[str, Any] = {"reason": reason, "started_at": datetime.now().isoformat(timespec="seconds")}
    try:
        root.mkdir(parents=True, exist_ok=True)
        for stale in root.glob(".*.partial"):
            shutil.rmtree(stale, ignore_errors=True)
        prev = (_snapshots(root) or [None])[-1]
        name = datetime.now().strftime(NAME_FMT)
        tmp = root / f".{name}.partial"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)

        src = sqlite3.connect(str(DB_PATH), timeout=30)
        dst = sqlite3.connect(str(tmp / "review_hub.db"))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()

        files, linked, copied = _copy_media(DATA_DIR, tmp, prev)
        final = root / name
        tmp.rename(final)
        removed = _prune(root)
        status.update(
            ok=True,
            name=name,
            path=str(final),
            files=files,
            files_linked=linked,
            bytes_copied=copied,
            removed=removed,
            seconds=round(time.time() - started, 1),
        )
    except Exception as exc:  # record the failure for the admin page
        status.update(ok=False, error=str(exc), seconds=round(time.time() - started, 1))
        raise
    finally:
        status["finished_at"] = datetime.now().isoformat(timespec="seconds")
        try:
            (root / STATUS_FILE).write_text(json.dumps(status, indent=2))
        except Exception:
            pass
        _lock.release()
    return status


def backup_overview() -> dict[str, Any]:
    root = backup_dir()
    if root is None:
        return {"enabled": False, "backups": [], "last": None}
    last = None
    try:
        last = json.loads((root / STATUS_FILE).read_text())
    except Exception:
        pass
    snaps = _snapshots(root)
    return {
        "enabled": True,
        "dir": str(root),
        "hour": _int_env("REVIEW_HUB_BACKUP_HOUR", 3, 0, 23),
        "keep_daily": _int_env("REVIEW_HUB_BACKUP_KEEP_DAILY", 7, 1, 365),
        "keep_weekly": _int_env("REVIEW_HUB_BACKUP_KEEP_WEEKLY", 4, 0, 520),
        "running": _lock.locked(),
        "last": last,
        "backups": [{"name": p.name} for p in reversed(snaps)],
        "total_bytes": _dir_size(root) if snaps else 0,
    }


async def nightly_loop() -> None:
    """Run a backup every day at REVIEW_HUB_BACKUP_HOUR local time."""
    while backup_dir() is not None:
        hour = _int_env("REVIEW_HUB_BACKUP_HOUR", 3, 0, 23)
        now = datetime.now()
        nxt = now.replace(hour=hour, minute=0, second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(days=1)
        await asyncio.sleep((nxt - now).total_seconds())
        try:
            await asyncio.to_thread(run_backup, "nightly")
        except Exception as exc:
            print(f"[backup] nightly backup failed: {exc}", flush=True)
