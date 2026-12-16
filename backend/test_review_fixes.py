"""Regression tests for security, correctness, and modularization fixes."""
from __future__ import annotations

import importlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))

STRONG_PW = "river-otter-741-lantern"
STRONG_PW_2 = "cedar-falcon-882-harbor"


def _png_bytes(color=(30, 120, 190)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(buf, "PNG")
    return buf.getvalue()


def _make_app(tmp: str):
    os.environ["REVIEW_HUB_DATA"] = tmp
    os.environ["REVIEW_HUB_BACKUP_DIR"] = ""
    static_dir = Path(tmp) / "static"
    static_dir.mkdir(exist_ok=True)
    (static_dir / "index.html").write_text("<html><body>SPA</body></html>", encoding="utf-8")
    os.environ["REVIEW_HUB_STATIC"] = str(static_dir)

    for mod_name in ("db", "security", "backup", "auth", "community", "app"):
        if mod_name in sys.modules:
            importlib.reload(sys.modules[mod_name])
    import app as app_mod  # noqa: E402
    import community as community_mod  # noqa: E402
    import db as db_mod  # noqa: E402
    import security as sec_mod  # noqa: E402

    db_mod.init_db()
    community_mod.init_community()
    return app_mod, db_mod, sec_mod


def _setup_owner(app_mod):
    owner = TestClient(app_mod.app)
    r = owner.post(
        "/api/auth/setup",
        json={"username": "admin", "display_name": "Site Admin", "password": STRONG_PW},
    )
    assert r.status_code == 200, r.text
    return owner, r.json()["api_key"]


def test_spa_fallback_blocks_path_traversal():
    with tempfile.TemporaryDirectory() as tmp:
        app_mod, db_mod, _ = _make_app(tmp)
        client = TestClient(app_mod.app)
        secret_file = Path(tmp) / "secret.txt"
        secret_file.write_text("TOP-SECRET-DATA", encoding="utf-8")

        for path in ("//secret.txt", "/../secret.txt", "/%2e%2e/secret.txt", f"/{secret_file}"):
            r = client.get(path)
            assert "TOP-SECRET-DATA" not in r.text, f"Leaked secret via {path}"
            assert r.status_code in (200, 400, 404)


def test_deleted_user_api_key_revoked_and_not_backfilled():
    with tempfile.TemporaryDirectory() as tmp:
        app_mod, db_mod, _ = _make_app(tmp)
        owner, _ = _setup_owner(app_mod)

        # Create creator user & mint an API key as that user
        r = owner.post(
            "/api/admin/users",
            json={
                "username": "creator1",
                "display_name": "Creator One",
                "password": STRONG_PW,
                "can_create_projects": True,
            },
        )
        assert r.status_code == 200, r.text
        uid = r.json()["user"]["id"]

        creator = TestClient(app_mod.app)
        assert creator.post("/api/auth/login", json={"username": "creator1", "password": STRONG_PW}).status_code == 200
        key_res = creator.post("/api/admin/api-keys", json={"name": "Creator Key"})
        assert key_res.status_code == 200, key_res.text
        creator_key = key_res.json()["key"]

        # Works before deletion
        agent = TestClient(app_mod.app, headers={"X-API-Key": creator_key})
        assert agent.get("/api/auth/me").status_code == 200

        # Delete user -> key immediately revoked and returns 401
        assert owner.delete(f"/api/admin/users/{uid}").status_code == 200
        assert agent.get("/api/auth/me").status_code == 401

        # Even if a legacy DB row has created_by = NULL and revoked = 0, init_db() must NOT backfill it to admin
        with db_mod.get_conn() as conn:
            conn.execute("UPDATE api_keys SET created_by = NULL, revoked = 0 WHERE id = ?", (key_res.json()["api_key"]["id"],))
        db_mod.init_db()
        assert agent.get("/api/auth/me").status_code == 401


def test_create_review_rejects_traversal_id():
    with tempfile.TemporaryDirectory() as tmp:
        app_mod, _, _ = _make_app(tmp)
        _, owner_key = _setup_owner(app_mod)
        sentinel = Path(tmp) / "sentinel_dir"
        sentinel.mkdir()
        (sentinel / "keep.txt").write_text("keep", encoding="utf-8")

        agent = TestClient(app_mod.app, headers={"X-API-Key": owner_key})
        for bad_id in ("../sentinel_dir", "../../etc", "a/b", "bad\\id", ".hidden"):
            meta = {"id": bad_id, "project": "Alpha", "title": "Bad ID", "dept": "art"}
            r = agent.post("/api/reviews", data={"metadata": json.dumps(meta)})
            assert r.status_code == 400, f"Expected 400 for {bad_id}, got {r.status_code}: {r.text}"
        assert (sentinel / "keep.txt").is_file()


def test_grant_and_share_reject_mismatched_review_project():
    with tempfile.TemporaryDirectory() as tmp:
        app_mod, _, _ = _make_app(tmp)
        owner, owner_key = _setup_owner(app_mod)
        assert owner.post("/api/projects", json={"slug": "alpha", "name": "Alpha"}).status_code == 200
        assert owner.post("/api/projects", json={"slug": "beta", "name": "Beta"}).status_code == 200

        agent = TestClient(app_mod.app, headers={"X-API-Key": owner_key})
        rv = agent.post(
            "/api/reviews",
            data={"metadata": json.dumps({"project_slug": "alpha", "title": "Alpha Rev", "dept": "art"})},
        )
        assert rv.status_code == 200, rv.text
        rev_id = rv.json()["review"]["id"]

        u = owner.post(
            "/api/admin/users",
            json={"username": "bob", "display_name": "Bob", "password": STRONG_PW},
        )
        assert u.status_code == 200
        bob_id = u.json()["user"]["id"]

        # Mismatched project_slug on review grant -> 400
        g = owner.post(
            f"/api/admin/users/{bob_id}/grants",
            json={"scope_type": "review", "project_slug": "beta", "scope_value": rev_id, "permission": "viewer"},
        )
        assert g.status_code == 400, g.text

        # Mismatched project_slug on review share link -> 400
        s = owner.post(
            "/api/admin/shares",
            json={"scope_type": "review", "project_slug": "beta", "scope_value": rev_id, "permission": "viewer"},
        )
        assert s.status_code == 400, s.text


def test_media_and_community_thumbs_block_html_xss():
    with tempfile.TemporaryDirectory() as tmp:
        app_mod, _, _ = _make_app(tmp)
        owner, owner_key = _setup_owner(app_mod)
        agent = TestClient(app_mod.app, headers={"X-API-Key": owner_key})

        rv = agent.post(
            "/api/reviews",
            data={"metadata": json.dumps({"project_slug": "alpha", "title": "XSS Check", "dept": "art"})},
            files=[
                ("files", ("evil.html", b"<script>alert(1)</script>", "text/html")),
                ("files", ("shot.png", _png_bytes(), "image/png")),
            ],
        )
        assert rv.status_code == 200, rv.text
        detail = owner.get(f"/api/reviews/{rv.json()['review']['id']}").json()
        by_name = {m["filename"]: m for m in detail["media"]}

        html_id = by_name["evil.html"]["id"]
        png_id = by_name["shot.png"]["id"]

        # /thumb must never serve raw HTML
        r_html_thumb = owner.get(f"/api/media/{html_id}/thumb")
        assert r_html_thumb.status_code == 404, r_html_thumb.text

        # /api/media/{id}/content and valid /thumb must carry sandbox CSP + nosniff
        r_html_file = owner.get(f"/api/media/{html_id}/content")
        assert r_html_file.status_code == 200
        assert "sandbox" in r_html_file.headers.get("content-security-policy", "")
        assert r_html_file.headers.get("x-content-type-options") == "nosniff"

        r_png_thumb = owner.get(f"/api/media/{png_id}/thumb")
        assert r_png_thumb.status_code == 200
        assert r_png_thumb.headers.get("x-content-type-options") == "nosniff"

        # Community Hub HTML upload
        cp = owner.post(
            "/api/community/posts",
            data={"metadata": json.dumps({"title": "Code post"})},
            files=[("files", ("page.html", b"<script>alert(2)</script>", "text/html"))],
        )
        assert cp.status_code == 200, cp.text
        cf = cp.json()["post"]["files"][0]
        cf_id = cf["id"]
        assert owner.get(f"/api/community/files/{cf_id}/thumb").status_code == 404
        r_cf = owner.get(cf["url"])
        assert r_cf.status_code == 200, r_cf.text
        assert r_cf.headers.get("x-content-type-options") == "nosniff"


def test_change_password_does_not_deadlock_on_session_touch():
    with tempfile.TemporaryDirectory() as tmp:
        app_mod, db_mod, _ = _make_app(tmp)
        owner, _ = _setup_owner(app_mod)

        # Force session touch_session to run on next request by backdating last_seen_at
        with db_mod.get_conn() as conn:
            conn.execute("UPDATE sessions SET last_seen_at = '2020-01-01T00:00:00Z'")

        # Wrong current password triggers touch_session + record_login_failure without SQLite lock deadlock
        r_bad = owner.post(
            "/api/auth/password",
            json={"current_password": "wrong-password-12345", "new_password": STRONG_PW_2},
        )
        assert r_bad.status_code == 400, r_bad.text

        with db_mod.get_conn() as conn:
            conn.execute("UPDATE sessions SET last_seen_at = '2020-01-01T00:00:00Z'")
        r_ok = owner.post(
            "/api/auth/password",
            json={"current_password": STRONG_PW, "new_password": STRONG_PW_2},
        )
        assert r_ok.status_code == 200, r_ok.text


def test_publish_board_sanitizes_html_and_blocks_cross_project_ticket_idor():
    with tempfile.TemporaryDirectory() as tmp:
        app_mod, _, _ = _make_app(tmp)
        owner, owner_key = _setup_owner(app_mod)
        assert owner.post("/api/projects", json={"slug": "alpha", "name": "Alpha"}).status_code == 200
        assert owner.post("/api/projects", json={"slug": "beta", "name": "Beta"}).status_code == 200

        # Ticket in beta
        tk = owner.post("/api/tickets", json={"project_slug": "beta", "title": "Beta Bug"})
        assert tk.status_code == 200
        beta_tid = tk.json()["ticket"]["id"]

        agent = TestClient(app_mod.app, headers={"X-API-Key": owner_key})
        pub = agent.post(
            "/api/projects/alpha/board",
            json={
                "name": "Alpha",
                "board": {"milestone": "M1", "depts": {}},
                "roadmap_html": '<p>Safe plan</p><script>alert(1)</script><img src=x onerror=alert(2)><a href="javascript:alert(3)">click</a>',
                "filed_tickets": [{"ticket": beta_tid, "filed_as": "HIJACKED-999"}],
            },
        )
        assert pub.status_code == 200, pub.text

        board = owner.get("/api/projects/alpha/board").json()
        rm = board["roadmap_html"]
        assert "<p>Safe plan</p>" in rm
        assert "<script" not in rm.lower()
        assert "onerror" not in rm.lower()
        assert "javascript:" not in rm.lower()

        # Beta ticket was untouched
        beta_tickets = owner.get("/api/tickets?project=beta").json()["tickets"]
        assert beta_tickets[0]["id"] == beta_tid
        assert beta_tickets[0]["filed_as"] == ""
        assert beta_tickets[0]["status"] != "filed"


def test_agent_api_key_blocked_from_browser_only_admin_endpoints():
    with tempfile.TemporaryDirectory() as tmp:
        app_mod, _, _ = _make_app(tmp)
        owner, owner_key = _setup_owner(app_mod)
        assert owner.post("/api/projects", json={"slug": "alpha", "name": "Alpha"}).status_code == 200

        agent = TestClient(app_mod.app, headers={"X-API-Key": owner_key})
        assert agent.post("/api/admin/users", json={"username": "u2", "password": STRONG_PW}).status_code == 403
        assert agent.post("/api/admin/api-keys", json={"name": "escalate"}).status_code == 403
        assert agent.delete("/api/projects/alpha").status_code == 403
        assert agent.post("/api/admin/backups").status_code == 403


def test_scoped_api_key_isolated_from_other_projects_and_community():
    with tempfile.TemporaryDirectory() as tmp:
        app_mod, _, _ = _make_app(tmp)
        owner, _ = _setup_owner(app_mod)
        assert owner.post("/api/projects", json={"slug": "alpha", "name": "Alpha"}).status_code == 200
        assert owner.post("/api/projects", json={"slug": "beta", "name": "Beta"}).status_code == 200

        k = owner.post("/api/admin/api-keys", json={"name": "Alpha Only", "project_slug": "alpha"})
        assert k.status_code == 200
        scoped = TestClient(app_mod.app, headers={"X-API-Key": k.json()["key"]})

        # Allowed on alpha
        assert scoped.post("/api/claims", json={"project_slug": "alpha", "target_type": "wo", "target_id": "WO-001"}).status_code == 200
        # Blocked on beta
        assert scoped.post("/api/claims", json={"project_slug": "beta", "target_type": "wo", "target_id": "WO-002"}).status_code == 403
        assert scoped.get("/api/claims?project=beta").status_code == 403
        # Blocked on Community Hub
        cp = scoped.post(
            "/api/community/posts",
            data={"metadata": json.dumps({"title": "Nope", "link_url": "https://example.com"})},
        )
        assert cp.status_code == 403


def test_dept_scoped_notifications_and_claim_dept_isolation():
    with tempfile.TemporaryDirectory() as tmp:
        app_mod, _, _ = _make_app(tmp)
        owner, owner_key = _setup_owner(app_mod)
        assert owner.post("/api/projects", json={"slug": "alpha", "name": "Alpha"}).status_code == 200

        u = owner.post("/api/admin/users", json={"username": "artist", "display_name": "Artist", "password": STRONG_PW})
        uid = u.json()["user"]["id"]
        assert owner.post(
            f"/api/admin/users/{uid}/grants",
            json={"scope_type": "dept", "project_slug": "alpha", "scope_value": "art", "permission": "contributor"},
        ).status_code == 200

        agent = TestClient(app_mod.app, headers={"X-API-Key": owner_key})
        rv_art = agent.post(
            "/api/reviews",
            data={"metadata": json.dumps({"project_slug": "alpha", "title": "Art Pass", "dept": "art"})},
        ).json()["review"]["id"]
        rv_eng = agent.post(
            "/api/reviews",
            data={"metadata": json.dumps({"project_slug": "alpha", "title": "Eng Pass", "dept": "engineering"})},
        ).json()["review"]["id"]

        artist = TestClient(app_mod.app)
        assert artist.post("/api/auth/login", json={"username": "artist", "password": STRONG_PW}).status_code == 200

        # Dept-scoped user receives new_review notification for art, not engineering
        notifs = artist.get("/api/notifications").json()["notifications"]
        notif_reviews = {n["review_id"] for n in notifs if n["kind"] == "new_review"}
        assert rv_art in notif_reviews
        assert rv_eng not in notif_reviews

        # Cannot claim engineering review (even by spoofing dept="art")
        r_bad = artist.post(
            "/api/claims",
            json={"project_slug": "alpha", "target_type": "review", "target_id": rv_eng, "dept": "art"},
        )
        assert r_bad.status_code == 403, r_bad.text

        # Can claim art review and server derives dept authoritatively
        r_ok = artist.post(
            "/api/claims",
            json={"project_slug": "alpha", "target_type": "review", "target_id": rv_art},
        )
        assert r_ok.status_code == 200, r_ok.text
        assert r_ok.json()["claim"]["dept"] == "art"


def test_mcp_rejects_share_links_handles_202_and_validates_pr_url():
    with tempfile.TemporaryDirectory() as tmp:
        app_mod, _, _ = _make_app(tmp)
        owner, owner_key = _setup_owner(app_mod)
        assert owner.post("/api/projects", json={"slug": "alpha", "name": "Alpha"}).status_code == 200

        # Share link cannot access /mcp
        sh = owner.post(
            "/api/admin/shares",
            json={"scope_type": "project", "project_slug": "alpha", "scope_value": "alpha", "permission": "commenter"},
        ).json()["share"]
        guest = TestClient(app_mod.app)
        assert guest.post("/api/auth/share-session", json={"token": sh["token"]}).status_code == 200
        r_mcp_guest = guest.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert r_mcp_guest.status_code == 403

        # JSON-RPC notification without id returns 202 with empty body
        agent = TestClient(app_mod.app, headers={"X-API-Key": owner_key})
        r_notif = agent.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"})
        assert r_notif.status_code == 202
        assert r_notif.content == b""

        # javascript: pr_url rejected with 400 on both reviews and claims
        r_bad_rev = agent.post(
            "/api/reviews",
            data={"metadata": json.dumps({"project_slug": "alpha", "title": "Bad PR", "dept": "art", "pr_url": "javascript:alert(1)"})},
        )
        assert r_bad_rev.status_code == 400
        r_bad_claim = agent.post(
            "/api/claims",
            json={"project_slug": "alpha", "target_type": "wo", "target_id": "WO-010", "pr_url": "javascript:alert(1)"},
        )
        assert r_bad_claim.status_code == 400


def test_clear_login_failures_preserves_ip_lockout():
    with tempfile.TemporaryDirectory() as tmp:
        _, db_mod, sec_mod = _make_app(tmp)
        for _ in range(3):
            sec_mod.record_login_failure("203.0.113.5", "alice")
        sec_mod.clear_login_failures("203.0.113.5", "alice")
        with db_mod.get_conn() as conn:
            user_rows = conn.execute("SELECT COUNT(*) FROM login_failures WHERE scope='user' AND key='alice'").fetchone()[0]
            ip_rows = conn.execute("SELECT COUNT(*) FROM login_failures WHERE scope='ip' AND key='203.0.113.5'").fetchone()[0]
            assert user_rows == 0
            assert ip_rows == 3


def run_all_tests():
    tests = [
        test_spa_fallback_blocks_path_traversal,
        test_deleted_user_api_key_revoked_and_not_backfilled,
        test_create_review_rejects_traversal_id,
        test_grant_and_share_reject_mismatched_review_project,
        test_media_and_community_thumbs_block_html_xss,
        test_change_password_does_not_deadlock_on_session_touch,
        test_publish_board_sanitizes_html_and_blocks_cross_project_ticket_idor,
        test_agent_api_key_blocked_from_browser_only_admin_endpoints,
        test_scoped_api_key_isolated_from_other_projects_and_community,
        test_dept_scoped_notifications_and_claim_dept_isolation,
        test_mcp_rejects_share_links_handles_202_and_validates_pr_url,
        test_clear_login_failures_preserves_ip_lockout,
    ]
    for fn in tests:
        fn()
        print(f"  PASS {fn.__name__}")
    print(f"All {len(tests)} review-fix regression tests passed!")


if __name__ == "__main__":
    run_all_tests()
