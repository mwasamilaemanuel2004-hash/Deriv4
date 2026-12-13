# Target Architecture

Phase 1 establishes boundaries and contracts. It does not implement the trading
engines that will live behind them.

## Layers

```
                    +--------------------------------------+
                    |            Frontend (SPA)            |
                    +------------------+-------------------+
                                       |
                    +------------------v-------------------+
                    |        Control plane (FastAPI)       |
                    |  auth, RBAC, audit, rate limits,     |
                    |  configuration, system health        |
                    +------------------+-------------------+
                                       |
              +------------------------+------------------------+
              |                                                 |
   +----------v-----------+                          +----------v----------+
   |    Mother Brain      |  DATA -> INTELLIGENCE ->  |   Risk Guardian     |
   |  (orchestration)     |  STRATEGY -> HARD RISK -> |  (veto authority)   |
   +----------+-----------+  EXECUTION               +----------+----------+
              |                                                 ^
              |  cannot bypass -------------------------------+
              |
   +----------v---------------------------------------------+
   |              Market divisions (7)                       |
   |  Deriv | Forex | Crypto | Stocks | Commodities |        |
   |        | Indices | Metals                              |
   +----------+----------------------+-----------------------+
              |                      |
   +----------v----------+  +--------v---------+
   | Market data adapters|  | Execution adapters|
   +---------------------+  +-------------------+

   Research plane (Phase 3), feeds Mother Brain as bounded evidence:

   +---------------------------------------------------------+
   |  Quantum research layer (app/quantum)                   |
   |  simulator | QML | QAOA | pattern discovery | research  |
   |  provider registry: simulator and hardware never merged  |
   +--------------------------+------------------------------+
                              | ResearchEvidence (validated only)
                              v
                        Mother Brain RESEARCH stage
```

## Module map (as implemented)

| Concern | Module | Rule |
| --- | --- | --- |
| Shared runtime contracts | `app/health.py` | Leaf module; imported by markets and integrations |
| Enumerations | `app/enums.py` | Leaf module |
| Division contracts | `app/markets/contracts.py` | No provider SDK imports |
| Division registry | `app/markets/registry.py` | Only registry knows all divisions |
| Deriv division adapters | `app/markets/deriv_division.py` | Wraps `app.deriv` |
| Risk authority | `app/orchestration/risk_guardian.py` | Depends only on enums |
| Orchestration | `app/orchestration/mother_brain.py` | Depends on risk + market contracts |
| Integration adapters | `app/integrations/` | One file per provider |
| Security | `app/security/` | No business logic |
| Control-plane API | `app/api/system.py` | Reads registries, never mutates providers |
| Quantum contracts | `app/quantum/contracts.py` | Leaf module; no numpy, no providers |
| Quantum simulator | `app/quantum/simulator.py` | Gate set only; exact amplitudes |
| Quantum providers | `app/quantum/providers.py` | Simulator and hardware reported separately |
| Quantum research engine | `app/quantum/research.py` | Reproducible runs; validation is a re-run |
| Quantum research API | `app/api/quantum.py` | RBAC, persistence, audit; no execution path |

Dependency direction is one-way: `api` -> `orchestration` -> `markets` ->
`integrations` -> `health`/`enums`. `risk_guardian` sits beside `markets` and
nothing above it may be imported by it.

## Shared infrastructure vs division logic

Shared (reusable for every division):

- Authentication, RBAC, audit, rate limiting, security headers.
- Database models for instruments, orders, executions, positions, risk
  assessments, strategies, bots, signals, model versions.
- `DataQuality`, `MarketDataFrame`, `AdapterHealth`, `CapabilityState`.
- Risk Guardian limits and verdicts.
- Integration registry and probe policy.
- Quantum research layer: providers, simulator, QML, optimisation, pattern
  discovery and the validation engine (`docs/quantum/QUANTUM_ARCHITECTURE.md`).

Division-specific (must never leak across divisions):

- Instrument discovery and symbol naming.
- Market behaviour profiles and regime detection.
- Pattern records and market memory.
- Strategy definitions and their parameters.
- Bot definitions and schedules.
- Execution adapters and contract semantics.

`DivisionBundle.validate()` enforces this: a market data adapter, strategy or
execution adapter that declares a different division than the bundle is rejected
with `DivisionContractError`.

## Control plane

Implemented now: authentication, JWT sessions, RBAC (`admin`, `trader`,
`viewer`, `risk_operator`, `researcher`), account isolation by `user_id`, configuration via
environment settings, audit logging, request rate limiting, security headers,
`/api/system/health` component reporting, `/api/system/audit-events`.

Tables exist but have no runtime yet: `api_keys`, `automation_jobs`,
`system_health_snapshots`, `mfa_credentials`. They are foundations, not features.

## Execution path

There is exactly one order submission path today: `POST /api/trades` in
`app/main.py`. It performs, in order:

1. Account ownership check.
2. Stake bounds.
3. `LIVE_TRADING_ENABLED` check for live accounts.
4. `acknowledge_live_risk` check for live accounts.
5. Deriv proposal, then buy.
6. Persist the trade, then write an audit event.

Mother Brain does not call this path. When a gateway is added it must call the
same guards, and the guards should move into a shared module at that point.

## Anti-goals

- No microservices. One API process, one worker when needed.
- No second orchestration engine.
- No second database.
- No dashboard rewrite.
- No provider adapter that reports connected without a successful probe.
- No quantum provider that reports hardware when it simulated the circuit.
- No research result that reaches the risk gate.
