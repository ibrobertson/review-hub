"""Tests for the v1.6.0 Community Hub."""
from __future__ import annotations

import io
import json
import os
import tempfile
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from test_multi_creator import make_client

PW = "amber-otter-lantern-42"


def png_bytes(size=(64, 36), color=(200, 80, 40)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def post(client: TestClient, meta: dict, files=(), headers=None):
    return client.post(
        "/api/community/posts",
        data={"metadata": json.dumps(meta)},
        files=[("files", f) for f in files],
        headers=headers or {},
    )


def run_all_tests() -> None:
    with tempfile.TemporaryDirectory() as td:
        alice = make_client(Path(td), quota_mb=1, max_file_mb=1)
        import community

        r = alice.post("/api/auth/setup", json={"username": "alice", "password": PW})
        alice_key = r.json()["api_key"]
        for u in ("bob", "carol"):
            assert alice.post("/api/admin/users", json={"username": u, "password": f"{u}-river-stone-long"}).status_code == 200
        bob, carol = TestClient(alice.app), TestClient(alice.app)
        assert bob.post("/api/auth/login", json={"username": "bob", "password": "bob-river-stone-long"}).status_code == 200
        assert carol.post("/api/auth/login", json={"username": "carol", "password": "carol-river-stone-long"}).status_code == 200

        # Anonymous visitors can't see the hub
        anon = TestClient(alice.app)
        assert anon.get("/api/community/posts").status_code == 401

        # Validation
        assert post(bob, {"title": ""}, [("a.png", png_bytes(), "image/png")]).status_code == 400
        assert post(bob, {"title": "Nothing attached"}).status_code == 400
        assert post(bob, {"title": "Bad type"}, [("x.svg", b"<svg/>", "image/svg+xml")]).status_code == 400
        assert post(bob, {"title": "Bad link", "link_url": "javascript:alert(1)"}).status_code == 400

        # Friend posts a screenshot
        r = post(bob, {"title": "Mech walk", "game": "Bob's Game", "body": "First pass"}, [("walk.png", png_bytes(), "image/png")])
        assert r.status_code == 200, r.text
        shot = r.json()["post"]
        assert shot["author_name"] == "bob" and shot["files"][0]["kind"] == "image" and shot["files"][0]["thumb_url"]
        img = shot["files"][0]
        assert carol.get(img["url"]).status_code == 200
        assert anon.get(img["url"]).status_code == 401

        # Playable demo
        demo_zip = zip_bytes({
            "export/index.html": b"<html><script src='game.js'></script></html>",
            "export/game.js": b"console.log('hi')",
            "export/game.wasm": b"\0asm\1\0\0\0",
            "export/assets/data.pck": b"PCK",
        })
        r = post(bob, {"title": "Playable mech"}, [("mech-web.zip", demo_zip, "application/zip")])
        assert r.status_code == 200, r.text
        demo = r.json()["post"]["files"][0]
        assert demo["kind"] == "demo" and demo["demo_url"].endswith("/export/index.html"), demo
        page = anon.get(demo["demo_url"])  # capability URL: no cookie needed (the sandboxed page has none)
        assert page.status_code == 200
        csp = page.headers["content-security-policy"]
        assert csp.startswith("sandbox allow-scripts") and "allow-same-origin" not in csp, csp
        assert page.headers["x-frame-options"] == "SAMEORIGIN"
        base = demo["demo_url"].rsplit("/", 1)[0]
        wasm = anon.get(f"{base}/game.wasm")
        assert wasm.status_code == 200 and wasm.headers["content-type"] == "application/wasm"
        assert wasm.headers["access-control-allow-origin"] == "*"
        assert anon.get(f"{base}/assets/data.pck").status_code == 200
        token = demo["demo_url"].split("/")[2]
        assert anon.get(f"/community-demo/{token}/../../review_hub.db").status_code == 404
        assert anon.get(f"/community-demo/{token}/%2e%2e/%2e%2e/review_hub.db").status_code == 404
        assert anon.get("/community-demo/not-a-token/export/index.html").status_code == 404

        # Unsafe or useless zips are refused
        evil = zip_bytes({"../../evil.html": b"x"})
        assert post(bob, {"title": "Evil"}, [("evil.zip", evil, "application/zip")]).status_code == 400
        assert post(bob, {"title": "No html"}, [("nohtml.zip", zip_bytes({"a.txt": b"x"}), "application/zip")]).status_code == 400
        assert post(bob, {"title": "Not zip"}, [("fake.zip", b"not a zip", "application/zip")]).status_code == 400
        assert not list(community.COMMUNITY_DIR.glob("*/evil.html")) and not (Path(td).parent / "evil.html").exists()

        # Feed and filters
        feed = carol.get("/api/community/posts").json()
        assert [p["title"] for p in feed["posts"]] == ["Playable mech", "Mech walk"]
        assert [p["title"] for p in carol.get("/api/community/posts?kind=demo").json()["posts"]] == ["Playable mech"]
        assert [p["title"] for p in carol.get("/api/community/posts?author=bob&kind=image").json()["posts"]] == ["Mech walk"]

        # Comments and moderation
        r = alice.post(f"/api/community/posts/{shot['id']}/comments", json={"body": "Looks great!"})
        assert r.status_code == 200
        cid = r.json()["post"]["comments"][0]["id"]
        r = carol.post(f"/api/community/posts/{shot['id']}/comments", json={"body": "Agreed"})
        carol_cid = r.json()["post"]["comments"][1]["id"]
        assert carol.delete(f"/api/community/comments/{cid}").status_code == 403  # not hers, not her post
        assert bob.delete(f"/api/community/comments/{carol_cid}").status_code == 200  # his post
        assert carol.patch(f"/api/community/posts/{shot['id']}", json={"title": "hacked"}).status_code == 403
        assert carol.delete(f"/api/community/posts/{shot['id']}").status_code == 403
        r = bob.patch(f"/api/community/posts/{shot['id']}", json={"title": "Mech walk v2"})
        assert r.status_code == 200 and r.json()["post"]["title"] == "Mech walk v2"

        # Owner shares media straight from a review; friends can't share someone else's review media
        r = alice.post(
            "/api/reviews",
            headers={"X-API-Key": alice_key},
            data={"metadata": json.dumps({"project": "Mend River", "project_slug": "mend-river", "title": "Trout R1"})},
            files=[("files", ("trout.png", png_bytes((80, 45)), "image/png"))],
        )
        assert r.status_code == 200, r.text
        media_id = r.json()["review"]["media"][0]["id"] if "media" in r.json()["review"] else alice.get(
            f"/api/reviews/{r.json()['review']['id']}"
        ).json()["media"][0]["id"]
        r = post(alice, {"title": "Trout", "game": "Mend River", "review_media_ids": [media_id]})
        assert r.status_code == 200, r.text
        assert r.json()["post"]["files"][0]["filename"] == "trout.png"
        assert post(bob, {"title": "Steal", "review_media_ids": [media_id]}).status_code == 403

        # Every kind of review item can be shared: attachments (code, markdown), audio, .glb, redlines
        r = alice.post(
            "/api/reviews",
            headers={"X-API-Key": alice_key},
            data={"metadata": json.dumps({"project": "Mend River", "project_slug": "mend-river", "title": "Kitchen sink"})},
            files=[
                ("files", ("shot.png", png_bytes((80, 45)), "image/png")),
                ("files", ("reel.ogg", b"OggS" + b"\0" * 200, "audio/ogg")),
                ("files", ("trout.glb", b"glTF" + b"\0" * 200, "model/gltf-binary")),
                ("attachments", ("cast.gd", b"extends Node\nfunc _ready():\n    pass\n", "text/plain")),
                ("attachments", ("notes.md", b"# Notes\n\nLooks good", "text/markdown")),
                ("attachments", ("evil.html", b"<script>alert(document.cookie)</script>", "text/html")),
            ],
        )
        assert r.status_code == 200, r.text
        sink_id = r.json()["review"]["id"]
        detail = alice.get(f"/api/reviews/{sink_id}").json()
        items = {m["filename"]: m for m in detail["media"] + detail["attachments"]}
        shot_m = items["shot.png"]
        r = alice.post(
            f"/api/reviews/{sink_id}/redlines",
            json={"media_id": shot_m["id"], "kind": "image_redline", "overall_comment": "Bigger splash",
                  "annotations": [{"type": "circle", "x": 0.5, "y": 0.5, "r": 0.1, "color": "#ff0000"}]},
        )
        assert r.status_code == 200, r.text
        rl_id = r.json()["redline"]["id"]
        ids = [items[n]["id"] for n in ("reel.ogg", "trout.glb", "cast.gd", "notes.md", "evil.html")]
        r = post(alice, {"title": "Everything", "review_media_ids": ids, "review_redline_ids": [rl_id]})
        assert r.status_code == 200, r.text
        kinds = {f["filename"]: f["kind"] for f in r.json()["post"]["files"]}
        assert kinds == {"reel.ogg": "audio", "trout.glb": "model", "cast.gd": "code", "notes.md": "doc",
                         "evil.html": "code", f"redline-{rl_id}-shot.png": "image"}, kinds
        files = {f["filename"]: f for f in r.json()["post"]["files"]}
        html = carol.get(files["evil.html"]["url"])
        assert html.status_code == 200 and html.headers["content-type"].startswith("text/plain"), html.headers
        assert html.headers["x-content-type-options"] == "nosniff"
        assert carol.get(files["cast.gd"]["url"]).text.startswith("extends Node")
        assert carol.get(files["trout.glb"]["url"]).headers["content-type"] == "model/gltf-binary"
        assert carol.get(files[f"redline-{rl_id}-shot.png"]["url"]).content[:4] == b"\x89PNG"
        assert [p["title"] for p in carol.get("/api/community/posts?kind=code").json()["posts"]] == ["Everything"]
        assert post(bob, {"title": "Steal redline", "review_redline_ids": [rl_id]}).status_code == 403
        # Direct uploads of the new kinds work too; unknown types are still refused
        r = post(bob, {"title": "Snippet"}, [("fish.py", b"print('trout')", "text/x-python"), ("hit.wav", b"RIFF" + b"\0" * 64, "audio/wav")])
        assert r.status_code == 200 and {f["kind"] for f in r.json()["post"]["files"]} == {"code", "audio"}, r.text
        assert post(bob, {"title": "Exe"}, [("tool.exe", b"MZ", "application/octet-stream")]).status_code == 400

        # Agents post on behalf of their owner
        r = post(alice, {"title": "Nightly build"}, [("n.png", png_bytes(), "image/png")], headers={"X-API-Key": alice_key})
        assert r.status_code == 200 and r.json()["post"]["via_agent"] and r.json()["post"]["author_name"] == "alice"

        # Per-person quota (1 MB here); the site admin is unlimited
        os.environ["REVIEW_HUB_COMMUNITY_QUOTA_MB"] = "1"
        try:
            big = (b"\0" * (700 * 1024), "video/mp4")
            assert post(carol, {"title": "Clip 1"}, [("a.mp4", big[0], big[1])]).status_code == 200
            r = post(carol, {"title": "Clip 2"}, [("b.mp4", big[0], big[1])])
            assert r.status_code == 413 and "Community Hub space" in r.text, r.text
            assert post(alice, {"title": "Admin clip"}, [("c.mp4", big[0], big[1])]).status_code == 200
        finally:
            os.environ.pop("REVIEW_HUB_COMMUNITY_QUOTA_MB", None)

        # Admin can delete anyone's post; files go with it
        demo_post_dir = community.COMMUNITY_DIR / [p for p in feed["posts"] if p["title"] == "Playable mech"][0]["id"]
        assert demo_post_dir.exists()
        assert alice.delete(f"/api/community/posts/{demo_post_dir.name}").status_code == 200
        assert not demo_post_dir.exists()
        assert anon.get(demo["demo_url"]).status_code == 404

        print("ALL COMMUNITY HUB TESTS PASSED!")


if __name__ == "__main__":
    run_all_tests()
