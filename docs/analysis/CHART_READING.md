# Chart reading: measuring the environment instead of describing it

Status: **implemented and tested** — `app/markets/chart_reading.py`,
`tests/test_chart_reading.py` (15 tests). Deterministic. No model produces a number.

## The problem with indicator panes

Chart-analysis products (LuxAlgo, TradingView's script library, gofreechart, the Vela
family) put one indicator per pane and leave the synthesis to the reader. The synthesis
is the part that decides a trade, so it is the part that must be measured rather than
eyeballed. This module does the synthesis and shows its work.

## What it measures, from OHLC bars

| Metric | What it answers |
|---|---|
| `efficiency_ratio` (Kaufman) | distance travelled ÷ path walked — the best trend/range separator |
| `r_squared` | how much of the move a straight line explains |
| `slope_per_bar_atr` | direction and speed, normalised by volatility so markets compare |
| `atr_pct` | typical bar range as a fraction of price |
| `volatility_percentile` | current ATR against its own recent distribution |
| `range_expansion` | recent half-window range ÷ prior half-window range |
| `structure` | higher highs and higher lows / lower highs and lower lows / mixed / none |
| `higher_highs`, `higher_lows`, `lower_highs`, `lower_lows` | the swing counts behind `structure` |
| `body_ratio` | body ÷ total range — conviction inside the bars |
| `upper_wick_share`, `lower_wick_share` | rejection, per side |
| `momentum_decay` | recent leg vs prior leg |
| `support`, `resistance` | nearest pivot below and above the current price |
| `volume_trend` | recent half vs prior half, **`None`** when the source has no volume |

## The environments it names

| Environment | Conditions | Suits | Avoids |
|---|---|---|---|
| `trending_up` / `trending_down` | efficiency ≥ 0.35, R² ≥ 0.50, slope sign | trend, momentum, breakout | mean reversion |
| `breakout_expansion` | range expansion ≥ 1.50 and volatility ≥ 70th percentile | breakout, momentum | mean reversion |
| `ranging_quiet` | efficiency < 0.20, volatility ≤ 35th percentile | mean reversion | trend, breakout, momentum |
| `ranging_volatile` | efficiency < 0.20, volatility ≥ 65th percentile | mean reversion | trend, breakout |
| `exhaustion` | trend plus counter-trend wicks > 0.45 and momentum decay ≥ 0.50 | — | all four |
| `indeterminate` | the metrics do not agree | — | — |

Each label carries `agreeing` (the measurements that support it), `conflicting` (the
ones that do not), `confidence` (agreeing ÷ total), `reason` and `invalidation`. A label
without its evidence is not produced.

## Cross-checked against the instrument's own profile

`app/markets/behaviour.py` (MBPI) profiles an instrument over its whole history from
closes. This module reads the current window from full OHLC. When the two disagree the
disagreement is reported and confidence falls, because two measurements of the same
market that disagree are evidence of uncertainty, not a tie to break. The read also
carries MBPI's `strategy_compatibility` for the same series, so the playbook is backed by
that instrument's measured behaviour, not only by a static table.

## Why this is not a chart-vision model

Reading pixels from a screenshot would let a model hallucinate a pattern that is not in
the data. Reading OHLC gives numbers anyone can re-derive. If a screenshot must be read,
the honest route is OCR → prices → this module, and the OCR step must be labelled as such.

## Tests

Fifteen tests build series whose answer is known by construction:

- a clean uptrend is named `trending_up` with confidence > 0.5 and `trend` in `suits`;
- the same series with a negative step is named `trending_down`;
- a range is named `ranging_*`, suits mean reversion and avoids trend following;
- a compressed range that breaks out is named `breakout_expansion` or `trending_up`;
- volume is `None` when absent and measured when present;
- support sits below the price and resistance above it, when they exist;
- fewer than 40 bars raises `ChartReadError`;
- every environment has a playbook entry with a reason and an invalidation.

## Wiring

- Capability `market.chart_reading` in `app/capabilities/registry.py`, `TESTED`, module
  `app/markets/chart_reading.py`.
- Read-only generalist intent `chart` (keywords: chart, pattern, environment, regime,
  trend, range, breakout, mazingira, chati). A generalist run has no symbol, so it
  reports the metrics and playbook it *can* produce and says plainly that it is not
  reporting any market's environment.
- On live data: `DerivConnection.candles()` → `read_chart()`. The Deriv WebSocket
  answered HTTP 530 from this deployment on 2026-12-21, so the live end-to-end run is
  pending that edge recovering; the offline tests cover the reader itself.

## Multi-timeframe confluence, added 2026-12-22

A trend on one timeframe is noise on another, so `app/markets/confluence.py` resamples
the same candles to coarser scales and compares the reads:

| Verdict | Meaning |
|---|---|
| `aligned_up` / `aligned_down` | every readable timeframe named the same direction |
| `mixed` | the timeframes disagree, and each one's read is reported |
| `insufficient` | fewer than two scales could be read |

A factor that cannot be read (too few bars after resampling) is listed in
`skipped_factors`, because two timeframes presented as three is a false claim. Eleven
tests cover aggregation, alignment, disagreement, skipped factors and the short-series
case.

Default factors are 1×, 4× and 16× the source interval, so a 60-second feed is read at
1m, 4m and 16m. Capability: `market.timeframe_confluence` (`TESTED`).
