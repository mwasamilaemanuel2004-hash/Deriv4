# Institutional Quantitative Research Programme

Status: **architecture and capability assessment**, written before implementation, as the
directive requires. Nothing here claims a capability the code does not have.

Written 2026-12-23 against branch `phase4-master-reconciliation` by reading the tree. Every
"exists today" claim names a module; every "missing" claim is something a search could not
find.

## 0. What this document is not

It is not a claim of parity with JPMorgan, Jane Street, Citadel Securities, Two Sigma,
Renaissance, D. E. Shaw or Optiver. We have no access to their systems, models, datasets or
results, and no public benchmark compares us to them. What is public - papers, talks,
exchange documentation, patents, textbooks - describes families of method. This programme
adopts methods, not secrets.

The comparison available to us is against our own baseline, measured on data we can obtain,
with costs applied and out-of-sample discipline enforced.

## 1. Existing capability assessment

| Area | Exists today | Module | State |
|---|---|---|---|
| Indicators | SMA/EMA/WMA/HMA, ATR, ADX, Aroon, Bollinger, Keltner, Donchian, MACD, stochastic, VWMA, trend strength | `app/quant/indicators.py` | TESTED |
| Volatility | Realised and percentile estimation | `app/quant/volatility.py` | TESTED |
| Regimes | Rule-based regime labelling over returns | `app/quant/regimes.py` | TESTED |
| Stochastic | OU process and probability transforms | `app/quant/stochastic.py` | TESTED |
| Options | Black-Scholes pricing and greeks | `app/quant/options.py` | TESTED, no live chain |
| Portfolio | Weighting and risk aggregation | `app/quant/portfolio.py` | TESTED |
| Optimisation | Parameter search with constraints | `app/quant/optimize.py` | TESTED |
| Microstructure | Spread and impact primitives | `app/quant/microstructure.py`, `app/execution/micro.py` | TESTED, no live book |
| Chart reading | Environment synthesis over OHLC | `app/markets/chart_reading.py` | TESTED |
| Behaviour profile | Instrument personality over closes | `app/markets/behaviour.py` | TESTED |
| BT brief | Evidence-bearing answers, or a refusal | `app/intelligence/bt/` | TESTED |
| Backtesting | Ladder, walk-forward, benchmark, demo evidence | `app/backtesting/` (15 modules) | VERIFIED |
| Research harness | Series, claims, study, sweep, funding, metrics | `app/research/` (11 modules) | TESTED |
| Learning | Features, splits, lifecycle, trainer | `app/learning/` (5 modules) | TESTED, no promoted model |
| Execution | Gateway, lifecycle, adapters, modes, evidence | `app/execution/` (11 modules) | VERIFIED (Deriv) |
| Risk | Guardian, metrics, scenario suite | `app/orchestration/risk_guardian.py`, `risk_metrics.py`, `app/validation/risk_scenarios.py` | VERIFIED |
| Autonomy | Agent policy, delegation with caps and expiry | `app/orchestration/agent_policy.py`, `delegation.py` | TESTED |
| Provenance | Freshness, quality, readiness, store | `app/provenance/` (6 modules) | TESTED |

## 2. Missing capability report

Ordered by what blocks the most. Each row says why it matters, not only that it is absent.

| # | Missing | Why it blocks | Depends on |
|---|---|---|---|
| 1 | Cointegration testing | Statistical arbitrage and market-neutral books need a test for a stable spread | nothing |
| 2 | Hidden Markov regime model | Current regimes are rules; HMM gives transition probabilities a sizing rule can use | nothing |
| 3 | Kalman filter | Dynamic hedge ratios and signal-to-noise separation | #1 |
| 4 | Monte Carlo engine | Stress tests are scenario lists, not distributions; ruin needs paths | nothing |
| 5 | Extreme value theory | Tail sizing is a percentile; EVT estimates beyond the sample | #4 |
| 6 | Deflated Sharpe, PBO | Without them, parameter search manufactures false discoveries | #4 |
| 7 | Cost and slippage model | A backtest that ignores spread and impact is optimistic by construction | spread data |
| 8 | Order-book analysis | Imbalance, depth and impact are impossible without a book | a venue with a book |
| 9 | Knowledge base with citations | Research is re-derived; nothing accumulates | nothing |
| 10 | Model registry with promotion gates | Models exist in code; nothing decides which may be promoted | #6 |
| 11 | Correlation-aware exposure | Per-position risk hides compounded correlated exposure | nothing |
| 12 | Alpha decay monitoring | A decayed strategy is retired only when a human notices | #10 |
| 13 | Fractional Kelly under estimation error | Sizing uses fixed fractions; Kelly needs a defensible edge estimate | #6 |
| 14 | Execution quality per venue | No implementation shortfall measurement today | fill data |
| 15 | Ensemble and stacking layer | Selection is per-strategy, never combined with weights | #10 |

## 3. Data availability assessment

The constraint that shapes everything: a method we cannot feed is a method we must not
pretend to run.

