"""Tests for agent key expiry and the unused-key flag (/api/admin/api-keys)."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from test_multi_creator import make_client


def run_all_tests() -> None:
    with tempfile.TemporaryDirectory() as td:
        admin = make_client(Path(td))
        db = sys.modules["db"]

        r = admin.post("/api/auth/setup", json={"username": "alice", "password": "amber-otter-lantern-42"})
        assert r.status_code == 200, r.text

        # A key that never expires, and one that expires in 30 days.
        r = admin.post("/api/admin/api-keys", json={"name": "Forever"})
        assert r.status_code == 200, r.text
        forever_key, forever = r.json()["key"], r.json()["api_key"]
        assert forever["expires_at"] == "" and not forever["expired"] and not forever["unused"], forever
        assert "key_hash" not in forever, forever

        r = admin.post("/api/admin/api-keys", json={"name": "Month", "expires_in_days": 30})
        assert r.status_code == 200, r.text
        month_key, month = r.json()["key"], r.json()["api_key"]
        assert month["expires_at"] > month["created_at"], month

        # Out-of-range expiry is refused.
        for bad in (0, -5, 5000):
            r = admin.post("/api/admin/api-keys", json={"name": "Bad", "expires_in_days": bad})
            assert r.status_code == 422, (bad, r.text)

        # Both keys work today.
        for k in (forever_key, month_key):
            r = admin.get("/api/auth/me", headers={"x-api-key": k})
            assert r.status_code == 200 and r.json()["kind"] == "agent", r.text

        # Once the expiry date passes, the key is refused and listed as expired.
        with db.get_conn() as conn:
            conn.execute("UPDATE api_keys SET expires_at = '2020-01-01T00:00:00Z' WHERE id = ?", (month["id"],))
        r = admin.get("/api/auth/me", headers={"x-api-key": month_key})
        assert r.status_code == 401 and "expired" in r.text, r.text
        keys = {k["id"]: k for k in admin.get("/api/admin/api-keys").json()["api_keys"]}
        assert keys[month["id"]]["expired"] and not keys[month["id"]]["unused"], keys[month["id"]]

        # A key last used over 60 days ago is flagged unused; using it clears the flag.
        with db.get_conn() as conn:
            conn.execute(
                "UPDATE api_keys SET last_used_at = '2020-01-01T00:00:00Z', created_at = '2019-06-01T00:00:00Z' WHERE id = ?",
                (forever["id"],),
            )
        body = admin.get("/api/admin/api-keys").json()
        assert body["unused_after_days"] == 60, body
        assert {k["id"]: k for k in body["api_keys"]}[forever["id"]]["unused"], body
        admin.get("/api/auth/me", headers={"x-api-key": forever_key})
        keys = {k["id"]: k for k in admin.get("/api/admin/api-keys").json()["api_keys"]}
        assert not keys[forever["id"]]["unused"], keys[forever["id"]]

        # A key created long ago and never used is flagged too; revoked keys are not.
        r = admin.post("/api/admin/api-keys", json={"name": "Old never used"})
        old = r.json()["api_key"]
        with db.get_conn() as conn:
            conn.execute("UPDATE api_keys SET created_at = '2019-06-01T00:00:00Z' WHERE id = ?", (old["id"],))
        keys = {k["id"]: k for k in admin.get("/api/admin/api-keys").json()["api_keys"]}
        assert keys[old["id"]]["unused"], keys[old["id"]]
        admin.delete(f"/api/admin/api-keys/{old['id']}")
        keys = {k["id"]: k for k in admin.get("/api/admin/api-keys").json()["api_keys"]}
        assert keys[old["id"]]["revoked"] and not keys[old["id"]]["unused"], keys[old["id"]]

    print("test_api_key_hygiene: all passed")


if __name__ == "__main__":
    run_all_tests()
