#!/usr/bin/env python3
"""lanes: a memory/VRAM gate for heavy jobs run by parallel Claude sessions.

Each heavy command (a Blender render, a Godot run, an export) asks for a lane:
an amount of RAM and VRAM plus a tag. A lane is granted when the reservation
fits under the machine's budget and the tag's slot limit; otherwise the
command waits in line. The lane is released when the command exits, and
lanes held by dead processes are reclaimed automatically.

    python lanes.py run --mem 6G --vram 3G --tag blender -- blender -b x.blend ...
    python lanes.py run --mem 3G --vram 2G --tag godot --limit 700 --watch-ssh --once -- ...
    python lanes.py run --exclusive --tag godot -- ...    # whole machine (perf runs)
    python lanes.py check --mem 3G --vram 2G --tag blender   # would it start now? (exit 0/1)
    python lanes.py status
    python lanes.py config            # print the config and where it lives
    python lanes.py ssh-pid           # pid of the sshd session this runs under (0: none)

Safety nets, so a lane is never held by a job nobody is waiting for:
  --limit S       kill the command's process tree S seconds after the lane is
                  granted (exit 124); the lane records "until" and any lane
                  more than GRACE seconds past it is dropped as stale (a
                  reused pid can't keep it).
  --watch-ssh     find the sshd session this runs under and, when it ends
                  (the client hung up or the connection dropped), stop waiting
                  or kill the command's tree and release (exit 129). Windows
                  OpenSSH leaves the remote command running when the client
                  dies, so without this a dropped job runs on for nobody.
  --watch-pid P   the same for any process id (used by remote_godot.sh's
                  desktop-session runs, which are not under sshd).
  --exclusive     wait until no other lane is held, then hold the whole RAM
                  and VRAM budget (older lanes.py copies see a full machine);
                  while it waits, new lanes queue behind it.
  --vram-floor S  a job that asks for VRAM also waits while the GPU's real free
                  memory is under S (default: config "vram_floor", 0). For a GPU
                  shared with programs that don't take lanes (e.g. local AI
                  models): set it near the free VRAM with them unloaded, and a
                  render starts only when they are not loaded.

No third-party dependencies. Windows and Linux.
State and config live in ~/.lanes/ (override with LANES_HOME).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HOME = Path(os.environ.get("LANES_HOME", Path.home() / ".lanes"))
STATE = HOME / "state.json"
LOCK = HOME / "state.lock"
CONFIG = HOME / "config.json"

DEFAULT_CONFIG = {
    # RAM kept free for the OS, editors and Claude itself.
    "ram_reserve": "6G",
    # VRAM kept free for the desktop/compositor.
    "vram_reserve": "1G",
    # A request with VRAM waits while the real free VRAM is under this (a GPU
    # shared with programs outside the lanes, e.g. local AI models). 0: off.
    "vram_floor": "0",
    # Max concurrent lanes per tag. Tags not listed are unlimited.
    "slots": {"blender": 2, "godot": 3, "export": 1},
    # Seconds between checks while waiting.
    "poll": 3,
}

IS_WIN = os.name == "nt"
# A lane more than this many seconds past its "until" is stale (dropped).
GRACE = 60


# ---------- sizes ----------

def parse_size(s: str | int | float) -> int:
    if isinstance(s, (int, float)):
        return int(s)
    s = s.strip().upper().removesuffix("B")
    mult = {"K": 1 << 10, "M": 1 << 20, "G": 1 << 30, "T": 1 << 40}
    if s and s[-1] in mult:
        return int(float(s[:-1]) * mult[s[-1]])
    return int(float(s))


def fmt(n: int) -> str:
    return f"{n / (1 << 30):.1f}G"


# ---------- machine facts ----------

def ram_total_avail() -> tuple[int, int]:
    if IS_WIN:
        import ctypes

        class MS(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        m = MS()
        m.dwLength = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return m.ullTotalPhys, m.ullAvailPhys
    info = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, v = line.split(":", 1)
            info[k] = int(v.split()[0]) * 1024
    return info["MemTotal"], info.get("MemAvailable", info["MemFree"])


def vram_total_free() -> tuple[int, int] | None:
    """(total, free) bytes of the GPU a job would use, or None if unknown.
    Several GPUs: the one CUDA_VISIBLE_DEVICES pins (a single index), else the
    one with the least free memory. Any failure (no nvidia-smi, timeout,
    non-zero exit, [N/A], no lines) is None."""
    if os.environ.get("LANES_TEST") == "1":   # tests only: "total,free" (e.g. "8G,2G")
        fake = os.environ.get("LANES_TEST_VRAM")
        if fake:
            total, free = (parse_size(x) for x in fake.split(","))
            return total, free
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        r = subprocess.run(
            [exe, "--query-gpu=memory.total,memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10)
        if r.returncode != 0:
            return None
        gpus = [tuple(int(x.strip()) * (1 << 20) for x in line.split(","))
                for line in r.stdout.strip().splitlines()]
        if not gpus or any(len(g) != 2 for g in gpus):
            return None
        pin = os.environ.get("CUDA_VISIBLE_DEVICES", "").strip()
        if pin.isdigit() and int(pin) < len(gpus):
            return gpus[int(pin)]
        return min(gpus, key=lambda g: g[1])
    except Exception:
        return None


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if IS_WIN:
        import ctypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = ctypes.c_void_p
        h = k.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not h:
            # Access denied means it exists but belongs to someone else (e.g. the
            # sshd session seen from a desktop-session task); only "no such
            # process" (invalid parameter) means it is gone.
            return ctypes.get_last_error() == 5
        k.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        k.CloseHandle.argtypes = [ctypes.c_void_p]
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def proc_table() -> dict[int, tuple[int, str]]:
    """pid -> (parent pid, executable name) for every process."""
    out: dict[int, tuple[int, str]] = {}
    if IS_WIN:
        import ctypes
        from ctypes import wintypes

        class PE(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260),
            ]
        k = ctypes.windll.kernel32
        k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        snap = k.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
        e = PE()
        e.dwSize = ctypes.sizeof(PE)
        ok = k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            out[e.th32ProcessID] = (e.th32ParentProcessID, e.szExeFile)
            ok = k.Process32NextW(snap, ctypes.byref(e))
        k.CloseHandle(snap)
        return out
    for d in Path("/proc").iterdir():
        if d.name.isdigit():
            try:
                stat = (d / "stat").read_text()
            except OSError:
                continue
            name = stat[stat.index("(") + 1:stat.rindex(")")]
            out[int(d.name)] = (int(stat[stat.rindex(")") + 2:].split()[1]), name)
    return out


def ssh_session_pid(pid: int | None = None) -> int:
    """Nearest ancestor of pid (default: this process) that is an sshd process; 0 if none."""
    table = proc_table()
    pid = pid or os.getpid()
    for _ in range(40):
        if pid not in table:
            return 0
        ppid, _name = table[pid]
        if ppid <= 0 or ppid == pid or ppid not in table:
            return 0
        if table[ppid][1].lower().startswith("sshd"):
            return ppid
        pid = ppid
    return 0


class Watch:
    """Is the watched process (e.g. the sshd session) still there? Uses the
    process list, not OpenProcess: from a desktop-session task, a SYSTEM-owned
    sshd-session that has exited but still has open handles answers "access
    denied" like a live one. A pid reused by another program counts as gone."""

    def __init__(self, pid: int):
        self.pid = pid
        self.name = proc_table().get(pid, (0, ""))[1] if pid else ""

    def gone(self) -> bool:
        if not self.pid:
            return False
        entry = proc_table().get(self.pid)
        return entry is None or (bool(self.name) and entry[1] != self.name)


