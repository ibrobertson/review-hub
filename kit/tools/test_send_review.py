#!/usr/bin/env python3
"""Unit tests for tools/send_review.py (stdlib only; zero network calls)."""
from __future__ import annotations

import contextlib
import email
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import send_review


class _FakeHubResponse:
    def __init__(self, payload: dict) -> None:
        self._body = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeHubResponse:
        return self

    def __exit__(self, *args) -> None:
        return None


def _parse_multipart(body: bytes, content_type: str) -> tuple[dict, list[tuple[str, str, bytes]]]:
    """Parse multipart/form-data produced by send_review._encode_multipart."""
    raw = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + body
    msg = email.message_from_bytes(raw)
    fields: dict[str, str] = {}
    files: list[tuple[str, str, bytes]] = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        name = part.get_param("name", header="content-disposition")
        filename = part.get_filename()
        payload = part.get_payload(decode=True) or b""
        if filename is not None:
            files.append((name or "", filename, payload))
        elif name is not None:
            fields[name] = payload.decode("utf-8")
    return fields, files


def _make_clean_env(tmp: Path) -> dict[str, str]:
    """Return an isolated env so ~/.config/claude-gamedev-kit/hosts.env is ignored."""
    env = os.environ.copy()
    env["XDG_CONFIG_HOME"] = str(tmp / "empty-xdg")
    env.pop("REVIEW_HUB_URL", None)
    env.pop("REVIEW_HOST", None)
    env.pop("REVIEW_DIR", None)
    env.pop("REVIEW_ARCHIVE", None)
    return env


