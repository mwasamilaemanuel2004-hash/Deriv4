# Backtesting and Strategy Validation Department

This document describes the department that decides what a backtest is worth. It
does not describe a new engine: the engine already exists in `app/research`, and
this department reads its output.

The distinction matters. A backtest engine answers "what would this rule have
earned?". That number is almost always optimistic, because it is the best of
however many rules someone tried. The department's job is the second question:
**what is this number evidence of?** Everything below is machinery for that
question, and for refusing to answer it when the evidence does not support an
answer.

## 1. What existed before this work

| Module | Lines | What it does |
|---|---|---|
| `app/research/backtest.py` | 555 | `CostModel`, `run_backtest()`, `evaluate()`, `ValidationPolicy` |
| `app/research/metrics.py` | 208 | `compute_metrics`, drawdown, profit factor, ruin |
| `app/research/series.py` | 145 | `PriceSeries`, chronological `split`, `slice` |
| `app/research/strategies.py` | 184 | `StrategySpec`, parameter fingerprint |
| `app/research/sweep.py` | 200 | Walk-forward parameter sweep, honest about best-of-N |
| `app/research/scheduler.py` | 238 | `run_lab_cycle`, the `research.lab` job handler |
| `app/research/datafeed.py` | 148 | Series requests and source resolution |
| `app/validation/replay.py` | 235 | Order replay |
| `app/validation/risk_scenarios.py` | 905 | Risk scenario battery |
| `app/validation/security_checks.py` | 266 | Security checks |

## Costs

`CostModel` carries spread, slippage and fee per round trip, and — since Addendum 13
— a **funding** term for perpetual swaps:

```python
CostModel(fee_bps=2, spread_bps=1, slippage_bps=0.5, funding_bps=1.0, funding_interval_hours=8)
```

`funding_bps=None` means funding is **not modelled**, which is not the same as
zero. Every report prints `costs.funding_modelled`, so a perpetual result that
never charged funding is visible as such instead of silently optimistic. Funding is
charged per bar in proportion to elapsed time and to position sign: a long pays a
positive rate, a short receives it. It is not applied when the series has no
timestamps, because elapsed time would then be unknown rather than zero.

Funding is meaningless for spot equity, cash forex and cash indices, so it stays
`None` there. Setting it on those instruments would invent a cost that does not
exist.

### Observed funding (Addendum 14)

A constant rate is an assumption. `app/research/funding.py` carries the alternative:
`FundingSeries` of `FundingObservation` events, each naming its provider, instrument,
settlement currency, retrieval time, source reference and dataset version, and
carrying a content hash over instrument, time, rate and currency only.

```python
CostModel(funding_series=series)   # observed, per settlement
CostModel(funding_bps=1.0)         # assumed, per elapsed time
```

Setting both is refused. Charging happens at each event's own `settlement_time`,
inside the half-open bar interval `(previous_bar, this_bar]`, against the position
held *through* that interval — so an entry or exit on the settlement bar is charged
to the position that actually held the risk, and no event is billed twice.

Coverage is a first-class result, not an afterthought:

| Status | Meaning |
|---|---|
| `FUNDING_VALIDATED` | every settlement the documented schedule implies is present |
| `FUNDING_DATA_INCOMPLETE` | events are missing, or the window extends past the data |
| `FUNDING_DATA_MISSING` | no observations at all |
| `OBSERVED_FUNDING` / `CONSTANT_RATE_ASSUMPTION` | which input produced the charge |

A report whose coverage is incomplete is capped below `validated` with a reason
saying so. Cost stress (`scaled`) leaves an observed series untouched and reports
`funding_scaled_with_costs: false`, because doubling real settlements would be a
fabricated series rather than a stress test.

`compare_funding()` runs one strategy under both inputs and returns each cash flow,
net profit, drawdown, the difference, and the dataset version.

**No provider is registered.** OKX terms are unreviewed — see
`docs/integrations/OKX_FUNDING_SOURCE_REVIEW.md` — so every funding series in this
repository is a synthetic test fixture, labelled as such, and no perpetual result
rests on real carry.

`evaluate()` already ran a real battery: in-sample, out-of-sample,
walk-forward stability, Monte Carlo resampling, cost stress, parameter
sensitivity. It already refused to call a single profitable backtest `validated`.
That is a good engine, and none of it was replaced.

What it did not do:

1. **No ordered ladder.** `evaluate()` returns `tested` or `validated`; nothing
   said which specific evidence was missing for the next step, or that a strong
   holdout could not substitute for a thin in-sample sample.
