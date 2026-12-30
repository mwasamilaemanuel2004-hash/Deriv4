# Stage 1.2 report — connection health, credential rotation, instrument filters

Branch `phase-8.7`, PR #16 (draft). Base `phase4-pr11-integration`. Started from `57e9c53` (stage 1, CI green).

## 1. Files inspected

`app/accounts/connections.py` (connect/verify/disconnect/list/funded_capital, `STATUS_*`), `app/accounts/venues.py`
(`VenueSpec`, `VenueClient.fetch_account`, `VenueAuthError`/`VenuePermissionError`/`VenueUnavailable`),
`app/accounts/provider_matrix.py`, `app/api/connections.py`, `app/security/rbac.py`, `app/security/crypto.py`
(`encrypt_token`/`decrypt_token` — the single encryption service), `app/security/audit.py` (`record_audit`),
`app/venue_http.py` (`request_json`, retry policy), `app/binance.py` (signed private endpoints), `app/models.py`
(`BrokerConnection`), `migrations/versions/0024_execution_slots.py`, `tests/support.py`, stage 1 tests and report.

## 2. Files changed

| File | Change |
| --- | --- |
| `app/accounts/instruments.py` | new — `SymbolRules`, `parse_exchange_info`, `check_order`, TTL cache, stale detection |
| `app/accounts/health.py` | new — status vocabulary, `probe`, `classify`, `classify_reason`, `view_of`, `current` |
| `app/accounts/connections.py` | +`rotate()`, +`credential_history()`, +`_audit_credential()` |
| `app/models.py` | +`ConnectionHealth`, +`CredentialAudit` |
| `migrations/versions/0025_connection_health.py` | new — two tables, four indexes |
| `app/api/connections.py` | +5 routes on the existing router |
| `app/accounts/provider_matrix.py` | `instruments` row now reflects the live metadata cache |
| `tests/test_stage1_2_connections.py` | new — 30 tests |

## 3. Existing systems reused

- **Encryption:** `app/security/crypto.encrypt_token`. No second encryption service was created; rotation re-encrypts
  through the same function and `decrypt_token` proves the old ciphertext is gone.
- **Verification path:** `connections.verify()` is the probe. Health does not re-implement venue calls, so a fix in
  verify is a fix in health.
- **Transport:** `venue_http.request_json` for public metadata, so retries, timeouts and scheme refusal are shared.
- **Audit:** `record_audit` plus a per-connection `credential_audit` table (the domain record, newest first).
- **Catalogue and matrix:** no new venue registry, no second matrix; `VENUES` and `provider_matrix.py` extended.

## 4. New functionality

- Health statuses: `CONFIGURED`, `CONNECTED`, `DEGRADED`, `DISCONNECTED`, `AUTH_FAILED`, `RATE_LIMITED`, `EXPIRED`,
  `UNKNOWN`, with latency, `checked_at`, `last_success_at`, `last_failure_at`, safe `failure_reason`, and `stale`
  (older than 15 minutes).
- Probes cannot propagate: `probe()` catches everything, classifies it, and persists the outcome. One failing venue
  leaves other connections untouched (tested with two users).
- Credentials alone never produce `CONNECTED`; only a provider response that returned an account does (tested).
- Rotation returns the connection to `configured_unverified`, clears `last_verified_at`, writes a `credential_audit`
  row and an audit event. Incomplete replacements and missing connections are refused with 400.
- Instrument filters: symbol status, base/quote assets, min/max quantity, step size, min notional, tick size, price and
  quantity precision, market-order permission, trading permission. All arithmetic on `Decimal`.
- Freshness: snapshot carries `fetched_at`, TTL 5 minutes; `check_order()` refuses a stale snapshot outright, so a
  caller that ignores freshness fails closed.
- API (all on the existing router, existing RBAC): `GET /{venue}/{environment}/health`,
  `POST /{venue}/{environment}/health/check`, `GET /{venue}/{environment}/instruments`,
  `POST /{venue}/{environment}/credentials/rotate`, `GET /{venue}/{environment}/credentials/history`.