def kill_tree(p: subprocess.Popen) -> None:
    if IS_WIN:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    else:
        import signal
        try:
            os.killpg(p.pid, signal.SIGKILL)  # started with start_new_session
        except OSError:
            p.kill()
    try:
        p.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


# ---------- state ----------

class Locked:
    """Cross-process lock via exclusive create of a lock file."""

    def __enter__(self):
        HOME.mkdir(parents=True, exist_ok=True)
        start = time.time()
        while True:
            try:
                self.fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(self.fd, str(os.getpid()).encode())
                return self
            except FileExistsError:
                # Break a lock left by a crashed holder.
                try:
                    holder = int(LOCK.read_text() or 0)
                except (ValueError, OSError):
                    holder = 0
                if (holder and not pid_alive(holder)) or time.time() - start > 30:
                    _unlink(LOCK)
                    start = time.time()
                time.sleep(0.1)

    def __exit__(self, *exc):
        os.close(self.fd)
        _unlink(LOCK)


def _retry(fn, *args) -> None:
    """Windows can't delete or replace a file another process has open (a
    waiter reading the lock holder's pid); retry briefly instead of leaving
    the lock behind (which stalled every other lane for up to 30 s)."""
    for _ in range(100):
        try:
            return fn(*args)
        except FileNotFoundError:
            return None
        except PermissionError:
            time.sleep(0.02)
    return fn(*args)


