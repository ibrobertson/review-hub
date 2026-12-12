#!/usr/bin/env python3
"""Unit tests for tools/bug_notes.py (stdlib only; no ssh: the local backend
on a temp folder, plus the pure helpers). The remote path is tested by hand
against the engine machine (README "Tool status")."""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import base64
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bug_notes


def make_note(root: Path, nid: str, comment: str, triage: dict | None = None, frames: int = 2) -> None:
    d = root / nid
    (d / "frames").mkdir(parents=True)
    for i in range(frames):
        (d / "frames" / f"f_{i:03d}.png").write_bytes(b"\x89PNG")
    (d / "screenshot.png").write_bytes(b"\x89PNG")
    note = {"id": nid, "created": "2026-12-12T10:00:00", "comment": comment, "status": "open",
            "scene": "res://scenes/main.tscn", "screenshot": "screenshot.png", "state": {"line": {"x": 1}}}
    if triage:
        note["triage"] = triage
    (d / "note.json").write_text(json.dumps(note, indent="  "), encoding="utf-8")
    with open(root / "index.jsonl", "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps({"id": nid, "created": note["created"], "comment": comment, "scene": note["scene"]}) + "\n")


class Helpers(unittest.TestCase):
    def test_user_dir_name(self) -> None:
        pg = '[application]\n\nconfig/name="Fishing"\nconfig/features=PackedStringArray("4.7")\n'
        self.assertEqual(bug_notes.user_dir_name(pg), ("Fishing", False))
        pg2 = pg + 'config/use_custom_user_dir=true\nconfig/custom_user_dir_name="MendRiver"\n'
        self.assertEqual(bug_notes.user_dir_name(pg2), ("MendRiver", True))
        self.assertEqual(bug_notes.user_dir_name('[other]\nconfig/name="X"\n'), ("", False))

    def test_check_id(self) -> None:
        self.assertEqual(bug_notes.check_id("bn-20261206-123109"), "bn-20261206-123109")
        for bad in ("../x", "bn-1/../../y", "bn-1;rm", "x-20261206", "bn-1 2"):
            with self.assertRaises(bug_notes.Failed):
                bug_notes.check_id(bad)

    def test_drop_index_lines_keeps_others(self) -> None:
        text = ('{"id":"bn-1","comment":"a"}\n'
                'not json\n'
                '{"id":"bn-2","comment":"b"}\n\n'
                '{"id":"bn-1","comment":"dup"}\n')
        out, n = bug_notes.drop_index_lines(text, "bn-1")
        self.assertEqual(n, 2)
        self.assertEqual(out, 'not json\n{"id":"bn-2","comment":"b"}\n')
        self.assertEqual(bug_notes.drop_index_lines('{"id":"bn-1"}\n', "bn-1"), ("", 1))

    def test_with_triage_keeps_keys_and_order(self) -> None:
        note = {"id": "bn-1", "comment": "c", "status": "open", "state": {"a": [1, 2]}}
        new = bug_notes.with_triage(note, {"by": "qa", "result": "filed"})
        self.assertEqual(list(new)[:4], ["id", "comment", "status", "state"])
        self.assertEqual(new["triage"]["result"], "filed")
        self.assertNotIn("triage", note)

    def test_is_test_note(self) -> None:
        self.assertTrue(bug_notes.is_test_note("TEST NOTE (WO-021 dry run) ..."))
        for user in ("Test note: the seam fly sinks", "test note for the seam fly", "  TEST NOTE x",
                     "the fish came up onto the bank", "", None, 42, ["TEST NOTE"]):
            self.assertFalse(bug_notes.is_test_note(user), user)

    def test_index_helpers_skip_non_objects(self) -> None:
        text = '[1, 2]\n"bn-1"\n{"id": 5}\n{"id": "bn-1"}\n'
        self.assertEqual(bug_notes.index_ids(text), ["", "", "", "bn-1"])
        out, n = bug_notes.drop_index_lines(text, "bn-1")
        self.assertEqual((out, n), ('[1, 2]\n"bn-1"\n{"id": 5}\n', 1))

    def test_psq(self) -> None:
        self.assertEqual(bug_notes.psq("a'b$c"), "'a''b$c'")

    def test_scp_path(self) -> None:
        be = bug_notes.RemoteBackend("engine-pc", "Fishing", False, None)
        be.dir = r"C:\Users\dev\AppData\Roaming\Godot\app_userdata\Fishing\bug_notes"
        be.home = r"C:\Users\dev"
        self.assertEqual(be.scp_path("bn-1", "note.json"),
                         "engine-pc:AppData/Roaming/Godot/app_userdata/Fishing/bug_notes/bn-1/note.json")
        be.dir = r"D:\notes"
        self.assertEqual(be.scp_path("bn-1"), "engine-pc:/D:/notes/bn-1")


class LocalRoundTrip(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "bug_notes"
        self.root.mkdir()
        make_note(self.root, "bn-20261212-100000", "TEST NOTE delete me")
        make_note(self.root, "bn-20261212-090000", "fly drifts upstream",
                  triage={"by": "qa", "result": "filed", "severity": "S2", "backlog": "ENG-031"})
        self.base = ["--host", "local", "--game", "Fishing", "--notes-dir", str(self.root)]

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_tool(self, *args: str) -> tuple[int, list[str]]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = bug_notes.main([*self.base, *args])
        return rc, buf.getvalue().splitlines()

    def test_list(self) -> None:
        rc, out = self.run_tool("list")
        self.assertEqual(rc, 0)
        self.assertTrue(out[0].startswith("bn-20261212-100000  open   NEW"), out[0])
        self.assertIn("filed", out[1])
        self.assertEqual(out[-1].split(" (")[0], "BUG-NOTES-LIST: OK")
        self.assertIn("2 notes, 1 new", out[-1])
        rc, out = self.run_tool("list", "--new", "--json")
        rows = [json.loads(l) for l in out[:-1]]
        self.assertEqual([r["id"] for r in rows], ["bn-20261212-100000"])
        self.assertEqual(rows[0]["frames"], 2)

    def test_list_warns_on_index_mismatch(self) -> None:
        with open(self.root / "index.jsonl", "a", encoding="utf-8") as f:
            f.write('{"id":"bn-20261212-110000","comment":"gone"}\n')
        rc, out = self.run_tool("list")
        self.assertEqual(rc, 0)
        self.assertTrue(any("bn-20261212-110000 is in index.jsonl but has no folder" in l for l in out))

    def test_list_no_folder(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = bug_notes.main(["--host", "local", "--game", "X", "--notes-dir", str(self.root / "nope"), "list"])
        self.assertEqual(rc, 0)
        self.assertIn("0 notes; no bug_notes folder yet", buf.getvalue())

    def test_fetch(self) -> None:
        dest = Path(self.tmp.name) / "out"
        rc, out = self.run_tool("fetch", "--new", "--out", str(dest))
        self.assertEqual(rc, 0, out)
        self.assertTrue((dest / "bn-20261212-100000" / "frames" / "f_001.png").is_file())
        self.assertFalse((dest / "bn-20261212-090000").exists())
        rc, out = self.run_tool("fetch", "bn-20261212-090000", "--out", str(dest))
        self.assertEqual(rc, 0, out)
        self.assertIn("1 note(s)", out[-1])
        rc, out = self.run_tool("fetch", "bn-20990101-000000", "--out", str(dest))
        self.assertEqual(rc, 1)
        self.assertIn("no such note", out[-1])

    def test_mark_triage_and_fixed(self) -> None:
        nid = "bn-20261212-100000"
        rc, out = self.run_tool("mark", nid, "--result", "cannot-reproduce", "--severity", "S3",
                                "--work-order", "WO-030", "--summary", "dry run", "--date", "2026-12-12")
        self.assertEqual(rc, 0, out)
        note = json.loads((self.root / nid / "note.json").read_text(encoding="utf-8"))
        self.assertEqual(note["triage"], {"by": "qa", "date": "2026-12-12", "work_order": "WO-030",
                                          "result": "cannot-reproduce", "severity": "S3", "summary": "dry run"})
        self.assertEqual(note["status"], "open")
        self.assertEqual(note["state"], {"line": {"x": 1}})
        rc, out = self.run_tool("mark", nid, "--fixed", "--fixed-in", "abc123", "--fix-summary", "clamped")
        self.assertEqual(rc, 0, out)
        note = json.loads((self.root / nid / "note.json").read_text(encoding="utf-8"))
        self.assertEqual((note["status"], note["fixed_in"]), ("fixed", "abc123"))
        self.assertIn("triage", note)

    def test_mark_needs_result(self) -> None:
        rc, out = self.run_tool("mark", "bn-20261212-100000")
        self.assertEqual(rc, 1)
        self.assertIn("--result", out[-1])

    def test_delete_only_test_notes(self) -> None:
        rc, out = self.run_tool("delete", "bn-20261212-090000")
        self.assertEqual(rc, 1)
        self.assertIn("not a test note", out[-1])
        self.assertTrue((self.root / "bn-20261212-090000").is_dir())
        rc, out = self.run_tool("delete", "bn-20261212-100000")
        self.assertEqual(rc, 0, out)
        self.assertFalse((self.root / "bn-20261212-100000").exists())
        idx = (self.root / "index.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("bn-20261212-100000", idx)
        self.assertIn("bn-20261212-090000", idx)
        self.assertIn("1 note(s) left", out[-1])
        rc, out = self.run_tool("delete", "bn-20261212-100000")
        self.assertEqual(rc, 1)

    def test_bad_id_is_refused(self) -> None:
        rc, out = self.run_tool("delete", "../bug_notes")
        self.assertEqual(rc, 1)
        self.assertIn("not a bug note id", out[-1])


class OddNotes(unittest.TestCase):
    """Malformed note.json / index lines end with a verdict, never a traceback."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "bug_notes"
        self.root.mkdir()
        self.base = ["--host", "local", "--game", "Fishing", "--notes-dir", str(self.root)]

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_tool(self, *args: str) -> tuple[int, list[str]]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = bug_notes.main([*self.base, *args])
        return rc, buf.getvalue().splitlines()

    def odd(self, nid: str, content: object, index_line: str | None = None) -> None:
        (self.root / nid).mkdir()
        (self.root / nid / "note.json").write_text(json.dumps(content), encoding="utf-8")
        with open(self.root / "index.jsonl", "a", encoding="utf-8") as f:
            f.write((index_line if index_line is not None else json.dumps({"id": nid})) + "\n")

    def test_list_note_json_list_and_odd_types(self) -> None:
        self.odd("bn-20261212-000001", ["TEST NOTE"], index_line="[1]")
        self.odd("bn-20261212-000002", {"comment": 7, "status": ["open"], "triage": "filed", "created": None})
        rc, out = self.run_tool("list")
        self.assertEqual(rc, 0, out)
        self.assertTrue(any("not a JSON object" in l for l in out), out)
        self.assertTrue(out[-1].startswith("BUG-NOTES-LIST: OK"), out)
        rc, out = self.run_tool("list", "--json")
        self.assertEqual(rc, 0, out)

    def test_mark_and_delete_refuse_non_object(self) -> None:
        self.odd("bn-20261212-000001", ["TEST NOTE"])
        rc, out = self.run_tool("mark", "bn-20261212-000001", "--result", "filed")
        self.assertEqual(rc, 1)
        self.assertIn("not a JSON object", out[-1])
        rc, out = self.run_tool("delete", "bn-20261212-000001")
        self.assertEqual(rc, 1)
        self.assertIn("not a test note", out[-1])
        self.assertTrue((self.root / "bn-20261212-000001").is_dir())

    def test_delete_refuses_non_string_comment(self) -> None:
        self.odd("bn-20261212-000003", {"comment": ["TEST NOTE"]})
        rc, out = self.run_tool("delete", "bn-20261212-000003")
        self.assertEqual(rc, 1)
        self.assertIn("not a test note", out[-1])

    def test_delete_refuses_lowercase_test_note(self) -> None:
        self.odd("bn-20261212-000004", {"comment": "Test note: the seam fly sinks"})
        rc, out = self.run_tool("delete", "bn-20261212-000004")
        self.assertEqual(rc, 1)
        self.assertTrue((self.root / "bn-20261212-000004").is_dir())

    def test_mark_fixed_rejects_triage_options(self) -> None:
        self.odd("bn-20261212-000005", {"comment": "c", "status": "open"})
        rc, out = self.run_tool("mark", "bn-20261212-000005", "--fixed", "--fixed-in", "abc",
                                "--fix-summary", "s", "--result", "filed")
        self.assertEqual(rc, 1)
        self.assertIn("can't be combined with --result", out[-1])
        rc, out = self.run_tool("mark", "bn-20261212-000005", "--result", "filed", "--fixed-in", "abc")
        self.assertEqual(rc, 1)
        note = json.loads((self.root / "bn-20261212-000005" / "note.json").read_text(encoding="utf-8"))
        self.assertEqual(note, {"comment": "c", "status": "open"})

    def test_local_write_failure_leaves_no_temp(self) -> None:
        self.odd("bn-20261212-000006", {"comment": "c"})
        with mock.patch.object(bug_notes.os, "replace", side_effect=PermissionError("locked")):
            rc, out = self.run_tool("mark", "bn-20261212-000006", "--result", "filed")
        self.assertEqual(rc, 1)
        self.assertTrue(out[-1].startswith("BUG-NOTES-MARK: FAIL (PermissionError"), out)
        self.assertEqual(sorted(p.name for p in (self.root / "bn-20261212-000006").iterdir()), ["note.json"])


class _Run:
    """Fake subprocess.run for RemoteBackend: answers in order."""

    def __init__(self, *answers: tuple[int, str]) -> None:
        self.answers = list(answers)
        self.calls = 0

    def __call__(self, cmd, **kw):
        self.calls += 1
        rc, out = self.answers.pop(0)
        return subprocess.CompletedProcess(cmd, rc, out.encode(), b"")


def b64(obj: object) -> str:
    return base64.b64encode(json.dumps(obj).encode()).decode()


DIRLINE = "DIR\tC:\\Users\\R\\AppData\\Roaming\\Godot\\app_userdata\\Fishing\\bug_notes\tC:\\Users\\R\n"


class RemoteVerdicts(unittest.TestCase):
    """RemoteBackend with a fake ssh: what each verdict claims."""

    def run_tool(self, fake: _Run, *args: str) -> tuple[int, list[str]]:
        buf = io.StringIO()
        with mock.patch.object(bug_notes.subprocess, "run", fake), contextlib.redirect_stdout(buf):
            rc = bug_notes.main(["--host", "fakehost", "--game", "Fishing", *args])
        return rc, buf.getvalue().splitlines()

    def test_precheck_failure_says_nothing_changed(self) -> None:
        rc, out = self.run_tool(_Run((255, "")), "delete", "bn-20261212-010101")
        self.assertEqual(rc, 2)
        self.assertIn("unreachable over ssh; nothing was changed", out[-1])

    def test_drop_during_delete_says_state_unknown(self) -> None:
        note = {"id": "bn-20261212-010101", "comment": "TEST NOTE x"}
        fake = _Run((0, ""), (0, DIRLINE + "NOTE\t" + b64(note) + "\n"), (255, ""))
        rc, out = self.run_tool(fake, "delete", "bn-20261212-010101")
        self.assertEqual(rc, 2)
        self.assertTrue(out[-1].startswith("BUG-NOTES-DELETE: UNVERIFIED"), out)
        self.assertIn("may or may not have happened", out[-1])
        self.assertNotIn("nothing was changed", out[-1])

    def test_drop_during_read_says_nothing_changed(self) -> None:
        rc, out = self.run_tool(_Run((0, ""), (255, "")), "mark", "bn-20261212-010101", "--result", "filed")
        self.assertEqual(rc, 2)
        self.assertIn("dropped; nothing was changed", out[-1])

    def test_garbled_listing_is_a_fail_verdict(self) -> None:
        fake = _Run((0, ""), (0, DIRLINE + "INDEX\t@@not base64@@\nNOTE\tbn-1\tx\t-\nEND\n"))
        rc, out = self.run_tool(fake, "list")
        self.assertEqual(rc, 1)
        self.assertTrue(out[-1].startswith("BUG-NOTES-LIST: FAIL (garbled listing"), out)

    def test_garbled_note_is_a_fail_verdict(self) -> None:
        fake = _Run((0, ""), (0, DIRLINE + "NOTE\t%%%\n"))
        rc, out = self.run_tool(fake, "delete", "bn-20261212-010101")
        self.assertEqual(rc, 1)
        self.assertTrue(out[-1].startswith("BUG-NOTES-DELETE: FAIL (garbled answer"), out)

    def test_ps_script_has_no_console_encoding_and_cleans_up_on_move_failure(self) -> None:
        seen = []

        def fake(cmd, **kw):
            seen.append(cmd)
            if len(seen) == 1:      # pre-check
                return subprocess.CompletedProcess(cmd, 0, b"", b"")
            if cmd[0] == "scp":
                return subprocess.CompletedProcess(cmd, 0, b"", b"")
            if len(seen) == 2:      # read_note
                return subprocess.CompletedProcess(cmd, 0, (DIRLINE + "NOTE\t" + b64({"comment": "c"})).encode(), b"")
            return subprocess.CompletedProcess(cmd, 1, b"", b"Move-Item: access denied")
        buf = io.StringIO()
        with mock.patch.object(bug_notes.subprocess, "run", fake), contextlib.redirect_stdout(buf):
            rc = bug_notes.main(["--host", "fakehost", "--game", "Fishing", "mark", "bn-20261212-010101", "--result", "filed"])
        self.assertEqual(rc, 1)
        scripts = [base64.b64decode(c[-1].split("-EncodedCommand ")[1].split(";")[0]).decode("utf-16-le")
                   for c in seen if c[0] == "ssh" and "-EncodedCommand" in c[-1]]
        self.assertTrue(scripts)
        self.assertFalse(any("OutputEncoding" in s for s in scripts))
        self.assertIn("Remove-Item -LiteralPath ($n + '.new')", scripts[-1])


class Unreachable(unittest.TestCase):
    def test_unreachable_is_unverified(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = bug_notes.main(["--host", "no-such-host.invalid", "--game", "Fishing", "list"])
        self.assertEqual(rc, 2)
        self.assertTrue(buf.getvalue().splitlines()[-1].startswith("BUG-NOTES-LIST: UNVERIFIED"))


if __name__ == "__main__":
    unittest.main()