2. **No correction for the search.** A sweep of 200 parameter sets reports the
   best one. `sweep.py` warns about this in prose; nothing measured it.
3. **No regime split.** One number for the whole holdout hides the fact that a
   trend follower and a mean-reversion rule need different markets.
4. **No named weaknesses.** The reasons were free text, not measurements a reader
   could act on or a test could assert.
5. **No coverage matrix.** Nothing said which of the seven divisions had ever been
   tested, and nothing stopped an untested division from looking complete.
6. **No candidate comparison.** "This version is better" had no definition.

## 2. What was added

New package `app/backtesting/`, one concern per module:

| Module | Question it answers |
|---|---|
| `contracts.py` | The status vocabulary and the ladder order |
| `gates.py` | Which rung does this evidence reach, and what is missing for the next |
| `multiple_testing.py` | Is this Sharpe unusual for the best of N trials |
| `regimes.py` | In which market conditions does this work |
| `weaknesses.py` | What is measurably wrong |
| `improvements.py` | Is the candidate better than the champion, or just different |
| `coverage.py` | Which instruments have been tested, per division |
| `department.py` | The eighteen named roles, and what answers each one today |

Plus:

- `app/api/backtesting.py` — four read/decide endpoints, no execution.
- `backtesting_supervisor` and `backtest_analyst` in
  `app/orchestration/agent_policy.py`, with `plan_backtest_review()` in
  `app/orchestration/supervisor.py`.
- Team `backtesting.department` in `app/hmaca/teams.py`, verified by seven probes.
- `tests/test_backtesting_department.py` — 43 tests.

## 3. The acceptance ladder

`gates.decide()` reads the stored report — the same mapping
`BacktestRecord.metrics` holds — and returns the highest rung whose requirements
are all met. It never re-runs the engine, so a record always yields the same
decision.

| Rung | Required evidence | Where it comes from |
|---|---|---|
| `RESEARCH_ONLY` | a completed evaluation | `evaluate()` |
| `IN_SAMPLE_PASSED` | ≥ 12 trades, profit factor ≥ 1.0 | in-sample metrics |
| `OUT_OF_SAMPLE_PASSED` | chronological separation, ≥ 12 trades, PF ≥ 1.05, consistency ≥ 0.5 | holdout metrics |
| `WALK_FORWARD_PASSED` | ≥ 2 windows, ≥ 60% positive | walk-forward windows |
| `ROBUSTNESS_PASSED` | profitable at 2× costs, ruin ≤ 10%, no parameter sign flip, deflated Sharpe ≥ 0.95, PBO ≤ 0.5 | stress, Monte Carlo, sensitivity, `multiple_testing` |
| `DEMO_RUNNING` | any recorded demo trades | demo evidence supplied by the caller |
| `DEMO_VALIDATED` | ≥ 20 demo trades, consistency ≥ 30% of backtest | demo evidence |
| `PAPER_ELIGIBLE` | Hard Risk clearance | `risk_clear` flag |
| `OWNER_APPROVAL_REQUIRED` | recorded owner authorisation | `owner_approved` flag |

Two rules give the ladder its meaning:

- **No skipping.** A rung is reachable only when every rung below is satisfied. A
  strategy with three in-sample trades and a spectacular holdout stays at
  `RESEARCH_ONLY` — and a probe asserts exactly that.
- **Terminal failures.** Losing money in-sample, losing money out of sample, or a
  Monte Carlo ruin probability above twice the limit produces `REJECTED`. The
  decision does not creep forward because some other check passed.

`GateDecision.execution_permitted` is always `False`, and the payload carries the
reason:

> A gate decision records evidence, not permission. Paper or live execution needs
> Hard Risk and owner authorisation outside this decision.

That field exists so a caller reading JSON cannot mistake "passed the ladder" for
"allowed to trade". A probe asserts it stays `False` even with every input set to
its most permissive value.

## 4. Multiple-testing corrections

Two numbers, both from the literature, both reported with their assumptions.

**Deflated Sharpe Ratio** (Bailey & López de Prado, 2014). The probability that the
observed Sharpe exceeds what the *best of N* trials would produce with no edge at
all:

```
SR0 = σ(SR) · [ (1-γ)·Φ⁻¹(1 - 1/N) + γ·Φ⁻¹(1 - 1/(N·e)) ]
DSR = Φ( (SR - SR0)·√(T-1) / √(1 - γ₃·SR + ((γ₄-1)/4)·SR²) )
```