class TestSplitCaptionSpec(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_plain_existing_file(self) -> None:
        img = self.tmp / "shot.png"
        img.write_bytes(b"png")
        path, cap, has_cap = send_review.split_caption_spec(str(img))
        self.assertEqual((path, cap, has_cap), (str(img), "", False))

    def test_existing_file_with_caption_and_colons(self) -> None:
        img = self.tmp / "shot.png"
        img.write_bytes(b"png")
        spec = f"{img}:Round 2: backlit: warm"
        path, cap, has_cap = send_review.split_caption_spec(spec)
        self.assertEqual((path, cap, has_cap), (str(img), "Round 2: backlit: warm", True))

    def test_existing_filename_with_colon_verbatim_and_captioned(self) -> None:
        weird = self.tmp / "log_12:30.txt"
        weird.write_text("hello", encoding="utf-8")
        self.assertEqual(
            send_review.split_caption_spec(str(weird)),
            (str(weird), "", False),
        )
        self.assertEqual(
            send_review.split_caption_spec(f"{weird}:My note: ok"),
            (str(weird), "My note: ok", True),
        )

    def test_parent_directory_with_colon(self) -> None:
        sub = self.tmp / "round:2"
        sub.mkdir()
        img = sub / "shot.png"
        img.write_bytes(b"png")
        spec = f"{img}:Hero angle"
        self.assertEqual(
            send_review.split_caption_spec(spec),
            (str(img), "Hero angle", True),
        )

    def test_missing_media_file_with_caption(self) -> None:
        spec = str(self.tmp / "missing.png") + ":Hero angle"
        path, cap, has_cap = send_review.split_caption_spec(spec)
        self.assertEqual((path, cap, has_cap), (str(self.tmp / "missing.png"), "Hero angle", True))

        vid_spec = str(self.tmp / "missing.MP4") + ":Walk cycle"
        self.assertEqual(
            send_review.split_caption_spec(vid_spec),
            (str(self.tmp / "missing.MP4"), "Walk cycle", True),
        )

    def test_missing_timestamp_non_media_file_not_split(self) -> None:
        spec = str(self.tmp / "log_12:30:00.txt")
        self.assertEqual(send_review.split_caption_spec(spec), (spec, "", False))

    def test_missing_non_media_caption_mentioning_png_not_mis_split(self) -> None:
        spec = str(self.tmp / "missing_doc.txt") + ":compare with hero.png: v2"
        self.assertEqual(send_review.split_caption_spec(spec), (spec, "", False))

    def test_windows_drive_paths_plain_and_captioned(self) -> None:
        # Even if a file named "C" existed in cwd, Windows drive letter must not split.
        old_cwd = Path.cwd()
        try:
            os.chdir(self.tmp)
            (self.tmp / "C").write_text("decoy", encoding="utf-8")
            plain_win = r"C:\Users\dev\tex_albedo.png"
            self.assertEqual(send_review.split_caption_spec(plain_win), (plain_win, "", False))
            plain_win_slash = "D:/art/budget.json"
            self.assertEqual(send_review.split_caption_spec(plain_win_slash), (plain_win_slash, "", False))
            self.assertEqual(send_review.split_caption_spec("C:"), ("C:", "", False))

            cap_win = r"C:\Users\dev\shot.png:Hero: warm"
            self.assertEqual(
                send_review.split_caption_spec(cap_win),
                (r"C:\Users\dev\shot.png", "Hero: warm", True),
            )
            cap_win_vid = "D:/art/clip.mp4:Walk: 60fps"
            self.assertEqual(
                send_review.split_caption_spec(cap_win_vid),
                ("D:/art/clip.mp4", "Walk: 60fps", True),
            )
        finally:
            os.chdir(old_cwd)

    def test_directory_not_treated_as_captioned_file(self) -> None:
        d = self.tmp / "folder"
        d.mkdir()
        spec = f"{d}:not_a_caption"
        self.assertEqual(send_review.split_caption_spec(spec), (spec, "", False))

    def test_empty_string_directory_and_symlink_dir_not_split(self) -> None:
        self.assertEqual(send_review.split_caption_spec(""), ("", "", False))
        d = self.tmp / "adir"
        d.mkdir()
        sym = self.tmp / "symdir"
        sym.symlink_to(d)
        self.assertEqual(send_review.split_caption_spec(str(d)), (str(d), "", False))
        self.assertEqual(send_review.split_caption_spec(str(sym)), (str(sym), "", False))

    def test_missing_media_in_parent_dir_with_colon(self) -> None:
        self.assertEqual(
            send_review.split_caption_spec("round:2/missing.png:Hero"),
            ("round:2/missing.png", "Hero", True),
        )
        self.assertEqual(
            send_review.split_caption_spec("round:2/missing.png:A/B comparison"),
            ("round:2/missing.png", "A/B comparison", True),
        )
        self.assertEqual(
            send_review.split_caption_spec("a:b/c:d/missing.mp4:Walk: 60fps"),
            ("a:b/c:d/missing.mp4", "Walk: 60fps", True),
        )
        self.assertEqual(
            send_review.split_caption_spec(r"C:\dir:1\missing.png:Hero: warm"),
            (r"C:\dir:1\missing.png", "Hero: warm", True),
        )
        bad = "dir:1/missing_doc.txt:compare with hero.png: v2"
        self.assertEqual(send_review.split_caption_spec(bad), (bad, "", False))


class TestAttachParsing(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.f1 = self.tmp / "script.py"
        self.f2 = self.tmp / "budget.json"
        self.doc = self.tmp / "notes.md"
        self.tex1 = self.tmp / "albedo.png"
        self.tex2 = self.tmp / "normal.png"
        self.img1 = self.tmp / "shot1.png"
        self.img2 = self.tmp / "shot2.png"
        self.clip = self.tmp / "walk.mp4"
        for f in (self.f1, self.f2, self.doc, self.tex1, self.tex2, self.img1, self.img2, self.clip):
            f.write_bytes(b"data")
        self._env_patch = mock.patch.dict(os.environ, _make_clean_env(self.tmp), clear=True)
        self._env_patch.start()

    def tearDown(self) -> None:
        self._env_patch.stop()
        self._tmp.cleanup()

    def _base(self, *extra: str) -> list[str]:
        return ["--game", "Mend River", "--dept", "art", "--topic", "Test topic", *extra]

    def _parse_expect_error(self, argv: list[str]) -> str:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                send_review.parse_args(argv)
        self.assertEqual(ctx.exception.code, 2)
        return err.getvalue()

    def test_repeated_attach_before_captioned_images(self) -> None:
        argv = self._base(
            "--attach", str(self.f1),
            "--attach", str(self.f2),
            f"{self.img1}:Hero: warm",
            f"{self.img2}:Backlit",
        )
        a = send_review.parse_args(argv)
        self.assertEqual(a.attach, [str(self.f1), str(self.f2)])
        self.assertEqual(a.files, [f"{self.img1}:Hero: warm", f"{self.img2}:Backlit"])

    def test_repeated_attach_before_captioned_then_uncaptioned_image(self) -> None:
        argv = self._base(
            "--attach", str(self.f1),
            "--attach", str(self.f2),
            f"{self.img1}:Hero",
            str(self.img2),
        )
        a = send_review.parse_args(argv)
        self.assertEqual(a.attach, [str(self.f1), str(self.f2)])
        self.assertEqual(a.files, [f"{self.img1}:Hero", str(self.img2)])

    def test_legacy_attach_after_captioned_images(self) -> None:
        argv = self._base(
            f"{self.img1}:Hero",
            f"{self.clip}:Walk cycle",
            "--attach", str(self.f1), str(self.f2),
        )
        a = send_review.parse_args(argv)
        self.assertEqual(a.files, [f"{self.img1}:Hero", f"{self.clip}:Walk cycle"])
        self.assertEqual(a.attach, [str(self.f1), str(self.f2)])

    def test_legacy_attach_png_textures_after_images_allowed(self) -> None:
        argv = self._base(
            f"{self.img1}:Render",
            "--attach", str(self.tex1), str(self.tex2),
        )
        a = send_review.parse_args(argv)
        self.assertEqual(a.files, [f"{self.img1}:Render"])
        self.assertEqual(a.attach, [str(self.tex1), str(self.tex2)])

    def test_legacy_attach_before_flag_then_images(self) -> None:
        argv = self._base(
            "--attach", str(self.f1), str(self.f2),
            "--note", "Check silhouettes",
            f"{self.img1}:Hero",
            str(self.img2),
        )
        a = send_review.parse_args(argv)
        self.assertEqual(a.attach, [str(self.f1), str(self.f2)])
        self.assertEqual(a.files, [f"{self.img1}:Hero", str(self.img2)])

    def test_legacy_attach_immediately_before_captioned_image_rescues_cleanly(self) -> None:
        argv = self._base(
            "--attach", str(self.f1),
            f"{self.img1}:Hero view",
            f"{self.img2}:Side view",
        )
        a = send_review.parse_args(argv)
        self.assertEqual(a.attach, [str(self.f1)])
        self.assertEqual(a.files, [f"{self.img1}:Hero view", f"{self.img2}:Side view"])

    def test_legacy_multi_attach_immediately_before_captioned_image_rescues_cleanly(self) -> None:
        argv = self._base(
            "--attach", str(self.f1), str(self.f2),
            f"{self.img1}:Hero view",
            str(self.img2),
        )
        a = send_review.parse_args(argv)
        self.assertEqual(a.attach, [str(self.f1), str(self.f2)])
        self.assertEqual(a.files, [f"{self.img1}:Hero view", str(self.img2)])

    def test_attach_starting_with_captioned_image_fails_loudly(self) -> None:
        msg = self._parse_expect_error(self._base("--attach", f"{self.img1}:Hero"))
        self.assertIn("captioned review file", msg)
        self.assertIn("--attach", msg)

    def test_second_attach_starting_with_captioned_image_fails_loudly(self) -> None:
        msg = self._parse_expect_error(
            self._base("--attach", str(self.f1), "--attach", f"{self.img1}:Hero")
        )
        self.assertIn("captioned review file", msg)

    def test_attach_with_no_args_fails_loudly(self) -> None:
        msg = self._parse_expect_error(self._base("--attach", "--note", "oops", f"{self.img1}:Hero"))
        self.assertIn("--attach", msg)

    def test_uncaptioned_image_swallowed_by_attach_fails_loudly_even_in_hub_mode(self) -> None:
        msg1 = self._parse_expect_error(
            self._base("--hub", "http://hub.test", "--attach", str(self.f1), str(self.img1))
        )
        self.assertIn("consumed media file", msg1)

        msg2 = self._parse_expect_error(
            self._base(
                "--hub", "http://hub.test",
                "--attach", str(self.f1),
                "--attach", str(self.f2),
                str(self.img1),
                str(self.img2),
            )
        )
        self.assertIn("consumed media file", msg2)

    def test_double_dash_and_equals_form_with_uncaptioned_images(self) -> None:
        a1 = send_review.parse_args(
            self._base("--attach", str(self.f1), "--", str(self.img1), str(self.img2))
        )
        self.assertEqual(a1.attach, [str(self.f1)])
        self.assertEqual(a1.files, [str(self.img1), str(self.img2)])

        a2 = send_review.parse_args(
            self._base(f"--attach={self.f1}", f"--attach={self.f2}", str(self.img1), str(self.img2))
        )
        self.assertEqual(a2.attach, [str(self.f1), str(self.f2)])
        self.assertEqual(a2.files, [str(self.img1), str(self.img2)])

    def test_windows_drive_paths_in_attach_and_captioned_image(self) -> None:
        argv = self._base(
            "--attach", r"C:\Users\art\tex.png",
            r"C:\Users\art\shot.png:Hero: warm",
        )
        a = send_review.parse_args(argv)
        self.assertEqual(a.attach, [r"C:\Users\art\tex.png"])
        self.assertEqual(a.files, [r"C:\Users\art\shot.png:Hero: warm"])

    def test_text_only_hub_review_with_doc_attach_and_no_images(self) -> None:
        argv = self._base("--hub", "http://hub.test", "--attach", str(self.doc))
        a = send_review.parse_args(argv)
        self.assertEqual(a.files, [])
        self.assertEqual(a.attach, [str(self.doc)])

        argv2 = self._base("--hub", "http://hub.test", "--attach", str(self.doc), str(self.f2))
        a2 = send_review.parse_args(argv2)
        self.assertEqual(a2.files, [])
        self.assertEqual(a2.attach, [str(self.doc), str(self.f2)])

    def test_text_only_hub_review_attach_leading_image_and_non_media_allowed(self) -> None:
        # First attachment is a texture PNG, trailing attachment is non-media JSON -> allowed
        argv = self._base("--hub", "http://hub.test", "--attach", str(self.tex1), str(self.f2))
        a = send_review.parse_args(argv)
        self.assertEqual(a.files, [])
        self.assertEqual(a.attach, [str(self.tex1), str(self.f2)])

        # Trailing uncaptioned image after texture PNG -> still fails loudly
        msg = self._parse_expect_error(
            self._base("--hub", "http://hub.test", "--attach", str(self.tex1), str(self.img1))
        )
        self.assertIn("consumed media file", msg)

    def test_interleaved_attach_and_positional_files_preserve_cli_order(self) -> None:
        # Rescued file BEFORE --note must stay BEFORE positional file AFTER --note
        argv1 = self._base(
            "--attach", str(self.f1),
            f"{self.img1}:1",
            "--note", "compare order",
            f"{self.img2}:2",
        )
        a1 = send_review.parse_args(argv1)
        self.assertEqual(a1.attach, [str(self.f1)])
        self.assertEqual(a1.files, [f"{self.img1}:1", f"{self.img2}:2"])

        # Positional file BEFORE --attach must stay BEFORE rescued file AFTER --attach
        argv2 = self._base(
            f"{self.img1}:1",
            "--attach", str(self.f1),
            f"{self.img2}:2",
        )
        a2 = send_review.parse_args(argv2)
        self.assertEqual(a2.attach, [str(self.f1)])
        self.assertEqual(a2.files, [f"{self.img1}:1", f"{self.img2}:2"])

        # Multiple interleaved --attach rescues + trailing positional file
        argv3 = self._base(
            "--attach", str(self.f1), f"{self.img1}:1",
            "--attach", str(self.f2), f"{self.clip}:2",
            "--note", "three items",
            f"{self.img2}:3",
        )
        a3 = send_review.parse_args(argv3)
        self.assertEqual(a3.attach, [str(self.f1), str(self.f2)])
        self.assertEqual(a3.files, [f"{self.img1}:1", f"{self.clip}:2", f"{self.img2}:3"])


class TestEndToEndNoNetwork(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.f1 = self.tmp / "grass.py"
        self.f2 = self.tmp / "budget.json"
        self.doc = self.tmp / "design.md"
        self.img1 = self.tmp / "hero.png"
        self.img2 = self.tmp / "backlit.png"
        self.f1.write_text("# blender script\n", encoding="utf-8")
        self.f2.write_text(json.dumps({"tris": 420}) + "\n", encoding="utf-8")
        self.doc.write_text("# Design notes\n", encoding="utf-8")
        # Minimal valid 1x1 PNG bytes (redline_source gracefully handles or skips PIL)
        png_1x1 = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
            b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        self.img1.write_bytes(png_1x1)
        self.img2.write_bytes(png_1x1)
        self._env_patch = mock.patch.dict(os.environ, _make_clean_env(self.tmp), clear=True)
        self._env_patch.start()

    def tearDown(self) -> None:
        self._env_patch.stop()
        self._tmp.cleanup()

    def test_hub_upload_subject_captions(self) -> None:
        captured: list[dict] = []

        def fake_urlopen(req, timeout=60):
            fields, _files = _parse_multipart(req.data, req.get_header("Content-type"))
            captured.append(json.loads(fields["metadata"]))
            return _FakeHubResponse({"review": {"id": "2026-12-12-1400-fins"}, "url": "/?project=mend-river&review=x"})

        with mock.patch.object(send_review.urllib.request, "urlopen", side_effect=fake_urlopen):
            with contextlib.redirect_stdout(io.StringIO()):
                rc = send_review.main([
                    "--game", "Mend River", "--dept", "art", "--topic", "Fins",
                    "--hub", "http://hub.test", "--archive", str(self.tmp / "archive"),
                    f"{self.img1}:Trout fins > side",
                    f"{self.img2}:Before > after shot",
                ])
        self.assertEqual(rc, 0)
        meta = captured[0]
        self.assertEqual(meta["subjects"], {"hero.png": "Trout fins", "backlit.png": "Before"})
        self.assertEqual(meta["captions"], {"hero.png": "side", "backlit.png": "after shot"})

    def test_split_subject(self) -> None:
        self.assertEqual(send_review.split_subject("Trout fins > side"), ("Trout fins", "side"))
        self.assertEqual(send_review.split_subject("a>b no spaces"), ("", "a>b no spaces"))
        self.assertEqual(send_review.split_subject(" > only caption"), ("", "only caption"))
        self.assertEqual(send_review.split_subject("A > B > C"), ("A", "B > C"))

    def test_hub_upload_repeated_attach_before_images(self) -> None:
        captured: list[tuple[str, dict, list[tuple[str, str, bytes]]]] = []

        def fake_urlopen(req, timeout=60):
            fields, files = _parse_multipart(req.data, req.get_header("Content-type"))
            captured.append((req.full_url, json.loads(fields["metadata"]), files))
            return _FakeHubResponse({"review": {"id": "2026-12-09-1400-test"}, "url": "/?project=mend-river&review=2026-12-09-1400-test"})

        arch = self.tmp / "archive"
        out = io.StringIO()
        with mock.patch.object(send_review.urllib.request, "urlopen", side_effect=fake_urlopen):
            with contextlib.redirect_stdout(out):
                rc = send_review.main([
                    "--game", "Mend River",
                    "--dept", "art",
                    "--topic", "Grass round 2",
                    "--hub", "http://hub.test",
                    "--archive", str(arch),
                    "--attach", str(self.f1),
                    "--attach", str(self.f2),
                    f"{self.img1}:Hero: morning",
                    f"{self.img2}:Backlit",
                ])
        self.assertEqual(rc, 0)
        self.assertEqual(len(captured), 1)
        url, meta, files = captured[0]
        self.assertEqual(url, "http://hub.test/api/reviews")
        self.assertEqual(meta["captions"], {"hero.png": "Hero: morning", "backlit.png": "Backlit"})
        self.assertEqual(
            [(field, fname) for field, fname, _ in files],
            [
                ("files", "hero.png"),
                ("files", "backlit.png"),
                ("attachments", "grass.py"),
                ("attachments", "budget.json"),
            ],
        )
        snap = arch / "2026-12-09-1400-test"
        self.assertTrue((snap / "hero.png").is_file())
        self.assertTrue((snap / "backlit.png").is_file())
        self.assertTrue((snap / "files" / "grass.py").is_file())
        self.assertTrue((snap / "files" / "budget.json").is_file())
        rev_meta = json.loads((snap / "review.json").read_text(encoding="utf-8"))
        self.assertEqual(rev_meta["images"], 2)

    def test_hub_upload_text_only_with_doc_attach_no_images(self) -> None:
        captured: list[tuple[dict, list[tuple[str, str, bytes]]]] = []

        def fake_urlopen(req, timeout=60):
            fields, files = _parse_multipart(req.data, req.get_header("Content-type"))
            captured.append((json.loads(fields["metadata"]), files))
            return _FakeHubResponse({"review": {"id": "2026-12-09-1401-doc"}, "url": "/?project=mend-river&review=2026-12-09-1401-doc"})

        arch = self.tmp / "archive-doc"
        out = io.StringIO()
        with mock.patch.object(send_review.urllib.request, "urlopen", side_effect=fake_urlopen):
            with contextlib.redirect_stdout(out):
                rc = send_review.main([
                    "--game", "Mend River",
                    "--dept", "systems",
                    "--topic", "Design doc review",
                    "--note", "Please review design.md",
                    "--hub", "http://hub.test",
                    "--archive", str(arch),
                    "--attach", str(self.doc),
                ])
        self.assertEqual(rc, 0)
        self.assertEqual(len(captured), 1)
        meta, files = captured[0]
        self.assertEqual(meta["captions"], {})
        self.assertEqual([(field, fname) for field, fname, _ in files], [("attachments", "design.md")])
        self.assertTrue((arch / "2026-12-09-1401-doc" / "files" / "design.md").is_file())

    def test_missing_attachment_fails_loudly_without_network(self) -> None:
        missing = self.tmp / "does_not_exist.txt"
        with mock.patch.object(send_review.urllib.request, "urlopen") as mocked_open:
            with self.assertRaises(SystemExit) as ctx:
                send_review.main([
                    "--game", "Mend River",
                    "--dept", "art",
                    "--topic", "Missing attach",
                    "--hub", "http://hub.test",
                    "--archive", str(self.tmp / "arch"),
                    "--attach", str(missing),
                    f"{self.img1}:Hero",
                ])
        mocked_open.assert_not_called()
        self.assertIn("missing attachment", str(ctx.exception))
        self.assertIn("does_not_exist.txt", str(ctx.exception))

    def test_missing_captioned_image_after_attach_reports_missing_file_not_attachment(self) -> None:
        missing_img = self.tmp / "nope.png"
        with mock.patch.object(send_review.urllib.request, "urlopen") as mocked_open:
            with self.assertRaises(SystemExit) as ctx:
                send_review.main([
                    "--game", "Mend River",
                    "--dept", "art",
                    "--topic", "Missing image",
                    "--hub", "http://hub.test",
                    "--archive", str(self.tmp / "arch"),
                    "--attach", str(self.f1),
                    f"{missing_img}:Hero",
                ])
        mocked_open.assert_not_called()
        self.assertIn("missing file", str(ctx.exception))
        self.assertIn("nope.png", str(ctx.exception))

    def test_local_static_mode_legacy_attach_at_end_and_repeated_before(self) -> None:
        review_root = self.tmp / "Review"
        arch_root = self.tmp / "archive-static"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc1 = send_review.main([
                "--game", "Mend River",
                "--dept", "art",
                "--topic", "Static legacy",
                "--host", "local",
                "--hub", "",
                "--dir", str(review_root),
                "--archive", str(arch_root),
                f"{self.img1}:Hero",
                "--attach", str(self.f1), str(self.f2),
            ])
        self.assertEqual(rc1, 0)
        game_dir = review_root / "mend-river"
        folders1 = [d for d in game_dir.iterdir() if d.is_dir() and d.name.endswith("-static-legacy")]
        self.assertEqual(len(folders1), 1)
        fdir = folders1[0]
        self.assertTrue((fdir / "hero.png").is_file())
        self.assertTrue((fdir / "files" / "grass.py").is_file())
        self.assertTrue((fdir / "files" / "budget.json").is_file())
        meta1 = json.loads((fdir / "review.json").read_text(encoding="utf-8"))
        self.assertEqual(meta1["images"], 1)

        out2 = io.StringIO()
        with contextlib.redirect_stdout(out2):
            rc2 = send_review.main([
                "--game", "Mend River",
                "--dept", "art",
                "--topic", "Static repeated",
                "--host", "local",
                "--hub", "",
                "--dir", str(review_root),
                "--archive", str(arch_root),
                "--attach", str(self.f1),
                "--attach", str(self.f2),
                f"{self.img1}:Hero",
                f"{self.img2}:Backlit",
            ])
        self.assertEqual(rc2, 0)
        folders2 = [d for d in game_dir.iterdir() if d.is_dir() and d.name.endswith("-static-repeated")]
        self.assertEqual(len(folders2), 1)
        fdir2 = folders2[0]
        self.assertTrue((fdir2 / "hero.png").is_file())
        self.assertTrue((fdir2 / "backlit.png").is_file())
        self.assertTrue((fdir2 / "files" / "grass.py").is_file())
        self.assertTrue((fdir2 / "files" / "budget.json").is_file())
        meta2 = json.loads((fdir2 / "review.json").read_text(encoding="utf-8"))
        self.assertEqual(meta2["images"], 2)

    def test_directory_symlink_dir_and_empty_path_exit_cleanly(self) -> None:
        d = self.tmp / "some_dir"
        d.mkdir()
        sym = self.tmp / "sym_dir"
        sym.symlink_to(d)

        cases = [
            # Directory / symlink-to-dir / empty string in positional files
            (["--hub", "http://hub.test", str(d)], "not a file"),
            (["--hub", "http://hub.test", str(sym)], "not a file"),
            (["--hub", "http://hub.test", ""], "missing file"),
            # Directory / symlink-to-dir / empty string in --attach
            (["--hub", "http://hub.test", "--attach", str(d), f"{self.img1}:Hero"], "attachment is not a file"),
            (["--hub", "http://hub.test", "--attach", str(sym), f"{self.img1}:Hero"], "attachment is not a file"),
            (["--hub", "http://hub.test", "--attach", "", f"{self.img1}:Hero"], "missing attachment"),
        ]
        for extra, expected in cases:
            with self.subTest(extra=extra):
                with mock.patch.object(send_review.urllib.request, "urlopen") as mocked_open:
                    with self.assertRaises(SystemExit) as ctx:
                        send_review.main([
                            "--game", "Mend River",
                            "--dept", "art",
                            "--topic", "Bad path",
                            "--archive", str(self.tmp / "arch-bad"),
                            *extra,
                        ])
                mocked_open.assert_not_called()
                self.assertIn(expected, str(ctx.exception))

    def test_duplicate_attachment_basenames_disambiguated_in_hub_and_static_modes(self) -> None:
        lod0 = self.tmp / "lod0"
        lod1 = self.tmp / "lod1"
        other_lod1 = self.tmp / "other" / "lod1"
        lod0.mkdir()
        lod1.mkdir()
        other_lod1.mkdir(parents=True)
        b0 = lod0 / "budget.json"
        b1 = lod1 / "budget.json"
        b2 = other_lod1 / "budget.json"
        b0.write_text("lod0-data", encoding="utf-8")
        b1.write_text("lod1-data", encoding="utf-8")
        b2.write_text("other-lod1-data", encoding="utf-8")

        # Hub mode + archive
        captured: list[list[tuple[str, str, bytes]]] = []

        def fake_urlopen(req, timeout=60):
            _, files = _parse_multipart(req.data, req.get_header("Content-type"))
            captured.append(files)
            return _FakeHubResponse({
                "review": {"id": "2026-12-09-1430-dups"},
                "url": "/?project=mend-river&review=2026-12-09-1430-dups",
            })

        arch_hub = self.tmp / "arch-dups-hub"
        out = io.StringIO()
        with mock.patch.object(send_review.urllib.request, "urlopen", side_effect=fake_urlopen):
            with contextlib.redirect_stdout(out):
                rc = send_review.main([
                    "--game", "Mend River",
                    "--dept", "art",
                    "--topic", "Dup attach hub",
                    "--hub", "http://hub.test",
                    "--archive", str(arch_hub),
                    "--attach", str(b0),
                    "--attach", str(b1),
                    "--attach", str(b2),
                    f"{self.img1}:Hero",
                ])
        self.assertEqual(rc, 0)
        att_parts = [(fname, data.decode("utf-8")) for field, fname, data in captured[0] if field == "attachments"]
        self.assertEqual(
            att_parts,
            [
                ("budget.json", "lod0-data"),
                ("lod1-budget.json", "lod1-data"),
                ("lod1-budget-2.json", "other-lod1-data"),
            ],
        )
        snap = arch_hub / "2026-12-09-1430-dups" / "files"
        self.assertEqual((snap / "budget.json").read_text(encoding="utf-8"), "lod0-data")
        self.assertEqual((snap / "lod1-budget.json").read_text(encoding="utf-8"), "lod1-data")
        self.assertEqual((snap / "lod1-budget-2.json").read_text(encoding="utf-8"), "other-lod1-data")

        # Static local mode
        review_root = self.tmp / "Review-dups"
        arch_static = self.tmp / "arch-dups-static"
        out2 = io.StringIO()
        with contextlib.redirect_stdout(out2):
            rc2 = send_review.main([
                "--game", "Mend River",
                "--dept", "art",
                "--topic", "Dup attach static",
                "--host", "local",
                "--hub", "",
                "--dir", str(review_root),
                "--archive", str(arch_static),
                f"{self.img1}:Hero",
                "--attach", str(b0), str(b1), str(b2),
            ])
        self.assertEqual(rc2, 0)
        game_dir = review_root / "mend-river"
        fdir = [d for d in game_dir.iterdir() if d.is_dir() and d.name.endswith("-dup-attach-static")][0]
        self.assertEqual((fdir / "files" / "budget.json").read_text(encoding="utf-8"), "lod0-data")
        self.assertEqual((fdir / "files" / "lod1-budget.json").read_text(encoding="utf-8"), "lod1-data")
        self.assertEqual((fdir / "files" / "lod1-budget-2.json").read_text(encoding="utf-8"), "other-lod1-data")

    def test_hub_upload_preserves_gallery_and_thumbnail_order_when_interleaved(self) -> None:
        captured: list[list[tuple[str, str]]] = []

        def fake_urlopen(req, timeout=60):
            _, files = _parse_multipart(req.data, req.get_header("Content-type"))
            captured.append([(field, fname) for field, fname, _ in files])
            return _FakeHubResponse({
                "review": {"id": "2026-12-09-1431-order"},
                "url": "/?project=mend-river&review=2026-12-09-1431-order",
            })

        arch = self.tmp / "arch-order"
        out = io.StringIO()
        with mock.patch.object(send_review.urllib.request, "urlopen", side_effect=fake_urlopen):
            with contextlib.redirect_stdout(out):
                rc = send_review.main([
                    "--game", "Mend River",
                    "--dept", "art",
                    "--topic", "Order check",
                    "--hub", "http://hub.test",
                    "--archive", str(arch),
                    "--attach", str(self.f1),
                    f"{self.img1}:First",
                    "--note", "hero first, backlit second",
                    f"{self.img2}:Second",
                ])
        self.assertEqual(rc, 0)
        self.assertEqual(
            captured[0],
            [("files", "hero.png"), ("files", "backlit.png"), ("attachments", "grass.py")],
        )
        rev_meta = json.loads((arch / "2026-12-09-1431-order" / "review.json").read_text(encoding="utf-8"))
        self.assertEqual(rev_meta["thumb"], "hero.png")

    def test_hub_collect_audio_comments_model3d_and_ticket_attachment(self) -> None:
        inbox_payload = {
            "feedback": [],
            "decisions": [],
            "redlines": [
                {
                    "id": 10,
                    "review_id": "2026-12-09-audio",
                    "kind": "audio_comments",
                    "suggested_filename": "redline_2026-12-09-audio__cast.md",
                    "markdown": "# Audio comments: cast.wav\n\n- **0:00.4** Soften attack\n",
                    "image_url": "",
                },
                {
                    "id": 11,
                    "review_id": "2026-12-09-trout",
                    "kind": "model3d_redline",
                    "suggested_filename": "redline_2026-12-09-trout__trout_r11.png",
                    "image_url": "/api/redlines/11/image",
                },
            ],
            "tickets": [
                {
                    "id": "T-20261209-221500",
                    "suggested_filename": "ticket_20261209-221500_shoreline-seam.md",
                    "attachment_url": "/api/tickets/T-20261209-221500/attachment",
                    "markdown": (
                        "---\n"
                        "ticket: T-20261209-221500\n"
                        "title: Shoreline seam\n"
                        "attachment: /api/tickets/T-20261209-221500/attachment\n"
                        "---\n\nVisible gap on near bank.\n"
                    ),
                }
            ],
        }
        acked: list[dict] = []

        class _FakeBytesResp:
            def __init__(self, data: bytes):
                self._data = data

            def read(self) -> bytes:
                return self._data

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(req, timeout=30):
            url = req if isinstance(req, str) else req.full_url
            if "/api/inbox?" in url:
                return _FakeHubResponse(inbox_payload)
            if "/api/inbox/ack" in url:
                acked.append(json.loads(req.data.decode("utf-8")))
                return _FakeHubResponse({"ok": True})
            if url.endswith("/api/redlines/11/image"):
                return _FakeBytesResp(b"\x89PNG-model3d")
            if url.endswith("/api/tickets/T-20261209-221500/attachment"):
                return _FakeBytesResp(b"\x89PNG-ticket-shot")
            raise AssertionError(f"Unexpected URL: {url}")

        repo_root = self.tmp / "repo-collect"
        arch = repo_root / "reviews"
        repo_root.mkdir(parents=True, exist_ok=True)
        out = io.StringIO()
        with mock.patch.object(send_review.urllib.request, "urlopen", side_effect=fake_urlopen):
            with mock.patch.object(
                send_review.subprocess,
                "run",
                return_value=mock.Mock(stdout=str(repo_root) + "\n"),
            ):
                with contextlib.redirect_stdout(out):
                    rc = send_review.main([
                        "--game", "Mend River",
                        "--hub", "http://hub.test",
                        "--archive", str(arch),
                        "--collect",
                    ])
        self.assertEqual(rc, 0)
        # Audio comments markdown saved
        audio_md = arch / "2026-12-09-audio" / "redlines" / "redline_2026-12-09-audio__cast.md"
        self.assertIn("# Audio comments: cast.wav", audio_md.read_text(encoding="utf-8"))
        # 3D model snapshot PNG saved
        m3d_png = arch / "2026-12-09-trout" / "redlines" / "redline_2026-12-09-trout__trout_r11.png"
        self.assertEqual(m3d_png.read_bytes(), b"\x89PNG-model3d")
        # Ticket markdown + adjacent screenshot PNG saved, and frontmatter rewritten to local filename
        tk_md = repo_root / "docs/studio/inbox" / "ticket_20261209-221500_shoreline-seam.md"
        tk_png = repo_root / "docs/studio/inbox" / "ticket_20261209-221500_shoreline-seam.png"
        self.assertEqual(tk_png.read_bytes(), b"\x89PNG-ticket-shot")
        self.assertIn("attachment: ticket_20261209-221500_shoreline-seam.png", tk_md.read_text(encoding="utf-8"))
        # All IDs acknowledged
        self.assertEqual(acked[0]["redline_ids"], [10, 11])
        self.assertEqual(acked[0]["ticket_ids"], ["T-20261209-221500"])

    def test_hub_api_key_header_sent_on_upload_and_collect(self) -> None:
        seen_headers: list[tuple[str, str | None]] = []

        class _FakeBytesResp:
            def read(self) -> bytes:
                return b"\x89PNG"

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(req, timeout=60):
            url = req.full_url
            seen_headers.append((url, req.get_header("X-api-key")))
            if url.endswith("/api/reviews"):
                return _FakeHubResponse({
                    "review": {"id": "2026-12-10-auth"},
                    "url": "/?project=mend-river&review=2026-12-10-auth",
                })
            if "/api/inbox?" in url:
                return _FakeHubResponse({
                    "feedback": [],
                    "decisions": [],
                    "redlines": [{"id": 1, "review_id": "r1", "kind": "image_redline", "image_url": "/api/redlines/1/image"}],
                    "tickets": [],
                })
            if url.endswith("/api/redlines/1/image"):
                return _FakeBytesResp()
            if url.endswith("/api/inbox/ack"):
                return _FakeHubResponse({"ok": True})
            raise AssertionError(f"Unexpected URL: {url}")

        arch = self.tmp / "arch-auth"
        out = io.StringIO()
        with mock.patch.object(send_review.urllib.request, "urlopen", side_effect=fake_urlopen):
            with mock.patch.object(
                send_review.subprocess,
                "run",
                return_value=mock.Mock(stdout=str(self.tmp) + "\n"),
            ):
                with contextlib.redirect_stdout(out):
                    rc1 = send_review.main([
                        "--game", "Mend River",
                        "--dept", "art",
                        "--topic", "Auth check",
                        "--hub", "http://hub.test",
                        "--api-key", "rhk_secret_test_key",
                        "--archive", str(arch),
                        f"{self.img1}:Hero",
                    ])
                    rc2 = send_review.main([
                        "--game", "Mend River",
                        "--hub", "http://hub.test",
                        "--api-key", "rhk_secret_test_key",
                        "--archive", str(arch),
                        "--collect",
                    ])
        self.assertEqual(rc1, 0)
        self.assertEqual(rc2, 0)
        self.assertGreaterEqual(len(seen_headers), 4)
        for url, key in seen_headers:
            self.assertEqual(key, "rhk_secret_test_key", f"Missing X-API-Key on {url}")


if __name__ == "__main__":
    unittest.main()
