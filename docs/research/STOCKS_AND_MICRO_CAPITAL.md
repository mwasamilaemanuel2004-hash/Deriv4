# Stocks study on MIT-licensed bars, and the micro-capital question

Two things were measured on 2026-12-21, both on real, licensed data:

1. whether any of the four strategy families survives on US large-cap daily bars,
2. what a $1–$1000 account can actually send at a venue, in arithmetic rather than
   aspiration.

Neither answer is flattering. Both are checkable.

## Data

`hf_twelvedata_fwm` — [Twelve Data financial world model](https://huggingface.co/datasets/twelvedata/financial-world-model),
**MIT licence**, 29 files, downloaded 2026-12-21. The shipped splits were honoured
rather than re-sliced, which is the point of the dataset:

| Split | File | Rows | Symbols | Range |
|---|---|---|---|---|
| validation | `bars_1day/val.parquet` | 12,852 | 51 | 2024-01-02 → 2024-12-31 |
| test | `bars_1day/test.parquet` | 25,143 | 51 | 2025-01-02 → 2026-12-18 |

Per-symbol extraction used `app/data/multisymbol.py` (7 tests), which writes standard
`time, open, high, low, close, volume` columns and records a SHA-256 of the result.

AAPL, val: 252 bars, sha `cbb5b52ba7a3`. AAPL, test: 493 bars, sha `7d60c7058887`.
NVDA, val: 252 bars, sha `c74ac161bcb3`. NVDA, test: 493 bars, sha `4f0949e61191`.

### Data quality

`load_candles` did **not** pass either split, and said why:

- AAPL val: 52 session closures (weekends/holidays, expected) and **4 gaps larger than
  1.5× 86400s inside a session**.
- AAPL test: 102 session closures and **6 unexplained gaps**.
- NVDA: the same pattern, 4 and 6 gaps.

Those gaps are real (halts or holidays missing from the calendar). They are reported,
not smoothed away.

## Strategy results

Four families, proportional costs, walk-forward windows, out-of-sample scoring.

### AAPL, validation year (2024, 252 bars)

No strategy produced a verdict: with 252 daily bars the warm-up, in-sample window and
walk-forward folds do not leave enough out-of-sample trades, so each family returned
`insufficient_data` rather than a number. **A single year of daily bars is too short to
certify a strategy** — that is a finding about the data, not about the market.

Data track: accuracy 0.609 against a base rate of 0.630, log loss 0.673 →
**below the base rate, not informative**.

### AAPL, test period (2025-01-02 → 2026-12-18, 493 bars)

| Strategy | Status | Profit factor | Walk-forward |
|---|---|---|---|
| `trend-8-24` | `insufficient_data` | 2.556 | **4/4 profitable** |
| `meanrev-20` | `rejected` | 0.847 | 1/4 |
| `breakout-20` | `rejected` | 0.565 | 1/4 |
| `momentum-20` | `rejected` | 0.521 | 3/4 |

The trend family has a profit factor of 2.56 and four profitable walk-forward windows
and **still** does not earn a verdict: not enough trades to certify. That is the
validator working. A 2.56 on 493 daily bars with a handful of trades is a lead to
investigate, not a strategy to fund.

Data track: accuracy 0.404 against a base rate of 0.479, log loss 0.695 →
**not informative**.

### NVDA, test period

| Strategy | Status | Profit factor | Walk-forward |
|---|---|---|---|
| `meanrev-20` | `tested` | 1.026 | 2/4 |
| `momentum-20` | `rejected` | 0.987 | 2/4 |
| `trend-8-24` | `insufficient_data` | 0.545 | 2/4 |
| `breakout-20` | `rejected` | 0.309 | 1/4 |

`tested` at a profit factor of 1.026 with two of four windows profitable is
indistinguishable from noise after costs. It is reported as `tested`, not `validated`.

## The micro-capital question, computed

`app/execution/micro.py` (18 tests) answers "can a small account trade this" with
arithmetic. For a 5 USDT minimum notional, 0.00001 step, 10 bps fee, 1 bp spread and
2 bps slippage — round-trip cost 28 bps:

| Capital | Executable | Why |
|---|---|---|
| $1 | no | notional 0.5 USDT is below the 5 USDT floor |
| $5 | no | 4.99 USDT of notional after costs, still under the floor |
| **$5.02** | **yes** | the floor divided by (1 − 0.0028), rounded up |
| $10 | yes | |
| $1,000 | yes | cost is 0.28% of the account per round trip either way |

So the answer to "trade from $1" is **no, and not because of the strategy**: below the
venue's floor no signal can be sent. At $5.02 the order becomes possible, and the
question becomes whether an edge exists that clears 0.28% per round trip — which the
studies above say has not yet been demonstrated on any market measured so far.

With a 1% stop, the plan reports how many full-size losses halve the account; with no
stop, the adverse move to halve it is 49.72% (50% less the costs). Both are printed so
the risk is visible before the first order, not after.

## What would change these answers

- **More bars.** 252 daily bars cannot certify anything. Five years per symbol would
  give the walk-forward folds enough out-of-sample trades to decide.
- **Intraday bars.** The Garyliuwen set has 1-minute bars for stocks, commodities and
  crypto, but its licence is `other` with no stated terms, so it is registered as
  licence-unclear and **not used**. DDZI43's Tradelab set is also `other`.
- **An execution venue.** Nothing above can be traded until a venue holds a credential
  and confirms an order. That is the one blocker no amount of research removes.
