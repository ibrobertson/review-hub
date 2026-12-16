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
import html as html_lib
import ipaddress
import logging
import os
import re
import time
import unicodedata
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

from argon2 import PasswordHasher
from argon2 import exceptions as argon2_exceptions
from fastapi import HTTPException, Request

from db import get_conn

logger = logging.getLogger("review_hub.security")

MIN_PASSWORD_LEN = 15
MAX_PASSWORD_LEN = 256

# OWASP minimum for Argon2id: 19 MiB, 2 iterations, 1 lane.
_hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1, hash_len=32, salt_len=16)
# Precomputed dummy hash so missing-user logins take comparable Argon2id time.
_DUMMY_HASH = _hasher.hash("dummy-timing-guard-password-0000")

BLOCKLIST_PATH = Path(__file__).resolve().parent / "common_passwords.txt"
SITE_WORDS = ("reviewhub", "review hub", "review-hub", "reviewstudio", "review studio", "password", "passwordpassword")

LOGIN_WINDOW_SEC = 15 * 60
LOGIN_MAX_FAILURES_IP = 12
LOGIN_MAX_FAILURES_ACCOUNT = 10

_REVIEW_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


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
        logger.warning("Password blocklist not found at %s; leaked-password checks disabled", BLOCKLIST_PATH)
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
    if folded in _blocklist() or folded.strip() in _blocklist():
        return "That password is on a list of common or leaked passwords. Please choose another."
    squashed = _squash(pw)
    if len(set(squashed or folded)) <= 2:
        return "That password is too repetitive. Please choose another."
    seq_patterns = (
        "0123456789" * 30,
        "9876543210" * 30,
        "abcdefghijklmnopqrstuvwxyz" * 10,
        "zyxwvutsrqponmlkjihgfedcba" * 10,
        "qwertyuiopasdfghjklzxcvbnm" * 10,
    )
    if squashed and any(squashed in p for p in seq_patterns):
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
    if not stored or len(password) > MAX_PASSWORD_LEN:
        return False
    if stored.startswith("$argon2"):
        try:
            return _hasher.verify(stored, _nfc(password))
        except (argon2_exceptions.VerificationError, argon2_exceptions.InvalidHashError):
            return False
    # Pre-1.5.0 hashes were made from the password exactly as typed.
    return _verify_scrypt(password, stored)


def verify_password_dummy(password: str) -> None:
    """Run constant-time dummy hash check to mitigate username timing enumeration."""
    try:
        _hasher.verify(_DUMMY_HASH, _nfc(password[:MAX_PASSWORD_LEN]))
    except Exception:
        pass


def password_needs_rehash(stored: str) -> bool:
    if not stored.startswith("$argon2"):
        return True
    try:
        return _hasher.check_needs_rehash(stored)
    except Exception:
        return True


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
    # Only clear per-account failures on successful login; never wipe IP-wide failure
    # counters (otherwise an attacker with one valid account can reset IP lockouts).
    if not username:
        return
    with get_conn() as conn:
        conn.execute("DELETE FROM login_failures WHERE scope = 'user' AND key = ?", (username.lower(),))


# ---- Plain-HTTP guard & trusted proxies ----

def _parse_ip(raw: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if not raw:
        return None
    try:
        addr = ipaddress.ip_address(raw.strip())
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    return addr


def _trusted_networks() -> list[ipaddress._BaseNetwork]:
    nets: list[ipaddress._BaseNetwork] = [ipaddress.ip_network("127.0.0.0/8"), ipaddress.ip_network("::1/128")]
    for part in os.environ.get("REVIEW_HUB_TRUSTED_NETWORKS", "").split(","):
        part = part.strip()
        if part:
            try:
                nets.append(ipaddress.ip_network(part, strict=False))
            except ValueError:
                logger.warning("Ignoring invalid CIDR in REVIEW_HUB_TRUSTED_NETWORKS: %r", part)
    return nets


_DEFAULT_PROXY_NETS: tuple[ipaddress._BaseNetwork, ...] = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("fc00::/7"),
)


def is_trusted_proxy_peer(peer: str) -> bool:
    """Return True if the direct TCP peer is allowed to supply X-Forwarded-* headers."""
    if not peer:
        return False
    if peer == "testclient":
        return True
    addr = _parse_ip(peer)
    if addr is None:
        return False
    if any(addr in net for net in _trusted_networks()):
        return True
    return any(addr in net for net in _DEFAULT_PROXY_NETS)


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
    addr = _parse_ip(peer)
    if addr is not None and any(addr in net for net in _trusted_networks()):
        return
    public = os.environ.get("REVIEW_HUB_PUBLIC_URL", "").strip().rstrip("/")
    where = f" Please use {public} instead." if public else " Please use the site's https:// address instead."
    raise HTTPException(403, "Passwords can't be sent over an unencrypted connection." + where)


# ---- Input validation & HTML sanitization ----

def validate_review_id(review_id: str) -> str:
    rid = (review_id or "").strip()
    if not rid or ".." in rid or not _REVIEW_ID_RE.match(rid):
        raise HTTPException(
            400,
            "Invalid review id: use only letters, numbers, '.', '_' or '-' (no path separators or '..').",
        )
    return rid


