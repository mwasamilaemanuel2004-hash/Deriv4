# Connector inventory

Evidence for every claim here is the code path named next to it and the test that covers it. Statuses are
deliberately narrow: nothing is `VERIFIED` or `ACTIVE` in this repository, because that requires a live
provider session that no automated test (and no sandbox) can supply.

Status vocabulary: `IMPLEMENTED` (code exists), `TESTED` (automated tests), `NOT_IMPLEMENTED` (catalogued
only), `BLOCKED` (needs infrastructure or approval), `DATA_REQUIRED` (needs owner credentials or region).

## 1. Inventory (35 providers)

Source of truth: `backend/app/providers.py` (catalogue) + `backend/app/venues.py` (adapters, hosts, probes).
`GET /api/providers` serves it; the dashboard panel "Provider catalogue" renders it.

| Category | Count | Providers |
| --- | --- | --- |
| Exchanges | 18 | binance, bybit, okx, coinbase, kraken, kucoin, gateio, bitget, mexc, htx, cryptocom, bingx, deribit, bitfinex, whitebit, phemex, deriv (synthetics/CFD), ctrader |
| Brokers | 13 | oanda, fxcm, ibkr, exness, pepperstone, icmarkets, xm, fpmarkets, tickmill, admirals, hfm, avatrade, roboforex |
| Terminals | 3 | mt5_exness (bridge), mt4, tradingview |
| Other markets | 1 | dse (Dar es Salaam Stock Exchange) |

## 2. Connection-method matrix

| Method | Implemented for | Notes |
| --- | --- | --- |
| `official_connect` | all 35 | `official_url` + `api_docs` per row; the UI links out, it never submits passwords |
| `api_key` | deriv, binance, bybit, oanda | signed clients, per-environment credentials |
| `oauth` | none yet | catalogued where the provider supports it (coinbase, ctrader, ibkr); no flow shipped |
| `terminal_bridge` | mt5_exness | `integrations/mt5_bridge` (HMAC body signature) |
| `fix` | none | fxcm needs a FIX engine; catalogued only |
| `read_only` | binance (`app/binance.py`) | public market data without keys |

## 3. Capability matrix (what Deriv4 can do today)

| Provider | Market data | Account read | Demo orders | Live orders | Reconcile |
| --- | --- | --- | --- | --- | --- |
| deriv | yes | yes | yes | yes (gated) | yes |
| binance | yes (public) | yes | yes | yes (gated) | order response only |
| bybit | no | yes | yes | yes (gated) | order response only |
| oanda | no | yes | yes | yes (gated) | order response only |
| mt5_exness | no | yes (bridge) | yes | yes (gated) | ticket only |
| fxcm, ibkr, ctrader | no | no | no | no | no |
| other 27 | no | no | no | no | no |

"Order response only" is the honest label: the clients return the venue's fill/acknowledgement, but there is
no worker that polls positions and reconciles them against `order_audit` yet.

## 4. Permission modes

`permission_modes` = what the provider offers. `enabled_modes` = what Deriv4 can exercise now.
`venue_config_guard` refuses an order unless `enabled_modes` contains `DEMO_TRADING` / `LIVE_TRADING`, so the
matrix is enforced, not decorative (`tests/test_providers.py::test_permission_gate_blocks_a_venue_that_does_not_declare_live_trading`).

Withdrawal and fund-transfer modes are not modelled at all, by design.

## 5. API inventory

| Endpoint | Purpose |
| --- | --- |
| `GET /api/providers` | catalogue: methods, permission modes, enabled modes, status, adapters |
| `GET /api/venues` (`?probe=true`) | per-environment hosts, credentials present, egress |
| `GET /api/venues/{venue}/{demo\|live}/account` | balances for the four adapters (+ bridge) |
| `POST /api/venues/{binance\|bybit\|oanda\|mt5_exness}/{demo\|live}/orders` | gated order placement |
| `GET /api/audit/orders` | every attempt, including rejected ones |

## 6. Blockers

| Provider | Blocker | What unblocks it |
| --- | --- | --- |
| fxcm | REST retired; FIX 4.4 only | a FIX engine + session certificates |
| ibkr | Client Portal Gateway + OAuth 1.0a + daily 2FA | gateway container + re-auth flow |
| ctrader | protobuf over gRPC + OAuth refresh | official protobuf schema + OAuth app |
| mt4 | `MetaTrader5` package speaks MT5 only | a separate MT4 bridge |
| 27 others | no adapter | adapters written the same way: client, fake-server tests, gates |
| bybit / binance live | HTTP 403 / 451 from this datacentre range | smoke test from a permitted region |

## 6b. User connections (Phase 5)