def _unlink(path: Path) -> None:
    try:
        _retry(path.unlink)
    except OSError:
        pass


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG.exists():
        cfg.update(json.loads(CONFIG.read_text()))
    return cfg


def load_state() -> list[dict]:
    if not STATE.exists():
        return []
    try:
        lanes = json.loads(STATE.read_text())
    except json.JSONDecodeError:
        return []
    now = time.time()
    return [l for l in lanes if pid_alive(l["pid"])
            and not (l.get("until") and now > l["until"] + GRACE)]


def save_state(lanes: list[dict]) -> None:
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(lanes, indent=1))
    _retry(os.replace, tmp, STATE)


# ---------- decisions ----------

def describe(lanes: list[dict]) -> str:
    now = time.time()
    return ", ".join(f"{l['tag']} '{l['label']}' {now - l['since']:.0f}s" for l in lanes) or "none"


def fits(req_mem: int, req_vram: int, tag: str, lanes: list[dict], cfg: dict,
         exclusive: bool = False, me: int = 0, floor: int | None = None) -> str | None:
    """None if the request fits now, else the reason it has to wait."""
    held = [l for l in lanes if not l.get("pending") and l["pid"] != me]
    floor = parse_size(cfg.get("vram_floor", 0)) if floor is None else floor
    if floor and (req_vram or exclusive):   # GPU shared outside the lanes: fail closed
        v = vram_total_free()
        if v is None:
            return f"VRAM floor {fmt(floor)} set but the GPU's free memory can't be read (nvidia-smi)"
        if v[1] < floor:
            return f"VRAM free {fmt(v[1])} under the floor {fmt(floor)} (GPU in use outside the lanes)"
    if exclusive:
        ahead = [l for l in lanes if l.get("pending") and l["pid"] != me
                 and l["since"] < next((m["since"] for m in lanes if m["pid"] == me), time.time())]
        if held:
            return f"exclusive: waiting for every other lane to end (held: {describe(held)})"
        if ahead:
            return f"exclusive: another exclusive run is first in line ({describe(ahead)})"
        return None
    ex = [l for l in held if l.get("exclusive")]
    if ex:
        return f"the machine is held exclusively ({describe(ex)})"
    pend = [l for l in lanes if l.get("pending") and l["pid"] != me]
    if pend:
        return f"an exclusive run is waiting for the machine ({describe(pend)})"
    lanes = held
    limit = cfg["slots"].get(tag)
    if limit is not None and sum(1 for l in lanes if l["tag"] == tag) >= limit:
        return f"all {limit} '{tag}' slots busy"

    total, avail = ram_total_avail()
    budget = total - parse_size(cfg["ram_reserve"])
    held = sum(l["mem"] for l in lanes)
    if held + req_mem > budget:
        return f"RAM budget: {fmt(held)} held + {fmt(req_mem)} > {fmt(budget)}"
    # Reservations not yet "used" by their processes still count, so also
    # check the real free memory against this request.
    if avail - parse_size(cfg["ram_reserve"]) < req_mem:
        return f"RAM free {fmt(avail)} too low for {fmt(req_mem)}"

    if req_vram:
        v = vram_total_free()
        if v:
            vtotal, vfree = v
            vbudget = vtotal - parse_size(cfg["vram_reserve"])
            vheld = sum(l["vram"] for l in lanes)
            if vheld + req_vram > vbudget:
                return f"VRAM budget: {fmt(vheld)} held + {fmt(req_vram)} > {fmt(vbudget)}"
            if vfree < req_vram:
                return f"VRAM free {fmt(vfree)} too low for {fmt(req_vram)}"
    return None


def whole_machine(cfg: dict) -> tuple[int, int]:
    """RAM and VRAM budgets: what an exclusive lane reserves."""
    total, _ = ram_total_avail()
    v = vram_total_free()
    vram = v[0] - parse_size(cfg["vram_reserve"]) if v else 0
    return max(total - parse_size(cfg["ram_reserve"]), 0), max(vram, 0)


