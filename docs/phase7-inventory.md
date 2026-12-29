# Phase 7 implementation inventory

Baseline: `226c10a39c522caabc528f68a87de1dce2491767`. Branch: `phase-7-universal-connectivity`.
This file is the audit that Phase 7 starts from. It is deliberately blunt: a row only says VERIFIED when a
test or a live probe proved it in this repository.

Status vocabulary (one per row, never merged into a single badge):

| Status | Meaning |
| --- | --- |
| `IMPLEMENTED` | Code exists and is wired to a route or a scheduled task |
| `TESTED` | Automated tests exercise the real code path |
| `VERIFIED` | A live probe against the real provider or the deployed origin confirmed it |
| `ACTIVE` | Running by default in the deployed service |
| `DEGRADED` | Works, but a known limit means it cannot be trusted for the full claim |
| `BLOCKED` | Needs infrastructure, credentials or an approval that is not available here |
| `DATA_REQUIRED` | Cannot be checked without owner credentials or a specific region |
| `NOT_IMPLEMENTED` | Catalogued or planned only; no code |

## 1. Provider connectivity

| Area | Where | Status | Evidence / limit |
| --- | --- | --- | --- |
| Provider catalogue (35 rows, official links, permission modes, honest status) | `backend/app/providers.py` | TESTED | `tests/test_providers.py` (7) |
| Venue registry with demo/live environments and egress probe | `backend/app/venues.py` | TESTED | `tests/test_venues.py` (19) |
| Deriv adapter (WebSocket, proposal/buy, market data) | `backend/app/deriv.py` | TESTED | `tests/test_deriv.py`, live origin in Phase 6.10 |
| Binance Spot adapter (testnet + live, HMAC) | `backend/app/binance_spot.py` | TESTED | `tests/test_reconcile.py` via fake venue; live Binance answers 451 from this region → `DATA_REQUIRED` for live |
| Bybit adapter | `backend/app/bybit.py` | TESTED | fake-venue tests; no live key here → `DATA_REQUIRED` |
| OKX adapter (demo + live, passphrase) | `backend/app/okx.py` | TESTED | `tests/test_okx_kraken.py` |
| Kraken adapter (read-only balances) | `backend/app/kraken.py` | TESTED | `tests/test_okx_kraken.py` |
| OANDA adapter (v20, practice/live) | `backend/app/oanda.py` | TESTED | fake-venue tests |
| MT5 bridge (HMAC-signed HTTP bridge for a Windows terminal) | `backend/app/mt5_bridge.py` + `integrations/mt5_bridge/` | IMPLEMENTED, TESTED for the contract | `tests/test_connections.py`; no Windows terminal in this environment → no live MT5 connection |
| MT4 | — | NOT_IMPLEMENTED | `providers.py` says so; the MetaTrader5 package speaks MT5 only |
| cTrader Open API (OAuth + protobuf/gRPC) | — | NOT_IMPLEMENTED | Catalogued in `venues.py`; needs an app registration |
| FIX (FXCM) | — | NOT_IMPLEMENTED | Catalogued; needs a FIX engine and session config |
| 16 exchanges / 12 brokers named in the directive | `providers.py` | NOT_IMPLEMENTED | Catalogued with `enabled_modes=(MANUAL_ONLY,)`; the API answers 501 rather than pretending |

## 2. Account manager

