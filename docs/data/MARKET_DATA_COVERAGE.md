# Market data coverage

What data exists per division, what it may be used for, and what is honestly
missing. A division with no decision-grade data cannot produce a validated
strategy, and saying so is the point of this page.

Legend: **Decision-grade** = licensed for a trading decision. **Research only** =
readable, measurable, not usable to inform an order. **None** = no genuine data.

## Summary

| Division | Decision-grade source | Research-only source | Timeframes available | Honest state |
| --- | --- | --- | --- | --- |
| Deriv (synthetics) | none | none | — | `DATA_REQUIRED` |
| Forex | `hf_yllvar_fx` (30 pairs) | `hf_ddzi43_tradelab` (60 pairs), `gh_yllvar_fx` | M1–D1 | usable, one pair validated |
| Crypto | `hf_crypto_3ltrashpanda` (BTCUSDT perp) | `hf_garyliuwen_syncster` (BTCUSD 1m), `gh_sepaulresearch` (BTCUSD M1) | 1m + funding | usable for one instrument, futures only |
| Stocks | `hf_twelvedata_fwm` | `hf_garyliuwen_syncster` (12,050 symbols), `hf_ddzi43_tradelab` (1,253), `gh_revred_tradesmart` | 1min, 1h, 1day | usable, split discipline required |
| Indices | none | `hf_garyliuwen_syncster` (33 index series + ETFs) | 1m, daily | `LICENSE_RESTRICTED` only |
| Commodities | none | `hf_garyliuwen_syncster` (Brent, WTI 1m from 2025-01) | 1m | too short and restricted |
| Metals | none | `gh_sepaulresearch` (XAUUSD H1), `hf_garyliuwen_syncster` | H1, 1m | restricted only |

## Forex

`hf_yllvar_fx` is the only decision-grade FX source: CC-BY-4.0, 30 pairs, seven
timeframes, timestamps in UTC, tick-count volume, coverage from 2009-2010
depending on the pair. AUDCAD H4 has been ingested and validated end to end — see
`REAL_DATA_VALIDATION_REPORT.md`.

What it does not have: bid/ask, spread history, or traded volume. Any FX backtest
therefore needs a declared cost assumption (the validation run used 2.5 bps spread
plus 1 bps slippage) rather than a measured spread.

`hf_ddzi43_tradelab` covers 60 FX/CFD pairs from 2022-01, but its card says "not
for trading", so it can only be used to cross-check, never to decide.

## Crypto

`hf_crypto_3ltrashpanda` gives BTCUSDT perpetual klines with funding rates,
premium index and open interest — everything a perpetual backtest needs to charge
carry honestly. It is futures only; there is no spot series, so a spot strategy
must not borrow it.

Not covered: any instrument other than BTCUSDT, and any venue other than Binance.

## Stocks

`hf_twelvedata_fwm` is decision-grade and, more importantly, ships timestamp-based
train/validation/test splits. Those splits must be used as published; re-slicing
would discard the provider's leakage protection.

Two traps in the alternatives:

- `hf_garyliuwen_syncster` index groups list constituents as of 2026-10-25, so a
  group backtest is survivorship-biased. Per-symbol files are not.
- `hf_ddzi43_tradelab` is New York time with no timezone marker, split-adjusted
  but not dividend-adjusted. Mixing it with an adjusted series distorts returns.

## Indices, commodities, metals

No decision-grade source exists. Syncster has index series and one year of Brent
and WTI, Sepaul has XAUUSD H1, and both are restricted to research.

This means the seven-division architecture has decision-grade data for **three**
divisions today: forex, crypto and stocks. Indices, commodities and metals are
`LICENSE_RESTRICTED`; the synthetics are `DATA_REQUIRED`.

## Deriv synthetics

No genuine instrument-specific history has been captured. Deriv generates these
series, and no public archive of them was found. A synthetic backtest is therefore
impossible until ticks are captured through the existing WebSocket adapter and
ingested like any other source. A generated series would be a simulation of our
own assumptions, not a test of the instrument, and must never be labelled a
backtest.

## Where this is visible in the product

`GET /api/research/data-sources` returns this table as data: `divisions` maps each
division to the ids that may back a decision, and `sources` carries the licence,
status and coverage of every entry. The UI can therefore show "no decision-grade
data" for indices, commodities, metals and the synthetics from the same source of
truth the ingestion path enforces.

## What a strategy may claim, per division

| Division | May claim |
| --- | --- |
| Forex | "Backtested on 16 years of AUDCAD H4 from a CC-BY-4.0 source, rejected on out-of-sample" |
| Crypto | "Not yet backtested; the data is available" |
| Stocks | "Not yet backtested; the data is available" |
| Indices, commodities, metals | "No decision-grade data" |
| Deriv synthetics | "No history captured" |