| Data | Available today | Consequence |
|---|---|---|
| Deriv ticks and candles | Yes, virtual account verified | The only fully verified feed. No volume, no book. |
| Binance/OKX/Bybit/Coinbase REST | Clients implemented, signing tested against local servers | Binance answers 451 here, Bybit 403. No verified live call. |
| Order book (any venue) | No | Every flow, depth, imbalance and impact claim stays UNAVAILABLE |
| Funding / open interest | No | Derivatives sentiment stays out of scope |
| News | `app/news/` with configured providers | Text research possible; nothing verified |
| Fundamentals | No | Equity factor work stays out of scope |
| Options chain | No | Greeks calculator only; no surface |

Rule adopted: a strategy is evaluated only on data whose provenance row says VERIFIED. A
synthetic series is a test fixture, and BT and the acceptance ladder refuse it.

## 4. Mathematical methodology catalogue

Each entry states basis, assumptions, limitations and evaluation. This is the contract the
implementation must satisfy, so no method arrives without one.

**Cointegration (Engle-Granger, Johansen).** Basis: two I(1) series whose combination is
stationary. Assumptions: linear, stable relationship with enough observations for power.
Limitations: a structural break fakes cointegration; window-sensitive; Johansen needs more
data than we often have. Evaluation: out-of-sample spread stationarity, half-life stability,
and net P&L on a walk-forward split.

**Kalman filter.** Basis: linear-Gaussian state space with recursive Bayes updates.
Assumptions: linear dynamics, Gaussian noise, known variances. Limitations: mis-specified
noise yields confident errors; nonlinear cases need EKF/UKF, not built first. Evaluation:
held-out prediction error, and beating a rolling-OLS hedge ratio or not being used.

**Hidden Markov Model.** Basis: latent states with a transition matrix and emissions.
Assumptions: Markov property, fixed state count, stationary transitions. Limitations: the
state count is chosen, so label instability is common. Evaluation: regime persistence,
out-of-sample likelihood, and whether conditioning improves a fixed strategy.

**GARCH(1,1).** Basis: conditional variance from past shocks and past variance. Assumptions:
volatility clustering, stated innovation distribution. Limitations: slow at jumps, unstable
across regimes. Evaluation: out-of-sample forecast error against realised volatility, and
VaR breach counts versus stated confidence.

**Extreme value theory (peaks over threshold, GPD).** Basis: exceedances over a high
threshold converge to a generalised Pareto. Assumptions: threshold high enough, serial
independence after declustering. Limitations: threshold choice drives the estimate; thin
samples destabilise the shape parameter. Evaluation: breach counts of predicted tail
quantiles on held-out data.

**Monte Carlo.** Basis: sample paths under a stated data-generating process. Assumptions:
the DGP is useful and its parameters are estimated with error. Limitations: precision is
not accuracy. Evaluation: simulated versus realised drawdown distributions, and stability
under parameter perturbation.

**Deflated Sharpe ratio; probability of backtest overfitting.** Basis: correct the best
in-sample Sharpe for trials and non-normality. Assumptions: the trial count is honest.
Limitations: undocumented trials cannot be corrected. Evaluation: always report the
deflated figure next to the raw one.

**Fractional Kelly.** Basis: growth-optimal fraction under known edge. Assumptions: edge and
odds known, independent bets. Limitations: edge is estimated, so full Kelly overbets.
Evaluation: growth versus drawdown across bootstrap resamples; must survive a 20% edge
haircut inside the drawdown limit.

**Robust optimisation.** Basis: minimise worst-case regret over an uncertainty set.
Assumptions: the set contains the truth. Limitations: too wide a set produces a do-nothing
portfolio. Evaluation: turnover and regret against equal weight across regimes.

**Bayesian inference and calibration.** Basis: posterior updating with stated priors.
Limitations: priors are a disclosed modelling choice. Evaluation: reliability diagrams and
Brier score out of sample.

**Ensemble and stacking.** Basis: combine predictors with out-of-sample weights.
Assumptions: members err differently. Limitations: stacking on selection data leaks.
Evaluation: nested out-of-sample comparison against the best single member.

## 5. Agent architecture (extends Mother Brain, does not replace it)

`app/orchestration/mother_brain.py` stays the only orchestrator. The specialists below
register in the existing catalogue and policy layer (`app/orchestration/agent_policy.py`).
Each may read and propose, never execute, and every proposal passes Hard Risk.

