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
| OKX | **verified** | parsed a real `BTC-USDT` trade |
| Bybit | **verified** | parsed a real `BTCUSDT` trade |
| Coinbase | **verified** | parsed a real `BTC-USD` match |
| Binance | failed | `HTTP 451` — the venue refused this host by region |
| Deriv | failed | `HTTP 530` from the provider edge at check time |

Binance and Deriv are implemented and dialect-tested but **not verified live** from this
host. That is a deployment-network fact, not a code claim: run the same script from a
permitted region and the report changes. Nothing in the codebase reports them as connected.

## 5. Not done

* Authenticated streams (account, positions, order updates) need credentials and are not
  implemented; the contract has `AuthStatus` ready for them.
* No persistent consumer writes ticks to the database yet: `TickSink` is the seam, and the
  existing store is the intended sink.
* Bar aggregation from ticks is not part of this increment.
