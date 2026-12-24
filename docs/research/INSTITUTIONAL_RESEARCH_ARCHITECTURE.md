# Institutional research architecture (deliverable index)

This is the entry point for the institutional quant directive. It does not repeat the other
documents; it says where each required deliverable lives, what is measured, and what remains.

Measured snapshot, 2026-12-23, from the code and registries (not from estimates):

| Measure | Value | How it was obtained |
|---|---|---|
| Registered capabilities | 91 | `app.quant.registry.summary()` |
| Implemented / partial / data-required / research-only / not-implemented / unavailable | 47 / 15 / 7 / 3 / 16 / 3 | same |
| Agent-facing skills | 34 | `app.capabilities.registry.SKILLS` |
| Backend test cases | 2,276 | pytest suite (2,258) + this increment (18) |
| Backend source files type-checked | 260 | `mypy app` |

## 1. The eleven required deliverables

| # | Deliverable | Where it lives | Status |
|---|---|---|---|
| 1 | Institutional research architecture | this file | DONE |
| 2 | Existing capability assessment | `docs/architecture/IMPLEMENTATION_INVENTORY.md`, `docs/architecture/CURRENT_SYSTEM_AUDIT.md` | DONE |
| 3 | Missing capability report | `docs/research/INSTITUTIONAL_QUANT_PROGRAMME.md` §2 (15 items with reasons), `docs/programme/TASK_REGISTRY.md` | DONE |
| 4 | Technical dependency analysis | §3 below | DONE |
| 5 | Data availability assessment | `docs/research/INSTITUTIONAL_QUANT_PROGRAMME.md` §3, `docs/marketdata/MAI01_DATA_INFRASTRUCTURE.md` §6 | DONE |
| 6 | Agent architecture | `docs/research/INSTITUTIONAL_QUANT_PROGRAMME.md` §5 (14 roles, propose-only) | DONE (not implemented) |
| 7 | Mathematical methodology catalogue | `docs/research/INSTITUTIONAL_QUANT_PROGRAMME.md` §4 (basis, assumptions, limits, evaluation) | DONE |
| 8 | RAG architecture | `docs/research/INSTITUTIONAL_QUANT_PROGRAMME.md` §6 | DONE (not implemented) |
| 9 | Risk architecture | `docs/architecture/RISK_GUARDIAN_CONTRACT.md`, programme §7 | DONE |
| 10 | Implementation roadmap | `docs/roadmap/PHASE_2_TO_5.md`, programme §9, task registry `IQR-*` / `MAI-*` | DONE |
| 11 | Testing and validation plan | `docs/testing/TEST_STRATEGY.md`, programme §10 | DONE |

"Documentation is not implementation" is the rule that governs this table: rows 1-5, 7, 9-11
are documents about code that exists; rows 6 and 8 are designs for code that does not, and
the task registry says so.

## 2. What separates this from a bot that looks for entries

The platform now has a research gate (`app/research/hypotheses.py`). An idea enters as a
falsifiable prediction registered **before** the experiment, carrying the dataset hash it
will be tested on. It can only advance when the evidence is:

- out of sample,
- net of costs,
- produced by a declared number of trials,
- deflated (probability ≥ 0.95 against the expected maximum of those trials),
- not overfit (PBO ≤ 0.5),
- reproduced on a **second, independent dataset**.

One dataset can never produce `SUPPORTED`. A good gross figure with a negative net figure is
`REJECTED`, because that is what it is.

`SUPPORTED` means "may become an experiment in the strategy lab", not "may trade". Promotion
still needs the acceptance ladder and Hard Risk, and live execution stays disabled by
default.

## 3. Dependency graph

```
                    ┌──────────────────────────────┐
                    │  marketdata (MAI-01 core)    │  bars, validation, store, feed health
                    └──────────────┬───────────────┘
                                   │ bars
        ┌──────────────────────────┼───────────────────────────┐
        ▼                          ▼                           ▼
┌───────────────┐        ┌──────────────────┐        ┌──────────────────┐
│ quant methods │        │ research gate    │        │ backtesting      │
│ costs, coin-  │◄───────┤ hypotheses +     │───────►│ ladder, walk-    │
│ tegration, MC,│ metrics│ evidence + rules │ decision│ forward, bench  │
│ HMM, Kalman,  │        └──────────────────┘        └────────┬─────────┘
│ EVT, PBO      │                                             │
└───────┬───────┘                                             │
        │                                                     ▼
        │                                          ┌────────────────────┐
        └─────────────────────────────────────────►│ strategy lab (MAI-05)│
                                                   │ registry, promotion │
                                                   └─────────┬──────────┘
                                                             ▼
                                                   ┌────────────────────┐
                                                   │ Hard Risk + gateway │  execution stays off
                                                   └────────────────────┘
```

Blocking edges, stated plainly: the strategy lab needs the research gate and the backtest
ladder; the terminal needs a live feed (`MAI-01b`); microstructure research needs a venue
that supplies a book, which none reachable today does.

## 4. What this platform will not claim

- It will not claim out-performance against JPMorgan, Jane Street, Citadel, Two Sigma,
  Renaissance, D. E. Shaw or Optiver. There is no comparable, independently verifiable
  evidence, and saying otherwise would be marketing.
- It will not claim order-flow, liquidity or book intelligence while no reachable provider
  supplies depth (`coverage_gaps()` names order book, trades, funding, open interest).
- It will not claim a trained model is better than the market. A model clears the gate above
  or stays `EXPERIMENTAL` with no capital.
- It will not enable live trading, raise risk limits, or promote a strategy without the
  owner's authorization.

## 5. Next increments in dependency order

| Order | Task | Why now |
|---|---|---|
| 1 | `MAI-01b` Deriv stream + backfill | real rows in the store; briefs stop depending on caller candles |
| 2 | `RSH-02` experiment runner that produces `Evidence` from a backtest run | closes the loop from hypothesis to measured net Sharpe |
| 3 | `MAI-03` universal RAG with citations | research accumulates instead of being re-derived |
| 4 | `MAI-05` strategy lab with promotion and decay | only after 1-3, because promotion without data and retrieval is theatre |
