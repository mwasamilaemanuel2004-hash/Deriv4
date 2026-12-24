# Adaptive Trading Intelligence: master directive and status map

Recorded 2026-12-23. This document is the directive, converted into what exists, what does
not, and in what order the gap is closed. It is written so that a later reader can check
every claim against a module and a test.

Governing rules that do not move: one Mother Brain, one Hard Risk authority, live execution
disabled by default, no fabricated data or performance, and a human owns the risk gate.

## 1. What the directive asks for, mapped to the repository

| Requirement | Exists today | Gap | State |
|---|---|---|---|
| Multi-market intelligence (forex, crypto, metals, stocks, indices, CFDs, DSE, synthetics) | `app/markets/` profiles and behaviour, `app/quant/` methods, market division contracts | per-market strategy registries and benchmarks | PARTIAL |
| Universal RAG with citations, provenance, staleness, contradictions | `app/news/` ingest, `app/provenance/` freshness, `app/research/` claims | the retrieval store itself: chunking, embeddings, hybrid search, citation enforcement | NOT_IMPLEMENTED (design in `INSTITUTIONAL_QUANT_PROGRAMME.md` §6) |
| Advanced quantitative research | costs, cointegration, Monte Carlo, deflated Sharpe/PBO, HMM, Kalman, EVT, GARCH, options greeks, regime rules | Johansen, Heston, Black-Litterman, PCA/factor models, change-point detection | PARTIAL |
| Look-ahead and leakage prevention | walk-forward, purged splits (`app/learning/splits.py`), BT staleness gates, provenance | automated leakage tests on every dataset, embargo registry | PARTIAL |
| Realistic backtesting | cost model, acceptance ladder, benchmark harness, walk-forward | partial fills, rejects, latency, funding/swap, tick sizes, lot sizes | PARTIAL |
| Alpha discovery and decay | research harness, BT evidence, model drift modules | alpha research engine, decay monitoring against a live baseline | NOT_IMPLEMENTED |
| Adaptive learning | features, splits, trainer, lifecycle, drift | online/continual learning, meta-learning, RL in simulation, rollback gates | PARTIAL |
| Regime and behaviour intelligence | rule regimes, HMM (new), behaviour profiles | regime-conditioned strategy switching | PARTIAL |
| Advanced trade management | risk guardian, gateway, lifecycle, micro | dynamic sizing from calibrated edge, correlation-aware exposure | PARTIAL |
| Multi-agent hierarchy | Mother Brain, supervisor, agent policy, delegation | specialist quant agents registered and evaluated | PARTIAL |
| News intelligence | `app/news/` providers, alerts | entity extraction, event classification, credibility scoring | PARTIAL |
| Low-latency execution | async FastAPI, WebSockets for Deriv, worker queue | measured latency, backpressure metrics, circuit breaker telemetry | PARTIAL |
| Universal connections | Deriv verified; Binance/OKX/Bybit/Coinbase/OANDA/MEXC/Kraken signing-tested; MT4/MT5/cTrader/Exness adapters absent | adapters for MT4/MT5/cTrader; per-venue capability discovery | PARTIAL / BLOCKED_EXTERNAL |
| Security and authorization | Fernet vault, RBAC, audit log, delegation caps | AES-GCM migration path, duplicate-order guards measured | PARTIAL |
| Agent evaluation centre | capability registry, validation suites | per-agent scoring on identical datasets and costs | NOT_IMPLEMENTED |
| Dashboard and terminal | React terminal, connectors UI | BT workspace, quant/risk/RAG centres | PARTIAL |
| Strict capability status | `Status`/`OperationalState` vocabularies, generated registry | — | DONE |

## 2. What was built in this increment

