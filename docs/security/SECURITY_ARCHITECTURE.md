# Security Architecture

## Trust boundaries

1. Browser -> nginx (`:8080`): HTTPS in production, CSP and security headers.
2. nginx -> API (`:8000`): Docker network, no public exposure of the API.
3. API -> PostgreSQL: credentials from environment, pool with pre-ping.
4. API -> Deriv WebSocket: TLS, per-user token decrypted in memory only.
5. API -> 51Ultron MCP: not connected in Phase 1.

## Authentication

- Email/password with Argon2 via `pwdlib` (`app/security/passwords.py`).
- `verify_password` returns `False` for unknown hash formats instead of raising,
  so a corrupt record cannot become an authentication bypass or a 500.
- JWT bearer tokens (`app/security/tokens.py`) signed with `JWT_SECRET`
  (minimum 32 characters, enforced by settings validation).
- `ACCESS_TOKEN` TTL: `JWT_EXPIRE_MINUTES` (default 1440).
- Every request re-loads the user from the database, so deleting a user takes
  effect immediately.

## Authorization

RBAC in `app/security/rbac.py`. Permissions:

`account.read`, `account.write`, `trade.read`, `trade.write`, `trade.live`,
`agents.read`, `agents.write`, `strategy.write`, `bot.write`, `system.read`,
`system.operate`, `audit.read`, `admin.users`.

| Role | Permissions |
| --- | --- |
| `admin` | all |
| `trader` (default) | account.read/write, trade.read/write, agents.read/write, system.read |
| `viewer` | account.read, trade.read, agents.read, system.read |
| `risk_operator` | account.read, trade.read, system.read, audit.read |

A user with no explicit role is treated as `trader`, so accounts created before
Phase 1 keep working without a data migration. `require_permission("...")`
returns a dependency that raises `403`.

Account isolation: every account, trade and agent query filters by `user_id`.

## Secrets and credential encryption

- `TOKEN_ENCRYPTION_KEY` is a Fernet key from the environment; it is never
  logged, returned or written to the database.
- Stored broker tokens use a versioned envelope: `v1:<fernet-token>`.
- `needs_rotation()` reports `True` for legacy unprefixed values and for values
  decrypted with a rotation key.
- `TOKEN_ENCRYPTION_ROTATION_KEYS` is a comma-separated list used **only** for
  decryption. Rotation procedure:
  1. Generate a new key, set it as `TOKEN_ENCRYPTION_KEY`.
  2. Move the old key into `TOKEN_ENCRYPTION_ROTATION_KEYS`.
  3. Restart. Existing tokens still decrypt.
  4. Re-encrypt (`rotate_token`) per account, then remove the old key.
- Tokens are decrypted only inside the request that needs the broker connection
  and never placed in a response model, log line or audit detail.
- Audit details pass through `_sanitize`, which replaces values for keys such as
  `password`, `token`, `api_token`, `access_token`, `authorization`, `secret`,
  `private_key`, `encrypted_token`, `encrypted_credentials` with `[redacted]`.

## Transport and response hardening

`SecurityHeadersMiddleware` sets on every response:

- `X-Content-Type-Options: nosniff`
- `X-Frame-Options: DENY`
- `Referrer-Policy: no-referrer`
- `Cross-Origin-Opener-Policy: same-origin`
- `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'; base-uri 'none'`
- `Cache-Control: no-store`
- `Strict-Transport-Security` when the request is HTTPS (directly or via
  `X-Forwarded-Proto`)

nginx sets its own headers for the SPA, including a CSP that allows only self
scripts, self styles plus Google Fonts, and self connections.

## Rate limiting

- nginx: `limit_req` on `/api/auth/(login|register)`, 10 requests/minute per IP.
- Application: `RateLimitMiddleware` with a fixed window.
  - Auth bucket: `RATE_LIMIT_AUTH_PER_MINUTE` (default 10) keyed by client IP.
  - Default bucket: `RATE_LIMIT_DEFAULT_PER_MINUTE` (default 120) keyed by user id
    when authenticated, otherwise client IP.
  - `/api/healthz` is exempt so container health checks never consume quota.
  - Exceeding the limit returns `429` with `Retry-After`.
  - The map is bounded and pruned per window to avoid unbounded memory.

## Audit trail