| Capability | Status | Evidence |
| --- | --- | --- |
| `VenueConnection` model (encrypted secrets, permission mode, health fields) | IMPLEMENTED | `backend/app/models.py` |
| Encryption at rest with `TOKEN_ENCRYPTION_KEY`, no secret in any response | TESTED | `tests/test_connections.py::test_connection_is_encrypted_at_rest_and_never_returned` |
| Validation against the provider, honest `error`/`invalid` on failure | TESTED | `test_bad_credentials_mark_the_connection_invalid_without_leaking`, `test_connection_reconnect_after_a_transient_failure` |
| Permission modes with no silent elevation, live needs confirmation | TESTED | `test_live_trading_needs_explicit_confirmation`, `test_permission_changes_are_explicit_and_audited` |
| Cross-user isolation (404 for someone else's id) | TESTED | `test_one_user_cannot_touch_another_users_connection` |
| Revoke wipes keys, delete removes the row | TESTED | `test_revoke_wipes_secrets_and_blocks_everything`, `test_deleting_a_connection_removes_it` |
| Orders through a connection gated by permission + operator switches | TESTED | `test_orders_through_a_connection_follow_the_permission_mode` |
| Lifecycle audit (`connection_events`) | TESTED | asserted in the encryption and permission tests |
| UI: list, connect form, permission change, test, revoke, delete | IMPLEMENTED (build + unit tests, no component test yet) | `frontend/src/ConnectionsPanel.tsx` |
| Key rotation endpoint | NOT_IMPLEMENTED | rotating `TOKEN_ENCRYPTION_KEY` still requires re-entering credentials |
| OAuth (Coinbase, cTrader, IBKR) | NOT_IMPLEMENTED | needs provider app registration and a callback URL |
| OKX / Kraken adapters | NOT_IMPLEMENTED | next block; Bybit is the reference |
| Reconciliation worker | NOT_IMPLEMENTED | order acks are stored, positions are not polled |

Verified live integration (`VERIFIED`/`ACTIVE`) is **not** claimed for any provider: that needs real
credentials and a permitted region, neither of which this environment has.

## 6c. Phase 5.5 — OKX and Kraken

| Capability | OKX | Kraken | Evidence |
| --- | --- | --- | --- |
| Balance | TESTED | TESTED | `tests/test_okx_kraken.py` with signature-checking fake servers |
| Market data (ticker) | TESTED | TESTED | same file |
| Market order | TESTED | TESTED | OKX quote-sized buy, base-sized sell; Kraken quote→base conversion |
| Demo environment | yes (`x-simulated-trading: 1`) | **no sandbox** — demo connection refused with 409 | registry + `test_kraken_demo_connection_is_refused_because_no_sandbox_exists` |
| Signature failure | TESTED | TESTED | wrong secret/base64 key raises `VenueHttpError` |
| Order through a user connection | TESTED | implemented | `test_okx_connection_validates_and_trades_through_its_own_keys` |
| Live/sandbox with real keys | DATA_REQUIRED | DATA_REQUIRED | no keys, and OKX/Kraken may block this region |

Total backend suite after this phase: **133 passed, 2 skipped**.

## 6d. Reconciliation worker (Phase 5.8)

`app/reconcile.py` compares `order_audit` rows with the venue's own order state and records findings in
`reconciliation_events`. It never places, cancels or retries an order.

| Finding | Severity | Rule |
| --- | --- | --- |
| `missing_order` | critical | audit says submitted, venue does not know the id → row becomes `unconfirmed` |
| `duplicate_order` | critical | one venue order id across several audit rows |
| `stale_order` | warning | still open after `stale_minutes` (default 15) — outcome stays `submitted`, never "filled" |
| `state_changed` | info | venue reports filled/cancelled/rejected → audit outcome follows the venue |
| unsupported venue | none | no order-status endpoint (kraken, mt5, oanda) → counted, never guessed |

Adapters gained `order_status`: binance (`/api/v3/order`), bybit (`/v5/order/history`), okx (`/api/v5/trade/order`).
`order_audit` gained `venue_order_id` and `venue_reported_status`, added in place by `ensure_schema_upgrades`.
API: `POST /api/connections/reconcile/run`, `GET /api/connections/reconcile/events` (user-scoped).
Six tests in `tests/test_reconcile.py` cover the five rules plus user isolation. A scheduler is **not** wired:
the run is operator-triggered today.

## 7. What is still missing versus the directive

1. Per-user encrypted credentials in the database (`VenueConnection` model) — credentials are currently
   process-level environment variables. A DB model plus validation endpoint is the next block of work, and it
   is what "connect your own account" finally means.
2. OAuth start/callback endpoints with PKCE and state (coinbase, ctrader, ibkr).
3. Position/order reconciliation worker across venues.
4. Terminals: MT4 bridge, cTrader desktop integration.
5. Mobile (Android) and Windows client packaging.
