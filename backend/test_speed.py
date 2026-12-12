"""Tests for response compression and caching (roadmap item 21)."""
from __future__ import annotations

import gzip
import importlib
import json
import os
import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from test_multi_creator import make_client

BIG_JS = ("console.log('review hub');\n" * 4000).encode()


def make_static(root: Path) -> Path:
    static = root / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<!doctype html><title>Review Hub</title>" + "<!-- pad -->" * 200)
    (static / "assets" / "index-abc123.js").write_bytes(BIG_JS)
    (static / "assets" / "index-abc123.js.gz").write_bytes(gzip.compress(BIG_JS))
    (static / "assets" / "small-def456.css").write_text("body{margin:0}")
    (static / "big.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 50_000)
    (static / "notes.txt").write_text("river " * 20_000)
    return static


def run_all_tests() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        admin = make_client(root)
        # make_client points the app at no frontend; reload it with a fake build to test asset serving.
        os.environ["REVIEW_HUB_STATIC"] = str(make_static(root))
        app_mod = importlib.reload(sys.modules["app"])
        admin = TestClient(app_mod.app)

        r = admin.post("/api/auth/setup", json={"username": "alice", "password": "amber-otter-lantern-42"})
        assert r.status_code == 200, r.text
        alice_key = r.json()["api_key"]

        # Hashed assets: the stored .gz copy is sent to gzip browsers, cached for a year.
        r = admin.get("/assets/index-abc123.js", headers={"accept-encoding": "gzip"})
        assert r.status_code == 200, r.text
        assert r.headers["content-encoding"] == "gzip", r.headers
        assert "immutable" in r.headers["cache-control"] and "max-age=31536000" in r.headers["cache-control"]
        assert r.headers["content-type"].startswith("text/javascript") or "javascript" in r.headers["content-type"]
        assert int(r.headers["content-length"]) < len(BIG_JS) / 10, r.headers
        assert r.content == BIG_JS  # the client decodes it back
        # Browsers without gzip get the plain file, still cached.
        r = admin.get("/assets/index-abc123.js", headers={"accept-encoding": "identity"})
        assert r.status_code == 200 and "content-encoding" not in r.headers, r.headers
        assert r.content == BIG_JS and "immutable" in r.headers["cache-control"]
        # A small asset with no .gz copy is sent as is.
        r = admin.get("/assets/small-def456.css")
        assert r.status_code == 200 and "content-encoding" not in r.headers and r.text == "body{margin:0}"
        # No escaping the assets folder, no made-up files.
        assert admin.get("/assets/%2e%2e/index.html").status_code == 404
        assert admin.get("/assets/nope.js").status_code == 404

        # index.html: always revalidated, so a deploy shows up at once; compressed.
        r = admin.get("/", headers={"accept-encoding": "gzip"})
        assert r.status_code == 200 and r.headers["cache-control"] == "no-cache", r.headers
        assert r.headers.get("content-encoding") == "gzip", r.headers
        r = admin.get("/reviews/some-deep-link", headers={"accept-encoding": "gzip"})
        assert r.headers["cache-control"] == "no-cache", r.headers

        # Images aren't recompressed; text is.
        r = admin.get("/big.png", headers={"accept-encoding": "gzip"})
        assert r.status_code == 200 and "content-encoding" not in r.headers, r.headers
        r = admin.get("/notes.txt", headers={"accept-encoding": "gzip"})
        assert r.headers.get("content-encoding") == "gzip", r.headers
        # Range requests (video seeking) are never compressed.
        r = admin.get("/notes.txt", headers={"accept-encoding": "gzip", "range": "bytes=0-99"})
        assert r.status_code == 206 and "content-encoding" not in r.headers, r.headers
        assert r.content == b"river " * 16 + b"rive", r.content[:40]

        # JSON API responses are compressed when large, and not when tiny.
        r = admin.get("/api/agent-guide", headers={"accept-encoding": "gzip"})
        assert r.status_code == 200, r.text
        assert r.headers.get("content-encoding") == "gzip", r.headers
        r = admin.get("/api/health", headers={"accept-encoding": "gzip"})
        assert "content-encoding" not in r.headers, r.headers

        # Uploaded media and thumbnails: cached privately for a week.
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 1024
        r = admin.post(
            "/api/reviews",
            headers={"X-API-Key": alice_key},
            data={"metadata": json.dumps({"project": "Mend River", "project_slug": "mend-river", "title": "Shot"})},
            files=[("files", ("shot.png", png, "image/png"))],
        )
        assert r.status_code == 200, r.text
        review_id = r.json()["review"]["id"]
        media_id = admin.get(f"/api/reviews/{review_id}").json()["media"][0]["id"]
        for url in (f"/api/media/{media_id}/content", f"/api/media/{media_id}/thumb"):
            r = admin.get(url, headers={"accept-encoding": "gzip"})
            assert r.status_code == 200, (url, r.text)
            assert r.headers["cache-control"] == "private, max-age=604800", (url, r.headers)
            assert "content-encoding" not in r.headers, (url, r.headers)

    print("test_speed: all passed")


if __name__ == "__main__":
    run_all_tests()