def validate_http_url(raw: str | None, max_len: int = 400, field: str = "URL") -> str:
    url = (raw or "").strip()
    if not url:
        return ""
    if len(url) > max_len:
        raise HTTPException(400, f"{field} is too long (max {max_len} characters).")
    if any(ch.isspace() or ord(ch) < 32 for ch in url):
        raise HTTPException(400, f"{field} contains invalid characters.")
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise HTTPException(400, f"{field} must start with http:// or https://.")
    return url


def safe_resolve_under(root: Path, rel: str | Path) -> Path | None:
    """Resolve `rel` under `root` and return the path only if strictly contained within `root`."""
    try:
        root_resolved = root.resolve()
        rel_str = str(rel).lstrip("/")
        if not rel_str:
            return None
        candidate = (root_resolved / rel_str).resolve()
        if root_resolved in candidate.parents:
            return candidate
    except (OSError, ValueError):
        return None
    return None


_ALLOWED_HTML_TAGS = frozenset({
    "a", "b", "blockquote", "br", "code", "dd", "del", "details", "div", "dl", "dt",
    "em", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "i", "li", "ol", "p", "pre",
    "s", "small", "span", "strong", "sub", "summary", "sup", "table", "tbody",
    "td", "tfoot", "th", "thead", "tr", "u", "ul",
})
_VOID_HTML_TAGS = frozenset({"br", "hr"})
_DROP_CONTENT_TAGS = frozenset({"script", "style", "iframe", "object", "embed", "svg", "math", "template", "noscript"})
_ALLOWED_HTML_ATTRS: dict[str, frozenset[str]] = {
    "a": frozenset({"href", "title", "target", "rel"}),
    "th": frozenset({"colspan", "rowspan", "align"}),
    "td": frozenset({"colspan", "rowspan", "align"}),
    "details": frozenset({"open"}),
}
_GLOBAL_HTML_ATTRS = frozenset({"id", "class", "title"})


def _safe_href(val: str) -> str | None:
    v = (val or "").strip()
    if not v or any(ord(c) < 32 for c in v):
        return None
    if v.startswith("#"):
        return v
    parsed = urlparse(v)
    if parsed.scheme.lower() in ("http", "https") and parsed.netloc:
        return v
    return None


class _AllowlistSanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self._drop_depth = 0
        self._stack: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in _DROP_CONTENT_TAGS:
            self._drop_depth += 1
            return
        if self._drop_depth > 0 or t not in _ALLOWED_HTML_TAGS:
            return
        allowed = _GLOBAL_HTML_ATTRS | _ALLOWED_HTML_ATTRS.get(t, frozenset())
        parts: list[str] = []
        has_href = False
        for k, v in attrs:
            kl = k.lower()
            if kl not in allowed or kl.startswith("on"):
                continue
            val = "" if v is None else v
            if kl == "href":
                safe = _safe_href(val)
                if safe is None:
                    continue
                val = safe
                has_href = True
            elif kl == "target":
                if val not in ("_blank", "_self"):
                    continue
            elif kl == "class":
                # Keep only benign CSS identifier tokens
                tokens = [tok for tok in val.split() if re.match(r"^[A-Za-z0-9_-]{1,64}$", tok)]
                if not tokens:
                    continue
                val = " ".join(tokens)
            elif kl == "id":
                if not re.match(r"^[A-Za-z0-9_.:-]{1,128}$", val):
                    continue
            elif kl in ("colspan", "rowspan"):
                if not val.isdigit():
                    continue
            elif kl == "align":
                if val.lower() not in ("left", "center", "right"):
                    continue
            elif kl == "open":
                parts.append("open")
                continue
            parts.append(f'{kl}="{html_lib.escape(val, quote=True)}"')
        if t == "a" and has_href:
            # Always force noopener noreferrer on links
            parts = [p for p in parts if not p.startswith("rel=")]
            parts.append('rel="noopener noreferrer"')
        attr_str = (" " + " ".join(parts)) if parts else ""
        self.out.append(f"<{t}{attr_str}>")
        if t not in _VOID_HTML_TAGS:
            self._stack.append(t)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _DROP_CONTENT_TAGS:
            if self._drop_depth > 0:
                self._drop_depth -= 1
            return
        if self._drop_depth > 0 or t not in _ALLOWED_HTML_TAGS or t in _VOID_HTML_TAGS:
            return
        if t in self._stack:
            while self._stack:
                top = self._stack.pop()
                self.out.append(f"</{top}>")
                if top == t:
                    break

    def handle_data(self, data: str) -> None:
        if self._drop_depth == 0:
            self.out.append(html_lib.escape(data, quote=False))

    def finish(self) -> str:
        while self._stack:
            self.out.append(f"</{self._stack.pop()}>")
        return "".join(self.out)


def sanitize_html(raw: str | None) -> str:
    """Strip scripts, event handlers, and unsafe tags/URLs from untrusted HTML snippets."""
    if not raw:
        return ""
    parser = _AllowlistSanitizer()
    parser.feed(raw)
    parser.close()
    return parser.finish()
