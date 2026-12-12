#!/usr/bin/env python3
"""Tests for tools/lanes.py: release on exit, --limit, --watch-pid, --exclusive
queueing, stale-lane recovery. Runs real lanes.py processes against a private
LANES_HOME, so it never touches the machine's real lanes.

Run:
    python3 tools/test_lanes.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

LANES = Path(__file__).resolve().parent / "lanes.py"
PY = sys.executable


class TestLanes(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        (self.home / "config.json").write_text(json.dumps(
            {"ram_reserve": "0", "vram_reserve": "0", "poll": 0.3, "slots": {"one": 1}}))
        self.env = dict(os.environ, LANES_HOME=str(self.home), PYTHONUNBUFFERED="1", LANES_TEST="1")
        self.procs: list[subprocess.Popen] = []

    def tearDown(self) -> None:
        for p in self.procs:
            if p.poll() is None:
                p.kill()
                p.wait()
        self.tmp.cleanup()

    # helpers
    def start(self, *args: str, cmd: list[str] | None = None) -> subprocess.Popen:
        cmd = cmd or [PY, "-c", "import time; time.sleep(30)"]
        p = subprocess.Popen([PY, str(LANES), "run", "--mem", "1M", *args, "--", *cmd],
                             env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.procs.append(p)
        return p

    def state(self) -> list[dict]:
        f = self.home / "state.json"
        for _ in range(50):   # Windows: the file may be mid-replace
            try:
                return json.loads(f.read_text()) if f.exists() else []
            except (PermissionError, json.JSONDecodeError):
                time.sleep(0.02)
        return json.loads(f.read_text())

    def status(self) -> str:
        return subprocess.run([PY, str(LANES), "status"], env=self.env, capture_output=True,
                              text=True).stdout

    def wait_for(self, cond, secs: float = 10) -> bool:
        end = time.time() + secs
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.1)
        return False

    def held(self, label_part: str) -> bool:
        return any(label_part in l["label"] and not l.get("pending") for l in self.state())

    # tests
    def test_exit_code_passed_and_lane_released(self) -> None:
        p = self.start("--tag", "t", cmd=[PY, "-c", "import sys; sys.exit(3)"])
        self.assertEqual(p.wait(10), 3)
        self.assertEqual(self.state(), [])

    def test_limit_kills_tree_and_releases(self) -> None:
        # the child starts a grandchild; both must die at the limit
        marker = self.home / "grandchild.pid"
        code = ("import subprocess,sys,time;"
                f"g=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']);"
                f"open(r'{marker}','w').write(str(g.pid)); time.sleep(60)")
        p = self.start("--tag", "t", "--limit", "1.5", "--label", "lim", cmd=[PY, "-c", code])
        self.assertTrue(self.wait_for(lambda: self.held("lim")))
        self.assertIn("until", self.state()[0])
        self.assertEqual(p.wait(15), 124)
        self.assertIn("limit", p.stdout.read())
        self.assertEqual(self.state(), [])
        gpid = int(marker.read_text())
        if sys.platform.startswith("linux"):
            self.assertTrue(self.wait_for(lambda: not Path(f"/proc/{gpid}").exists() or
                                        "Z" in Path(f"/proc/{gpid}/stat").read_text().split()[2], 5),
                            "grandchild survived the limit kill")
        else:
            sys.path.insert(0, str(LANES.parent))
            import lanes
            self.assertTrue(self.wait_for(lambda: not lanes.pid_alive(gpid), 5),
                            "grandchild survived the limit kill")

    def test_watch_pid_ends_job_when_watched_process_dies(self) -> None:
        watched = subprocess.Popen([PY, "-c", "import time; time.sleep(60)"])
        self.procs.append(watched)
        p = self.start("--tag", "t", "--watch-pid", str(watched.pid), "--label", "w")
        self.assertTrue(self.wait_for(lambda: self.held("w")))
        watched.kill()
        watched.wait()
        self.assertEqual(p.wait(15), 129)
        self.assertEqual(self.state(), [])

    def test_watch_pid_while_waiting(self) -> None:
        a = self.start("--tag", "one", "--label", "first")
        self.assertTrue(self.wait_for(lambda: self.held("first")))
        watched = subprocess.Popen([PY, "-c", "import time; time.sleep(60)"])
        self.procs.append(watched)
        b = self.start("--tag", "one", "--watch-pid", str(watched.pid), "--label", "second")
        time.sleep(1)
        watched.kill()
        watched.wait()
        self.assertEqual(b.wait(15), 129)
        self.assertFalse(self.held("second"))
        a.kill()

    def test_watch_pid_already_gone_means_no_run(self) -> None:
        dead = subprocess.Popen([PY, "-c", "pass"])
        dead.wait()
        p = self.start("--tag", "t", "--watch-pid", str(dead.pid), cmd=[PY, "-c", "print('RAN')"])
        self.assertEqual(p.wait(10), 129)
        self.assertNotIn("RAN", p.stdout.read())
        self.assertEqual(self.state(), [])

    def test_wait_message_to_closed_pipe_does_not_crash(self) -> None:
        a = self.start("--tag", "one", "--label", "first \u2192 \u00e9", cmd=[PY, "-c", "import time; time.sleep(2)"])
        self.assertTrue(self.wait_for(lambda: self.held("first")))
        b = subprocess.Popen([PY, str(LANES), "run", "--mem", "1M", "--tag", "one", "--once", "--label",
                              "s\u00e9cond \u2192", "--", PY, "-c", "pass"],
                             env=dict(self.env, PYTHONIOENCODING="ascii"), stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL)
        self.procs.append(b)
        b.stdout.close()   # the reader (an ssh client) is gone
        self.assertEqual(b.wait(15), 0)
        self.assertEqual(a.wait(15), 0)
        self.assertEqual(self.state(), [])

    def test_slot_queue_and_once(self) -> None:
        a = self.start("--tag", "one", "--label", "first", cmd=[PY, "-c", "import time; time.sleep(2)"])
        self.assertTrue(self.wait_for(lambda: self.held("first")))
        b = self.start("--tag", "one", "--label", "second", "--once", cmd=[PY, "-c", "pass"])
        self.assertEqual(a.wait(15), 0)
        self.assertEqual(b.wait(15), 0)
        out = b.stdout.read()
        self.assertEqual(out.count("waiting for"), 1, out)
        self.assertIn("all 1 'one' slots busy", out)
        self.assertIn("granted after", out)

    def test_exclusive_waits_for_all_and_blocks_newcomers(self) -> None:
        a = self.start("--tag", "t", "--label", "A", cmd=[PY, "-c", "import time; time.sleep(5)"])
        b = self.start("--tag", "u", "--label", "B", cmd=[PY, "-c", "import time; time.sleep(6)"])
        if not self.wait_for(lambda: self.held("A") and self.held("B")):
            for q in (a, b):
                q.kill()
            self.fail(f"A and B not both held: {self.state()}\nA: {a.stdout.read()}\nB: {b.stdout.read()}")
        x = self.start("--tag", "t", "--exclusive", "--once", "--label", "X",
                       cmd=[PY, "-c", "import time; time.sleep(2)"])
        self.assertTrue(self.wait_for(lambda: any(l.get("pending") for l in self.state())))
        c = self.start("--tag", "t", "--once", "--label", "C", cmd=[PY, "-c", "pass"])
        time.sleep(1)
        self.assertFalse(self.held("C"), "a newcomer got in ahead of a waiting exclusive run")
        self.assertTrue(self.wait_for(lambda: self.held("EXCLUSIVE X"), 10))
        self.assertFalse(self.held("A") or self.held("B"))
        st = self.status()
        self.assertIn("EXCLUSIVE X", st)
        self.assertEqual(x.wait(15), 0)
        self.assertEqual(c.wait(15), 0)
        self.assertIn("waiting for every other lane", x.stdout.read())
        self.assertIn("exclusive run is waiting", c.stdout.read())
        self.assertEqual(self.state(), [])

    def test_exclusive_reserves_whole_budget_for_old_copies(self) -> None:
        x = self.start("--tag", "t", "--exclusive", "--label", "X")
        self.assertTrue(self.wait_for(lambda: self.held("X")))
        lane = self.state()[0]
        sys.path.insert(0, str(LANES.parent))
        import lanes
        total = lanes.ram_total_avail()[0]
        self.assertGreaterEqual(lane["mem"], total * 0.99)
        self.assertTrue(lane["exclusive"])
        x.kill()

    def test_stale_lane_past_until_is_dropped(self) -> None:
        live = os.getpid()   # a live pid, as a reused pid would be
        now = time.time()
        (self.home / "state.json").write_text(json.dumps([
            {"pid": live, "tag": "one", "mem": 1, "vram": 0, "label": "stale", "since": now - 999,
             "until": now - 200},
            {"pid": live, "tag": "x", "mem": 1, "vram": 0, "label": "fresh", "since": now,
             "until": now + 600}]))
        st = self.status()
        self.assertNotIn("stale", st)
        self.assertIn("fresh", st)
        p = self.start("--tag", "one", cmd=[PY, "-c", "pass"])
        self.assertEqual(p.wait(10), 0)

    def test_dead_exclusive_waiter_does_not_block(self) -> None:
        now = time.time()
        (self.home / "state.json").write_text(json.dumps([
            {"pid": os.getpid(), "tag": "exclusive-wait", "mem": 0, "vram": 0,
             "label": "waiting: hung", "since": now - 300, "until": now - 100, "pending": True}]))
        p = self.start("--tag", "t", cmd=[PY, "-c", "pass"])
        self.assertEqual(p.wait(10), 0)

    def check(self, *args: str, vram: str = "8G,3G") -> subprocess.CompletedProcess:
        return subprocess.run([PY, str(LANES), "check", "--mem", "1M", *args],
                              env=dict(self.env, LANES_TEST_VRAM=vram), capture_output=True, text=True)

    def test_vram_floor_check(self) -> None:
        r = self.check("--vram", "1G", "--vram-floor", "4G")      # 3G free < 4G floor
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("LANES-CHECK: WAIT", r.stdout)
        self.assertIn("under the floor", r.stdout)
        r = self.check("--vram", "1G", "--vram-floor", "2G")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "LANES-CHECK: FITS"))
        r = self.check("--vram", "0", "--vram-floor", "4G")       # CPU-only jobs ignore the floor
        self.assertEqual(r.returncode, 0, r.stdout)
        r = self.check("--vram", "4G")                             # plain free-VRAM check still there
        self.assertIn("too low", r.stdout)

    def test_vram_floor_from_config(self) -> None:
        cfg = json.loads((self.home / "config.json").read_text())
        (self.home / "config.json").write_text(json.dumps(dict(cfg, vram_floor="5G")))
        self.assertEqual(self.check("--vram", "1G").returncode, 1)
        self.assertEqual(self.check("--vram", "1G", vram="8G,6G").returncode, 0)
        self.assertEqual(self.check("--vram", "1G", "--vram-floor", "0").returncode, 0)  # flag overrides

    def test_run_waits_under_floor_then_times_out(self) -> None:
        p = subprocess.Popen([PY, str(LANES), "run", "--mem", "1M", "--vram", "1G", "--vram-floor", "4G",
                              "--tag", "t", "--once", "--timeout", "1", "--", PY, "-c", "print('RAN')"],
                             env=dict(self.env, LANES_TEST_VRAM="8G,3G"), stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True)
        self.procs.append(p)
        self.assertEqual(p.wait(15), 75)
        out = p.stdout.read()
        self.assertIn("under the floor", out)
        self.assertNotIn("RAN", out)
        self.assertEqual(self.state(), [])

    @unittest.skipUnless(sys.platform.startswith("linux"), "fake nvidia-smi is a shell script")
    def test_floor_fails_closed_without_gpu_reading(self) -> None:
        bindir = self.home / "bin"
        bindir.mkdir()
        smi = bindir / "nvidia-smi"
        cases = {"missing": None, "exit 1": "exit 1", "N/A": "echo '[N/A], [N/A]'", "empty": "true"}
        for name, body in cases.items():
            if smi.exists():
                smi.unlink()
            if body:
                smi.write_text(f"#!/bin/sh\n{body}\n")
                smi.chmod(0o755)
            env = dict(self.env, PATH=str(bindir))
            env.pop("LANES_TEST_VRAM", None)
            for extra in (["--vram", "1G"], ):
                r = subprocess.run([PY, str(LANES), "check", "--mem", "1M", *extra, "--vram-floor", "4G"],
                                   env=env, capture_output=True, text=True)
                self.assertEqual(r.returncode, 1, f"{name}: {r.stdout}{r.stderr}")
                self.assertIn("can't be read", r.stdout, name)
            # no floor: a GPU-less machine still runs GPU jobs as before
            r = subprocess.run([PY, str(LANES), "check", "--mem", "1M", "--vram", "1G"],
                               env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"{name} without floor: {r.stdout}{r.stderr}")
        # two GPUs: the one with less free memory counts
        smi.write_text("#!/bin/sh\necho '8192, 7000'\necho '8192, 1000'\n")
        r = subprocess.run([PY, str(LANES), "check", "--mem", "1M", "--vram", "1G", "--vram-floor", "4G"],
                           env=dict(self.env, PATH=str(bindir)), capture_output=True, text=True)
        self.assertIn("under the floor", r.stdout)

    def test_exclusive_respects_floor(self) -> None:
        r = self.check("--vram-floor", "4G")   # plain check: no VRAM asked, floor not applied
        self.assertEqual(r.returncode, 0, r.stdout)
        p = subprocess.Popen([PY, str(LANES), "run", "--mem", "1M", "--exclusive", "--vram-floor", "4G",
                              "--tag", "t", "--once", "--timeout", "1", "--", PY, "-c", "print('RAN')"],
                             env=dict(self.env, LANES_TEST_VRAM="8G,3G"), stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True)
        self.procs.append(p)
        self.assertEqual(p.wait(15), 75)
        self.assertIn("under the floor", p.stdout.read())

    def test_fake_vram_needs_test_flag(self) -> None:
        env = dict(self.env, LANES_TEST_VRAM="8G,0.5G")
        env.pop("LANES_TEST")
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import lanes; "
                "print(lanes.vram_total_free() != (8 << 30, 1 << 29))")
        out = subprocess.run([PY, "-c", code, str(LANES.parent)], env=env, capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), "True", out.stderr)

    @unittest.skipUnless(sys.platform.startswith("linux"), "SIGHUP/SIGTERM handling is POSIX")
    def test_hangup_between_grant_and_start(self) -> None:
        import signal
        marker = self.home / "late.pid"
        code = f"import os,time; open(r'{marker}','w').write(str(os.getpid())); time.sleep(30)"
        p = subprocess.Popen([PY, str(LANES), "run", "--mem", "1M", "--tag", "t", "--label", "late",
                              "--", PY, "-c", code],
                             env=dict(self.env, LANES_TEST_GRANT_PAUSE="1.5"), stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True)
        self.procs.append(p)
        self.assertTrue(self.wait_for(lambda: self.held("late")))
        p.send_signal(signal.SIGHUP)      # lane granted, job not started yet
        self.assertEqual(p.wait(15), 130)
        self.assertEqual(self.state(), [])
        if marker.exists():               # it may have started before the signal was let in
            job = int(marker.read_text())
            self.assertTrue(self.wait_for(lambda: not Path(f"/proc/{job}").exists() or
                                        "Z" in Path(f"/proc/{job}/stat").read_text().split()[2], 5),
                            "job orphaned")

    @unittest.skipUnless(sys.platform.startswith("linux"), "nohup is POSIX")
    def test_nohup_ignores_hangup(self) -> None:
        import signal
        p = subprocess.Popen(["nohup", PY, str(LANES), "run", "--mem", "1M", "--tag", "t", "--label", "nh",
                              "--", PY, "-c", "import time; time.sleep(2)"],
                             env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.procs.append(p)
        self.assertTrue(self.wait_for(lambda: self.held("nh")))
        p.send_signal(signal.SIGHUP)
        self.assertEqual(p.wait(15), 0)

    @unittest.skipUnless(sys.platform.startswith("linux"), "SIGHUP/SIGTERM handling is POSIX")
    def test_hangup_kills_job_and_releases(self) -> None:
        import signal
        for sig in (signal.SIGHUP, signal.SIGTERM):
            marker = self.home / f"job{int(sig)}.pid"
            code = f"import os,time; open(r'{marker}','w').write(str(os.getpid())); time.sleep(30)"
            p = self.start("--tag", "t", "--label", f"sig{int(sig)}", cmd=[PY, "-c", code])
            self.assertTrue(self.wait_for(lambda: self.held(f"sig{int(sig)}") and marker.exists()))
            job = int(marker.read_text())
            p.send_signal(sig)
            self.assertEqual(p.wait(15), 130)
            self.assertEqual(self.state(), [], f"lane kept after {sig}")
            self.assertTrue(self.wait_for(lambda: not Path(f"/proc/{job}").exists() or
                                        "Z" in Path(f"/proc/{job}/stat").read_text().split()[2], 5),
                            f"job survived {sig}")

    def test_ssh_pid_subcommand(self) -> None:
        out = subprocess.run([PY, str(LANES), "ssh-pid"], env=self.env, capture_output=True,
                             text=True).stdout.strip()
        self.assertTrue(out.isdigit())


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestLanes)
    result = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(suite)
    if result.wasSuccessful():
        print(f"LANES-TESTS: PASS ({result.testsRun} tests)")
        sys.exit(0)
    print(f"LANES-TESTS: FAIL ({len(result.failures)} failures, {len(result.errors)} errors)")
    sys.exit(1)
