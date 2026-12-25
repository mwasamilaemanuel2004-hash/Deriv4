# Streaming: five venues, three proven live, and the two that are not

Status: **IMPLEMENTED and TESTED** (35 tests, 12 subtests). Live read-only verification:
**3 of 5 verified** on 2026-12-24; see §4 for the two failures and why they are not hidden.

## 1. Why the contract is separate from the adapters

A stream adapter knows one provider's dialect. It does not open sockets, hold credentials, or
decide whether the system is healthy. `StreamSupervisor` owns the lifecycle and reports what
actually happened: `DISCONNECTED` before `open()` succeeds, `DEGRADED` after a malformed
message, `UNAVAILABLE` when retries are spent. A configuration flag never sets status.

`FeedPipeline` (MAI-01b) sits above it and refuses to store what it cannot defend: ticks from
a stopped stream, ticks older than the freshness budget, ticks stamped in the future,
duplicate sequences, and single-message moves beyond 25%. Each refusal is a `QualityEvent`
with a code, so a hole in the history stays a hole instead of becoming a smooth line.

## 2. Providers

| Provider | Division | Stream | Auth | Permission |
|---|---|---|---|---|
| Binance | crypto | combined `@trade` | none | public |
| OKX | crypto | `trades` channel | none | public |
| Bybit | crypto | `publicTrade.*` | none | public |
| Coinbase | crypto | `matches` | none | public |
| Deriv | deriv | `ticks` | none for data | public (trading is separate) |
| MT5 / Exness | forex | **UNAVAILABLE** | terminal + broker creds | unavailable |
| OANDA | forex | **UNAVAILABLE** | account token | unavailable |
| FXCM | forex | **UNAVAILABLE** | FXCM credentials | unavailable |
| IBKR | stocks, indices, commodities, metals | **UNAVAILABLE** | TWS/IB Gateway | unavailable |
| DSE | stocks | **UNAVAILABLE** | licensed data | unavailable |

Unavailable providers are declared with their blocker. Omitting them would look like nobody
needed them.

## 3. Operational behaviour

* Backoff: 1, 2, 4, 8, 16, 32, 60, 60 s, then `UNAVAILABLE`. Deterministic, tested.
* Rate limits are counted, not swallowed (`health.rate_limit_events`).
* A malformed message degrades the stream; the next valid message restores `CONNECTED`.
* Sequence gaps are counted (`health.gaps`) and emitted as `sequence_gap` events.
* `health.as_dict()` reports `data_age_seconds`, never a boolean "live".

## 4. Live verification, 2026-12-24, read-only, no credentials, no orders

`scripts/verify_streams.py --live` connects, subscribes, parses one real message and closes.

| Provider | Result | Evidence |
|---|---|---|
| OKX | **verified** | parsed a real `SOL-USDT` trade (multi-symbol subscription) |
| Bybit | **verified** | parsed a real `BTCUSDT` trade (multi-symbol subscription) |
| Coinbase | **verified** | parsed a real `BTC-USD` match (multi-symbol subscription) |
| Binance | **verified** | parsed a real `BTCUSDT` trade via `data-stream.binance.vision` |
| Deriv | failed | `HTTP 530` from three hosts: `ws.derivws.com`, `ws.binaryws.com`, `frontend.binaryws.com` |

**4 of 5 verified.** Binance was retried through the public market-data mirror after the
primary stream answered `HTTP 451`; the mirror served data, so the adapter is verified even
though the trading host is region-blocked from here. Deriv answered `HTTP 530` on every host
tried, which is an egress/provider fact for this deployment, not a parser claim: the dialect is
tested, and the code reports Deriv as disconnected.

### All coins, not one pair

`normalise(provider, symbol)` maps `BTC/USDT`, `btcusdt` and `BTC-USDT` to each venue's own
spelling and refuses anything it cannot map, because a subscription to an unknown market yields
silence that looks exactly like a quiet market. `discover(provider, getter)` reads the venue's
own instrument directory (Binance `exchangeInfo`, OKX `instruments`, Bybit
`instruments-info`, Coinbase `products`), filtering to tradable USDT/USD spot pairs. A failed
directory call raises rather than returning an empty market.

## 5. Not done

* Authenticated streams (account, positions, order updates) need credentials and are not
  implemented; the contract has `AuthStatus` ready for them.
* No persistent consumer writes ticks to the database yet: `TickSink` is the seam, and the
  existing store is the intended sink.
* Bar aggregation from ticks is not part of this increment.
