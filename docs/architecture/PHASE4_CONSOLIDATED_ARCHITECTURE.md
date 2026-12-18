# Phase 4 consolidated architecture

This is the architecture of the branch `phase4-master-reconciliation`: the Phase 4
foundation (PR #2), the Phase 4B quantitative library (PR #3), the Coinbase public
market-data adapter (PR #3 and PR #4, identical code) and the Deriv recovery probe
(PR #4), with the duplicates resolved. `docs/architecture/PR_RECONCILIATION_MATRIX.md`
records how each part was decided.

Nothing here is new architecture. Every component listed already existed on one of
the three branches; the consolidation removed a duplicate and added tests.

## 1. Layers

```
                 ┌──────────────────────────────────────────────────────┐
   HTTP          │ app/api/*  (auth, market, research, risk, system,     │
                 │             quant, validation, operations, …)         │
                 └───────────────┬──────────────────────────────────────┘
                                 │
                 ┌───────────────▼──────────────────────────────────────┐
   Decision      │ app/orchestration/mother_brain.py                    │
                 │   DATA → INTELLIGENCE → STRATEGY → HARD RISK → EXEC   │
                 │ app/orchestration/risk_guardian.py  (independent veto)│
                 │ app/execution/modes.py  (paper / sandbox / live)      │
                 └───────────────┬──────────────────────────────────────┘
                                 │
   Market        ┌───────────────▼──────────────┐   ┌───────────────────┐
   intelligence  │ app/markets/registry.py      │   │ app/intelligence/ │
                 │  deriv_division.py           │   │  director,        │
                 │  crypto_division.py          │   │  champion, drift  │
                 │  contracts, readiness,       │   └───────────────────┘
                 │  behaviour                   │
                 └───────────────┬──────────────┘
                                 │
   Providers     ┌───────────────▼──────────────────────────────────────┐
                 │ app/integrations/registry.py      (capabilities)      │
                 │   deriv_adapter.py   coinbase.py   unavailable.py     │
                 │ app/integrations/connectivity.py  (recorded state)    │
                 └───────────────┬──────────────────────────────────────┘
                                 │
   Data          ┌───────────────▼──────────────┐   ┌───────────────────┐
                 │ app/data/datasets.py         │   │ app/workers/      │
                 │  DatasetVersion + hash       │   │  runtime, handlers│
                 └───────────────┬──────────────┘   └───────────────────┘
                                 │
   Research      ┌───────────────▼──────────────────────────────────────┐
                 │ app/research/  series, datafeed, strategies,          │
                 │                backtest, sweep, metrics, scheduler    │
                 │ app/quant/     indicators, volatility, stochastic,    │
                 │                options, portfolio, regimes,           │
                 │                microstructure, optimize, registry     │
                 │ app/validation/ replay, risk_scenarios, security      │
                 └──────────────────────────────────────────────────────┘
```

## 2. Single-instance inventory

The reconciliation rule was "one of each". This table is the proof, with the file
and the test that hold each invariant.

| Concern | The one implementation | Invariant held by |
| --- | --- | --- |
| Orchestration | `app/orchestration/mother_brain.py` | `tests/test_mother_brain.py`: a veto cannot produce `TRADE`; `execution_permitted` only on `TRADE` |
| Hard risk | `app/orchestration/risk_guardian.py` | `tests/test_risk_guardian.py`: every limit produces a veto, and no orchestration path bypasses it |
| Execution modes | `app/execution/modes.py` | `tests/test_execution_modes.py`: `LIVE` needs four independent agreements; live is refused by default |
| Provider registry | `app/integrations/registry.py` | `tests/test_integrations.py`: unimplemented providers probe 409 and never report `connected` |
| Provider state | `app/integrations/connectivity.py` | `tests/test_api_system.py`: one probe writes one snapshot, one incident, one audit event |
| Coinbase | `app/integrations/coinbase.py` (+ `app/markets/crypto_division.py`) | `tests/test_coinbase_adapter.py`: 49 tests, one adapter, no second client |
| Deriv | `app/integrations/deriv_adapter.py` (+ `app/deriv.py`) | `tests/test_integrations.py::DerivAdapterTests`: the probe is a real request, never a config read |
| Market divisions | `app/markets/registry.py` | `tests/test_market_divisions.py`: `execution_available` is false for crypto |
| Datasets | `app/data/datasets.py` | `tests/test_evidence_integrity.py`: OHLCV hashed over six fields, versioned, deduplicated |
| Research engine | `app/research/backtest.py` | `tests/test_research_backtest.py`: replay digest, no-look-ahead, walk-forward, Monte Carlo |
| Capability registry | `app/quant/registry.py` | `tests/test_quant_registry.py`: implemented entries name a real module and test; the document matches the code |
| Background work | `app/workers/runtime.py` | `tests/test_worker_runtime.py`: leases, retries, one handler per job kind |

## 3. Data flow for a real dataset

```
CoinbasePublicClient.fetch_candles("BTC-USD", 1m, 900)
  → CandleSeries (validated, ordered, gaps reported)
    → datasets.ingest(series, candles=…)          → DatasetVersion(status=verified, content_hash)
      → CoinbaseSeriesSource(series)              → CandleSeries
        → backtest.evaluate(spec)                 → ProofReport(IS/OOS/walk-forward/MC/stress)
        → sweep.sweep_moving_average_crossover()  → SweepReport(trials, distribution, caveats)
          → intelligence/champion                  → promotion only on `validated`
```

Every arrow above is a function call that exists today. The provenance chain
(provider, instrument, provider timestamp, retrieval timestamp, timeframe, quality
report, hash) is stored with the version, not reconstructed later.

## 4. Status vocabulary

The platform reports state with a fixed set of words, and each word has a rule:

| Word | Rule | Where it is enforced |
| --- | --- | --- |
| `implemented` | code exists and a test asserts behaviour | `app/quant/registry.py` + `tests/test_quant_registry.py` |
| `tested` | a test drives the code against a controlled input | same |
| `verified` | a real provider response produced the record | `DatasetVersion.status`, `scripts/*_evidence.py` |
| `data_required` | the mathematics exists, the input does not | registry `data_requirement` |
| `unavailable` | blocked by an external source, credential or by design | registry, `UnavailableAdapter` |
| `disconnected` | the provider was probed and failed | `app/integrations/connectivity.py` |

A provider listing never implies a working connection: `IntegrationDescriptor`
separates capabilities from health, and `/api/system/health` reports "probe to
verify" rather than "ok" for anything unprobed.

## 5. Execution integrity

- `execution.live_orders` is `unavailable` in the capability registry, and
  `tests/test_quant_registry.py::test_live_orders_are_not_reported_as_available`
  fails if that changes.
- The crypto division registers a market-data adapter and **no** execution
  adapter, so `capability_report()["execution_available"]` is `False`.
- `MotherBrain` raises `RiskOverrideError` if a risk veto is paired with `TRADE`.
- `ExecutionMode.LIVE` requires `LIVE_TRADING_ENABLED`, a live-capable provider, a
  validated strategy and an explicit operator decision; the default configuration
  fails the first of those.

## 6. What a future agent must carry

No agent, bot or placeholder was created in Phase 4. The contract a future member
of the workforce must satisfy is recorded here so that Phase 5 adds agents rather
than inventing governance:

| Field | Enforced by |
| --- | --- |
| Unique identity and role | RBAC roles in `app/security/` |
| Input/output contract | typed request and result, like `AdapterHealth` and `ProofReport` |
| Permission scope | the role matrix, not the agent's own claim |
| Supervisor | `MotherBrain` remains the only orchestrator; an agent proposes, it does not execute |
| Resource limits | worker lease and retry policy in `app/workers/runtime.py` |
| Failure handling | incidents in `app/governance/incidents.py` |
| Audit trail | `AuditEvent` rows written on every state change |
| Test evidence | the registry entry that names the module and the test |

Hard risk keeps its veto regardless of which agent proposes a trade.

## 7. What Phase 4 does not include

- No live execution, no funding, no withdrawal, no account access.
- No Deriv market data (B1 open: HTTP 520 re-verified 2026-12-15).
- No second live provider beyond Coinbase public market data.
- No option chain, VIX, factor or dark-pool data, so those capabilities stay
  `data_required` or `unavailable`.
- No agent workforce, no autonomous scheduling of trading decisions.
- No claim that any strategy is profitable: the one recorded replay was rejected.

## 8. Verification

```bash
cd backend
PYTHONPATH=tests ../.venv/bin/python -m pytest -q          # backend suite
../.venv/bin/ruff check . && ../.venv/bin/ruff format --check .
../.venv/bin/mypy app && ../.venv/bin/bandit -r app -ll -q
PYTHONPATH=. ../.venv/bin/python scripts/generate_capability_registry.py --check
PYTHONPATH=. ../.venv/bin/python scripts/coinbase_evidence.py --count 900   # live provider
PYTHONPATH=. ../.venv/bin/python scripts/deriv_probe_evidence.py            # live probe
```

The last two reach the public internet; the first four do not.