| Agent | Reads | Produces | Cannot |
|---|---|---|---|
| Quantitative Research | verified series, artefacts | notes with method and numbers | size or place orders |
| Mathematical Modelling | method catalogue, code | specifications and assumptions | approve its own method |
| Probability Analysis | distributions, forecasts | calibrated probabilities | drop calibration reporting |
| Market Microstructure | spread, latency, fills | execution-quality findings or a refusal | infer a book from candles |
| Statistical Arbitrage | cointegration tests | candidate spreads with half-life | trade a spread that fails OOS |
| Regime Detection | returns, volatility, HMM | state probabilities with transitions | label without evidence |
| Volatility Research | realised and implied series | forecasts with error bounds | claim implied data we lack |
| Derivatives Intelligence | option chains when available | greeks and surfaces | price from nothing |
| Execution Optimisation | fills, spread history | scheduling recommendations | bypass the risk cap |
| Portfolio Optimisation | positions, correlations | weights with turnover cost | exceed exposure limits |
| Risk Intelligence | all of the above | assessments | override Risk Guardian |
| Strategy Evaluation | backtest and OOS artefacts | promote or retire recommendations | promote on in-sample results |
| Model Validation | registry, calibration logs | verdicts | validate its own model |
| Research Verification | claims, sources | corroboration or rejection | accept a claim unsourced |

## 6. RAG architecture (new work in `app/knowledge/`)

Nothing retrieves prior research today. `app/news/` ingests text; `app/provenance/` tracks
freshness. The knowledge base is new, with these contracts:

1. **Ingest with provenance.** Store source URL or DOI, publisher, publication date,
   retrieval date, licence, hash and state (`PUBLISHED_FACT`, `HYPOTHESIS`,
   `MODEL_OUTPUT`, `EXPERIMENT_VERIFIED`).
2. **Chunk and version.** Chunks carry the document version; re-ingesting creates a new
   version and never mutates the old one, so a citation stays reproducible.
3. **Retrieve with citations.** Every answer returns chunk ids; an answer without a chunk
   may not state a figure.
4. **Contradiction detection.** Two chunks asserting different values for one claim are
   surfaced, not silently ranked.
5. **Freshness.** Items not re-verified within their domain window are marked STALE and not
   cited as current.
6. **Experiment linkage.** A verified experiment writes a knowledge item with commit,
   dataset hash and metrics.

Embeddings run through `app/llm` routing, and the model is recorded per index so a re-embed
cannot silently change answers.

## 7. Risk architecture (authority unchanged, measurement extended)

Hard Risk stays where it is: `app/orchestration/risk_guardian.py` and the gateway gate. New
measurements feed it; none bypass it.

- Account, portfolio, market, strategy, bot, trade limits, evaluated in that order.
- New: correlation-aware exposure, risk of ruin from Monte Carlo, EVT tail estimates
  alongside percentile limits.
- Every limit keeps a unit, window and breach action. A limit without a breach action is
  documentation, not control.
- Live execution stays disabled by default. Delegation cannot grant withdrawal or transfer
  and cannot mark execution permitted; that is enforced in code and tested.

## 8. Benchmarking protocol

No comparison to a named institution without comparable, independently verifiable data.
Every strategy reports raw and deflated Sharpe, Sortino, maximum drawdown, Calmar, profit
factor, win rate, expectancy, turnover, cost drag, slippage against arrival price and
stability across regime buckets - each with a block-bootstrap interval, each computed on
out-of-sample data only.

Eligibility for paper trading requires the acceptance ladder in `app/backtesting/`; live
trading requires explicit owner approval with Hard Risk enabled.

## 9. Roadmap

**Phase A - measurement foundations.** Done so far: the cost and slippage model
(`app/quant/costs.py`) and Engle-Granger cointegration (`app/quant/cointegration.py`), both
tested, with the refusal cases pinned. Remaining: HMM, Kalman, Monte Carlo, EVT, deflated
Sharpe and PBO; Johansen is registered as IQR-02b. No strategy is promoted.

**Phase B - knowledge base.** `app/knowledge/` ingest, versioning, retrieval, citations,
contradiction detection; BT gains a retrieval tool that must cite.

**Phase C - strategy lab.** Strategies registered with method, assumptions, dataset hash and
metrics; walk-forward, OOS and Monte Carlo gate; automatic retirement on degradation.

**Phase D - microstructure and execution quality.** Only with a venue that supplies a book
and fills; until then the module reports UNAVAILABLE rather than estimating.

**Phase E - portfolio and capital.** Correlation-aware exposure, fractional Kelly under Hard
Risk caps, drawdown and ruin limits, ensembles with nested validation.

Each phase ends with tests, a measured before-and-after, and an honest list of what stays
unverified.

## 10. Testing and validation plan

- Pure mathematics: property-based tests (monotonicity, invariance, analytic cases).
- Estimators: recovery on simulated data with known parameters, plus failure tests where an
  assumption breaks and the estimator must say so.
- Backtests: walk-forward with a locked holdout; a test fails if a strategy touches the
  holdout before final evaluation.
- Risk: scenario suites extended for correlation and ruin; a breach must produce a refusal.
- Provenance: every reported number traces to a dataset hash, asserted by test.
- Regression: a promoted strategy changes only with a reproducible artefact comparison.

## 11. What the directive asks for that this programme deliberately does not do yet

- No claim of institutional order flow, book pressure or liquidity mapping: there is no book.
- No trained or promoted forecasting model: no verified dataset large enough.
- No claim of out-performance against named institutions: no comparable evidence.
- No competing central brain: Mother Brain stays central, specialists advise.
- No live trading: disabled by default, owner approval required.
