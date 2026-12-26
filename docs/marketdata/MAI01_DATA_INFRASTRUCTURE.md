# MAI-01: Institutional market data infrastructure

Status of this increment: **infrastructure core IMPLEMENTED and TESTED; provider wiring
PARTIAL.** What exists is measured below. What does not exist is named at the end, and the
task register reflects the same split (`MAI-01` / `MAI-01b`).

## 1. Inspection: what was already here and was reused

| Existing piece | Role in MAI-01 |
|---|---|
| `app/markets/contracts.py` (`Tick`, `MarketDataFrame`, `MarketDataAdapter`) | kept untouched; division-level frame contract |
| `app/provenance/quality.py` (`validate`, `QualityStatus`) | kept; category-level validation for non-OHLCV data |
| `app/provenance/freshness.py` (per-category max age) | kept; freshness budgets still govern non-bar data |
| `app/data/archive.py`, `app/data/parquet_source.py`, `app/data/sources.py` | kept; archive acquisition unchanged |
| `app/integrations/public_market.py`, `app/integrations/deriv*.py` | kept; the provider side of the pipeline |
| `app/quant/*` (costs, cointegration, Monte Carlo, overfitting, HMM, Kalman, EVT) | consume bars; no duplicate engine was created |

No existing module was replaced and no second market-data registry was created: the new
package is the *bar-level* layer those modules lacked, not a parallel system.

## 2. What was added (`app/marketdata/`)

| Module | Contract |
|---|---|
| `contracts.py` | `Bar`, `Trade`, `BookSnapshot`, `Provenance`, `QualityReport`, `FeedState`. A bar without provenance, with a misaligned close time, or with impossible OHLC cannot be constructed. |
| `validate.py` | findings as `Issue(code, detail)`; nothing is mutated or filled |
| `aggregate.py` | trades → bars, bar → coarser bar, `latest_closed`, alignment on close time |
| `store.py` | SQLite bar store, idempotent upsert, coverage, gap list, ingest log |
| `feed.py` | feed state machine with measured latency and staleness |
| `providers.py` | capability matrix with evidence and honest states |
| `pipeline.py` | the only path into the store: validate → gate → write, or refuse |

## 3. Validation rules and the defect each one catches

| Code | Why it exists |
|---|---|
| `EMPTY` | a caller treated "no data" as "no problem" |
| `MIXED_SERIES` | two symbols or timeframes pasted into one frame |
| `OUT_OF_ORDER` | look-ahead in any window that assumes increasing time |
| `DUPLICATE` | a bar counted twice, inflating volume and returns |
| `GAP` | indicators computed across a hole |
| `IMPOSSIBLE_RANGE` | high/low span above 90%: a data error or an unadjusted split |
| `ABNORMAL_VOLUME` | robust z above 8; with a degenerate MAD, a print above 10x the median |
| `PARTIAL_DATASET` | fewer rows than the caller declared |

Volume is flagged, never corrected. A feed defect and a real event look identical to a
validator, so a human decides.

## 4. Point-in-time semantics

- `close_time` is exclusive and must equal `open_time + timeframe`; a bar is complete at
  `close_time`.
- `latest_closed(bars, now)` returns only bars that finished printing.
- `look_ahead_violations(bars, decision_time)` lists bars that had not closed at the decision.
- The ingestion gate refuses any bar whose `close_time` is after `now` (`FUTURE_DATA`).
- `SourceKind.FIXTURE` may not enter a strategy evaluation (`FIXTURE_SOURCE`), so a
  synthetic test series cannot be mistaken for market data.

These rules are the anti-look-ahead spine; MAI-09 extends them into feature tests.

## 5. Storage

SQLite is the research store: no server, survives restart, fast enough at research scale.
It is deliberately the same shape a Postgres migration would use:

