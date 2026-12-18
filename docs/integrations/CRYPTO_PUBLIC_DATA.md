# Crypto public market data: what is actually reachable

Investigated 2026-12-17 from this deployment, no account, no API key. The question
was whether funding, open interest and historical candles can be obtained without
an exchange account — and whether "public" means reachable.

Every result below is an observed HTTP response, not a documented claim.

## Results

| Venue | Endpoint | Result |
|---|---|---|
| Binance | `fapi/v1/fundingRate` | **HTTP 451** — "Service unavailable from a restricted location according to 'b. Eligibility'" |
| Binance | `futures/data/openInterestHist` | **HTTP 451**, same message |
| Bybit | `v5/market/funding/history` | **blocked** — "The Amazon CloudFront distribution is configured to block access from your country" |
| OKX | `v5/public/funding-rate` | **HTTP 200** — live rate for `BTC-USDT-SWAP` |
| OKX | `v5/market/history-candles` | **HTTP 200** — `bar=1D`, daily OHLCV with volume and quote volume |
| OKX | `v5/public/open-interest` | **HTTP 200** — `oi`, `oiCcy`, `oiUsd` |

Sample of the OKX funding response (trimmed):

```json
{"code":"0","data":[{"instId":"BTC-USDT-SWAP","instType":"SWAP",
  "fundingRate":"0.0000732013100399","fundingTime":"1797552000000",
  "nextFundingTime":"1797580800000","minFundingRate":"-0.00375",
  "maxFundingRate":"0.00375","settState":"settled"}]}
```

Sample of the OKX daily candle row: `[ts, open, high, low, close, vol, volCcy,
volCcyQuote, confirm]` — the last field is a settlement flag, which matters: an
unconfirmed bar must not enter a backtest as if it were final.

## What this changes

`app/platforms/crypto.py` reports every derivative instrument as `DATA_REQUIRED`
because no funding dataset was registered. That was correct when written and is
still correct for *this deployment*: nothing has been ingested. But the blocker is
now narrower and more precise than "no funding data exists anywhere":

- **Binance is unusable from here** for any purpose, public or private, by legal
  restriction. It is not a rate limit and not a credentials problem; retrying will
  not help. Any Binance-based plan is dead in this deployment.
- **Bybit is unusable from here** for the same class of reason.
- **OKX is reachable without an account**, and exposes all three things a
  perpetual-swap backtest needs: candles, funding, open interest.

Liquidations are the gap: neither OKX nor Binance serves a public historical
liquidation endpoint over REST. Binance's `forceOrder` stream is real-time only, so
a liquidation dataset would have to be captured prospectively, not downloaded.

## Licence position — deliberately unresolved

Reachability is not permission. OKX's terms of use for market data have **not**
been reviewed, so no OKX source is registered in `app/data/sources.py` and no OKX
data has been ingested. When one is added it must be registered as research-only
until a licence review says otherwise; a public endpoint is not a decision-use
grant.

## What would have to be built, and why it is not built yet

An OKX history adapter needs:

1. pagination over `history-candles` (`after`/`before` cursors, 100 rows per call,
   so 5,000 hourly bars is ~50 calls), with rate-limit backoff;
2. the `confirm` flag honoured — an unsettled final bar is dropped, not stored;
3. ~~funding applied as a cost in the perpetual backtest.~~ Done in Addenda 13 and
   14: `CostModel` charges either a labelled constant rate or an observed
   `FundingSeries` at each settlement, and every report states which one produced
   the number and how much of the window the series covers. What remains is a
   *registered source*: see
   [OKX_FUNDING_SOURCE_REVIEW.md](OKX_FUNDING_SOURCE_REVIEW.md), which concludes
   `LEGAL_REVIEW_REQUIRED` and therefore ingests nothing;
4. a licence review before anything above research use.

Item 3 is now built, but it only removes one obstacle. Ingesting candles alone
would still produce a perpetual backtest that looks better than reality by the
funding it never charged, because a constant assumed rate is not the observed
funding series. Half of that pipeline would be worse than none of it.

## Consequences for status

| Division | Status | Reason |
|---|---|---|
| crypto spot | DATA_AVAILABLE_UNTESTED | `hf_crypto_3ltrashpanda` is registered, never ingested; it holds 1m futures klines only, so a decision timeframe needs a documented resample |
| crypto perpetual | DATA_REQUIRED | OKX funding is reachable but not ingested, and the engine has no funding cost term |
| crypto dated future / option | DATA_REQUIRED | no source |