| Capability | Status | Evidence / limit |
| --- | --- | --- |
| Multiple accounts per provider | TESTED | `UniqueConstraint(user_id, provider_id, account_name)`; `tests/test_connections.py` |
| Encrypted credentials (Fernet, `TOKEN_ENCRYPTION_KEY`) | TESTED | `tests/test_connections.py`; ciphertext never leaves `connections.py` |
| Permission enforcement (READ_ONLY / READ_TRADE / LIVE_TRADING) | TESTED | `orders_allowed()` refuses live venue under READ_TRADE |
| Connection validation (asks the provider who the credentials belong to) | TESTED | `POST /api/connections/{id}/validate` |
| Revocation wipes secrets first | TESTED | `revoke_connection()` |
| Account isolation (404 for someone else's id) | TESTED | `user_connection()` |
| Credential rotation | NOT_IMPLEMENTED → **added in 7.2** | `POST /api/connections/{id}/credentials` |
| Connection health aggregation | NOT_IMPLEMENTED → **added in 7.2** | `GET /api/connections/health` |
| Token expiry detection | DEGRADED | No provider in scope exposes token expiry through its API; health reports staleness and auth failures instead |

## 3. Reconciliation

| Capability | Status | Evidence / limit |
| --- | --- | --- |
| Manual per-user reconciliation | TESTED | `POST /api/connections/reconcile/run`, `tests/test_reconcile.py` |
| Venue state is the only truth; no fabricated fills | TESTED | `STATE_TO_OUTCOME`, `reconcile.py` docstring |
| Duplicate / missing / stale order detection | TESTED | `tests/test_reconcile.py` |
| Scheduled reconciliation | NOT_IMPLEMENTED → **added in 7.4** | `app/reconcile_scheduler.py`, off unless `RECONCILE_SCHEDULER_ENABLED=true` |
| Per-account reconciliation | NOT_IMPLEMENTED → **added in 7.4** | `POST /api/connections/{id}/reconcile` |
| Position and balance reconciliation | DEGRADED | Balances are read at validation/sync; no per-position diffing against the venue yet |
| Retry with idempotency | NOT_IMPLEMENTED → **added in 7.4** | Orders are never retried; the scheduler skips orders it already resolved |

## 4. Execution gateway

| Control | Status | Evidence |
| --- | --- | --- |
| `EXECUTION_HALT` operator kill switch | ACTIVE | `ensure_execution_allowed()` |
| Per-user asyncio + Postgres advisory lock | ACTIVE | `app/locks.py` |
| Hourly order cap, stake caps, 2%/5% risk caps | ACTIVE | `agent_team.review_trade`, `tests/test_agent_team.py` |
| Daily profit target / loss stop | ACTIVE | same |
| Live opt-in + explicit acknowledgement | ACTIVE | `agent_settings.live_execution_enabled`, `acknowledge_live_risk` |
| Single order path for manual and agent orders | ACTIVE | `POST /api/trades`; connection orders go through `POST /api/connections/{id}/orders` under the same lock |
| Demo / paper separation | ACTIVE | environment column on the connection and on the trading account |

## 5. MCP and external APIs

| Capability | Status |
| --- | --- |
| MCP server registry, tool discovery, permission isolation, circuit breaker, audit | NOT_IMPLEMENTED |
| REST/WebSocket/webhook external market data | NOT_IMPLEMENTED (Deriv and the venue adapters cover their own data) |

## 6. Funding

| Capability | Status |
| --- | --- |
| Deposit methods, addresses, history, withdrawals, transfers | NOT_IMPLEMENTED |
| Separate funding permissions (ACCOUNT_READ / TRADING / DEPOSIT / WITHDRAWAL / TRANSFER) | NOT_IMPLEMENTED → **added in 7.9** as a capability + handoff model; no provider in scope publishes a funding API for third-party apps, so every row answers `unsupported` with the official handoff URL |

## 7. Mother Brain and diagnosis

| Capability | Status | Limit |
| --- | --- | --- |
| Single deterministic desk, six reviewer roles, commands (TRADE/WAIT/…) | TESTED | `tests/test_agent_team.py` |
| Failure diagnosis of losing runs | DEGRADED | Reviewer reports explain a blocked run; there is no post-hoc loss attribution engine |

## What Phase 7 changed in this branch

Only what the table above marks "added in". Nothing that was working was replaced, and no provider was
labelled connected without a probe.

## Delivered, with the test that proves it

| Item | Code | Proof |
| --- | --- | --- |
| Connection health computed from observations (`healthy` / `stale` / `auth_expired` / `rate_limited` / `unreachable` / `rejected` / `unverified` / `revoked`) | `app/connections.py::connection_health`, `GET /api/connections/health` | `tests/test_phase7_connections.py` (health section) |
| Credential rotation that keeps the permission mode, refuses revoked connections and never logs values | `app/connections.py::rotate_credentials`, `POST /api/connections/{id}/credentials` | same file, rotation section |
| Per-account reconciliation | `POST /api/connections/{id}/reconcile` | same file, per-account section |
| Scheduled reconciliation, opt-in, with settle delay and re-check window | `app/reconcile_scheduler.py`, `RECONCILE_SCHEDULER_ENABLED` | same file, scheduler section |
| Funding capability per provider with an official handoff | `app/funding.py`, `GET /api/funding` | `tests/test_phase7_funding.py` |
| Funding permissions on their own axis, refused while no funding API exists | `app/connections.py::update_funding_permissions`, `POST /api/connections/{id}/funding-permissions` | same file |
| Panel shows health, funding handoff, reconcile and rotation | `frontend/src/ConnectionsPanel.tsx` | `frontend/src/__tests__/ConnectionsPanel.test.tsx`, Playwright suite |
| Connection health folded into the existing readiness answer (`/api/system/live-readiness`) | `app/live_setup.py::connection_checks` | `tests/test_phase7_readiness.py` |
| Encryption-key rotation over both ciphertext columns, dry-run by default, refuses a wrong key | `app/key_rotation.py` | `tests/test_key_rotation.py` |
| MT5 bridge heartbeat, positions and history; a reachable bridge is not a working terminal | `integrations/mt5_bridge/bridge.py` | reference script, not runnable in CI (no terminal) |

## Gap register: what is still NOT implemented, and why

These are refusals, not oversights. Each one needs either a licensed partner, a signed agreement, or a
reviewed change that cannot be tested from this repository.

| Item | Status | Reason it is not claimed |
| --- | --- | --- |
| Existing accounts / import from a provider session | NOT_IMPLEMENTED | Importing an existing account means holding a provider session or API key that was never issued for this app. Every catalogue provider issues keys per application; there is no import API. |
| Universal connectivity beyond the shipped adapters | PARTIAL | 35 providers are catalogued with honest per-environment status; only the adapters that exist can be verified. Adding an adapter without a live probe would be fabrication. |
| Live trading for providers without a live adapter | BLOCKED | `orders_allowed` requires a live-capable adapter plus `LIVE_TRADING` plus `VENUE_ORDERS_ENABLED`. Nothing bypasses that gate. |
| MCP servers / external tool connectivity | NOT_IMPLEMENTED | No MCP client, registry or trust model exists in the backend. A half-built client that cannot be verified against a real server would repeat exactly the failure mode Phase 6.9 fixed. |
| Deposit / withdrawal execution | NOT_SUPPORTED_THROUGH_API | No catalogue provider publishes a funding API for third-party apps. The endpoint answers 501 with the provider's own page. |
| Automatic retry of failed orders | NEVER | Out of scope by design: reconciliation reports, it does not re-submit. |
| Post-hoc loss attribution ("why did this run lose") | DEGRADED | Reviewers explain blocked runs; there is no attribution engine over closed trades. |
| MT4 terminal | NOT_IMPLEMENTED | No Python package equivalent to `MetaTrader5`; needs an MQL4 EA or the broker-gated MT4 Web API. |
| cTrader | NOT_IMPLEMENTED | Needs an OAuth 2.0 application registered with cTrader plus protobuf/gRPC. |
| FIX sessions | NOT_IMPLEMENTED | Needs a FIX engine and a session agreement with a broker. |
| TradingView | NOT_IMPLEMENTED | Alerts are webhooks, not an execution API. |
| New provider adapters (Coinbase Advanced, KuCoin, Gate.io, Bitget, MEXC, HTX, Crypto.com, BingX, Deribit, Bitfinex, WhiteBIT, Phemex, the forex brokers listed in the directive) | NOT_IMPLEMENTED | Each needs its own signed client and a sandbox probe. Catalogued status stays honest in the meantime; writing an adapter with no way to run it would be fabrication. |

## Verification runs (this branch)

| Command | Result |
| --- | --- |
| `cd backend && python -m pytest -q tests` | 185 passed, 2 skipped |
| `cd frontend && npm test` | 52 passed |
| `cd frontend && npx tsc --noEmit` | clean |
| `cd frontend && npm run build` | built |
| `cd frontend && npx playwright test` | 66 passed |

## Phase 7 final report

| Field | Value |
| --- | --- |
| Baseline commit | `226c10a39c522caabc528f68a87de1dce2491767` |
| Feature branch | `phase-7-universal-connectivity` |
| Draft PR | #13 (targets `main`; must not merge without owner approval) |
| Commits | `9f9c294` health/rotation/reconciliation · `1434360` funding + panel · `a4b05a4` docs · `57ecded` bridge/readiness/key rotation |
| Modified files | `backend/app/{connections,main,models,reconcile,live_setup}.py`, `frontend/src/{ConnectionsPanel,api,schemas}`, `integrations/mt5_bridge/{bridge.py,README.md}`, `docs/phase7-inventory.md` |
| New files | `backend/app/{funding,reconcile_scheduler,key_rotation}.py`, `backend/tests/test_phase7_{connections,funding,readiness}.py`, `backend/tests/test_key_rotation.py`, `frontend/src/__tests__/ConnectionsPanel.test.tsx` |
| Existing functionality preserved | No route removed, no gate loosened, no second reconciliation engine, no second Mother Brain. `reconcile.py` was extended, not replaced. |
| Providers implemented (adapters) | 7: deriv, binance, bybit, okx, kraken, oanda, mt5_exness — unchanged in this phase |
| Providers tested against a fake server | binance, bybit, okx, oanda, kraken, mt5_exness (signature paths exercised) |
| Providers verified against a live API | None in this phase. No live credentials were used, so nothing is labelled live-verified. |
| Demo execution evidence | `tests/test_phase7_connections.py` and the existing order tests place demo orders against `FakeVenue` (OKX HMAC verified server-side) |
| Live execution evidence | None. Live paths remain gated by `permission_mode=LIVE_TRADING` + `VENUE_ORDERS_ENABLED` + `confirm_live`. |
| Reconciliation evidence | `test_a_filled_order_is_reconciled_from_the_venue`, `test_per_account_reconciliation_leaves_the_other_account_alone`, `test_a_scheduler_cycle_reconciles_due_orders_and_stops_asking` |
| MCP integration evidence | None — not implemented (see gap register) |
| Funding integration evidence | `tests/test_phase7_funding.py` (12 tests, all negative-by-design) |
| Security results | Secrets never returned by any response (asserted); rotation refuses revoked connections and logs field names only; key rotation refuses a wrong key and writes nothing; funding cannot report success. |
| Test results | backend 185 passed / 2 skipped · frontend 52 unit · Playwright 66 · `tsc --noEmit` clean |
| CI results | `validate` job green on `a4b05a4`; re-run on `57ecded` |
| Deployment status | Not deployed. The branch is code + tests only. |
| Remaining blockers | Live provider credentials for any adapter beyond fake servers; a Windows host for MT5; partner agreements for funding, FIX and MT4/cTrader. |
| Technical debt | The provider catalogue still lists adapters that do not exist, but every row now carries a status, and funding rows carry a reason and an official page. |
