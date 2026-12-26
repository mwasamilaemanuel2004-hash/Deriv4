# Real data and capability gap register

Stage 1 of the upgrade directive: what exists, what does not, and what the
evidence for each answer is. Every row names the module, the route or the
measured number that produced it. Nothing here is a plan; plans are in
`docs/roadmap/PHASE_2_TO_5.md`.

Measured on a fresh database at commit `e771271` plus this branch's work.

## Stage 2 — real data foundation

The data registry (`app/data/sources.py`) is the only record of which datasets
exist and what their licences permit. Nine sources are declared:

| Source | Licence status | Divisions | Usage | Verdict |
|---|---|---|---|---|
| `hf_yllvar_fx` (Yllvar, HistData-derived) | VERIFIED, CC-BY-4.0 | forex | decision, research, redistribution | decision-grade |
| `hf_twelvedata_fwm` | VERIFIED, MIT | stocks | decision, research, redistribution | decision-grade |
| `hf_crypto_3ltrashpanda` | VERIFIED | crypto | decision, research, redistribution | decision-grade |
| `hf_garyliuwen_syncster` | LICENSE_RESTRICTED | commodities, crypto, indices, stocks | research only | not decision-grade |
| `gh_sepaulresearch` | LICENSE_RESTRICTED | crypto, metals | research only | not decision-grade |
| `gh_yllvar_fx` | LICENSE_RESTRICTED | forex | research only | a second copy, not independent evidence |
| `gh_revred_tradesmart` | LICENSE_RESTRICTED | stocks | research only | not decision-grade |
| `hf_ddzi43_tradelab` | LICENSE_RESTRICTED | forex, stocks | research only | not decision-grade |
| `deriv_synthetic_history` | DATA_REQUIRED | deriv | — | capture required |

Coverage (`app/backtesting/coverage.py`, `GET /api/backtesting/coverage`):

| Division | Data status | Recorded backtests |
|---|---|---|
| forex | **TESTED** (EURUSD, GBPUSD, USDJPY D1) | **12** |
| stocks | decision-grade source present | **0** |
| crypto | decision-grade source present | **0** |
| metals | DATA_REQUIRED | 0 |
| indices | DATA_REQUIRED | 0 |
| commodities | DATA_REQUIRED | 0 |
| deriv | DATA_REQUIRED | 0 |

Totals: `TESTED 1`, `DATA_AVAILABLE_UNTESTED 2`, `DATA_REQUIRED 4`.

Forex is `TESTED` because three pairs were ingested from `hf_yllvar_fx` and twelve
cells were evaluated and stored; see
[REAL_DATA_CAMPAIGN_EVIDENCE.md](REAL_DATA_CAMPAIGN_EVIDENCE.md) for the dataset
hashes, record IDs and reproduction results. That document also states what the
campaign does not prove: 11 of the 12 strategies underperformed buy-and-hold, and
nothing is approved.

So the honest state is: **the acquisition and licence layer exists and is tested,
and forex has now been carried end to end through ingestion, validation, campaign
and reproduction. Stocks and crypto have a decision-grade source registered but no
ingested dataset, and metals, indices, commodities and Deriv have no decision-grade
source at all.** The directive's instruction not to treat a research licence as a
decision licence is already implemented: `usable_sources(division, DECISION)`
returns nothing for metals and indices, and the coverage matrix says
DATA_REQUIRED rather than borrowing another market's series.

Remaining work, in order:

1. ~~Ingest the `hf_yllvar_fx` pairs and record a backtest.~~ Done for three pairs
   at D1. Still open: the remaining 27 pairs, and the H4/M1 files, which need a
   time-series store because the relational store refuses a version above 5,000
   bars.
2. Crypto: Binance and Bybit answer 451 / a country block from this deployment, so
   they are unusable here for any purpose. OKX public candles, funding and open
   interest are reachable without an account, but nothing is ingested. The engine
   now charges funding — observed per settlement or as a labelled constant — so the
   remaining blocker is a source decision, not code: OKX terms are unreviewed and
   the source is **not registered** — see
   [CRYPTO_PUBLIC_DATA.md](../integrations/CRYPTO_PUBLIC_DATA.md) and
   [OKX_FUNDING_SOURCE_REVIEW.md](../integrations/OKX_FUNDING_SOURCE_REVIEW.md).
4. Find a metals dataset whose licence permits decision use. The gold and silver
   question is a licence question before it is an engineering one.
3. Find an S&P 500 / Nasdaq source with a decision-use licence, or accept that
   indices stay DATA_REQUIRED and say so in every report.
4. Keep SPX, SPY, NDX, QQQ and the futures contracts as separate instruments with
   separate cost models — the division contract already has the fields
   (`app/markets/contracts.py`), but no dataset fills them yet.

## Crypto instruments and the Weltrade platform

`docs/architecture/CRYPTO_INSTRUMENTS.md` and `docs/integrations/WELTRADE.md`.

