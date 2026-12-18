# Phase 4B integration plan

Phase 4B adds a numerical library, not a second platform. This file records where
each requested area lands in the existing Deriv4 architecture, what it depends on,
and the order in which the remaining work can be done without rework.

## Where the new code sits

```mermaid
graph TD
    subgraph Data
        A[Provider adapters<br/>app/integrations] --> B[PriceSeries / bars<br/>app/research/series]
    end
    subgraph "Quant library (new, pure)"
        C[indicators] --> D[strategies<br/>app/research/strategies]
        E[volatility] --> F[regimes]
        G[stochastic] --> H[options]
        G --> I[portfolio]
        J[microstructure] --> K[cost model<br/>app/research/backtest]
    end
    B --> C
    B --> E
    B --> J
    D --> L[backtest + walk-forward<br/>app/research/backtest]
    F --> L
    H --> M[risk analytics]
    I --> M
    L --> N[validation / replay<br/>app/validation]
    M --> O[Risk Guardian<br/>app/orchestration/risk_guardian]
    N --> P[Mother Brain<br/>app/orchestration/mother_brain]
    O --> P
    P --> Q[Execution modes<br/>app/execution/modes]
```

Nothing in the quant library imports a provider, a database session or an
execution module. It takes arrays and returns numbers. That is what keeps it
testable and keeps it from becoming a second orchestration layer.

## Existing components it extends rather than replaces

| Requested area | Existing component | Phase 4B addition |
| --- | --- | --- |
| Strategy families | `app/research/strategies.py` | `app/quant/indicators.py` (SMA/EMA/WMA/HMA/VWMA, crossovers, ATR, trend strength) |
| Backtesting and validation | `app/research/backtest.py` (walk-forward, Monte Carlo, sensitivity) | Volatility and regime features to condition parameters; no new backtester |
| Risk | `app/orchestration/risk_guardian.py` | `app/quant/portfolio.py` (VaR, CVaR, drawdown, Kelly, allocation) |
| Market behaviour | `app/markets/behaviour.py` | `app/quant/regimes.py` (Kalman, HMM) |
| Quantum research | `app/quantum/*` | No change; the registry points at it rather than duplicating it |
| Execution | `app/execution/modes.py` | `app/quant/microstructure.py` cost model for expected slippage |

## Dependency order for the remaining work

1. **4B-1 (this change).** Numerical core, capability registry, read-only API,
   numerical validation. No market data required.
2. **4B-2 — dynamic MA crossover search.** Uses `indicators` and the existing
   `backtest` walk-forward loop. Blocked on B1: a parameter search needs a real
   series, and running it on synthetic data would produce a number nobody should
   act on.
3. **4B-3 — second-market adapter. DONE (2026-12-15).** `app/integrations/coinbase.py`
   implements the public Coinbase Exchange endpoints; the crypto division is
   registered with market data and no execution adapter, and
   `CoinbaseSeriesSource` feeds the same `DatasetVersion` pipeline as Deriv. See
   `docs/integrations/COINBASE.md`. It does not by itself change any registry
   status: `macro.cross_asset` still needs a recorded multi-symbol run.
4. **4B-4 — options and volatility surface.** Needs an option-chain provider with
   strikes, expiries and quotes. Until then `options.surface`, `volatility.heston`
   and `options.flow_implied_correlation` stay `data_required` / `not_implemented`.
5. **4B-5 — classical ML.** A deliberate dependency decision: adding
   scikit-learn/XGBoost is a maintenance and validation cost, not a one-line
   install. The quantum classifiers in `app/quantum/qml.py` already provide a
   baseline for comparison.
6. **4B-6 — macro and factor models.** Needs a macro release history and a
   survivorship-free universe. No free source is configured.

## Data requirements, in one place

| Data | Needed by | Current state |
| --- | --- | --- |
| OHLCV bars, one instrument | indicators, volatility, backtest | available for crypto (Coinbase, `BTC-USD` verified); Deriv still disconnected (B1) |
| Multi-instrument bars, synchronised | correlation, risk parity, frontier | reachable for crypto products; no synchronised run recorded yet |
| Level-2 book snapshots | spread, imbalance, microprice, market making | not held (Coinbase level2 needs authentication) |
| Trade prints with aggressor side | footprint, order flow, volume delta | available for crypto (Coinbase `/trades` carries `side`); no footprint run recorded yet |
| Option chain with open interest | Greeks by strike, max pain, surface, Heston | not held |
| Factor returns and universe membership | Carhart, Fama-French | not held |
| Macro releases | macro intelligence, economic calendar | not held |
| Funding / swap rates | carry strategies | not held |
| Dark-pool prints | dark-pool research | no lawful source configured |

## Governance rules that apply to all of Phase 4B

- No model output is an order. `execution.live_orders` stays `unavailable`.
- A capability is `implemented` only with a test that asserts behaviour; the
  registry test enforces that the named module and test file exist.
- A strategy that improves in a backtest is a candidate for paper trading, not for
  live trading. Promotion still goes through champion/challenger and Risk
  Guardian.
- Research results carry their sample size and their data source. A number
  computed on simulated data is labelled as simulated, in the code and in the
  documentation.

## What this change deliberately does not do

- It does not add a dashboard. The read-only endpoint is
  `GET /api/quant/capabilities`; a UI that displays numbers nobody can reproduce
  would be decoration.
- It does not install scikit-learn, XGBoost, PyTorch, statsmodels or scipy. Each
  would add attack surface and maintenance without a validated use yet; the
  models that need them are reported as `not_implemented` rather than half-built.
- It does not fit any model to Deriv data, because there is none.
