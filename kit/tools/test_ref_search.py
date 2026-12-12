#!/usr/bin/env python3
"""Unit tests for tools/ref_search.py (stdlib only; zero network calls)."""
from __future__ import annotations

import email.utils
import http.client
import io
import json
import sys
import tempfile
import unittest
import urllib.error
import warnings
from datetime import datetime, timedelta, timezone
from email.message import Message
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ref_search


class _FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *args) -> None:
        return None


class _IncompleteReadResponse:
    def read(self) -> bytes:
        raise http.client.IncompleteRead(b"partial", 100)

    def __enter__(self) -> _IncompleteReadResponse:
        return self

    def __exit__(self, *args) -> None:
        return None


def _http_error(code: int, url: str = "https://example.test", headers: dict[str, str] | None = None):
    hdrs = Message()
    for k, v in (headers or {}).items():
        hdrs[k] = v
    return urllib.error.HTTPError(url, code, f"HTTP {code}", hdrs, io.BytesIO(b""))


class TestRetryBackoff(unittest.TestCase):
    def test_429_exponential_backoff_without_retry_after(self) -> None:
        calls = []
        sleeps = []

        def fake_open(req, timeout=60):
            calls.append(req.get_header("User-agent"))
            if len(calls) <= 2:
                raise _http_error(429, req.full_url)
            return _FakeResponse(b"ok-bytes")

        data = ref_search.fetch_with_retry(
            "https://commons.wikimedia.org/w/api.php",
            max_retries=4,
            base_backoff=2.0,
            opener=fake_open,
            sleep_fn=sleeps.append,
            log_fn=lambda _: None,
        )
        self.assertEqual(data, b"ok-bytes")
        self.assertEqual(len(calls), 3)
        self.assertEqual(sleeps, [2.0, 4.0])
        self.assertIn("claude-gamedev-kit-ref-search", calls[0])

    def test_429_respects_numeric_retry_after(self) -> None:
        sleeps = []
        attempt = 0

        def fake_open(req, timeout=60):
            nonlocal attempt
            attempt += 1
            if attempt == 1:
                raise _http_error(429, req.full_url, {"Retry-After": "7"})
            return _FakeResponse(b"recovered")

        data = ref_search.fetch_with_retry(
            "https://commons.wikimedia.org/w/api.php",
            max_retries=3,
            base_backoff=2.0,
            opener=fake_open,
            sleep_fn=sleeps.append,
            log_fn=lambda _: None,
        )
        self.assertEqual(data, b"recovered")
        self.assertEqual(sleeps, [7.0])

    def test_503_respects_http_date_retry_after(self) -> None:
        sleeps = []
        attempt = 0
        future = datetime.now(timezone.utc) + timedelta(seconds=12)
        http_date = email.utils.format_datetime(future, usegmt=True)

        def fake_open(req, timeout=60):
            nonlocal attempt
            attempt += 1
            if attempt == 1:
                raise _http_error(503, req.full_url, {"Retry-After": http_date})
            return _FakeResponse(b"after-503")

        data = ref_search.fetch_with_retry(
            "https://commons.wikimedia.org/w/api.php",
            max_retries=2,
            base_backoff=1.0,
            opener=fake_open,
            sleep_fn=sleeps.append,
            log_fn=lambda _: None,
        )
        self.assertEqual(data, b"after-503")
        self.assertEqual(len(sleeps), 1)
        self.assertGreater(sleeps[0], 5.0)
        self.assertLessEqual(sleeps[0], 15.0)

    def test_incomplete_read_retries_with_backoff(self) -> None:
        sleeps = []
        attempt = 0

        def fake_open(req, timeout=60):
            nonlocal attempt
            attempt += 1
            if attempt == 1:
                return _IncompleteReadResponse()
            return _FakeResponse(b"complete-body")

        data = ref_search.fetch_with_retry(
            "https://upload.wikimedia.org/img.jpg",
            max_retries=2,
            base_backoff=1.5,
            opener=fake_open,
            sleep_fn=sleeps.append,
            log_fn=lambda _: None,
        )
        self.assertEqual(data, b"complete-body")
        self.assertEqual(sleeps, [1.5])

    def test_429_exhausts_retries_and_raises(self) -> None:
        sleeps = []

        def always_429(req, timeout=60):
            raise _http_error(429, req.full_url)

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            ref_search.fetch_with_retry(
                "https://commons.wikimedia.org/w/api.php",
                max_retries=3,
                base_backoff=1.0,
                opener=always_429,
                sleep_fn=sleeps.append,
                log_fn=lambda _: None,
            )
        self.assertEqual(ctx.exception.code, 429)
        ctx.exception.close()
        self.assertEqual(sleeps, [1.0, 2.0, 4.0])

    def test_404_fails_immediately_without_sleep(self) -> None:
        sleeps = []

        def always_404(req, timeout=60):
            raise _http_error(404, req.full_url)

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            ref_search.fetch_with_retry(
                "https://commons.wikimedia.org/w/api.php",
                max_retries=3,
                opener=always_404,
                sleep_fn=sleeps.append,
                log_fn=lambda _: None,
            )
        self.assertEqual(ctx.exception.code, 404)
        ctx.exception.close()
        self.assertEqual(sleeps, [])

    def test_negative_max_retries_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            ref_search.fetch_with_retry(
                "https://example.test",
                max_retries=-1,
                opener=lambda req, timeout=60: _FakeResponse(b"x"),
            )


