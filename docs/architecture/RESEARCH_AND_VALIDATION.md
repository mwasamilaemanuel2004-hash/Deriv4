# Research and Validation Layer

Phase 4. This layer answers one question for every strategy before capital is
at risk: *is there measured evidence, on real data, that this works?* It records
what it measured, and it says `rejected` or `insufficient_data` when the answer
is no.

Nothing here places an order. Nothing here enables live execution. The Risk
Guardian and Mother Brain from Phase 1 remain the only authorities above this
layer, and a `validated` backtest is not a permission to trade live.

## Modules

| Module | Responsibility |
| --- | --- |
| `app/research/series.py` | `PriceSeries`: immutable, provenance-carrying bars with validation and a train/test split |
| `app/research/metrics.py` | Performance metrics computed from an equity curve and trade list |
| `app/research/strategies.py` | Four reference strategy specs, parameter validation, deterministic fingerprints |
| `app/research/backtest.py` | Backtest engine plus the six-part proof protocol |
| `app/research/datafeed.py` | `SeriesRequest`/`SeriesSource` contract and `DataUnavailable` |
| `app/research/scheduler.py` | Lab job declaration, cadence arithmetic, one-cycle runner |
| `app/markets/behaviour.py` | Market Behaviour & Personality Intelligence (MBPI) profiles |
| `app/orchestration/risk_metrics.py` | VaR, CVaR, drawdown, concentration, correlation, slippage |
| `app/api/research.py` | `/api/research/*` endpoints |

## Price series and provenance

`PriceSeries` refuses to exist without a `source` label, and it refuses
non-positive, non-finite prices. Every downstream record keeps the label, so a
fixture can never be mistaken for a feed. When a series comes from a live
adapter the label is the adapter name (`deriv.ticks`); when it comes from a test
it says `test.*`.

Timestamps are optional. Without them, session behaviour cannot be computed and
the profile says so instead of guessing.

## Proof protocol

`backtest.evaluate()` runs six independent checks and reports each one:

1. **In-sample** — the strategy on the first `train_fraction` of the series.
2. **Out-of-sample** — the same parameters on the held-back remainder.
3. **Walk-forward** — rolling re-fit and forward evaluation across the series.
4. **Monte Carlo** — trade-order resampling to estimate ruin probability.
5. **Cost stress** — the out-of-sample run repeated at 2x modelled costs.
6. **Parameter sensitivity** — neighbouring parameters must not collapse.

Status is derived, never asserted:

| Status | Meaning |
| --- | --- |
| `insufficient_data` | The series is too short to split or too few trades occurred |
| `rejected` | At least one check failed; `reasons` lists every failure |
| `tested` | Every check passed at the configured thresholds |
| `validated` | `tested` plus the full strict policy (more trades, positive walk-forward windows, tighter ruin bound) |

`validated` is a statement about the recorded series and the modelled costs. It
is not a forecast, and the record keeps `reasons` even when it passes.

Exposure is full notional per bar (the engine takes a position of 1.0 unit), so
drawdown on a volatile series is large by design. This is a deliberate,
documented simplification: it makes strategy comparisons honest against each
other, and it is why cost stress and Monte Carlo matter.

## Market Behaviour & Personality Intelligence

`build_profile()` measures, from the instrument's own bars:

- regime (`trend_up`, `trend_down`, `range`, `volatile`) from drift and R²;
- per-bar volatility, labelled as not annualised;
- lag-1 return autocorrelation, with a guard against floating-point residue on
  near-constant series;
- motif frequencies over a 3-bar up/down alphabet;
- per-hour behaviour, only when timestamps exist;
- strategy-family compatibility scores derived from those measurements.

Confidence is a function of sample size (`low` < 200 bars, `medium` < 1000,
`high` above). Profiles are versioned: persisting a new profile closes the
previous one with `valid_to`, so history is never overwritten.

## Labs and the scheduler

`default_jobs()` declares one lab per instrument family Deriv actually serves:
`R_100`, `BOOM1000`, `CRASH1000`, `JD100`, `STPRNG`, each on a 60-minute
cadence. `run_lab_cycle()` fetches a series, records a profile, runs pattern
discovery and writes the job row.

The cycle never schedules itself. There is no daemon in this release, so labs
report `pending` until an operator or a future worker triggers them. A cycle
whose adapter is unavailable returns `skipped_no_data` with the reason, writes
no profile and marks the job `skipped`. There is no retry loop and no silent
substitution of sample data.

`GET /api/research/jobs` reads the same `automation_jobs` rows, and
`/api/system/health` reports the scheduler as `stale` when the last run is older
than its cadence.

## Measured timings

Median of five runs, Python 3.13, this container, 500-bar series:

| Operation | Median |
| --- | --- |
| Behaviour profile (500 bars) | 1.8 ms |
| Full six-part backtest (500 bars, `trend.sma_cross`) | 7.8 ms |
| Hybrid 16-node QAOA with classical fallback | 109 ms |

These are baselines, not claims of improvement. Re-measure before quoting a
change.

## API

| Endpoint | Permission |
| --- | --- |
| `GET /api/research/strategies` | `research.read` |
| `POST /api/research/backtests`, `GET /api/research/backtests` | `research.operate` / `research.read` |
| `POST /api/research/profiles`, `GET /api/research/profiles` | `research.operate` / `research.read` |
| `GET /api/research/labs`, `GET /api/research/jobs` | `research.read` |
| `POST /api/research/labs/{name}/run` | `research.operate` |
| `GET /api/research/risk/{symbol}` | `research.read` |
| `GET /api/quant/capabilities`, `GET /api/quant/capabilities/{key}` | `trade.read` |

The quant capability endpoints are read-only: they report the registry in
`app/quant/registry.py` and nothing else. They accept no price series, because a
compute endpoint without provenance would be a second, unaudited data path. See
`docs/quant/CAPABILITY_REGISTRY.md` and `docs/quant/INTEGRATION_PLAN.md`.

Backtests and profiles require a real series. When no adapter is configured the
endpoint answers `409` with the adapter's reason and records nothing; it never
falls back to synthetic data. Every backtest writes an audit event
(`research.backtest`).

## Known limits

- Only Deriv has a data adapter. The other six divisions have no series and no
  lab run.
- The engine is single-position, full-notional, long-or-flat.
- Walk-forward re-fits parameters over a small grid; it is not a hyperparameter
  search.
- Monte Carlo resamples trades; it does not regenerate prices.
- The lab scheduler has no worker process in this release.
