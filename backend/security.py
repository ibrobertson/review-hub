"""Password rules, hashing, login lockouts and the plain-HTTP guard (v1.5.0).

Follows NIST SP 800-63B-4 for passwords and the OWASP Password Storage Cheat Sheet
for hashing. See docs/upgrades/login-security.md.

- Length 15-256, no composition rules, whole-password blocklist check.
- Argon2id (m=19 MiB, t=2, p=1). Old scrypt hashes still verify and are rehashed on login.
- Failed logins are limited per client IP and per account, stored in SQLite so a
  restart doesn't reset them.
- Optionally refuses passwords sent over plain HTTP from untrusted networks.

common_passwords.txt holds the 15+ character entries (lowercased) of SecLists'
xato-net-10-million-passwords-1000000.txt (MIT licence, Daniel Miessler).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import os
import re
import time
import unicodedata
from functools import lru_cache
from pathlib import Path

from argon2 import PasswordHasher
from argon2 import exceptions as argon2_exceptions
from fastapi import HTTPException, Request

from db import get_conn

MIN_PASSWORD_LEN = 15
MAX_PASSWORD_LEN = 256

# OWASP minimum for Argon2id: 19 MiB, 2 iterations, 1 lane.
_hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1, hash_len=32, salt_len=16)

BLOCKLIST_PATH = Path(__file__).resolve().parent / "common_passwords.txt"
SITE_WORDS = ("reviewhub", "review hub", "review-hub", "password", "passwordpassword")

LOGIN_WINDOW_SEC = 15 * 60
LOGIN_MAX_FAILURES_IP = 12
LOGIN_MAX_FAILURES_ACCOUNT = 10


# ---- Passwords ----

def _nfc(password: str) -> str:
    return unicodedata.normalize("NFC", password)


@lru_cache(maxsize=1)
def _blocklist() -> frozenset[str]:
    try:
        return frozenset(
            line.strip() for line in BLOCKLIST_PATH.read_text(encoding="utf-8", errors="ignore").splitlines() if line.strip()
        )
    except FileNotFoundError:
        return frozenset()


def _squash(s: str) -> str:
    return re.sub(r"[^0-9a-z]", "", s.casefold())


def password_problem(password: str, username: str = "", display_name: str = "") -> str | None:
    """Return why a new password isn't allowed, or None if it's fine."""
    pw = _nfc(password)
    if len(pw) < MIN_PASSWORD_LEN:
        return f"Password must be at least {MIN_PASSWORD_LEN} characters. A few random words work well."
    if len(pw) > MAX_PASSWORD_LEN:
        return f"Password can be at most {MAX_PASSWORD_LEN} characters."
    folded = pw.casefold()
    if folded in _blocklist():
        return "That password is on a list of common or leaked passwords. Please choose another."
    squashed = _squash(pw)
    if len(set(squashed or folded)) <= 2:
        return "That password is too repetitive. Please choose another."
    if squashed and (squashed in "0123456789" * 30 or squashed in "abcdefghijklmnopqrstuvwxyz" * 10
                     or squashed in "qwertyuiopasdfghjklzxcvbnm" * 10):
        return "That password is a simple sequence. Please choose another."
    context = {_squash(w) for w in (username, display_name, *SITE_WORDS) if w and _squash(w)}
    for word in context:
        if squashed == word or squashed.rstrip("0123456789") == word:
            return "That password is too close to your name or the site's name. Please choose another."
    return None


def require_good_password(password: str, username: str = "", display_name: str = "") -> None:
    problem = password_problem(password, username, display_name)
    if problem:
        raise HTTPException(400, problem)


def hash_password(password: str) -> str:
    return _hasher.hash(_nfc(password))


def _verify_scrypt(password: str, stored: str) -> bool:
    try:
        parts = stored.split("$")
        if len(parts) != 6 or parts[0] != "scrypt":
            return False
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt = base64.b64decode(parts[4])
        expected = base64.b64decode(parts[5])
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=len(expected),
                                maxmem=256 * 1024 * 1024)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def verify_password(password: str, stored: str) -> bool:
    if not stored:
        return False
    if stored.startswith("$argon2"):
        try:
            return _hasher.verify(stored, _nfc(password))
        except (argon2_exceptions.VerificationError, argon2_exceptions.InvalidHashError):
            return False
    # Pre-1.5.0 hashes were made from the password exactly as typed.
    return _verify_scrypt(password, stored)


def password_needs_rehash(stored: str) -> bool:
    if not stored.startswith("$argon2"):
        return True
    try:
        return _hasher.check_needs_rehash(stored)
    except Exception:
        return True


def is_weak_existing_password(password: str, username: str = "", display_name: str = "") -> bool:
    return password_problem(password, username, display_name) is not None


# ---- Login lockouts (SQLite, survives restarts) ----

def _recent_failures(conn, scope: str, key: str, now: float) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM login_failures WHERE scope = ? AND key = ? AND at > ?",
        (scope, key, now - LOGIN_WINDOW_SEC),
    ).fetchone()
    return int(row["n"])


def check_login_rate_limit(client_ip: str, username: str = "") -> None:
    now = time.time()
    with get_conn() as conn:
        conn.execute("DELETE FROM login_failures WHERE at < ?", (now - LOGIN_WINDOW_SEC,))
        if _recent_failures(conn, "ip", client_ip, now) >= LOGIN_MAX_FAILURES_IP:
            raise HTTPException(429, "Too many failed sign-in attempts from your network. Please wait 15 minutes and try again.")
        if username and _recent_failures(conn, "user", username.lower(), now) >= LOGIN_MAX_FAILURES_ACCOUNT:
            raise HTTPException(429, "Too many failed sign-in attempts for this account. Please wait 15 minutes and try again.")


def record_login_failure(client_ip: str, username: str = "") -> None:
    # Own connection, so the record survives the caller's transaction rolling back on the HTTP error.
    now = time.time()
    with get_conn() as conn:
        conn.execute("INSERT INTO login_failures (scope, key, at) VALUES ('ip', ?, ?)", (client_ip, now))
        if username:
            conn.execute("INSERT INTO login_failures (scope, key, at) VALUES ('user', ?, ?)", (username.lower(), now))


def clear_login_failures(client_ip: str, username: str = "") -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM login_failures WHERE scope = 'ip' AND key = ?", (client_ip,))
        if username:
            conn.execute("DELETE FROM login_failures WHERE scope = 'user' AND key = ?", (username.lower(),))


# ---- Plain-HTTP guard ----

def _trusted_networks() -> list[ipaddress._BaseNetwork]:
    nets: list[ipaddress._BaseNetwork] = [ipaddress.ip_network("127.0.0.0/8"), ipaddress.ip_network("::1/128")]
    for part in os.environ.get("REVIEW_HUB_TRUSTED_NETWORKS", "").split(","):
        part = part.strip()
        if part:
            try:
                nets.append(ipaddress.ip_network(part, strict=False))
            except ValueError:
                pass
    return nets


def require_protected_channel(request: Request) -> None:
    """Refuse passwords sent over plain HTTP from untrusted networks.

    REVIEW_HUB_PLAIN_HTTP_PASSWORDS=allow (default, for local installs) or deny.
    With deny, a password request is accepted only if it arrived over HTTPS, or the
    direct peer is on a trusted network: localhost, plus REVIEW_HUB_TRUSTED_NETWORKS
    (for example a Tailscale range, whose tunnel is encrypted, or the Docker gateway
    a same-host HTTPS proxy such as Tailscale Funnel connects from). Only the direct
    peer address is used, never X-Forwarded-* headers, which clients can forge.
    """
    mode = os.environ.get("REVIEW_HUB_PLAIN_HTTP_PASSWORDS", "allow").strip().lower()
    if mode != "deny":
        return
    if request.url.scheme == "https":
        return
    peer = request.client.host if request.client else ""
    try:
        addr = ipaddress.ip_address(peer)
    except ValueError:
        addr = None
    if addr is not None and any(addr in net for net in _trusted_networks()):
        return
    public = os.environ.get("REVIEW_HUB_PUBLIC_URL", "").strip().rstrip("/")
    where = f" Please use {public} instead." if public else " Please use the site's https:// address instead."
    raise HTTPException(403, "Passwords can't be sent over an unencrypted connection." + where)