class TestMetadataAndImageHelpers(unittest.TestCase):
    def test_strip_html_skips_display_none_and_unclosed_inner_tags(self) -> None:
        raw = '<div class="fn value">\nUnknown author<span style="display: none;">Unknown author</span></div>'
        self.assertEqual(ref_search.strip_html(raw), "Unknown author")

        raw2 = '<a href="https://example.com">Jane &amp; John O&#39;Brien</a><style>.x{color:red}</style>'
        self.assertEqual(ref_search.strip_html(raw2), "Jane & John O'Brien")

        # Unclosed <p> inside display:none must not swallow following author text.
        raw3 = '<div style="display:none"><p>Hidden</div><a href="https://example.com">Jane Doe</a>'
        self.assertEqual(ref_search.strip_html(raw3), "Jane Doe")

        # Nested same-tag inside display:none stays hidden until outer tag closes.
        raw4 = '<div style="display:none"><div>inner</div>still hidden</div>Visible'
        self.assertEqual(ref_search.strip_html(raw4), "Visible")

    def test_md_escaping_backslash_pipe_and_parens_in_url(self) -> None:
        self.assertEqual(ref_search._md_cell(r"Alice\ | Photo"), r"Alice\\ \| Photo")
        self.assertEqual(
            ref_search._md_url("https://commons.wikimedia.org/wiki/File:River_(42).jpg"),
            "https://commons.wikimedia.org/wiki/File:River_%2842%29.jpg",
        )

    def test_detect_image_ext(self) -> None:
        self.assertEqual(ref_search.detect_image_ext(b"\xff\xd8\xff\xe0\x00\x10JFIF"), ".jpg")
        self.assertEqual(ref_search.detect_image_ext(b"\x89PNG\r\n\x1a\n\x00\x00"), ".png")
        self.assertEqual(ref_search.detect_image_ext(b"RIFF\x12\x00\x00\x00WEBPdata"), ".webp")
        self.assertIsNone(ref_search.detect_image_ext(b"<html>429 Too Many Requests</html>"))