`audit_events` records action, outcome, actor, resource, IP, user agent, method,
path and sanitized detail. Written on a separate session so a rejected login or a
failed request still leaves a record. Recorded actions include
`auth.register`, `auth.login` (allowed and denied), `account.connect`,
`account.disconnect`, `agents.settings.update`, `agents.demo_cycle` and
`trade.submit`.

## Live trading safety

- `LIVE_TRADING_ENABLED` defaults to `false`; `POST /api/trades` returns `403` for
  live accounts while it is false.
- Live accounts additionally require `acknowledge_live_risk`.
- Agents never submit live orders (`app/agent_team.py` returns `signal`).
- `GET /api/system/health` reports the flags so operators can verify them.
- CI asserts live trading is disabled in the built stack.

## Second factor (TOTP)

Status: IMPLEMENTED, TESTED and ENFORCED for any account that confirms a factor.

- `app/security/totp.py` implements RFC 6238 with the standard library and is
  checked against the published test vectors. The verifier accepts one step of
  drift either side and returns the matched step.
- `app/security/mfa.py` stores the secret encrypted with the same Fernet envelope
  as broker tokens, accepts each code once (`last_used_step`), locks the factor
  after five failures for fifteen minutes, and stores recovery codes as argon2
  hashes that are consumed once.
- `POST /api/auth/login` returns a *challenge* token instead of an access token
  when a confirmed factor exists. The challenge token carries `typ=mfa` and
  `decode_access_token` refuses it, so it opens exactly one route:
  `POST /api/auth/mfa/challenge`.
- `POST /api/auth/mfa/enroll`, `/confirm`, `/recovery-codes` and `/disable` manage
  the factor. Disabling needs the password *and* a current code, so a borrowed
  session cannot remove it.
- An administrator with `admin.users` can reset a lost factor
  (`POST /api/admin/users/{id}/mfa/reset`). The reset is audited as
  `admin.mfa.reset`, and the account falls back to password-only sign-in.

### Step-up: a proof that expires

A sign-in proves who is at the keyboard once. Two actions deserve a fresher proof,
because a session left open overnight should not be able to perform them:

| Action | Where it is checked |
| --- | --- |
| Submitting an order with `mode: "live"` | `POST /api/execution/orders` |
| Changing who holds a role | `PUT /api/admin/users/{id}/roles` |

`app/security/step_up.py` answers one question — has this account proven its second
factor within `STEP_UP_WINDOW_SECONDS` (300)? — and raises the same refusal
everywhere:

```json
{"code": "step_up_required", "message": "...", "action": "live order submission", "window_seconds": 300}
```

The refusal is a `403` with that code, and the denial is audited as
`auth.step_up.denied`. `POST /api/auth/mfa/step-up` accepts a current code and
refreshes the window without ending the session, so the operator is not signed out.
`GET /api/auth/mfa/status` reports `step_up_required` and `step_up_expires_at`, and
the Security workspace shows both with a field to prove the factor again.

The rule has one deliberate hole: an account with **no confirmed factor** is not
blocked, because there is nothing to prove with. Live execution stays blocked for
another reason (`LIVE_TRADING_ENABLED=false`), so the hole does not open a path to a
live order; it only means step-up adds nothing for an account that has not enrolled.

Known limits, stated so nobody over-reads the protection:

- There is no SMS or push channel; TOTP and recovery codes are the only methods.
- A reset by an administrator removes the factor without the user's code. That is
  the recovery path for a lost phone, and it is why the admin role is powerful.
- Nothing forces an account to enrol. A deployment is only MFA-protected for the
  accounts that confirmed a factor; `GET /api/auth/mfa/status` reports the truth
  per account.
- Step-up covers live order submission and role changes. Storing broker credentials
  and the emergency stop are not behind it yet.

## Dependency and code scanning

- `pip-audit` on `requirements.txt` (CI). This found the `cryptography` 45.x
  advisories that were fixed in Phase 1.
- `bandit -ll` on `app/` (CI).
- `ruff` with bugbear/simplify rules and `mypy` for the backend.
- `npm audit` runs as part of `npm install`; ESLint for the frontend.

## Secure error handling

- `HTTPException` details are user-safe strings; no stack traces or SQL reach the
  client.
- Deriv errors are mapped by `deriv_http_error()` to a 502 with the provider
  message, never the token.
- Unexpected errors return FastAPI's generic 500 body.

## Backup and recovery

See `docs/operations/DISASTER_RECOVERY.md`.