| Item | State |
|---|---|
| Crypto instrument taxonomy (spot / perpetual / dated future / option) | IMPLEMENTED, 10 instruments |
| Crypto spot data | decision-grade source registered, 0 evaluations |
| Crypto derivatives data (funding, OI, liquidations, options chain) | DATA_REQUIRED — the funding *consumer* is implemented and tested on synthetic series; no provider is registered, so no real funding is ingested |
| Crypto contract specifications (fees, contract size, maintenance margin) | UNVERIFIED — no exchange account |
| Weltrade platform selection | selectable, CONFIGURATION_REQUIRED |
| Weltrade account types and SyntX families | declared |
| Weltrade symbols and contract specifications | UNVERIFIED — no terminal, no account |
| Weltrade data and backtesting | not possible |
| Execution on any platform | disabled (`execution_permitted=false` everywhere) |

## Stage 3 — universal market backtesting

**IMPLEMENTED, UNUSED.** The engine, the acceptance ladder, walk-forward,
multiple-testing correction, regime split, Monte Carlo, buy-and-hold benchmark,
provenance and reproducibility exist and are tested
(`docs/architecture/BACKTESTING_DEPARTMENT.md`). Campaign dispatch exists
(`app/backtesting/campaign.py`, job kind `backtest.campaign`). Zero campaigns have
been run against real data in this deployment, because no dataset has been
ingested.

## Stage 4 — system capability testing

**IMPLEMENTED as a harness; nothing is VERIFIED, because no dataset is ingested.**

`app/validation/capability.py` scores an intelligence component against cases whose
answer is known, and compares it with the majority-class baseline. Three rules make
it worth having:

1. It fails a component that does not beat the baseline, so a broken predictor
   cannot pass. Tests assert that a constant predictor, an inverted predictor and a
   crashing predictor all score `failed`.
2. A crash is scored as a wrong answer, not skipped.
3. Synthetic ground truth yields `harness_only`, never `verified` — the harness
   proves it discriminates, not that the capability works on markets.

Scored today, through the worker job `validation.capability` (recorded as a
`ValidationRun`, exposed by `POST /api/validation/run`):

| Capability | Component | Cases | Result |
|---|---|---|---|
| `regime_detection` | `gaussian_hmm_fit` | 12 synthetic windows | measured, `harness_only` |
| `regime_detection_baseline` | 20-bar realised volatility | same 12 | measured, `harness_only` |
| `risk_veto` | `RiskGuardian` | 12 policy cases | measured, `harness_only` |

**A finding worth recording.** On the regime task the fitted HMM does not beat the
20-bar realised-volatility threshold; at a 0.6%/1.4% separation it scored 0.94
against the baseline's 1.00. The two-state fit estimates variance over the whole
window, including the part before the switch, while `current_regime` reports the
last state. The harness was left as it is and the detector was not tuned to the
benchmark. A detector change is a separate decision with its own evidence.

Still absent from Stage 4: market-structure labels (no such module exists), agent
reasoning, multi-agent coordination, and adaptive selection. The coordination
experiment the previous audit called `NOT MEASURED` is still not measured.

## Stage 5 — options intelligence

| Part | State | Evidence |
|---|---|---|
| Payoff, breakevens, strategy Greeks, iron condor, straddle, strangle, max pain, put/call ratio | VERIFIED | `app/quant/options.py`, `tests/test_quant_options.py` |
| Live chain, implied volatility surface, open interest, dealer positioning | DATA_REQUIRED | no licensed provider; declared as `options.live_chain` |
| Vanna, volga, charm, speed, color, zomma | ABSENT | not implemented; no test |
| IV rank, term structure, skew metrics | ABSENT as a named capability | `app/quant/volatility.py` has estimators, not an IV surface |

The registry says `options.greeks` is `execution_allowed=false`, so the maths can
be approved for research but never for execution.

## Stage 6 — simple hybrid intelligence

| Layer | State | Evidence |
|---|---|---|
| Deterministic analysis | IMPLEMENTED | indicators, volatility, regimes, structure, sizing |
| Quantitative models | IMPLEMENTED | `app/quant/*`, `app/research/*` |
| ML / DL | ABSENT | no trained model exists; `ModelVersion` table is empty |
| LLM reasoning | IMPLEMENTED, UNCONFIGURED | `app/llm/` router, provider clients, selection, retries, fallback, accounting; 34 tests against a real local HTTP server. No provider is configured here, so nothing has answered |
| Specialist agents | PARTIAL | policies and tool grants exist; a router exists for them to reason with, but no policy calls it yet |
| Shared knowledge | PARTIAL | this branch adds the skill registry; retrieval is by id |

## Stage 7 — learning and training

**IMPLEMENTED as governance plus one measurable trainer; no model is deployed.**