| Item | Module | Tests | Evidence |
|---|---|---|---|
| IQR-01 cost model | `app/quant/costs.py` | `tests/test_costs.py` | fee/spread/impact accounting, break-even, ledger |
| IQR-02 cointegration | `app/quant/cointegration.py` | `tests/test_cointegration.py` | known ratio recovered, independent walks rejected |
| IQR-05 Monte Carlo | `app/quant/montecarlo.py` | `tests/test_montecarlo_overfitting.py` | drawdown/ruin distributions, seed reproducibility |
| IQR-07 deflated Sharpe, PBO | `app/quant/overfitting.py` | `tests/test_montecarlo_overfitting.py` | more trials lower the surviving probability |
| IQR-03 HMM regimes | `app/quant/regimes_hmm.py` | `tests/test_regimes_kalman_evt.py` | two-regime recovery, transition matrix is a distribution |
| IQR-04 Kalman | `app/quant/kalman.py` | `tests/test_regimes_kalman_evt.py` | stable ratio recovered, a shift is tracked |
| IQR-06 EVT tail | `app/quant/evt.py` | `tests/test_regimes_kalman_evt.py` | GPD shape recovered, ES above VaR |

All seven are pure functions over caller-supplied data with stated assumptions and refusals.
None of them trades, sizes a position, or promotes a strategy.

## 3. Positions this programme takes on the directive's harder asks

**"Transformers and trained agents perform better than real trading."** A model that fits a
backtest better than the market is not evidence of a live edge; it is the definition of
overfitting, and IQR-07 exists to measure exactly that. Training work therefore enters only
with: a verified dataset with a dataset hash, purged walk-forward splits, a locked holdout,
net-of-cost evaluation, and the deflated Sharpe reported next to the raw one. Until a model
clears that gate it stays `EXPERIMENTAL` and cannot receive capital. No claim of superiority
over a live market is made, because none has been measured.

**"More reasoning and thinking in the agent and Mother Brain."** Two kinds of reasoning are
kept apart. The LLM proposes hypotheses, reads retrieved evidence and explains decisions.
The deterministic engines compute: costs, cointegration, regime probabilities, tail risk,
deflated performance. A proposal without a computed number behind it is labelled
`MODEL_INTERPRETATION`, never evidence. This is why the quant modules were built before any
new agent role: an agent with better reasoning and no measurement is a faster way to be
wrong.

**"Self-maintenance, self-improvement, innovation with positive trading impact."** What can
be automated honestly: health checks, data-freshness and staleness detection, drift
monitoring, connector reliability scoring, regression detection against a stored baseline,
incident reports, and proposing a fix as a draft pull request. What cannot: changing risk
limits, enabling live execution, promoting a strategy, or rewriting its own code without
review. The boundary is that self-maintenance may *propose and prepare*, and a human or the
existing CI gate *accepts*.

**"Exchange terminal and brokers should be connected and trade with that money."** Today:
Deriv is verified against a virtual account; four crypto venues and OANDA/MEXC/Kraken are
signing-tested but not verified live from this host (Binance 451, Bybit 403); MT4/MT5/cTrader
have no adapter. Live execution is disabled by default in configuration and in the gateway.
Enabling it requires owner authorization, a verified connector, and a Hard Risk pass - in
that order. Withdrawal and transfer permissions stay disabled regardless.

**"BT should be like Bloomberg."** BT's backend now produces evidence-bearing briefs with
refusals; it has no market feed of its own and no workspace in the UI. A terminal without
honest data is a screenshot generator, so the order is: feed, then quant panels, then the
workspace.

## 4. Order of work (dependency-true)

1. **BT feed** - one verified streaming source so briefs stop depending on caller-supplied
   candles. Prerequisite for panels, not optional.
2. **Universal RAG (IQR-09)** - retrieve with citations; evaluate pgvector before adding
   infrastructure.
3. **Strategy lab (IQR-10, IQR-12)** - registry, promotion gate, decay monitoring, all on
   the measurement stack built in this increment.
4. **Correlation-aware exposure (IQR-11)** and fractional Kelly (IQR-08) inside Hard Risk.
5. **Specialist agents (IQR-14)** - registered propose-only, each scored in the evaluation
   centre before it may act on anything.
6. **Execution quality (IQR-13)** - blocked until a venue returns fills.
7. **Self-maintenance automation** - health, freshness, drift and regression reports as
   scheduled jobs that open draft PRs, never as autonomous edits.

Numbering for the remaining master-prompt items is in `docs/programme/TASK_REGISTRY.md`
(`MAI-*`), which is the single register of unfinished work.
