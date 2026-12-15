# Coinbase Exchange — public market data adapter

Status: **IMPLEMENTED and VERIFIED against the live public provider.**
Module: `app/integrations/coinbase.py`, `app/markets/crypto_division.py`,
`app/research/datafeed.py` (`CoinbaseSeriesSource`).
Division: `crypto` (market data only). Execution: **UNAVAILABLE — no order path exists.**

## What this adapter is, and is not

| Capability | State | Evidence |
| --- | --- | --- |
| Public market data (`/time`, `/products`, `/ticker`, `/trades`, `/candles`) | IMPLEMENTED | live probe, 847 products, 498 online |
| Product discovery → `crypto` division instruments | IMPLEMENTED | `CoinbaseMarketDataAdapter.discover()` |
| OHLCV candles with provenance into `DatasetVersion` | IMPLEMENTED | 900 BTC-USD 1m bars stored, `status=verified` |
| Public ticker stream with reconnect + staleness watchdog | IMPLEMENTED | 3 live tickers + 1 heartbeat received |
| Private account data | UNAVAILABLE | no API key is used anywhere |
| Order execution / cancellation | UNAVAILABLE | no code path exists |

Nothing here reports `authenticated=True`. `GET /api/system/integrations`
therefore shows Coinbase as connected-but-public, and `POST
/api/system/integrations/coinbase/probe` records what the network actually said.

## Endpoints used

Base REST URL `https://api.exchange.coinbase.com`, stream
`wss://ws-feed.exchange.coinbase.com`. Documentation:
<https://docs.cdp.coinbase.com/exchange/>.

| Call | Purpose | Notes |
| --- | --- | --- |
| `GET /time` | provider clock | used to clamp the candle window, so a skewed local clock cannot request future bars |
| `GET /products` | discovery | `status`, `trading_disabled`, `quote_currency` decide `exchange_is_open` |
| `GET /products/{id}` | one product | available, not used by the research path |
| `GET /products/{id}/candles` | OHLCV | max 300 rows per request; `granularity` in seconds |
| `GET /products/{id}/ticker` | last trade, bid, ask | freshness probe |
| `GET /products/{id}/trades` | public trades | ticks carry price, size and aggressor `side` |
| WS `subscribe` `ticker`, `heartbeat` | live prices | sequence numbers recorded, liveness enforced |

## Mapping rules

- **Symbols** are normalised to `BASE-QUOTE`: `btcusd`, `btc/usd`, `btc_usd` →
  `BTC-USD`. An unrecognisable symbol is upper-cased and sent to the provider,
  which rejects it; the platform never guesses a product.
- **Timeframes** must be one of `1m, 5m, 15m, 1h, 6h, 1d`. Anything else is
  refused before a request is made (`DataUnavailable` lists the supported set).
- **Timestamps**: candles return epoch seconds, trades and the stream return
  ISO-8601. Both are normalised to UTC epoch seconds; the provider's own value is
  kept in `provider_timestamp` on every stored candle. An unparseable timestamp
  raises instead of defaulting to "now".
- **Candle field order** is `[time, low, high, open, close, volume]`, not OHLC.
  Parsing is covered by `test_parsing_rejects_*` style tests so this cannot
  silently regress.
- **Ticks are trades.** `fetch_ticks` reads `/trades`; it never derives ticks
  from candle closes.

## Data quality rules

- Rows that are not six numbers, have non-positive prices, violate
  `low <= open/close <= high`, or contradict an earlier row with the same start
  are **rejected and reported**; the adapter refuses a page that contains
  rejected rows rather than storing a repaired version.
- Exact duplicate rows are counted and collapsed; the count is part of the
  quality report.
- Missing windows are **reported, never filled**. `CandlePage.gaps()` and
  `CandleSeries.gaps()` list them, and `datasets.ingest` records the count in the
  version's quality report.
- The public stream's `sequence` counter is shared across products, so a jump
  does not prove a lost message for one product. The stream therefore does not
  claim gap detection: it reports heartbeats, last-message age and reconnects,
  and reconnects after `stale_after` seconds of silence.

## Transport behaviour

- `urllib` inside `asyncio.to_thread`; no new third-party HTTP dependency.
- Client-side throttle of 0.1 s between requests (≈10 req/s, the documented
  public limit).
- Retries: up to 3 attempts on `429`, `5xx` and network errors, honouring
  `Retry-After` when present, otherwise exponential backoff from 0.5 s. `4xx`
  other than `429` is never retried.
- Every failure is a `CoinbaseAPIError` carrying `status`, `endpoint` and
  `retryable`; the research path converts it to `DataUnavailable`, which the
  worker records as `skipped` plus a `system_health_snapshots` row for
  `integration:coinbase`.

## Storage and provenance

`CoinbaseSeriesSource.fetch_candles()` returns a `CandleSeries`; `fetch()` returns
its close-only `PriceSeries` so every existing research path works unchanged.
`datasets.ingest(series, candles=candles)` stores the full OHLCV next to the
closes and hashes **all six fields**, so two datasets with identical closes but
different highs cannot share a version. `datasets.version_candles()` rebuilds the
series from the stored payload.

## Recorded live evidence

Run: `cd backend && PYTHONPATH=. ../.venv/bin/python scripts/coinbase_evidence.py --count 900 --fresh`
(2026-12-15, `BTC-USD`, `1m`).

| Step | Result |
| --- | --- |
| Probe | `connected`, `authenticated=false`, 847 products (498 online), clock offset −0.131 s, latency 202 ms |
| Fetch | 900 bars, strictly increasing, 0 gaps, 0 duplicates, 0 rejected rows |
| Store | `status=verified`, 900 bars, `content_hash=842a6422b157809525531eca37b35bfddfd0fcb5ce60422d6836511bc51b2cdb` |
| Round-trip | stored OHLCV equals fetched OHLCV; stored closes equal fetched closes |
| Replay | `trend.sma_cross` evaluated on the stored series → `status=rejected` (out-of-sample net profit −519.78, profit factor 0.18) |
| Stream | 3 tickers + 1 heartbeat, sequence 141932868672, 0 reconnects |

The replay result is the platform's own proof gate doing its job: the data is
real and usable, and the reference strategy loses money on it. It is a plumbing
check, not a profitability claim.

Artifact: `/tmp/coinbase-evidence.json` (regenerate with the command above; the
script exits non-zero if any step fails).

## Limitations and next steps

- One venue, spot products only. No perpetuals, no funding, no order book
  (level2 requires authentication, so it is deliberately absent).
- No execution adapter: the crypto division reports
  `execution_available=false` everywhere.
- `datasets.ingest` still stores bars as JSON in SQLite/Postgres. That is
  acceptable for research-sized windows (thousands of bars); it is not a tick
  store. See `docs/architecture/TECHNICAL_DEBT.md`.
- A second venue (Binance/OKX/Bybit) can be added behind the same
  `MarketDataAdapter` + `SeriesSource` contracts without touching the research
  engine.
- `POST /api/research/backtests` for the crypto division calls the live provider
  inside the request, exactly as the Deriv path does. A provider failure returns
  `409` with the provider's message and an audit row, never a partial result. A
  large `count` pages several requests (≈0.1 s apart), so keep API-triggered
  requests to research-sized windows and use `data.backfill` jobs for bulk
  collection.
- The probe endpoint has no separate timeout budget: a fully failing provider can
  take up to 3 attempts × 10 s. Schedule `ops.provider_check` as a job rather than
  polling the endpoint when a provider is known to be down.
