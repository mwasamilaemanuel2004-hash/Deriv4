# Real-data validation report — AUDCAD H4

One file, one instrument, one timeframe, four reference strategies, and the
existing validation protocol. Every number below came from that run; nothing was
tuned to look better.

## The file

| Field | Value |
| --- | --- |
| Source | `hf_yllvar_fx` (CC-BY-4.0, decision-grade) |
| File | `AUDCAD/AUDCAD_H4.parquet` |
| SHA-256 | `6bab2ea91958f69a0c9737fd63860a32f934b168ac4ff4d7cc2432fc69933c4a` |
| Bars | 25,862 |
| Range | 2010-05-11 → 2026-05-28 |
| Interval | 14,400 s (H4) |
| Volume | tick count (not traded volume) |
| Timestamps | timezone-aware UTC, strictly increasing |

Command:

```bash
cd backend
PYTHONPATH=. DATABASE_URL=sqlite:////tmp/val.db JWT_SECRET=... TOKEN_ENCRYPTION_KEY=... \
  ../.venv/bin/python scripts/validate_real_dataset.py /tmp/audcad_h4.parquet \
    --source hf_yllvar_fx --symbol AUDCAD --division forex --timeframe H4 \
    --interval 14400 --fixed-holidays
```

## Quality gates

| Gate | Result |
| --- | --- |
| Duplicate timestamps | 0 |
| Out-of-order rows | 0 |
| OHLC invariants | every bar passes (`CandleSeries` refuses otherwise) |
| Non-positive prices | 0 |
| Zero-volume bars | 0 |
| Weekend / holiday closures | 853 — expected for FX |
| Gaps inside a session | **1** |
| Verdict | `PARTIAL` — one suspicious hole, everything else clean |

The single in-session gap is **2010-06-17 20:00 → 2010-06-18 04:00**, eight hours
(one missing H4 bar pair) on a Thursday. It is not a holiday and not a weekend. It
is one bar in sixteen years, and it is recorded rather than smoothed over.

Two classification steps produced that answer, and both were needed:

1. With no calendar, all 854 gaps look like defects.
2. Declaring weekends as closures leaves 17.
3. Declaring 1 January and 25 December as closures leaves 1.

The first rule (a flat three-day window) was wrong and was replaced: it called an
eight-hour hole "a session closure" because it was shorter than three days. The
rule that shipped checks whether the gap actually spans a non-trading day.

## The protocol

| Stage | Setting |
| --- | --- |
| In-sample | first 60% (15,517 bars) |
| Out-of-sample | last 40% (10,345 bars), untouched during development |
| Walk-forward | 4 windows over the out-of-sample period |
| Monte Carlo | 200 resamples of the out-of-sample trade sequence, seed 0 |
| Cost stress | 1× and 2× the declared costs |
| Sensitivity | ±20% on each strategy parameter |
| Costs | 2.5 bps spread + 1.0 bps slippage, no fee |
| Annualisation | 1,512 bars/year (6 H4 bars × 252 days) |

## Results

Starting equity 10,000. `IS` = in-sample, `OOS` = out-of-sample.

| Strategy | Verdict | Trades IS/OOS | Net IS | Net OOS | PF IS/OOS | Sharpe IS/OOS | Max DD OOS | Win rate OOS | Ruin |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `trend.sma_cross` | rejected | 769 / 532 | −6,710.57 | −5,405.97 | 0.609 / 0.598 | −1.31 / −1.48 | 57.4% | 32.0% | 0.705 |
| `momentum.lookback` | rejected | 2,049 / 1,397 | −8,726.00 | −7,490.65 | 0.586 / 0.565 | −2.45 / −2.65 | 78.0% | 24.3% | 0.995 |
| `mean_reversion.zscore` | rejected | 956 / 639 | −1,383.37 | −265.12 | 0.922 / 0.974 | −0.21 / −0.04 | 13.1% | 63.4% | 0.000 |
| `breakout.channel` | rejected | 985 / 639 | −6,847.50 | −5,604.65 | 0.560 / 0.496 | −1.94 / −2.18 | 58.5% | 26.4% | 0.805 |

Reasons recorded by the protocol for `breakout.channel`, as an example of what a
rejection looks like:

```
out-of-sample net profit -5604.6471 is not positive
out-of-sample profit factor 0.495865 < 1.05
only 0% of walk-forward windows are positive
Monte Carlo ruin probability 0.805 > 0.1
strategy loses money at 2x costs
out-of-sample consistency 0.321138 < 0.5
```

## What this means

**The platform has no edge on this instrument with these reference strategies.**
All four lose money after realistic FX costs, in-sample and out-of-sample, and all
four are rejected. That is the correct outcome and the useful one: the protocol
distinguishes "we tested something and it failed" from "we have a strategy", and
it did not flatter a losing system into a passing one.

Three details worth keeping:

- `mean_reversion.zscore` is the only strategy whose loss shrinks out-of-sample
  (−1,383 → −265) and whose drawdown stays near 13%. It is the closest to
  break-even and the only candidate worth further study — but a 0.974 profit
  factor still loses money, so it is not a candidate for paper trading.
- Win rate alone would have been misleading: `mean_reversion` wins 63% of trades
  and still loses money, because the average loss is larger than the average win.
- Costs matter at this frequency: 639 out-of-sample trades × 3.5 bps is ~2.2% of
  equity, which is the difference between −265 and roughly break-even.

## Reproducibility

The run is reproducible from the SHA-256 above, the cost model, the seed and the
strategy parameters, all of which are in the command and the tables. Running the
script twice on the same file with the same seed produces identical metrics; the
protocol has no wall-clock or random-state dependency beyond `seed`.

## What has not been done

- One instrument, one timeframe. Twenty-nine other FX pairs and six other
  timeframes are unmeasured.
- No crypto or stock backtest has been run on real data yet.
- Deflated Sharpe and probability-of-backtest-overfitting are not implemented;
  the number of variants tested is not yet counted across runs.
- The 2010-06-17 gap is recorded, not repaired. Repairing it would mean inventing
  a bar.