def cmd_run(a) -> int:
    cfg = load_config()
    req_mem, req_vram = parse_size(a.mem), parse_size(a.vram)
    label = a.label or " ".join(a.cmd)[:80]
    watch = Watch(a.watch_pid or (ssh_session_pid() if a.watch_ssh else 0))
    pid = os.getpid()
    floor = parse_size(a.vram_floor) if a.vram_floor is not None else None
    stops: list = []
    if not IS_WIN:   # hang-up or kill (a dropped ssh): end the job and release, as for Ctrl-C
        import signal

        def _stop(*_):
            raise KeyboardInterrupt
        for sig in (signal.SIGHUP, signal.SIGTERM):
            if signal.getsignal(sig) != signal.SIG_IGN:   # nohup: keep ignoring hang-ups
                signal.signal(sig, _stop)
                stops.append(sig)

    def block(on: bool) -> None:   # hold SIGHUP/SIGTERM from the grant until the job is guarded
        if stops:
            signal.pthread_sigmask(signal.SIG_BLOCK if on else signal.SIG_UNBLOCK, stops)

    def child_setup() -> None:     # the job must not inherit the blocked mask
        signal.pthread_sigmask(signal.SIG_UNBLOCK, stops)
    out = sys.stdout if a.once else sys.stderr   # --once: the wait line goes with the job's output

    def say(msg: str) -> None:
        # Never let a message kill the gate (a closed pipe when the ssh client
        # is gone, a console that can't encode a label).
        line = f"[lanes] {msg}"
        try:
            try:
                print(line, file=out, flush=True)
            except UnicodeEncodeError:
                enc = getattr(out, "encoding", None) or "ascii"
                print(line.encode(enc, "replace").decode(enc, "replace"), file=out, flush=True)
        except (OSError, ValueError):
            pass

    if a.watch_ssh and not watch.pid:
        say("note: --watch-ssh found no sshd session above this job; it won't stop if the connection drops")

    def remove_me() -> None:
        with Locked():
            save_state([l for l in load_state() if l["pid"] != pid])

    waited, last_reason, said = 0.0, None, False
    t0 = time.time()
    try:
        while True:
            if watch.gone():
                say(f"the watched session (pid {watch.pid}) is gone; not running")
                remove_me()
                return 129
            block(True)
            with Locked():
                lanes = [l for l in load_state() if l["pid"] != pid or l.get("pending")]
                reason = fits(req_mem, req_vram, a.tag, lanes, cfg, a.exclusive, pid, floor)
                if reason is None:
                    lanes = [l for l in lanes if l["pid"] != pid]
                    mem, vram = whole_machine(cfg) if a.exclusive else (req_mem, req_vram)
                    me = {"pid": pid, "tag": a.tag, "mem": max(mem, req_mem),
                          "vram": max(vram, req_vram), "label": label, "since": time.time()}
                    if a.exclusive:
                        me["exclusive"] = True
                        me["label"] = "EXCLUSIVE " + label
                    if a.limit:
                        me["until"] = me["since"] + a.limit
                    lanes.append(me)
                    save_state(lanes)
                    break
                if a.exclusive:   # keep a place in line; expires if this waiter dies or hangs
                    mine = next((l for l in lanes if l["pid"] == pid), None)
                    if mine is None:
                        mine = {"pid": pid, "tag": "exclusive-wait", "mem": 0, "vram": 0,
                                "label": "waiting: " + label, "since": time.time(), "pending": True}
                        lanes.append(mine)
                    mine["until"] = time.time() + 4 * cfg["poll"] + 30
                    save_state(lanes)
            block(False)   # not granted: a pending hang-up lands here (except below)
            if a.timeout and waited >= a.timeout:
                say(f"gave up after {waited:.0f}s: {reason}")
                remove_me()
                return 75
            gist = re.sub(r"[\d.]+", "#", reason)   # ages and sizes tick; say it again only when the reason itself changes
            if not (a.once and said) and gist != last_reason:
                what = "the whole machine" if a.exclusive else \
                    f"a '{a.tag}' lane ({fmt(req_mem)} RAM, {fmt(req_vram)} VRAM)"
                say(f"waiting for {what}: {reason}")
                last_reason, said = gist, True
            time.sleep(cfg["poll"])
            waited = time.time() - t0
    except KeyboardInterrupt:
        block(False)
        remove_me()
        return 130
    # Granted, signals still blocked: start the job, then let them in, so a
    # hang-up now kills the job and frees the lane instead of orphaning either.
    p = None
    try:
        if os.environ.get("LANES_TEST") == "1" and os.environ.get("LANES_TEST_GRANT_PAUSE"):
            time.sleep(float(os.environ["LANES_TEST_GRANT_PAUSE"]))   # tests: widen the window
        if waited:
            say(f"granted after {waited:.0f}s")
        try:
            p = subprocess.Popen(a.cmd, start_new_session=not IS_WIN,
                                 preexec_fn=child_setup if stops else None)
        except OSError as e:
            say(f"could not start {a.cmd[0]}: {e}")
            return 127
        started = time.time()
        block(False)
        while True:
            try:
                return p.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
            if a.limit and time.time() - started > a.limit:
                kill_tree(p)
                say(f"killed '{label}' after its {a.limit:.0f}s limit; lane released")
                return 124
            if watch.gone():
                kill_tree(p)
                say(f"the ssh session ended; killed '{label}'; lane released")
                return 129
    except KeyboardInterrupt:
        if p is not None:
            kill_tree(p)
        return 130
    finally:
        block(False)
        remove_me()


