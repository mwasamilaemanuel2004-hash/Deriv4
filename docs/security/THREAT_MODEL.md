# Threat Model

Scope: the Deriv4 deployment as shipped (single host, Docker Compose, Postgres,
one API process, nginx SPA). Assets: broker API tokens, user credentials, trade
history, agent configuration, audit trail.

## Assets and impact

| Asset | Impact if lost |
| --- | --- |
| Deriv API tokens | Full control of a user's broker account |
| `TOKEN_ENCRYPTION_KEY` | Decrypts every stored token |
| `JWT_SECRET` | Mint sessions for any user |
| User password hashes | Offline cracking, credential reuse |
| Trade history / positions | Financial and privacy exposure |
| Audit trail | Loss of accountability |
| `LIVE_TRADING_ENABLED` control | Unintended real-money orders |

## Threats

### T1. Stolen broker token used from the UI

- Vector: XSS or a leaked session in the browser, or a stolen database dump.
- Mitigations: tokens are never returned to the browser; stored values are
  encrypted with a key that lives only in the API environment; CSP on both API
  and SPA; `Cache-Control: no-store`.
- Residual: an attacker with both a session and the API can submit orders within
  stake limits. Live orders additionally need the deployment switch and the
  acknowledgement flag.

### T2. Database dump exfiltration

- Vector: backup leak or SQL injection.
- Mitigations: parameterised SQLAlchemy queries; tokens encrypted at rest;
  passwords Argon2; audit details sanitized.
- Residual: encrypted tokens are decryptable if `TOKEN_ENCRYPTION_KEY` leaks with
  the dump. Keep key material out of database backups.

### T3. Credential stuffing / brute force on login

- Mitigations: nginx 10 r/m per IP, application 10 r/m auth bucket, Argon2 cost,
  denied logins audited with source IP, and a confirmed second factor turns a
  stolen password into a challenge the attacker cannot answer. The factor itself
  locks for fifteen minutes after five wrong codes.
- Residual: distributed attacks from many IPs are only visible in the audit trail.
  An account that has not enrolled a factor is still password-only.

### T3a. Second factor bypassed or removed by the attacker

- Vectors: replaying a code, brute-forcing the six digits, using a challenge
  token as a session, or turning the factor off from a borrowed session.
- Mitigations: each code is accepted once (`last_used_step`) and five failures
  lock the factor; the challenge token carries `typ=mfa` and
  `decode_access_token` refuses it, so it opens exactly one route; disabling
  needs the password *and* a current code; recovery codes are argon2 hashes,
  single-use, and regenerating them needs a TOTP code; an administrator reset is
  audited as `admin.mfa.reset`.
- Residual: an administrator can remove any factor without the user's code. That
  is the lost-phone recovery path and the reason `admin.users` is a sensitive
  permission. A code read off the screen before it expires still works once.

### T3b. A stolen session performs a live action

- Vectors: an access token lifted from a browser, or a session left open on a
  shared machine, used to submit a live order or change roles.
- Mitigations: both actions require a second factor proven within 300 seconds
  (`app/security/step_up.py`), so the token alone is not enough after the window
  closes. The refusal is `403 step_up_required` and is audited as
  `auth.step_up.denied`; the operator re-proves the factor through
  `POST /api/auth/mfa/step-up` without ending the session.
- Residual: an account with no confirmed factor has nothing to step up with, so
  the control does nothing for it. Live execution is still blocked by
  `LIVE_TRADING_ENABLED=false`, and a stolen token can still read data and submit
  paper orders. Storing broker credentials and the emergency stop are not behind
  step-up yet.

### T4. Privilege escalation through the API

- Mitigations: `require_permission` on every system endpoint; roles seeded
  server-side; role changes go through `PUT /api/admin/users/{id}/roles`, which
  needs `admin.users`, refuses an unknown role, refuses to let an administrator
  drop their own admin role, and is audited as `admin.roles.update`.
- Residual: an administrator can grant `admin` to another account, and there is
  no second approver. Role changes are the highest-impact action in the system
  and are protected by a single permission plus, for an enrolled administrator, a
  second factor proven in the last five minutes.

### T4a. An agent exceeds its mandate

- Vectors: a model emits a step outside its grant, sizes an order, or claims to
  have executed.
- Mitigations: every step is a `Proposal` judged by `agent_policy.enforce` before
  anything happens; a refusal stops the task and is never retried; no policy
  grants execution and `max_proposal_notional` is zero everywhere; the runtime
  report carries `executed: false` as a constant.
- Residual: the steps are supplied by the caller today, so the runtime bounds
  what an agent may *do* but does not yet constrain what a model may *say*. That
  is the same boundary the model will enter through.

### T5. Live-order submission by an unauthorized actor

- Mitigations: `LIVE_TRADING_ENABLED` default false; acknowledgement flag;
  stake bounds; agents are signal-only; `trade.live` permission exists for a
  future gateway; Mother Brain cannot construct an executing decision under veto.
- Residual: a user with a session and the deployment switch enabled can still
  submit live orders. Per-account live enablement and a second approver are
  Phase 2 items.

### T6. Token replay after logout

- Mitigations: short-ish TTL (configurable, default 24h); user lookup per request.
- Residual: stateless JWT cannot be revoked before expiry. Revocation list or
  refresh-token rotation is Phase 2 work.

### T7. Audit tampering

- Vector: database access.
- Residual: `audit_events` is not append-only. An operator can modify rows. Hash
  chaining or WORM storage is required for evidentiary use.

### T8. Malicious automation input (51Ultron MCP)

- Mitigations: no connection is opened in Phase 1; the adapter reports
  `unavailable`/`unverified`; job kinds are an allow-list; no token is read.
- Requirement before enabling: authenticated transport, explicit job allow-list,
  no autonomous order placement, and the automation must never receive broker
  tokens.

### T9. Dependency compromise

- Mitigations: pinned ranges, `pip-audit` in CI, `bandit`, `npm audit`.
- Residual: no lockfile for Python. Generate one before production hardening.

### T10. Denial of service

- Mitigations: nginx rate limits, bounded limiter memory, connection pool
  pre-ping, `no-store` responses.
- Residual: `/api/markets` and `/api/trades/analyze` open a Deriv WebSocket per
  request; a burst can exhaust sockets. Cache and pooling are Phase 2.

### T11. Log leakage of secrets

- Mitigations: audit sanitizer, no token logging, uvicorn access logs contain only
  paths. Error bodies are sanitized.
- Residual: developer debugging could print a token. Review before adding logs.

### T12. Container escape / host access

- Mitigations: services run from official images; only the web port is published.
- Residual: containers run as root by default (no `USER` directive). Add a
  non-root user before production.

## Out of scope for Phase 1

- Multi-tenant SaaS isolation beyond `user_id` filtering.
- Hardware-backed key storage (KMS/HSM).
- Network segmentation beyond Docker networks.
- Full PCI/financial audit compliance.
