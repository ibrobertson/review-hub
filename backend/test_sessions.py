"""Tests for the signed-in devices list (/api/auth/sessions)."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from test_multi_creator import make_client

LAPTOP_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
PHONE_UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1"


def run_all_tests() -> None:
    with tempfile.TemporaryDirectory() as td:
        admin = make_client(Path(td))
        app = sys.modules["app"].app

        r = admin.post("/api/auth/setup", json={"username": "alice", "password": "amber-otter-lantern-42"})
        assert r.status_code == 200, r.text
        alice_key = r.json()["api_key"]
        r = admin.post("/api/admin/users", json={"username": "bob", "password": "bob-start-river-stone"})
        assert r.status_code == 200, r.text

        # Bob signs in from a laptop, a phone and a tablet.
        laptop = TestClient(app, headers={"user-agent": LAPTOP_UA, "x-forwarded-for": "81.2.69.160"})
        phone = TestClient(app, headers={"user-agent": PHONE_UA})
        tablet = TestClient(app)
        for c in (laptop, phone, tablet):
            r = c.post("/api/auth/login", json={"username": "bob", "password": "bob-start-river-stone"})
            assert r.status_code == 200, r.text

        # The list shows Bob's three browsers (not Alice's), marks the current one, and records browser and address.
        r = laptop.get("/api/auth/sessions")
        assert r.status_code == 200, r.text
        sessions = r.json()["sessions"]
        assert len(sessions) == 3, sessions
        current = [s for s in sessions if s["current"]]
        assert len(current) == 1 and current[0]["user_agent"] == LAPTOP_UA, current
        # The address is stored for the admin, but not sent to the browser.
        assert "ip" not in current[0], current[0]
        with sys.modules["db"].get_conn() as conn:
            ips = {r["ip"] for r in conn.execute("SELECT ip FROM sessions").fetchall()}
        assert "81.2.69.160" in ips, ips
        assert all(s["id"] and s["last_seen_at"] for s in sessions), sessions
        assert "token_hash" not in sessions[0], sessions[0]
        phone_id = next(s["id"] for s in sessions if s["user_agent"] == PHONE_UA)

        # Agents, guests and other users can't list or sign out Bob's devices.
        r = TestClient(app).get("/api/auth/sessions", headers={"authorization": f"Bearer {alice_key}"})
        assert r.status_code == 401, r.text
        r = TestClient(app).get("/api/auth/sessions")
        assert r.status_code == 401, r.text
        r = admin.get("/api/auth/sessions")
        assert r.status_code == 200 and len(r.json()["sessions"]) == 1, r.text
        r = admin.delete(f"/api/auth/sessions/{phone_id}")
        assert r.status_code == 404, r.text
        assert phone.get("/api/auth/me").json()["kind"] == "friend"

        # Signing out the phone from the laptop ends the phone's session only.
        r = laptop.delete(f"/api/auth/sessions/{phone_id}")
        assert r.status_code == 200 and r.json()["signed_out_current"] is False, r.text
        assert phone.get("/api/auth/me").json()["kind"] != "friend"
        assert laptop.get("/api/auth/me").json()["kind"] == "friend"
        r = laptop.delete(f"/api/auth/sessions/{phone_id}")
        assert r.status_code == 404, r.text

        # "Sign out all other devices" leaves only the laptop.
        r = laptop.post("/api/auth/sessions/sign-out-others")
        assert r.status_code == 200 and r.json()["signed_out"] == 1, r.text
        assert tablet.get("/api/auth/me").json()["kind"] != "friend"
        sessions = laptop.get("/api/auth/sessions").json()["sessions"]
        assert len(sessions) == 1 and sessions[0]["current"], sessions

        # Signing out the current device from the list signs this browser out.
        r = laptop.delete(f"/api/auth/sessions/{sessions[0]['id']}")
        assert r.status_code == 200 and r.json()["signed_out_current"] is True, r.text
        assert laptop.get("/api/auth/me").json()["kind"] != "friend"

    print("test_sessions: all passed")


if __name__ == "__main__":
    run_all_tests()
