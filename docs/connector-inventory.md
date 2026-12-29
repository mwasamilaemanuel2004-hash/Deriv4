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

## 7. What is still missing versus the directive

1. Per-user encrypted credentials in the database (`VenueConnection` model) — credentials are currently
   process-level environment variables. A DB model plus validation endpoint is the next block of work, and it
   is what "connect your own account" finally means.
2. OAuth start/callback endpoints with PKCE and state (coinbase, ctrader, ibkr).
3. Position/order reconciliation worker across venues.
4. Terminals: MT4 bridge, cTrader desktop integration.
5. Mobile (Android) and Windows client packaging.