| Piece | State | Evidence |
|---|---|---|
| Chronological splits with embargo | IMPLEMENTED | `app/learning/splits.py`; refuses out-of-order, overlapping or under-embargoed splits |
| Leakage guard against the feature window | IMPLEMENTED | `assert_no_leakage`; refuses an embargo shorter than the 20-bar window |
| Features with no look-ahead | IMPLEMENTED, proven | `app/learning/features.py`; a test mutates every price after a cut and asserts earlier rows are unchanged |
| Deterministic trainer | IMPLEMENTED | `app/learning/trainer.py`; logistic regression, scaler fitted on training rows only, identical weights on repeat runs |
| Out-of-sample evaluation | IMPLEMENTED | `trainer.evaluate`; validation rows cannot be passed as training |
| Lifecycle gate | IMPLEMENTED | `app/learning/lifecycle.py`; see below |
| Training on market data | DATA_REQUIRED | no dataset is ingested; the only training runs are on labelled synthetic series |
| Fine-tuning | ABSENT | no foundation model is fine-tuned, and none is claimed |
| Deployment | DISABLED | no model is deployed; the gate would refuse without an owner approval |

The lifecycle is the part the directive said was "not represented anywhere". It now
is, and each transition demands its evidence: `configured → selected` needs a
dataset version, `→ trained` an artifact hash and metrics, `→ evaluated` out-of-sample
rows explicitly from the test split, `→ validated` an independent reviewer who is not
the author plus a passing regression gate, `→ deployed` an approval whose scope is
`deploy` from someone other than the author plus a rollback target. Any stage can be
rejected with a reason; a deployed model is withdrawn by rollback, not rejection.

The distinction the directive demands — configured, selected, trained, evaluated,
validated, deployed — is now a state machine rather than a label, and the
fine-tuned state does not exist because no fine-tuning has happened.

## Stage 8 — shared skills and controlled activation

**IMPLEMENTED by this branch** (`docs/architecture/CAPABILITY_ACTIVATION.md`):
fourteen skills, per-market states, a recorded-approval gate, refusals for
self-approval, incompatible markets, missing evidence, `DATA_REQUIRED` skills and
live scope. Fresh-database totals: 84 APPROVAL_REQUIRED, 2 DATA_REQUIRED, 7
UNAVAILABLE, 0 ACTIVE.

## Stage 9 — regression and verification

**PARTIAL.** The suite, the probes, lint, types, bandit and the Docker contract
run in CI. What is not covered: no test exercises a real ingested dataset, because
none is ingested; no test exercises an LLM path, because none exists.

## Agentic and coordination testing

| Claim | State | Evidence |
|---|---|---|
| Agent policies grant tools and budgets | VERIFIED | `app/orchestration/agent_policy.py`, `tests/test_agent_policy.py` |
| A supervisor can only task its own reports | VERIFIED | `Supervisor.delegate` refuses otherwise |
| A delegated task produces proposals, never executions | VERIFIED | `tests/test_agent_runtime.py` |
| Multi-agent coordination improves an outcome | **NOT MEASURED** | no experiment compares independent with coordinated analysis |

The last row is the one the directive asks for most insistently, and it cannot be
answered by a test that asserts a coordinator was called. It needs a scored task
set, which does not exist.

## Risk management

**IMPLEMENTED and tested** for the deterministic path: Guardian veto, hard limits,
sizing with instrument constraints, portfolio concentration, VaR/CVaR, and
`app/validation/risk_scenarios.py` for stress. No adaptive model may raise a limit,
because no adaptive model can write a limit.

**Temperament** (`app/intelligence/temperament.py`) is the one psychological layer, and
it is a brake: a drawdown, a loss streak or a daily loss multiplies the approved size
by a value in `(0, 1]`, and three consecutive losses refuse new entries. The multiplier
cannot exceed 1 by construction, it is applied to the size Risk Guardian already
approved, and exits are never blocked. The gateway calls it, so it restricts real
orders rather than being available to.

**Edge evidence** (`app/markets/rng.py`) tests a return series against a random walk
before any edge is claimed, and reports `insufficient_evidence` rather than a quiet
yes. Deriv synthetics are declared not edge-eligible by policy. The detector is tested
against series with an injected edge, so `no_edge_detected` is a finding.

**Connector coverage** (`app/markets/connectors.py`) requires two distinct venues with
verified order submission before a division may be called live-ready. No division meets
that bar today, which is the reported result.

## Dashboard

The API exposes coverage, the capability report, HMACA, backtesting records and
system health. No frontend work was done in this stage. Every number the dashboard
would show exists behind a route; none of it is fabricated, and the empty states
(0 backtests, DATA_REQUIRED) are the truthful ones.

## Summary

| Stage | State |
|---|---|
| 1 Inspection | DONE — this document |
| 2 Real data | PARTIAL — acquisition and licence layer done; ingestion not performed |
| 3 Universal backtesting | IMPLEMENTED, UNUSED — no real campaign run |
| 4 System capability testing | IMPLEMENTED harness; no capability VERIFIED (no dataset) |
| 5 Options | PARTIAL — maths VERIFIED, data DATA_REQUIRED, advanced Greeks absent |
| 6 Hybrid intelligence | PARTIAL — deterministic layers only; no LLM, no ML |
| 7 Learning and training | IMPLEMENTED governance + deterministic trainer; nothing deployed |
| 8 Skills and activation | IMPLEMENTED |
| 9 Regression and verification | PARTIAL |

The two things that would move this furthest are, in order: ingest the licensed
forex history and run one real campaign, then build the capability evaluation
suite on top of the engine that campaign proves works. Both need real data in the
deployment, which is an operational step, not a code step.