**Probability of Backtest Overfitting** (Bailey, Borwein, López de Prado & Zhu,
2015), via combinatorially symmetric cross-validation: cut the return matrix into
an even number of contiguous blocks, and for every split into in-sample and
out-of-sample halves, rank the in-sample winner out-of-sample. PBO is the share of
splits where that winner lands below the out-of-sample median.

Measured on this commit, with the probe's fixed seeds:

| Case | Result |
|---|---|
| Same returns, 2 trials vs 60 trials | deflated Sharpe 0.2461 → 0.0740 |
| Pure noise, 8 trials, 600 periods | PBO = 0.496 |
| One trial with a persistent edge | PBO = 0.008 |

The first row is the point: the *same* result is worth less when it was chosen
from more trials. The second and third rows say the estimator behaves as theory
predicts — near one half for noise, near zero for a real edge.

Assumptions, stated in the module and returned with every report:

- Both assume the trials are draws from one search. Trials on different
  instruments or periods are not a single search and must not be pooled.
- Trial-Sharpe variance is estimated from the trials you ran. Too few trials make
  it noisy in both directions.
- A high DSR says the result is unlikely under no edge. It does not say the edge
  exists, and it does not survive a change of regime.
- PBO uses contiguous blocks; autocorrelated returns make the blocks less
  independent than the method assumes.

## 5. Regime split

`regimes.analyse()` slices the series into contiguous windows, labels each with the
existing classifier in `app.markets.behaviour.build_profile`, and runs the same
strategy and cost model on each window.

Two limits are stated rather than hidden:

- The classifier labels `trend_up`, `trend_down` or `range` from a linear fit.
  Volatility is recorded per window but is **not** a label, so "high volatility"
  is a number here, not a regime name.
- Each window is an independent test. Positions do not carry across boundaries, so
  a strategy that depends on holding through a regime change will look worse here
  than it is.

A regime that loses money on its own becomes a `regime_dependence` finding rather
than a footnote.

## 6. Weakness detection

`weaknesses.detect()` turns stored measurements into findings. Every finding
carries the number that produced it and a recommendation:

| Code | Trigger | Severity |
|---|---|---|
| `excessive_drawdown` | holdout drawdown > 25% | MEDIUM / HIGH above 50% |
| `weak_profit_factor` | holdout PF < 1.2 | MEDIUM, HIGH at ≤ 1.0 |
| `negative_expectancy` | expectancy ≤ 0 | HIGH |
| `loss_dependent_profile` | win rate < 35% and PF < 1.3 | MEDIUM |
| `thin_out_of_sample_sample` | < 30 holdout trades | INFO |
| `out_of_sample_decay` | holdout retains < 25% of in-sample profit | MEDIUM |
| `unstable_parameters` | a parameter sign flip in the sensitivity grid | HIGH |
| `cost_sensitivity` | unprofitable at 2× costs | HIGH |
| `ruin_risk` | ruin probability > 5% | HIGH |
| `unstable_across_subperiods` | < 60% of walk-forward windows positive | MEDIUM |
| `not_distinguishable_from_search` | deflated Sharpe < 0.95 | HIGH |
| `selection_overfit` | PBO > 0.5 | HIGH |
| `regime_dependence` | a labelled regime loses money with ≥ 2 trades | MEDIUM |
| `thin_regime_coverage` | ≤ 2 regimes observed | INFO |
| `no_demo_evidence` | nothing observed outside the backtest | INFO |
| `backtest_demo_divergence` | demo below 30% of backtest | MEDIUM |

A finding without a number is an opinion, and this module does not produce
opinions. A test asserts that a clean report produces no MEDIUM or HIGH finding,
so the rules do not fire on noise.

## 7. Improvement comparison

`improvements.compare(champion, candidate)` asks three questions before accepting
a claim of improvement:

1. Does the candidate reach at least the champion's rung?
2. Does it keep the holdout profit, within 10%?
3. Does it avoid a drawdown increase beyond 20%?

If any answer is no, the verdict is `REGRESSION`. If it is no worse but no better,
the verdict is `NO_MATERIAL_IMPROVEMENT` — keeping the champion beats churning
versions. Only a candidate that holds its rung and improves profit or drawdown is
`IMPROVEMENT`.

The champion is never modified, and the note in the API response says so: accepting
a comparison does not create a version.

## 8. Coverage matrix

`coverage.build()` joins two sources of truth — the licence registry in
`app.data.sources` and the persisted `BacktestRecord` rows — and nothing else.

Measured state on this commit:

