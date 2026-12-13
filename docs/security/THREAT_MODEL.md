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
  denied logins audited with source IP.
- Residual: distributed attacks from many IPs are only visible in the audit trail.

### T4. Privilege escalation through the API

- Mitigations: `require_permission` on every system endpoint; roles seeded
  server-side; users cannot assign their own roles (no endpoint exists yet).
- Residual: no endpoint exists for role management, so role changes are manual
  SQL. That is a control gap for Phase 2, not an escalation path today.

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
