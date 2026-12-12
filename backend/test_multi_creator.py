"""End-to-end tests for Review Hub v1.3.0 multi-creator isolation, quotas, and friend triage tickets."""
from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient


def make_client(tmp_dir: Path, quota_mb: int = 1, max_file_mb: int = 1):
    os.environ["REVIEW_HUB_DATA"] = str(tmp_dir)
    os.environ["REVIEW_HUB_DEFAULT_QUOTA_MB"] = str(quota_mb)
    os.environ["REVIEW_HUB_MAX_FILE_MB"] = str(max_file_mb)
    os.environ["REVIEW_HUB_STATIC"] = str(tmp_dir / "_no_static")

    backend_dir = str(Path(__file__).resolve().parent)
    if backend_dir not in sys.path:
        sys.path.insert(0, backend_dir)

    for mod_name in ("db", "security", "backup", "auth", "community", "app"):
        if mod_name in sys.modules:
            importlib.reload(sys.modules[mod_name])
    import db
    import app as app_mod

    import community

    db.init_db()
    community.init_community()
    return TestClient(app_mod.app)


def run_all_tests() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        client = make_client(tmp, quota_mb=1, max_file_mb=1)

        # 1. Setup Site Admin (Alice)
        r = client.post("/api/auth/setup", json={"username": "alice", "display_name": "Alice", "password": "amber-otter-lantern-42"})
        assert r.status_code == 200, r.text
        alice_key = r.json()["api_key"]
        alice_cookies = dict(client.cookies)
        assert r.json()["actor"]["is_site_admin"] is True
        assert r.json()["actor"]["can_create_projects"] is True

        # Alice creates her game via API key (unlimited quota for site admin)
        r = client.post(
            "/api/projects",
            headers={"X-API-Key": alice_key},
            json={"slug": "mend-river", "name": "Mend River"},
        )
        assert r.status_code == 200, r.text
        assert r.json()["storage_quota_mb"] == 0

        # Alice uploads a review to mend-river
        r = client.post(
            "/api/reviews",
            headers={"X-API-Key": alice_key},
            data={"metadata": json.dumps({"project": "Mend River", "project_slug": "mend-river", "title": "Water Shader R1"})},
            files=[("files", ("shot.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 1024, "image/png"))],
        )
        assert r.status_code == 200, r.text
        alice_review_id = r.json()["review"]["id"]

        # 2. Alice creates Friend Bob (Creator OFF initially) and Friend Carol (Creator ON)
        r = client.post(
            "/api/admin/users",
            cookies=alice_cookies,
            json={"username": "bob", "display_name": "Bob", "password": "amber-otter-lantern-42", "can_create_projects": False},
        )
        assert r.status_code == 200, r.text
        bob_id = r.json()["user"]["id"]
        assert r.json()["user"]["can_create_projects"] is False

        r = client.post(
            "/api/admin/users",
            cookies=alice_cookies,
            json={"username": "carol", "display_name": "Carol", "password": "amber-otter-lantern-42", "can_create_projects": True},
        )
        assert r.status_code == 200, r.text
        carol_id = r.json()["user"]["id"]
        assert r.json()["user"]["can_create_projects"] is True

        # Alice grants Bob commenter access on mend-river
        r = client.post(
            f"/api/admin/users/{bob_id}/grants",
            cookies=alice_cookies,
            json={"scope_type": "project", "project_slug": "mend-river", "scope_value": "mend-river", "permission": "commenter"},
        )
        assert r.status_code == 200, r.text

        # 3. Bob logs in (Creator OFF) -> cannot create projects or API keys
        bob_client = TestClient(client.app)
        r = bob_client.post("/api/auth/login", json={"username": "bob", "password": "amber-otter-lantern-42"})
        assert r.status_code == 200, r.text
        assert r.json()["actor"]["can_create_projects"] is False

        r = bob_client.post("/api/projects", json={"slug": "bobs-game", "name": "Bob's Game"})
        assert r.status_code == 403, f"Expected 403 for non-creator, got {r.status_code}"

        r = bob_client.post("/api/admin/api-keys", json={"name": "Bob Agent"})
        assert r.status_code == 403, f"Expected 403 for non-creator API key, got {r.status_code}"

        # 4. Alice toggles Creator ON for Bob!
        r = client.patch(f"/api/admin/users/{bob_id}", cookies=alice_cookies, json={"can_create_projects": True})
        assert r.status_code == 200 and r.json()["user"]["can_create_projects"] is True

        # Now Bob creates his own private game + Agent API key!
        r = bob_client.post("/api/projects", json={"slug": "bobs-game", "name": "Bob's Game"})
        assert r.status_code == 200, r.text
        assert r.json()["storage_quota_mb"] == 1

        r = bob_client.post("/api/admin/api-keys", json={"name": "Bob Claude Code"})
        assert r.status_code == 200, r.text
        bob_key = r.json()["key"]

        # Bob's agent can read agent-guide
        r = client.get("/api/agent-guide", headers={"X-API-Key": bob_key})
        assert r.status_code == 200, r.text

        # Bob's agent CANNOT upload to Alice's game or read Alice's inbox!
        r = client.post(
            "/api/reviews",
            headers={"X-API-Key": bob_key},
            data={"metadata": json.dumps({"project_slug": "mend-river", "title": "Hijack attempt"})},
        )
        assert r.status_code == 403, f"Bob's agent must not upload to Alice's game: {r.status_code}"

        r = client.get("/api/inbox?project=mend-river", headers={"X-API-Key": bob_key})
        assert r.status_code == 403, f"Bob's agent must not read Alice's inbox: {r.status_code}"

        # Bob's agent CAN upload to Bob's own game
        r = client.post(
            "/api/reviews",
            headers={"X-API-Key": bob_key},
            data={"metadata": json.dumps({"project_slug": "bobs-game", "title": "Mech Walk Cycle"})},
            files=[("files", ("walk.bin", b"A" * (600 * 1024), "application/octet-stream"))],
        )
        assert r.status_code == 200, r.text
        bob_review_id = r.json()["review"]["id"]

        # 5. Storage quota enforcement: Bob's game has 1 MB quota (600 KB used). Another 600 KB upload MUST fail with 413!
        r = client.post(
            "/api/reviews",
            headers={"X-API-Key": bob_key},
            data={"metadata": json.dumps({"project_slug": "bobs-game", "title": "Too Big Upload"})},
            files=[("files", ("huge.bin", b"B" * (600 * 1024), "application/octet-stream"))],
        )
        assert r.status_code == 413, f"Expected 413 quota exceeded, got {r.status_code}: {r.text}"

        # Single-file max limit check (1 MB limit, try 1.2 MB)
        r = client.post(
            "/api/reviews",
            headers={"X-API-Key": alice_key},
            data={"metadata": json.dumps({"project_slug": "mend-river", "title": "Too Big Single File"})},
            files=[("files", ("giant.bin", b"C" * (1200 * 1024), "application/octet-stream"))],
        )
        assert r.status_code == 413, f"Expected 413 max file size, got {r.status_code}: {r.text}"

        # 6. Private-until-shared check: Carol CANNOT see Bob's game or Alice's game
        carol_client = TestClient(client.app)
        r = carol_client.post("/api/auth/login", json={"username": "carol", "password": "amber-otter-lantern-42"})
        assert r.status_code == 200
        r = carol_client.get("/api/projects")
        assert r.status_code == 200 and r.json()["projects"] == []
        r = carol_client.get(f"/api/reviews/{bob_review_id}")
        assert r.status_code == 403

        # Bob shares his game with Carol (commenter) -> Carol CAN now see Bob's game, still CANNOT see Alice's!
        r = bob_client.post(
            f"/api/admin/users/{carol_id}/grants",
            json={"scope_type": "project", "project_slug": "bobs-game", "scope_value": "bobs-game", "permission": "commenter"},
        )
        assert r.status_code == 200, r.text
        # Bob CANNOT grant Carol access to Alice's game!
        r = bob_client.post(
            f"/api/admin/users/{carol_id}/grants",
            json={"scope_type": "project", "project_slug": "mend-river", "scope_value": "mend-river", "permission": "commenter"},
        )
        assert r.status_code == 403, f"Bob must not grant access to Alice's game: {r.status_code}"

        r = carol_client.get(f"/api/reviews/{bob_review_id}")
        assert r.status_code == 200 and r.json()["my_permission"] == "commenter"

        # 7. Bob has owner permissions on bobs-game, commenter on mend-river
        r = bob_client.get("/api/projects")
        perms = {p["slug"]: p["my_permission"] for p in r.json()["projects"]}
        assert perms == {"bobs-game": "owner", "mend-river": "commenter"}, perms

        # Bob's feedback on HIS game is official (advisory=False), on ALICE's game is advisory=True
        r = bob_client.post(f"/api/reviews/{bob_review_id}/feedback", json={"general_comment": "Ship it", "decision": "approved"})
        assert r.status_code == 200 and r.json()["feedback"]["advisory"] is False
        r = bob_client.post(f"/api/reviews/{alice_review_id}/feedback", json={"general_comment": "Love the foam!", "decision": "approved"})
        assert r.status_code == 200 and r.json()["feedback"]["advisory"] is True
        assert "Bob (@bob)" in r.json()["feedback"]["author_name"]

        # 8. Friend ideas into triage queue + attribution + Send to Agent forwarding
        r = bob_client.post(
            "/api/tickets",
            json={
                "project_slug": "mend-river",
                "title": "Add jumping trout splash particles",
                "type": "idea",
                "area": "art",
                "priority": "soon",
                "details": "Would make the river feel alive!",
            },
        )
        assert r.status_code == 200, r.text
        friend_tk = r.json()["ticket"]
        assert friend_tk["advisory"] is True
        assert "Bob (@bob)" in friend_tk["author_name"]

        # Not in Alice's agent inbox yet until Alice forwards it!
        r = client.get("/api/inbox?project=mend-river", headers={"X-API-Key": alice_key})
        assert r.status_code == 200
        assert len(r.json()["tickets"]) == 0

        # Bob CANNOT forward his own ticket on Alice's game
        r = bob_client.post(f"/api/tickets/{friend_tk['id']}/forward")
        assert r.status_code == 403

        # Alice clicks "Send to Agent" -> now in Alice's inbox with Bob's attribution in markdown!
        r = client.post(f"/api/tickets/{friend_tk['id']}/forward", cookies=alice_cookies)
        assert r.status_code == 200, r.text
        r = client.get("/api/inbox?project=mend-river", headers={"X-API-Key": alice_key})
        assert r.status_code == 200
        tks = r.json()["tickets"]
        assert len(tks) == 1 and tks[0]["id"] == friend_tk["id"]
        assert "Bob (@bob)" in tks[0]["markdown"]

        # Bob's agent CANNOT ack Alice's ticket!
        r = client.post(
            "/api/inbox/ack",
            headers={"X-API-Key": bob_key},
            json={"ticket_ids": [friend_tk["id"]], "collected_by": "evil"},
        )
        assert r.status_code == 200
        r = client.get("/api/inbox?project=mend-river", headers={"X-API-Key": alice_key})
        assert len(r.json()["tickets"]) == 1, "Bob's agent must not be able to ack Alice's inbox items!"

        # 9. Site admin can inspect all server storage & raise Bob's quota
        r = client.get("/api/admin/projects", cookies=alice_cookies)
        assert r.status_code == 200
        slugs_on_server = {p["slug"] for p in r.json()["projects"]}
        assert slugs_on_server == {"mend-river", "bobs-game"}
        r = client.patch("/api/projects/bobs-game", cookies=alice_cookies, json={"storage_quota_mb": 5})
        assert r.status_code == 200 and r.json()["storage_quota_mb"] == 5

        # 10. Trusted commenter: Bob upgrades Carol on bobs-game; her posts reach Bob's agent with no forward step
        r = client.get("/api/inbox?project=bobs-game", headers={"X-API-Key": bob_key})
        before_fb = len(r.json()["feedback"])
        r = carol_client.post(f"/api/reviews/{bob_review_id}/feedback", json={"general_comment": "Plain commenter note"})
        assert r.status_code == 200 and r.json()["feedback"]["advisory"] is True
        assert not r.json()["feedback"]["forwarded_at"]
        r = client.get("/api/inbox?project=bobs-game", headers={"X-API-Key": bob_key})
        assert len(r.json()["feedback"]) == before_fb, "plain commenter feedback must wait for the owner"

        r = bob_client.post(
            f"/api/admin/users/{carol_id}/grants",
            json={"scope_type": "project", "project_slug": "bobs-game", "scope_value": "bobs-game", "permission": "trusted"},
        )
        assert r.status_code == 200 and r.json()["grant"]["permission"] == "trusted", r.text
        r = carol_client.get(f"/api/reviews/{bob_review_id}")
        assert r.json()["my_permission"] == "trusted"
        status_before = r.json()["review"]["status"]

        r = carol_client.post(f"/api/reviews/{bob_review_id}/feedback", json={"general_comment": "Trusted note", "decision": "approved"})
        assert r.status_code == 200, r.text
        fb = r.json()["feedback"]
        assert fb["advisory"] is True and fb["forwarded_at"], fb
        assert r.json()["review_status"] == status_before, "trusted feedback must not change review status"

        r = carol_client.post(
            "/api/tickets",
            json={"project_slug": "bobs-game", "title": "Trusted idea", "type": "idea", "area": "art", "priority": "soon"},
        )
        assert r.status_code == 200 and r.json()["ticket"]["forwarded_at"], r.text

        r = client.get("/api/inbox?project=bobs-game", headers={"X-API-Key": bob_key})
        inbox = r.json()
        assert any("Trusted note" in json.dumps(f) for f in inbox["feedback"]), inbox["feedback"]
        assert not any("Plain commenter note" in json.dumps(f) for f in inbox["feedback"])
        assert any(t["title"] == "Trusted idea" for t in inbox["tickets"]), inbox["tickets"]

        # Trusted can't be put on an anonymous share link
        r = bob_client.post(
            "/api/admin/shares",
            json={"scope_type": "project", "project_slug": "bobs-game", "scope_value": "bobs-game", "permission": "trusted"},
        )
        assert r.status_code == 400, r.text

        # Downgrade back to commenter -> held again
        r = bob_client.post(
            f"/api/admin/users/{carol_id}/grants",
            json={"scope_type": "project", "project_slug": "bobs-game", "scope_value": "bobs-game", "permission": "commenter"},
        )
        assert r.status_code == 200
        r = carol_client.post(f"/api/reviews/{bob_review_id}/feedback", json={"general_comment": "Held again"})
        assert r.status_code == 200 and not r.json()["feedback"]["forwarded_at"]

        print("ALL MULTI-CREATOR TESTS PASSED!")


if __name__ == "__main__":
    run_all_tests()