| Division | Adapter | Decision-grade source | Status |
|---|---|---|---|
| deriv | implemented (live WebSocket) | none registered | `DATA_REQUIRED` |
| forex | unavailable | `hf_yllvar_fx` | `DATA_AVAILABLE_UNTESTED` |
| crypto | unavailable | `hf_crypto_3ltrashpanda` | `DATA_AVAILABLE_UNTESTED` |
| stocks | unavailable | `hf_tweledata_fwm` | `DATA_AVAILABLE_UNTESTED` |
| commodities | unavailable | none | `DATA_REQUIRED` |
| indices | unavailable | none | `DATA_REQUIRED` |
| metals | unavailable | none | `DATA_REQUIRED` |

Deriv deserves a note. It is the only division with a working live adapter, and it
is still `DATA_REQUIRED`, because a WebSocket feed is not a historical dataset and
a backtest needs history. The reason string says exactly that:

> the deriv adapter serves live data, but no historical dataset is registered, so
> no backtest can run against this division

A cell becomes `TESTED` only when a record exists for that instrument. A test
asserts that no cell claims `TESTED` on an empty database, and that storing a
record moves the cell.

Nothing in this matrix is inferred. Where a provider states coverage in prose,
instruments are enumerated only after a dataset is ingested and a record stored —
so the matrix is smaller than the ambition, and says so.

## 9. The roster

Eighteen roles are named in the operating model. They are **logical roles**: the
code that answers each question is the existing engine plus this package. Declaring
eighteen agents would have been theatre — eighteen rows in a policy table that no
runtime could distinguish.

`GET /api/backtesting/department` returns the roster with a capability per role:

| Capability | Count | Roles |
|---|---|---|
| `IMPLEMENTED` | 11 | data validation, engine testing, strategy testing, walk-forward, out-of-sample, Monte Carlo, cost, regime, sensitivity, statistical robustness, weakness detection |
| `PARTIAL` | 5 | bot testing, multi-timeframe testing, reproducibility, improvement research, report and evidence |
| `ABSENT` | 2 | portfolio and correlation testing, benchmark comparison |

The two absences are the important ones:

- **Portfolio and correlation testing.** No portfolio-level backtest, correlation
  matrix or shared-exposure test exists. Every record is single-instrument, so
  "these three strategies diversify each other" cannot be tested today.
- **Benchmark comparison.** No buy-and-hold or index benchmark is computed. A
  strategy's return has no reference point.

Both are named as absent in the registry rather than implied by a role title.

## 10. Evidence trail

Seven probes run against the live code on every `GET /api/hmaca/teams` request:

| Probe | Claim |
|---|---|
| `backtesting.gates_cannot_skip` | 3 in-sample trades + a profitable holdout → `RESEARCH_ONLY` |
| `backtesting.gate_is_not_permission` | a fully passed ladder reports `execution_permitted=false` |
| `backtesting.deflated_sharpe_penalises_search` | the same result is worth less after 60 trials than after 2 |
| `backtesting.pbo_separates_noise_from_edge` | PBO ≈ 0.5 for noise, < 0.2 for a persistent edge |
| `backtesting.data_required_is_not_tested` | a division with no decision source reports `DATA_REQUIRED` |
| `backtesting.regime_split_runs` | windows cover every bar and carry regime labels |
| `backtesting.regression_rejected` | a candidate earning less on the holdout is rejected |

Tests: 43 in `tests/test_backtesting_department.py` — the ladder's ordering and
terminal rules, the corrections' behaviour and input validation, the regime split,
each weakness rule, the comparison verdicts, the roster's honesty about absent
roles, the coverage matrix, and the API's permissions and 404s.

## 11. API

| Method | Path | Permission | What it does |
|---|---|---|---|
| GET | `/api/backtesting/department` | `research.read` | roster, counts, gate policy, ladder |
| GET | `/api/backtesting/coverage` | `research.read` | the matrix in section 8 |
| POST | `/api/backtesting/records/{id}/gate` | `research.operate` | decide the rung and list weaknesses |
| GET | `/api/backtesting/records/{id}/weaknesses` | `research.read` | findings for a stored record |
| POST | `/api/backtesting/compare` | `research.operate` | champion vs candidate verdict |
| GET | `/api/backtesting/plan` | `research.read` | which cells a campaign could run, and which it skips and why |
| POST | `/api/backtesting/campaign` | `research.operate` | run the runnable cells and store a record per cell |
| GET | `/api/backtesting/records/{id}/reproduce` | `research.read` | re-stamp the series and compare with the record |
| GET | `/api/backtesting/records/{id}/demo-evidence` | `research.read` | demo result measured from stored fills |
| POST | `/api/backtesting/portfolio` | `research.operate` | correlation and combined drawdown across symbols |