class TestCommonsEndToEnd(unittest.TestCase):
    def test_commons_downloads_filters_retries_and_writes_links_md(self) -> None:
        api_payload = {
            "query": {
                "pages": [
                    {
                        "index": 3,
                        "title": "File:Riverbank diagram.svg",
                        "imageinfo": [
                            {
                                "mime": "image/svg+xml",
                                "url": "https://upload.wikimedia.org/diagram.svg",
                                "descriptionurl": "https://commons.wikimedia.org/wiki/File:Riverbank_diagram.svg",
                                "extmetadata": {},
                            }
                        ],
                    },
                    {
                        "index": 1,
                        "title": "File:Riverbank Grass (Morning).jpg",
                        "imageinfo": [
                            {
                                "mime": "image/jpeg",
                                "width": 2400,
                                "height": 1600,
                                "thumbwidth": 1280,
                                "thumbheight": 853,
                                "url": "https://upload.wikimedia.org/orig1.jpg",
                                "thumburl": "https://thumb.wikimedia.org/1280px-orig1.jpg",
                                "descriptionurl": "https://commons.wikimedia.org/wiki/File:Riverbank_Grass_(Morning).jpg",
                                "extmetadata": {
                                    "Artist": {"value": '<a href="https://example.com">Alice\\ | Photo</a>'},
                                    "LicenseShortName": {"value": "CC BY-SA 4.0"},
                                    "ObjectName": {"value": "Riverbank Grass (Morning)"},
                                },
                            }
                        ],
                    },
                    {
                        "index": 2,
                        "title": "File:Sedge_tuft.png",
                        "imageinfo": [
                            {
                                "mime": "image/png",
                                "width": 800,
                                "height": 600,
                                "url": "https://upload.wikimedia.org/sedge.png",
                                "thumburl": "https://upload.wikimedia.org/sedge.png",
                                "descriptionurl": "https://commons.wikimedia.org/wiki/File:Sedge_tuft.png",
                                "extmetadata": {
                                    "Artist": {
                                        "value": '<div class="fn">NPS<span style="display:none">NPS</span></div>'
                                    },
                                    "LicenseShortName": {"value": "Public domain"},
                                },
                            }
                        ],
                    },
                ]
            }
        }

        fake_jpg = b"\xff\xd8\xff\xe0" + b"\x00" * 32
        fake_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
        hits: dict[str, int] = {}
        sleeps: list[float] = []

        def fake_open(req, timeout=60):
            url = req.full_url
            hits[url] = hits.get(url, 0) + 1
            if "api.php" in url:
                if hits[url] == 1:
                    raise _http_error(429, url, {"Retry-After": "3"})
                return _FakeResponse(json.dumps(api_payload).encode("utf-8"))
            if "1280px-orig1.jpg" in url:
                if hits[url] == 1:
                    raise _http_error(429, url)
                return _FakeResponse(fake_jpg)
            if "sedge.png" in url:
                return _FakeResponse(fake_png)
            raise _http_error(404, url)

        with tempfile.TemporaryDirectory() as tmp:
            rc = ref_search.commons(
                "riverbank grass",
                tmp,
                limit=2,
                width=1280,
                delay=0.25,
                max_retries=3,
                opener=fake_open,
                sleep_fn=sleeps.append,
            )
            self.assertEqual(rc, 0)
            out = Path(tmp)
            self.assertTrue((out / "Riverbank_Grass_Morning.jpg").exists())
            self.assertTrue((out / "Sedge_tuft.png").exists())
            self.assertEqual((out / "Riverbank_Grass_Morning.jpg").read_bytes(), fake_jpg)
            self.assertEqual((out / "Sedge_tuft.png").read_bytes(), fake_png)

            links = (out / "LINKS.md").read_text(encoding="utf-8")
            self.assertIn("`Riverbank_Grass_Morning.jpg`", links)
            self.assertIn(r"Alice\\ \| Photo", links)
            self.assertIn("CC BY-SA 4.0", links)
            self.assertIn(
                "https://commons.wikimedia.org/wiki/File:Riverbank_Grass_%28Morning%29.jpg",
                links,
            )
            self.assertIn("`Sedge_tuft.png`", links)
            self.assertIn("| NPS | Public domain |", links)
            self.assertNotIn("Riverbank_diagram.svg", links)

            meta = json.loads((out / "commons_meta.json").read_text(encoding="utf-8"))
            self.assertEqual(len(meta), 2)
            self.assertEqual(sleeps, [3.0, 2.0, 0.25])

            # Rerunning into the same directory should not duplicate LINKS.md rows.
            rc2 = ref_search.commons(
                "riverbank grass",
                tmp,
                limit=2,
                width=1280,
                delay=0.0,
                max_retries=3,
                opener=fake_open,
                sleep_fn=lambda _: None,
            )
            self.assertEqual(rc2, 0)
            links_after = (out / "LINKS.md").read_text(encoding="utf-8")
            self.assertEqual(links_after.count("File:Riverbank_Grass_%28Morning%29.jpg"), 1)

    def test_links_md_dedup_does_not_skip_prefix_urls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            ref_search._write_commons_metadata(
                out,
                [
                    {
                        "file": "River_1.jpg",
                        "title": "River (1)",
                        "author": "A",
                        "licence": "CC0",
                        "source_url": "https://commons.wikimedia.org/wiki/File:River.jpg_(1).jpg",
                        "query": "q1",
                    }
                ],
            )
            ref_search._write_commons_metadata(
                out,
                [
                    {
                        "file": "River.jpg",
                        "title": "River",
                        "author": "B",
                        "licence": "CC0",
                        "source_url": "https://commons.wikimedia.org/wiki/File:River.jpg",
                        "query": "q2",
                    }
                ],
            )
            links = (out / "LINKS.md").read_text(encoding="utf-8")
            self.assertIn("](https://commons.wikimedia.org/wiki/File:River.jpg_%281%29.jpg)", links)
            self.assertIn("](https://commons.wikimedia.org/wiki/File:River.jpg)", links)

    def test_rerun_with_different_image_format_updates_extension_and_removes_stale(self) -> None:
        fake_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
        fake_webp = b"RIFF\x12\x00\x00\x00WEBP" + b"\x00" * 16
        payload = {
            "query": {
                "pages": [
                    {
                        "index": 1,
                        "title": "File:Sedge.png",
                        "imageinfo": [
                            {
                                "mime": "image/png",
                                "width": 640,
                                "height": 480,
                                "url": "https://upload.wikimedia.org/sedge",
                                "descriptionurl": "https://commons.wikimedia.org/wiki/File:Sedge.png",
                                "extmetadata": {
                                    "Artist": {"value": "NPS"},
                                    "LicenseShortName": {"value": "Public domain"},
                                },
                            }
                        ],
                    }
                ]
            }
        }
        current_bytes = [fake_png]

        def fake_open(req, timeout=60):
            if "api.php" in req.full_url:
                return _FakeResponse(json.dumps(payload).encode("utf-8"))
            return _FakeResponse(current_bytes[0])

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            self.assertEqual(
                ref_search.commons("sedge", tmp, limit=1, delay=0.0, opener=fake_open, sleep_fn=lambda _: None),
                0,
            )
            self.assertTrue((out / "Sedge.png").exists())

            current_bytes[0] = fake_webp
            self.assertEqual(
                ref_search.commons("sedge", tmp, limit=1, delay=0.0, opener=fake_open, sleep_fn=lambda _: None),
                0,
            )
            self.assertFalse((out / "Sedge.png").exists())
            self.assertTrue((out / "Sedge.webp").exists())
            self.assertEqual((out / "Sedge.webp").read_bytes(), fake_webp)
            links = (out / "LINKS.md").read_text(encoding="utf-8")
            self.assertIn("`Sedge.webp`", links)
            self.assertNotIn("`Sedge.png`", links)
            meta = json.loads((out / "commons_meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta[0]["file"], "Sedge.webp")

    def test_incomplete_read_skips_file_and_writes_metadata_for_others(self) -> None:
        fake_jpg = b"\xff\xd8\xff\xe0" + b"\x00" * 16
        payload = {
            "query": {
                "pages": [
                    {
                        "index": 1,
                        "title": "File:Good.jpg",
                        "imageinfo": [
                            {
                                "mime": "image/jpeg",
                                "width": 640,
                                "height": 480,
                                "url": "https://upload.wikimedia.org/good.jpg",
                                "descriptionurl": "https://commons.wikimedia.org/wiki/File:Good.jpg",
                                "extmetadata": {"Artist": {"value": "A"}, "LicenseShortName": {"value": "CC0"}},
                            }
                        ],
                    },
                    {
                        "index": 2,
                        "title": "File:Truncated.jpg",
                        "imageinfo": [
                            {
                                "mime": "image/jpeg",
                                "width": 640,
                                "height": 480,
                                "url": "https://upload.wikimedia.org/bad.jpg",
                                "descriptionurl": "https://commons.wikimedia.org/wiki/File:Truncated.jpg",
                                "extmetadata": {"Artist": {"value": "B"}, "LicenseShortName": {"value": "CC0"}},
                            }
                        ],
                    },
                ]
            }
        }

        def fake_open(req, timeout=60):
            if "api.php" in req.full_url:
                return _FakeResponse(json.dumps(payload).encode("utf-8"))
            if "good.jpg" in req.full_url:
                return _FakeResponse(fake_jpg)
            return _IncompleteReadResponse()

        with tempfile.TemporaryDirectory() as tmp:
            rc = ref_search.commons(
                "river",
                tmp,
                limit=2,
                delay=0.0,
                max_retries=1,
                opener=fake_open,
                sleep_fn=lambda _: None,
            )
            self.assertEqual(rc, 0)
            out = Path(tmp)
            self.assertTrue((out / "Good.jpg").exists())
            self.assertTrue((out / "LINKS.md").exists())
            self.assertTrue((out / "commons_meta.json").exists())

    def test_invalid_utf8_search_and_http_errors_fail_without_resource_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # Non-UTF8 search response -> clean FAIL (exit 1).
            rc_utf8 = ref_search.commons(
                "bad",
                tmp,
                opener=lambda req, timeout=60: _FakeResponse(b"\xff\xfe\xfd"),
                sleep_fn=lambda _: None,
            )
            self.assertEqual(rc_utf8, 1)

            # Negative max_retries / delay -> clean FAIL (exit 1), never RuntimeError.
            self.assertEqual(ref_search.commons("bad", tmp, max_retries=-1), 1)
            self.assertEqual(ref_search.commons("bad", tmp, delay=-0.5), 1)

            # HTTP 404 on search and per-file download must close HTTPError with zero ResourceWarnings.
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always", ResourceWarning)
                rc_404 = ref_search.commons(
                    "bad",
                    tmp,
                    opener=lambda req, timeout=60: (_ for _ in ()).throw(_http_error(404, req.full_url)),
                    sleep_fn=lambda _: None,
                )
                self.assertEqual(rc_404, 1)

                payload = {
                    "query": {
                        "pages": [
                            {
                                "index": 1,
                                "title": "File:Missing.jpg",
                                "imageinfo": [
                                    {
                                        "mime": "image/jpeg",
                                        "width": 100,
                                        "height": 100,
                                        "url": "https://upload.wikimedia.org/missing.jpg",
                                        "descriptionurl": "https://commons.wikimedia.org/wiki/File:Missing.jpg",
                                        "extmetadata": {},
                                    }
                                ],
                            }
                        ]
                    }
                }

                def open_404_img(req, timeout=60):
                    if "api.php" in req.full_url:
                        return _FakeResponse(json.dumps(payload).encode("utf-8"))
                    raise _http_error(404, req.full_url)

                rc_img_404 = ref_search.commons(
                    "bad",
                    tmp,
                    delay=0.0,
                    opener=open_404_img,
                    sleep_fn=lambda _: None,
                )
                self.assertEqual(rc_img_404, 1)

            res_warnings = [w for w in caught if issubclass(w.category, ResourceWarning)]
            self.assertEqual(res_warnings, [])

    def test_corrupt_or_traversal_commons_meta_json_is_sanitized(self) -> None:
        fake_jpg = b"\xff\xd8\xff\xe0" + b"\x00" * 16
        payload = {
            "query": {
                "pages": [
                    {
                        "index": 1,
                        "title": "File:Safe.jpg",
                        "imageinfo": [
                            {
                                "mime": "image/jpeg",
                                "width": 100,
                                "height": 100,
                                "url": "https://upload.wikimedia.org/safe.jpg",
                                "descriptionurl": "https://commons.wikimedia.org/wiki/File:Safe.jpg",
                                "extmetadata": {"Artist": {"value": "A"}, "LicenseShortName": {"value": "CC0"}},
                            }
                        ],
                    }
                ]
            }
        }

        def fake_open(req, timeout=60):
            if "api.php" in req.full_url:
                return _FakeResponse(json.dumps(payload).encode("utf-8"))
            return _FakeResponse(fake_jpg)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "sub"
            out.mkdir()
            # Corrupt non-list JSON must not crash.
            (out / "commons_meta.json").write_text('{"not": "a list"}', encoding="utf-8")
            self.assertEqual(ref_search._load_commons_meta(out / "commons_meta.json"), [])

            # Path traversal and bad entries in commons_meta.json must be sanitized to out/.
            (out / "commons_meta.json").write_text(
                json.dumps(
                    [
                        "not-a-dict",
                        {"source_url": 123, "file": "bad.jpg"},
                        {"source_url": "https://commons.wikimedia.org/wiki/File:Safe.jpg", "file": "../../escape.jpg"},
                    ]
                ),
                encoding="utf-8",
            )
            rc = ref_search.commons("safe", str(out), limit=1, delay=0.0, opener=fake_open, sleep_fn=lambda _: None)
            self.assertEqual(rc, 0)
            self.assertFalse((root / "escape.jpg").exists())
            self.assertTrue((out / "escape.jpg").exists())

    def test_commons_returns_fail_when_no_usable_images(self) -> None:
        empty_payload = {"query": {"pages": []}}

        def fake_open(req, timeout=60):
            return _FakeResponse(json.dumps(empty_payload).encode("utf-8"))

        with tempfile.TemporaryDirectory() as tmp:
            rc = ref_search.commons(
                "nonexistent-xyzzy-12345",
                tmp,
                limit=2,
                opener=fake_open,
                sleep_fn=lambda _: None,
            )
            self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