def cmd_check(a) -> int:
    """Would this request get a lane right now? Takes nothing."""
    cfg = load_config()
    floor = parse_size(a.vram_floor) if a.vram_floor is not None else None
    with Locked():
        lanes = load_state()
    reason = fits(parse_size(a.mem), parse_size(a.vram), a.tag, lanes, cfg, floor=floor)
    print("LANES-CHECK: FITS" if reason is None else f"LANES-CHECK: WAIT ({reason})")
    return 0 if reason is None else 1


def cmd_status(_a) -> int:
    cfg = load_config()
    with Locked():
        lanes = load_state()
        save_state(lanes)
    total, avail = ram_total_avail()
    print(f"RAM  total {fmt(total)}  free {fmt(avail)}  reserve {cfg['ram_reserve']}  "
          f"held {fmt(sum(l['mem'] for l in lanes))}")
    v = vram_total_free()
    if v:
        print(f"VRAM total {fmt(v[0])}  free {fmt(v[1])}  reserve {cfg['vram_reserve']}  "
              f"held {fmt(sum(l['vram'] for l in lanes))}")
    if not lanes:
        print("no lanes held")
    for l in lanes:
        age = time.time() - l["since"]
        left = f"  limit in {l['until'] - time.time():.0f}s" if l.get("until") and not l.get("pending") else ""
        print(f"  pid {l['pid']:>7}  {l['tag']:<8} mem {fmt(l['mem'])}  vram {fmt(l['vram'])}  "
              f"{age:5.0f}s  {l['label']}{left}")
    return 0


def cmd_config(_a) -> int:
    print(f"# {CONFIG}{'' if CONFIG.exists() else ' (not created; defaults shown)'}")
    print(json.dumps(load_config(), indent=2))
    return 0


def main() -> int:
    p = argparse.ArgumentParser(prog="lanes", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd_name", required=True)
    r = sub.add_parser("run", help="wait for a lane, then run a command")
    r.add_argument("--mem", default="2G", help="RAM to reserve, e.g. 6G")
    r.add_argument("--vram", default="0", help="VRAM to reserve, e.g. 3G")
    r.add_argument("--tag", default="misc", help="slot group, e.g. blender, godot")
    r.add_argument("--label", help="text shown in status")
    r.add_argument("--timeout", type=float, default=0, help="give up waiting after N seconds (exit 75)")
    r.add_argument("--limit", type=float, default=0,
                   help="kill the command's process tree N seconds after the lane is granted (exit 124)")
    r.add_argument("--exclusive", action="store_true",
                   help="wait until no other lane is held, then hold the whole machine")
    r.add_argument("--watch-ssh", action="store_true",
                   help="stop (exit 129) when the sshd session this runs under ends")
    r.add_argument("--watch-pid", type=int, default=0, help="stop (exit 129) when this process ends")
    r.add_argument("--once", action="store_true",
                   help="print one wait line (to stdout), not one per change of reason")
    r.add_argument("--vram-floor", help="also wait while the real free VRAM is under this "
                   "(jobs asking for VRAM only; default: config vram_floor)")
    r.add_argument("cmd", nargs=argparse.REMAINDER, help="-- command and args")
    c = sub.add_parser("check", help="would a lane be granted now? LANES-CHECK: FITS (exit 0) | WAIT (exit 1)")
    c.add_argument("--mem", default="2G")
    c.add_argument("--vram", default="0")
    c.add_argument("--tag", default="misc")
    c.add_argument("--vram-floor")
    sub.add_parser("status", help="show lanes held and machine headroom")
    sub.add_parser("config", help="show config")
    sub.add_parser("ssh-pid", help="print the pid of the sshd session this runs under (0: none)")
    a = p.parse_args()
    if a.cmd_name == "run":
        if a.cmd and a.cmd[0] == "--":
            a.cmd = a.cmd[1:]
        if not a.cmd:
            p.error("run needs a command after --")
        return cmd_run(a)
    if a.cmd_name == "ssh-pid":
        print(ssh_session_pid())
        return 0
    return {"status": cmd_status, "config": cmd_config, "check": cmd_check}[a.cmd_name](a)


if __name__ == "__main__":
    sys.exit(main())
