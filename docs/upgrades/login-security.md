# Upgrade plan: login security

Status: **proposed, not started** (written 2026-12-12). A later version can pick this up as-is.

Goal: bring Review Hub's sign-in to current best practice. Passkeys become the main way in; passwords stay as a backup and follow NIST SP 800-63B-4 (final, August 2025) and the OWASP Password Storage Cheat Sheet.

## Where things stand (v1.4.0)

| | Now | Target |
|---|---|---|
| Minimum password length | 6 | **15** (NIST, password as the only factor) |
| Maximum length | not checked | allow at least 64 |
| Composition rules | none ✓ | none (NIST forbids them) |
| Breached/common password check | none | **reject**, against a bundled offline list (no outside calls) |
| Forced periodic change | none ✓ | none (only after a known compromise) |
| Paste and password managers | allowed ✓ | must stay allowed |
| Hashing | scrypt N=2^14, r=8, p=1 (16 MiB), `backend/auth.py` `hash_password` | **Argon2id m=19 MiB, t=2, p=1** (OWASP minimum) |
| Failed-login limit | per IP, in memory (lost on restart) | per IP **and per account**, stored in SQLite |
| Transport | depends on how the site is reached | password endpoints refuse plain HTTP unless the deployment trusts the network |
| Friend accounts | admin types the friend's password | one-time invite/reset link; the friend sets their own |

The current scrypt setting is below OWASP: at N=2^14 OWASP wants p=5, not p=1.

## Phase 1: password hardening (about an hour)

1. **Argon2id with rehash on login.** Add `argon2-cffi` to `requirements.txt`. New hashes use `argon2id$...`. `verify_password` keeps accepting `scrypt$...`; on a successful login with an old hash, rehash and store the new one. No resets needed.
2. **Length 15–64+.** Enforce in setup, create user, admin reset and change password (backend and the `PasswordModal` / `AuthScreen` / `AdminView` hints). Existing shorter passwords keep working; on next login the user is asked to choose a longer one (or add a passkey once Phase 2 exists).
3. **Blocklist.** Ship a common/breached password list (for example the top 100k from a public breach corpus) in the image; reject exact matches (whole password, case-folded, not substrings), plus context words such as the username and "reviewhub".
4. **Per-account limit.** Move `_login_failures` into a SQLite table keyed by IP and by username, so limits survive restarts and an attacker rotating IPs still hits the account limit.
5. **No passwords over plain HTTP.** New setting `REVIEW_HUB_PASSWORD_HTTP` (default `deny`): login, setup and password change return 403 unless the request is HTTPS (directly or via `X-Forwarded-Proto` from a trusted proxy) or comes from localhost / a configured trusted network (for example a Tailscale range). Deployments can also close the plain-HTTP port at the firewall.
6. Tests in `backend/test_multi_creator.py` / `test_password_change.py`: old scrypt hash logs in and is upgraded; short and blocklisted passwords rejected; per-account limit; HTTP refusal.

## Phase 2: passkeys and invite links (bigger)

1. **Passkeys (WebAuthn)** with the open-source `webauthn` (py_webauthn) library; no outside service.
   - Table `passkeys` (user_id, credential_id, public_key, sign_count, transports, name, created_at, last_used_at).
   - Endpoints: `/api/auth/passkey/register/begin|finish` (signed-in users), `/api/auth/passkey/login/begin|finish` (discoverable credentials, empty `allowCredentials`, so no username needed).
   - `rp_id` = the public hostname (setting `REVIEW_HUB_RP_ID`, defaulting to the host of `REVIEW_HUB_PUBLIC_URL`). Passkeys only work on that HTTPS origin; if the hostname ever changes, everyone registers again.
   - UI: "Sign in with a passkey" on the login screen (with form autofill), and a Passkeys section next to Change password (add, rename, remove).
   - Works with Google Password Manager (syncs across Chrome on Linux, Windows, Mac and Android), iCloud Keychain, 1Password, Android/iOS devices.
2. **Passkey-only accounts.** A per-user switch that turns off password login, with one-time recovery codes (shown once, stored hashed). Recommended for the site admin account.
3. **Invite and reset links.** Admin creates a user without a password and gets a one-time link (expires in 24 h, stored hashed); the friend opens it on the HTTPS address and sets a password or registers a passkey. Same flow for resets. The admin never sees or sends a password.

## Why passkeys

- Nothing secret crosses the network: the device signs a one-time challenge.
- Phishing-resistant: a passkey only works on the site it was made for. NIST: "Passwords are not phishing-resistant."
- A leaked database holds only public keys, useless to an attacker.

## Sources

- NIST SP 800-63B-4, password verifier rules: <https://pages.nist.gov/800-63-4/sp800-63b/authenticators#passwordver>
- NIST SP 800-63B-4, passwords appendix: <https://pages.nist.gov/800-63-4/sp800-63b/passwords>
- OWASP Password Storage Cheat Sheet: <https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html>
- Google Password Manager passkeys: <https://support.google.com/chrome/answer/13168025>
- Discoverable credentials: <https://web.dev/articles/webauthn-discoverable-credentials>
- py_webauthn: <https://pypi.org/project/webauthn>
