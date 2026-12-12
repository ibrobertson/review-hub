"""Tests for v1.5.0: password rules, Argon2id upgrade, lockouts, plain-HTTP guard and backups."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import sqlite3
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from test_multi_creator import make_client

GOOD = "amber-otter-lantern-42"


def old_scrypt_hash(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def run_all_tests() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        os.environ["REVIEW_HUB_BACKUP_DIR"] = str(tmp / "backups")
        admin = make_client(tmp / "data")
        import db

        # Password rules at setup
        for bad, why in [("short-pass", "at least 15"), ("000000000000000", "common or leaked"),
                         ("aaaaaaaaaaaaaaaaaa", "repetitive"), ("123456789012345678", "sequence")]:
            r = admin.post("/api/auth/setup", json={"username": "alice", "password": bad})
            assert r.status_code == 400 and (why in r.text or "common or leaked" in r.text), (bad, r.text)
        r = admin.post("/api/auth/setup", json={"username": "alice", "password": GOOD})
        assert r.status_code == 200, r.text
        with sqlite3.connect(db.DB_PATH) as c:
            assert c.execute("SELECT password_hash FROM users WHERE username='alice'").fetchone()[0].startswith("$argon2id$")

        # Admin-created friend must choose their own password; name-based passwords refused
        r = admin.post("/api/admin/users", json={"username": "bobthebuilder", "password": "bobthebuilder2026"})
        assert r.status_code == 400 and "your name" in r.text, r.text
        r = admin.post("/api/admin/users", json={"username": "bob", "password": "temporary-river-stone"})
        assert r.status_code == 200, r.text
        bob = TestClient(admin.app)
        r = bob.post("/api/auth/login", json={"username": "bob", "password": "temporary-river-stone"})
        assert r.status_code == 200 and r.json()["actor"]["user"]["must_change_password"] is True
        r = bob.post("/api/auth/password", json={"current_password": "temporary-river-stone", "new_password": "bob-own-quiet-meadow"})
        assert r.status_code == 200, r.text
        assert bob.get("/api/auth/me").json()["user"]["must_change_password"] is False

        # Legacy scrypt user with a short password: logs in, hash upgraded to Argon2id, asked to change
        with sqlite3.connect(db.DB_PATH) as c:
            c.execute(
                "INSERT INTO users (username, display_name, password_hash, role, can_create_projects, active, created_at) "
                "VALUES ('carol', 'Carol', ?, 'friend', 0, 1, '2026-01-01T00:00:00Z')",
                (old_scrypt_hash("oldpw123"),),
            )
        carol = TestClient(admin.app)
        r = carol.post("/api/auth/login", json={"username": "carol", "password": "oldpw123"})
        assert r.status_code == 200, r.text
        assert r.json()["actor"]["user"]["must_change_password"] is True
        with sqlite3.connect(db.DB_PATH) as c:
            assert c.execute("SELECT password_hash FROM users WHERE username='carol'").fetchone()[0].startswith("$argon2id$")
        assert TestClient(admin.app).post("/api/auth/login", json={"username": "carol", "password": "oldpw123"}).status_code == 200

        # Per-account lockout: 10 failures from 10 different addresses lock the account, even for the right password
        for i in range(10):
            r = TestClient(admin.app).post(
                "/api/auth/login", json={"username": "carol", "password": "wrong"},
                headers={"X-Forwarded-For": f"203.0.113.{i}"},
            )
            assert r.status_code == 401, r.status_code
        r = TestClient(admin.app).post(
            "/api/auth/login", json={"username": "carol", "password": "oldpw123"}, headers={"X-Forwarded-For": "198.51.100.7"}
        )
        assert r.status_code == 429 and "this account" in r.text, r.text
        with sqlite3.connect(db.DB_PATH) as c:  # stored in SQLite, so it survives restarts
            assert c.execute("SELECT COUNT(*) FROM login_failures WHERE scope='user' AND key='carol'").fetchone()[0] == 10
        # Other accounts are unaffected
        assert TestClient(admin.app).post("/api/auth/login", json={"username": "bob", "password": "bob-own-quiet-meadow"}).status_code == 200

        # Plain-HTTP guard
        os.environ["REVIEW_HUB_PLAIN_HTTP_PASSWORDS"] = "deny"
        os.environ["REVIEW_HUB_PUBLIC_URL"] = "https://hub.example"
        try:
            r = TestClient(admin.app).post("/api/auth/login", json={"username": "bob", "password": "bob-own-quiet-meadow"})
            assert r.status_code == 403 and "https://hub.example" in r.text, r.text
            # Forged X-Forwarded-Proto from an untrusted peer doesn't help
            r = TestClient(admin.app).post(
                "/api/auth/login", json={"username": "bob", "password": "bob-own-quiet-meadow"},
                headers={"X-Forwarded-Proto": "https"},
            )
            assert r.status_code == 403, r.text
            r = TestClient(admin.app, base_url="https://testserver").post(
                "/api/auth/login", json={"username": "bob", "password": "bob-own-quiet-meadow"}
            )
            assert r.status_code == 200, r.text
            os.environ["REVIEW_HUB_TRUSTED_NETWORKS"] = "100.64.0.0/10, 172.16.0.0/12"
            for ip, want in [("100.112.133.53", 200), ("172.26.0.1", 200), ("10.0.0.27", 403), ("127.0.0.1", 200)]:
                r = TestClient(admin.app, client=(ip, 50000)).post(
                    "/api/auth/login", json={"username": "bob", "password": "bob-own-quiet-meadow"}
                )
                assert r.status_code == want, (ip, r.status_code, r.text)
            # Non-password requests are never blocked
            assert TestClient(admin.app, client=("10.0.0.27", 1)).get("/api/health").status_code == 200
        finally:
            for k in ("REVIEW_HUB_PLAIN_HTTP_PASSWORDS", "REVIEW_HUB_PUBLIC_URL", "REVIEW_HUB_TRUSTED_NETWORKS"):
                os.environ.pop(k, None)

        # Backups: friends can't, admin can; second backup links unchanged media
        (db.UPLOADS_DIR / "demo").mkdir(parents=True, exist_ok=True)
        (db.UPLOADS_DIR / "demo" / "shot.png").write_bytes(b"\x89PNG" + b"\x00" * 50_000)
        assert bob.get("/api/admin/backups").status_code == 403
        assert bob.post("/api/admin/backups").status_code == 403
        r = admin.post("/api/admin/backups")
        assert r.status_code == 200, r.text
        first = r.json()["backup"]
        assert first["ok"] and first["files"] == 1 and first["files_linked"] == 0, first
        bdir = Path(first["path"])
        with sqlite3.connect(bdir / "review_hub.db") as c:
            assert c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 3

        # Make the first backup look a day older so the second one gets its own name
        older = bdir.parent / "20200101-030000"
        bdir.rename(older)
        r = admin.post("/api/admin/backups")
        second = r.json()["backup"]
        assert second["ok"] and second["files_linked"] == 1 and second["bytes_copied"] == 0, second
        a = older / "uploads" / "demo" / "shot.png"
        b = Path(second["path"]) / "uploads" / "demo" / "shot.png"
        assert a.stat().st_ino == b.stat().st_ino, "unchanged file should be hard-linked"

        # Retention: 7 daily + 4 weekly
        import backup as backup_mod
        root = Path(os.environ["REVIEW_HUB_BACKUP_DIR"])
        for day in range(1, 29):  # 28 old daily backups in Feb 2020
            (root / f"202002{day:02d}-030000").mkdir()
        backup_mod._prune(root)
        names = sorted(p.name for p in backup_mod._snapshots(root))
        # newest day (today's) + 6 newest Feb days daily; plus newest of 3 more ISO weeks
        assert len(names) <= 7 + 4, names
        assert Path(second["path"]).name in names
        assert "20200101-030000" not in names, names
        overview = admin.get("/api/admin/backups").json()
        assert overview["enabled"] and overview["last"]["ok"] and json.dumps(overview)

        print("ALL SECURITY & BACKUP TESTS PASSED!")


if __name__ == "__main__":
    run_all_tests()