```sql
CREATE TABLE bars (
    symbol TEXT, timeframe TEXT, open_time TIMESTAMPTZ, close_time TIMESTAMPTZ,
    open DOUBLE PRECISION, high DOUBLE PRECISION, low DOUBLE PRECISION, close DOUBLE PRECISION,
    volume DOUBLE PRECISION, trades INTEGER,
    provider TEXT, retrieved_at TIMESTAMPTZ, source_kind TEXT, collection_id TEXT,
    PRIMARY KEY (symbol, timeframe, open_time)
);
```

Re-ingesting the same rows reports `replaced`, never `inserted`, so idempotency is observable
rather than assumed.

## 6. Provider capability matrix (from this host)

| Venue | Markets | OHLCV | Ticks | Trades | Book | Funding | State | Evidence |
|---|---|---|---|---|---|---|---|---|
| deriv | synthetics, FX, commodities, indices, crypto | yes | yes | no | no | no | VERIFIED | public ticks and candles served here; virtual account verified |
| binance | crypto spot, derivatives | yes | - | yes | - | yes | BLOCKED | HTTP 451 from this host |
| bybit | crypto spot, derivatives | yes | - | yes | - | yes | BLOCKED | HTTP 403 from this host |
| okx / coinbase / kraken / mexc | crypto | yes | - | yes | - | partial | TESTED | signing verified locally, no live call |
| oanda | FX, metals, indices | yes | - | - | - | - | TESTED | signing verified locally |
| exness_mt5 | FX, metals, indices, commodities | - | - | - | - | - | UNAVAILABLE | no adapter |
| dse | equities | - | - | - | - | - | UNAVAILABLE | no licensed agreement |

`coverage_gaps()` returns the fields no verified provider supplies: **order book, trades,
funding, open interest**. Any microstructure claim therefore stays UNAVAILABLE, and this
matrix is the evidence.

## 7. Measured performance

`backend/scripts/bench_marketdata.py`, development container, 2026-12-23:

| Operation | Result |
|---|---|
| validate 120,000 bars | 0.114 s (~1.05M bars/s) |
| ingest 120,000 bars (SQLite, one commit) | 1.229 s (~97.7k bars/s) |
| query newest 5,000 bars | 0.047 s (~107k bars/s) |
| coverage query over 120k rows | 32 ms |
| resample 120k x 1m -> 15m | 0.274 s (8,000 bars) |
| 50,000 trades -> 1m bars | 0.125 s (5,834 bars) |
| file size | 29.2 MB / 120k bars |

These are ingestion and query measurements, not latency claims: no live streaming adapter is
wired yet, so section 8 says so instead of quoting a theoretical number.

## 8. What is not built

| Gap | Consequence | Task |
|---|---|---|
| Deriv streaming adapter writing through `DataPipeline` | the store can hold real data, but nothing feeds it live yet | MAI-01b |
| Provider HTTP history backfill job | history must be supplied by a caller | MAI-01b |
| Postgres store with partitioning | SQLite is per-process, not multi-tenant | MAI-01c |
| Session calendars, corporate actions, tick sizes | equities work would be wrong without them | MAI-02 prerequisite |
| Latency under live streaming | cannot be measured before a stream exists | MAI-08 |

## 9. Acceptance criteria against evidence

| Criterion | Evidence |
|---|---|
| data arrives from a real provider | **not yet**: the matrix shows what can be reached; wiring is MAI-01b |
| history is stored and restored exactly | `test_round_trip_preserves_every_field`, `test_a_restart_keeps_the_data` |
| a feed interruption is detected | `test_silence_beyond_two_bars_makes_it_stale_and_unusable`, `test_a_disconnect_and_reconnect_are_counted` |
| timestamps cannot leak the future | `test_a_bar_closing_after_the_decision_is_a_leak`, `test_future_bars_are_refused` |
| data quality is visible and measured | `test_a_gap_is_named`, `test_duplicates_are_counted`, `test_abnormal_volume_is_flagged_not_corrected` |
| quant engine receives the right schema | bars are the same `Bar` type the aggregation and store tests round-trip |
| performance is measured | section 7, reproducible with the script |
| provider failure produces no fake signal | `test_a_series_with_a_gap_is_refused_and_nothing_is_written`; `FeedMonitor.usable()` is false when stale |