The gate endpoint accepts the out-of-sample flag, the multiple-testing report and
demo evidence. With `"use_recorded_demo": true` it ignores caller-supplied demo
numbers and measures them from the fills stored for that strategy key, reporting
`demo_source: "recorded"` in the response. It deliberately does **not** accept `risk_clear` or
`owner_approved`: a request body cannot assert either, so this endpoint can never
report `PAPER_ELIGIBLE` or `OWNER_APPROVAL_REQUIRED`. Those two rungs are reached
where the risk authority and the owner act, and a test sends both flags and
asserts they are ignored.

```bash
# What has been tested, and what has not
curl -s localhost:8000/api/backtesting/coverage -H "Authorization: Bearer $TOKEN" | jq '.totals'

# What a stored record is worth
curl -s -X POST localhost:8000/api/backtesting/records/12/gate \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"oos_independent": true}' | jq '.decision.status, .decision.missing'

# Gate on measured demo fills instead of typed numbers
curl -s -X POST localhost:8000/api/backtesting/records/12/gate \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"use_recorded_demo": true}' | jq '.demo_source, .evidence.demo.trades'

# Run everything the ingested data allows, and store each result
curl -s -X POST localhost:8000/api/backtesting/campaign \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"limit": 20}' | jq '.counts'

# Is the stored number still the number this build produces?
curl -s localhost:8000/api/backtesting/records/12/reproduce \
  -H "Authorization: Bearer $TOKEN" | jq '.status, .reasons'
```

## 12. What the department now measures for itself

The first version of this department answered four questions by asking the caller.
Each is now computed from stored rows, and the module that does it is named so a
reviewer can read the arithmetic:

| Question | Before | Now |
|---|---|---|
| Can this record be reproduced? | not answerable | `provenance.py` stamps `engine_version` and a series fingerprint; migration 0019 stores it; `GET /reproduce` re-stamps and compares |
| Did it beat doing nothing? | not measured | `benchmark.py` measures buy-and-hold over the same bars and stores the verdict beside the result |
| What did the demo actually earn? | typed by the caller | `demo.py` FIFO-matches stored fills and computes expectancy and consistency |
| Do two strategies carry the same risk? | not measured | `portfolio.py` correlates bar returns and reports combined drawdown |
| Who runs the tests? | nobody | `campaign.py` plans and runs every cell an ingested dataset supports |

Three rules hold across all of them:

1. **A measurement is never back-filled.** A record written before migration 0019
   has no provenance, and `verify` says `UNAVAILABLE` rather than assuming a match.
2. **An unmeasured result is not a pass.** A record without a benchmark block
   produces an `INFO` finding (`benchmark_unavailable`), not silence, so a reader
   can tell "beats holding" from "never compared".
3. **A plan is arithmetic, not optimism.** `campaign.plan` derives the minimum bar
   count from the engine's own `ValidationPolicy`: the holdout must be cut into
   walk-forward windows, and each piece must clear `MIN_BARS`. A dataset below that
   floor is skipped with the number in the reason instead of failing later.

## 13. Limitations, and what Phase 2 must build

Stated here so the next phase does not have to rediscover them:

1. **Nothing schedules a campaign.** `backtest.campaign` is a job kind an operator
   or the queue can dispatch; it is not on a timer, and it runs only cells backed by
   an ingested dataset.
2. **The benchmark is one reference.** Buy-and-hold over the same bars ignores
   dividends, funding and financing, and there is no index or sector benchmark.
3. **Portfolio analysis is a measurement, not an engine.** Correlation and combined
   drawdown are computed; shared margin, joint position limits and simultaneous
   exposure are not modelled, and no record holds a multi-instrument result.
4. **Demo evidence covers closed trades only.** An open position is reported as
   quantity, not valued, and a sell larger than the book is closed only against
   what was actually bought.
5. **Bot testing is a registry lookup.** A bot points at a strategy version; no
   replay of signals, restarts or duplicate-signal handling exists.
6. **Coverage cannot enumerate prose.** Three divisions have a decision-grade
   source but no enumerated instruments, so their cells appear only after a dataset
   is ingested.
7. **A campaign stores records, not a verdict.** Each record is gated on request;
   nothing promotes a version automatically, and nothing here can place an order.

None of these are hidden in the code: each appears in the roster's `limitations`,
in the team's `known_weaknesses`, or in the coverage `reasons` a caller reads.
