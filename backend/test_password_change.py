"""Tests for users changing their own password (POST /api/auth/password)."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from test_multi_creator import make_client


def run_all_tests() -> None:
    with tempfile.TemporaryDirectory() as td:
        admin = make_client(Path(td))
        app = sys.modules["app"].app

        r = admin.post("/api/auth/setup", json={"username": "alice", "password": "amber-otter-lantern-42"})
        assert r.status_code == 200, r.text
        alice_key = r.json()["api_key"]
        r = admin.post("/api/admin/users", json={"username": "bob", "password": "bob-start-river-stone"})
        assert r.status_code == 200, r.text

        # Bob signs in from two browsers.
        laptop, phone = TestClient(app), TestClient(app)
        for c in (laptop, phone):
            r = c.post("/api/auth/login", json={"username": "bob", "password": "bob-start-river-stone"})
            assert r.status_code == 200, r.text

        # Wrong current password, too short, unchanged: all refused.
        r = laptop.post("/api/auth/password", json={"current_password": "nope", "new_password": "bob-new-quiet-meadow-1"})
        assert r.status_code == 400 and "incorrect" in r.text, r.text
        r = laptop.post("/api/auth/password", json={"current_password": "bob-start-river-stone", "new_password": "short"})
        assert r.status_code == 400, r.text
        r = laptop.post("/api/auth/password", json={"current_password": "bob-start-river-stone", "new_password": "bob-start-river-stone"})
        assert r.status_code == 400, r.text

        # Agent API keys and anonymous visitors can't change a password.
        r = TestClient(app).post(
            "/api/auth/password",
            headers={"X-API-Key": alice_key},
            json={"current_password": "amber-otter-lantern-42", "new_password": "agent-set-long-pass-77"},
        )
        assert r.status_code == 401, r.text
        r = TestClient(app).post("/api/auth/password", json={"current_password": "x", "new_password": "whatever-long-pass-88"})
        assert r.status_code == 401, r.text

        # Bob changes it from the laptop.
        r = laptop.post("/api/auth/password", json={"current_password": "bob-start-river-stone", "new_password": "bob-new-quiet-meadow-1"})
        assert r.status_code == 200, r.text

        # Laptop stays signed in; the phone session is gone; Alice is untouched.
        assert laptop.get("/api/auth/me").json()["kind"] == "friend"
        assert phone.get("/api/auth/me").json()["kind"] == "anonymous"
        assert admin.get("/api/auth/me").json()["kind"] == "owner"

        # Old password no longer works; the new one does.
        fresh = TestClient(app)
        assert fresh.post("/api/auth/login", json={"username": "bob", "password": "bob-start-river-stone"}).status_code == 401
        assert fresh.post("/api/auth/login", json={"username": "bob", "password": "bob-new-quiet-meadow-1"}).status_code == 200

        print("ALL PASSWORD CHANGE TESTS PASSED!")


if __name__ == "__main__":
    run_all_tests()
