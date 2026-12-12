"""Tests for in-app notifications and per-person settings (/api/notifications, roadmap item 5)."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from test_community import png_bytes
from test_multi_creator import make_client

PW = "amber-otter-lantern-42"


def login(app, username: str) -> TestClient:
    c = TestClient(app)
    r = c.post("/api/auth/login", json={"username": username, "password": PW})
    assert r.status_code == 200, r.text
    return c


def kinds(client: TestClient, unread_only: bool = True) -> list[str]:
    body = client.get("/api/notifications").json()
    return [n["kind"] for n in body["notifications"] if not (unread_only and n["read"])]


def read_all(client: TestClient) -> None:
    assert client.post("/api/notifications/read", json={"all": True}).json()["unread"] == 0


def upload(agent: TestClient, title: str, thread: str = "", round_label: str = "") -> str:
    meta = {"project": "Mend River", "project_slug": "mend-river", "title": title}
    if thread:
        meta.update(thread_key=thread, round_label=round_label)
    r = agent.post("/api/reviews", data={"metadata": json.dumps(meta)}, files=[("files", ("a.png", png_bytes(), "image/png"))])
    assert r.status_code == 200, r.text
    return r.json()["review"]["id"]


def run_all_tests() -> None:
    with tempfile.TemporaryDirectory() as td:
        alice = make_client(Path(td))
        app = sys.modules["app"].app
        r = alice.post("/api/auth/setup", json={"username": "alice", "password": PW})
        assert r.status_code == 200, r.text
        agent = TestClient(app, headers={"X-API-Key": r.json()["api_key"]})

        # The game exists before friends are invited.
        first = upload(agent, "Bank R1", "bank", "Round 1")
        assert kinds(alice) == ["new_review"], kinds(alice)  # from her agent
        read_all(alice)

        ids = {}
        for name in ("bob", "carol"):
            r = alice.post("/api/admin/users", json={"username": name, "password": PW})
            assert r.status_code == 200, r.text
            ids[name] = r.json()["user"]["id"]
        for name, perm in (("bob", "commenter"), ("carol", "viewer")):
            r = alice.post(
                f"/api/admin/users/{ids[name]}/grants",
                json={"scope_type": "project", "project_slug": "mend-river", "scope_value": "mend-river", "permission": perm},
            )
            assert r.status_code == 200, r.text
        bob, carol = login(app, "bob"), login(app, "carol")

        # Agents and share links have no bell.
        assert agent.get("/api/notifications").status_code == 403
        assert TestClient(app).get("/api/notifications").status_code in (401, 403)

        # Defaults: everything on.
        prefs = bob.get("/api/notifications/prefs").json()
        assert prefs["enabled"] is True and all(k["on"] for k in prefs["kinds"]), prefs
        assert {k["key"] for k in prefs["kinds"]} >= {"mention", "reply", "new_review", "new_round", "friend_activity", "sent_to_agent"}

        # Bob gives feedback: Alice hears about it.
        r = bob.post(f"/api/reviews/{first}/feedback", json={"general_comment": "Lip too high"})
        assert r.status_code == 200, r.text
        fb_id = r.json()["feedback"]["id"]
        n = alice.get("/api/notifications").json()
        assert n["unread"] == 1 and n["notifications"][0]["kind"] == "friend_activity", n
        assert n["notifications"][0]["review_id"] == first and n["notifications"][0]["target_id"] == str(fb_id)
        assert "bob" in n["notifications"][0]["title"], n["notifications"][0]
        read_all(alice)

        # Alice replies and mentions Carol: Carol gets a mention, Bob (the author) a reply, Alice nothing.
        r = alice.post("/api/replies", json={"target_type": "feedback", "target_id": str(fb_id), "body": "How much lower? @carol thoughts?"})
        assert r.status_code == 200, r.text
        assert kinds(carol) == ["mention"], kinds(carol)
        assert kinds(bob) == ["reply"], kinds(bob)
        assert kinds(alice) == [], kinds(alice)

        # Bob answers: Alice (owner) gets a reply; Carol only hears when mentioned.
        r = bob.post("/api/replies", json={"target_type": "feedback", "target_id": str(fb_id), "body": "A hand's width"})
        assert r.status_code == 200, r.text
        assert kinds(alice) == ["reply"], kinds(alice)
        assert kinds(carol) == ["mention"], kinds(carol)

        # Bob turns replies off: Alice's next reply doesn't reach him.
        r = bob.put("/api/notifications/prefs", json={"kinds": {"reply": False}})
        assert r.status_code == 200 and not next(k for k in r.json()["kinds"] if k["key"] == "reply")["on"], r.text
        read_all(bob)
        alice.post("/api/replies", json={"target_type": "feedback", "target_id": str(fb_id), "body": "Got it"})
        assert kinds(bob) == [], kinds(bob)
        # ...but a mention still does.
        alice.post("/api/replies", json={"target_type": "feedback", "target_id": str(fb_id), "body": "Thanks @bob"})
        assert kinds(bob) == ["mention"], kinds(bob)
        read_all(bob)

        # Bob turns everything off: nothing arrives, settings are kept for when he turns it back on.
        r = bob.put("/api/notifications/prefs", json={"enabled": False})
        assert r.status_code == 200 and r.json()["enabled"] is False, r.text
        assert bob.get("/api/notifications").json()["enabled"] is False
        alice.post("/api/replies", json={"target_type": "feedback", "target_id": str(fb_id), "body": "@bob still there?"})
        assert kinds(bob) == [], kinds(bob)
        r = bob.put("/api/notifications/prefs", json={"enabled": True})
        assert r.json()["enabled"] is True and not next(k for k in r.json()["kinds"] if k["key"] == "reply")["on"]
        assert bob.put("/api/notifications/prefs", json={"kinds": {"nonsense": True}}).status_code == 400

        # Sending Bob's feedback to agents tells him.
        r = alice.post(f"/api/reviews/{first}/feedback/{fb_id}/forward")
        assert r.status_code == 200, r.text
        assert kinds(bob) == ["sent_to_agent"], kinds(bob)
        read_all(bob)
        read_all(carol)
        read_all(alice)

        # A new round of the thread: Bob gave feedback on round 1, so he gets "new round"; Carol a new review.
        upload(agent, "Bank R2", "bank", "Round 2")
        assert kinds(bob) == ["new_round"], kinds(bob)
        assert kinds(carol) == ["new_review"], kinds(carol)
        assert kinds(alice) == ["new_round"], kinds(alice)  # she replied on round 1

        # Marking one read.
        top = carol.get("/api/notifications").json()["notifications"][0]
        r = carol.post("/api/notifications/read", json={"ids": [top["id"]]})
        assert r.json()["unread"] == 0, r.text
        # Can't mark someone else's.
        bob_top = bob.get("/api/notifications").json()["notifications"][0]
        carol.post("/api/notifications/read", json={"ids": [bob_top["id"]]})
        assert bob.get("/api/notifications").json()["unread"] == 1

        # Ideas: Bob's idea reaches Alice; her reply reaches Bob only if he wants replies (he doesn't).
        r = bob.post("/api/tickets", json={"project_slug": "mend-river", "title": "Jumping trout", "type": "idea"})
        tid = r.json()["ticket"]["id"]
        assert kinds(alice) == ["friend_activity", "new_round"], kinds(alice)

    print("test_notifications: all passed")


if __name__ == "__main__":
    run_all_tests()