## 5. Tests and exact results

| Command | Result |
| --- | --- |
| `pytest tests/test_stage1_2_connections.py -q` | **30 passed** |
| `python -m unittest discover -s tests` | **Ran 2505 tests, OK (skipped=5)**, 668.18s, exit 0 |
| `pytest -q` (stage 1) | 2690 passed, 5 skipped |

25 of the 30 tests are new behaviour; the 5 failures seen during development were real defects, not test noise:

1. A "valid" test order violated the minimum notional — the filter was right, the fixture was wrong.
2. `verify()` returns a `degraded` view rather than raising, so exception-based classification never saw rate limits.
   Fixed with `classify_reason()` over the returned reason.
3. SQLite returns naive datetimes while Postgres returns aware ones, so `view_of()` raised
   `can't subtract offset-naive and offset-aware datetimes`. Fixed with an explicit UTC normalisation.

Regression coverage exercised by the full suite: existing connection routes, venue registry, provider matrix,
capability activation gates, Mother Brain, execution simulator, migrations (0025 applied during tests).

## 6. CI results

All four checks **success** on `ad4c577`: `Backend quality and tests`, `Docker stack and endpoint contract`,
`Frontend quality and tests`, `Secret scan`. The same gates were also run locally (`ruff check`, `ruff format --check`,
`mypy app` over 304 files, `bandit -r app -ll -q` exit 0) before pushing.

## 7. Security findings

- No credential, API key or provider payload appears in any response, log or test assertion: every health and rotation
  test asserts the literal secret strings are absent from the response body.
- `failure_reason` is bounded to 200 characters and contains only the venue's classification sentence.
- `credential_history` returns action/outcome/detail/timestamp — no secrets.
- User isolation tested: another user sees an empty history and `checked: false`.
- Rotation requires `account.write`; a viewer is refused with 403 (tested).
- Instrument metadata is public; the API labels its evidence `public metadata only` so it can never be mistaken for
  authenticated capability.

## 8. Provider verification evidence

**None against a real provider.** Every response in this stage came from a local HTTP fixture. Therefore:

- `providers_with_verified_capability` remains `[]`;
- `instruments` moves no further than `IMPLEMENTED` and only after a real metadata fetch;
- `submit`, `sandbox_connection`, `live_authentication`, `balance` stay `DATA_REQUIRED` — asserted by
  `test_public_metadata_never_verifies_trading_capability`.

The rate-limit classification is derived from the venue's error text; it has **not** been observed against Binance's
real 429 behaviour.

## 9. Remaining blockers

1. **No exchange sandbox credential**, so nothing can reach `VERIFIED`. Binance testnet keys are the cheapest route.
2. **Spot only.** The filters read `/api/v3/exchangeInfo`. Binance Margin and Futures use different endpoints and
   contract fields (`/sapi/v1/margin/...`, `/fapi/v1/exchangeInfo`), and futures filters include `MARKET_LOT_SIZE`
   semantics this parser only partially covers. Margin and Futures are therefore `NOT_IMPLEMENTED`, not "supported".
3. **Rotation is local.** Binance has no API to rotate a key pair; the platform can only replace and re-encrypt what the
   owner supplies. No automatic rotation is claimed or attempted.
4. Metadata is cached in-process, so a restart empties it; the matrix then correctly reports `DATA_REQUIRED`.

## 10. Stage 1.3 recommendations

1. Persist instrument snapshots (table + `fetched_at`) so freshness survives a restart and can be shown per environment.
2. Route instrument refresh through the per-venue adapter rather than a hard-coded `/api/v3/exchangeInfo` path, then
   extend the parser for Margin and Futures with explicit per-market-type rules.
3. Add a scheduled health sweep with backoff (retry policy is currently a single probe; `venue_http` retries transport
   only), and record a small history instead of one row per connection.
4. With owner credentials: verify one Binance testnet connection end to end and move exactly the capabilities that
   respond to `VERIFIED`, one at a time.
