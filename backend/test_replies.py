"""Tests for replies under feedback, redlines and ideas (/api/replies, roadmap item 4)."""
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


def reply(client: TestClient, target_type: str, target_id, body: str, **kw):
    return client.post("/api/replies", json={"target_type": target_type, "target_id": str(target_id), "body": body, **kw})


def run_all_tests() -> None:
    with tempfile.TemporaryDirectory() as td:
        alice = make_client(Path(td))
        app = sys.modules["app"].app

        r = alice.post("/api/auth/setup", json={"username": "alice", "password": PW})
        assert r.status_code == 200, r.text
        alice_key = r.json()["api_key"]
        agent = TestClient(app, headers={"X-API-Key": alice_key})

        users = {}
        for name in ("bob", "carol", "dave"):
            r = alice.post("/api/admin/users", json={"username": name, "password": PW})
            assert r.status_code == 200, r.text
            users[name] = r.json()["user"]["id"] if "user" in r.json() else r.json()["id"]

        # Alice's agent uploads a review to Mend River.
        r = agent.post(
            "/api/reviews",
            data={"metadata": json.dumps({"project": "Mend River", "project_slug": "mend-river", "title": "Bank R1"})},
            files=[("files", ("bank.png", png_bytes((80, 45)), "image/png"))],
        )
        assert r.status_code == 200, r.text
        review_id = r.json()["review"]["id"]

        # Bob comments, Carol views, Dave has no access.
        for name, perm in (("bob", "commenter"), ("carol", "viewer")):
            r = alice.post(
                f"/api/admin/users/{users[name]}/grants",
                json={"scope_type": "project", "project_slug": "mend-river", "scope_value": "mend-river", "permission": perm},
            )
            assert r.status_code == 200, r.text
        bob, carol, dave = login(app, "bob"), login(app, "carol"), login(app, "dave")

        # Bob leaves feedback and a redline; both are advisory.
        r = bob.post(f"/api/reviews/{review_id}/feedback", json={"general_comment": "The bank lip is too high"})
        assert r.status_code == 200, r.text
        fb_id = r.json()["feedback"]["id"]
        media_id = alice.get(f"/api/reviews/{review_id}").json()["media"][0]["id"]
        r = bob.post(
            f"/api/reviews/{review_id}/redlines",
            json={"media_id": media_id, "kind": "image_redline", "annotations": [], "overall_comment": "Here"},
        )
        assert r.status_code == 200, r.text
        rl_id = r.json()["redline"]["id"]

        # Alice answers Bob, mentioning him (and Dave, who can't see the game, so isn't matched).
        r = reply(alice, "feedback", fb_id, "What did you mean by too high, @bob? cc @dave")
        assert r.status_code == 200, r.text
        rep = r.json()["reply"]
        assert rep["mentions"] == ["bob"], rep
        assert rep["author_role"] == "owner" and rep["author_username"] == "alice", rep
        assert rep["forwarded_at"] is None

        # Bob answers back; Carol (viewer) can read but not reply; Dave can't read.
        r = reply(bob, "feedback", fb_id, "About a hand's width lower, @alice")
        assert r.status_code == 200 and r.json()["reply"]["mentions"] == ["alice"], r.text
        bob_reply_id = r.json()["reply"]["id"]
        assert reply(carol, "feedback", fb_id, "me too").status_code == 403
        r = carol.get(f"/api/reviews/{review_id}")
        fb = next(f for f in r.json()["feedback_history"] if f["id"] == fb_id)
        assert [x["body"][:4] for x in fb["replies"]] == ["What", "Abou"], fb["replies"]
        assert r.json()["can_reply"] is False
        assert bob.get(f"/api/reviews/{review_id}").json()["can_reply"] is True
        r = carol.get(f"/api/replies?target_type=feedback&target_id={fb_id}")
        assert r.status_code == 200 and len(r.json()["replies"]) == 2 and r.json()["can_reply"] is False, r.text
        assert reply(dave, "feedback", fb_id, "hi").status_code == 403
        assert dave.get(f"/api/replies?target_type=feedback&target_id={fb_id}").status_code == 403

        # Alice's agent replies on the redline.
        r = reply(agent, "redline", rl_id, "Fixed in Round 2: lip lowered 20 cm.")
        assert r.status_code == 200, r.text
        assert r.json()["reply"]["author_role"] == "agent", r.json()
        rl = next(x for x in bob.get(f"/api/reviews/{review_id}").json()["redlines"] if x["id"] == rl_id)
        assert rl["replies"][0]["body"].startswith("Fixed"), rl

        # Bad input.
        assert reply(alice, "nonsense", fb_id, "x").status_code == 400
        assert reply(alice, "feedback", 99999, "x").status_code == 404
        assert reply(alice, "feedback", fb_id, "   ").status_code in (400, 422)
        assert reply(alice, "feedback", fb_id, "x" * 5000).status_code == 422

        # Ideas: only the author and the owner can see and reply.
        r = bob.post("/api/tickets", json={"project_slug": "mend-river", "title": "Jumping trout", "type": "idea"})
        assert r.status_code == 200, r.text
        tid = r.json()["ticket"]["id"]
        assert reply(alice, "ticket", tid, "Love it, @bob. Which pool?").status_code == 200
        assert reply(bob, "ticket", tid, "The deep one").status_code == 200
        assert reply(carol, "ticket", tid, "+1").status_code == 403
        assert carol.get(f"/api/replies?target_type=ticket&target_id={tid}").status_code == 403
        tickets = {t["id"]: t for t in bob.get("/api/tickets?project=mend-river").json()["tickets"]}
        assert len(tickets[tid]["replies"]) == 2, tickets[tid]

        # Replies stay out of the agent inbox until the owner forwards one.
        inbox = agent.get("/api/inbox?project=mend-river").json()
        assert inbox["counts"]["replies"] == 0 and inbox["replies"] == [], inbox["counts"]
        assert bob.post(f"/api/replies/{bob_reply_id}/forward").status_code == 403
        r = alice.post(f"/api/replies/{bob_reply_id}/forward")
        assert r.status_code == 200 and r.json()["reply"]["forwarded_at"], r.text
        inbox = agent.get("/api/inbox?project=mend-river").json()
        assert inbox["counts"]["replies"] == 1, inbox["counts"]
        item = inbox["replies"][0]
        assert item["id"] == bob_reply_id and "hand's width" in item["markdown"], item
        assert item["suggested_filename"].endswith(".md"), item
        r = agent.post("/api/inbox/ack", json={"reply_ids": [bob_reply_id], "collected_by": "test"})
        assert r.status_code == 200, r.text
        assert agent.get("/api/inbox?project=mend-river").json()["counts"]["replies"] == 0

        # Deleting: your own reply, or any reply on your game.
        alice_reply_id = fb["replies"][0]["id"]
        assert bob.delete(f"/api/replies/{alice_reply_id}").status_code == 403
        assert carol.delete(f"/api/replies/{bob_reply_id}").status_code == 403
        assert bob.delete(f"/api/replies/{bob_reply_id}").status_code == 200
        assert alice.delete(f"/api/replies/{alice_reply_id}").status_code == 200
        assert alice.delete(f"/api/replies/{alice_reply_id}").status_code == 404

        # Deleting the review removes its feedback and redline replies.
        db = sys.modules["db"]
        with db.get_conn() as conn:
            before = conn.execute("SELECT COUNT(*) FROM replies WHERE review_id = ? AND target_type != 'ticket'", (review_id,)).fetchone()[0]
        assert before == 1, before  # the agent's redline reply
        r = alice.delete(f"/api/reviews/{review_id}")
        assert r.status_code == 200, r.text
        with db.get_conn() as conn:
            after = conn.execute("SELECT COUNT(*) FROM replies WHERE review_id = ? AND target_type != 'ticket'", (review_id,)).fetchone()[0]
        assert after == 0, after

    print("test_replies: all passed")


if __name__ == "__main__":
    run_all_tests()
