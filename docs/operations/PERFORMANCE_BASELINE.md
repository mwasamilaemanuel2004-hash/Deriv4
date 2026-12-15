# Performance Baseline

Measured in Phase 1 to make future comparisons possible. Reproduce with:

```bash
cd backend
../.venv/bin/python scripts/benchmark.py
```

## Method

- `fastapi.testclient.TestClient`, in-process, single thread, no network.
- SQLite file database created fresh by the script, migrations at head.
- 4 vCPU / 16 GB container, Python 3.13.15, `/tmp` storage.
- Percentiles computed over the sample count shown.

These numbers include TestClient and Python overhead. They are valid for
before/after comparisons on the same machine. They are **not** production
capacity claims: production runs PostgreSQL and a real ASGI server.

## External provider latency (Phase 4B-2, 2026-12-15)

Measured with `backend/scripts/coinbase_evidence.py` against the live public
Coinbase Exchange endpoints from the same container. Network time dominates; these
are the numbers a research job actually waits for, not platform overhead.

| Operation | Result |
| --- | --- |
| `GET /time` + `GET /products` (probe) | 202 ms total, 847 products |
| 900 `BTC-USD` 1m bars | 3 paged requests, 0 gaps |
| Ticker stream first message | under 1 s after subscribe (3 tickers + 1 heartbeat in 1 s) |

Client-side throttling is 0.1 s between requests, so a 900-bar backfill takes at
least 0.3 s of deliberate spacing plus network time. Reproduce with:

```bash
cd backend
PYTHONPATH=. ../.venv/bin/python scripts/coinbase_evidence.py --count 900 --fresh
```

## Results (Phase 1, after changes)

| Endpoint | Samples | p50 | p95 | p99 | max | req/s |
| --- | --- | --- | --- | --- | --- | --- |
| `GET /api/healthz` | 300 | 2.59 ms | 3.19 ms | 3.75 ms | 49.17 ms | 351 |
| `GET /api/system/health` | 200 | 3.71 ms | 4.42 ms | 4.66 ms | 5.65 ms | 275 |
| `GET /api/system/integrations` | 200 | 4.13 ms | 5.26 ms | 6.18 ms | 7.61 ms | 233 |
| `GET /api/auth/me` | 200 | 3.84 ms | 4.39 ms | 4.89 ms | 7.39 ms | 260 |
| `GET /api/trades` | 200 | 4.24 ms | 4.88 ms | 5.31 ms | 7.11 ms | 230 |
| `POST /api/system/mother-brain/evaluate` | 200 | 11.10 ms | 13.05 ms | 16.19 ms | 19.53 ms | 88 |
| `POST /api/auth/login` | 100 | 66.53 ms | 77.42 ms | 92.80 ms | 95.49 ms | 15 |

Interpretation:

- The security middleware (headers, rate limiter, JWT decode, RBAC lookup) keeps
  cheap endpoints at ~3–4 ms p50.
- Mother Brain evaluation is ~11 ms p50 because each call runs the full risk
  evaluation with `Decimal` arithmetic and builds five stage records.
- Login is ~66 ms p50 by design: Argon2 verification is intentionally expensive.
  Do not "optimise" this without changing the hashing parameters.

## Known costs not measured here

- `/api/markets`, `/api/account` and `/api/trades/analyze` open a Deriv WebSocket
  per request. Their latency is dominated by the provider round trip and is not
  reproducible offline.
- `POST /api/trades` performs two provider round trips (proposal + buy) before it
  returns.
- The first request after startup pays for Alembic inspection and role seeding.

## Phase 1 effect on latency

The Phase 1 middleware adds one dictionary lookup plus a few header writes per
request. `GET /api/healthz` was not benchmarked before Phase 1, so no
before/after delta is claimed. Any future claim must come from re-running this
script on the same host and comparing the table above.

## Phase 3 quantum endpoints (measured 2026-12-13)

Measured with the in-process `TestClient` against a fresh SQLite database,
median of 5 requests, single user with the `researcher` role. The same caveat as
above applies: this includes test-client overhead and is only useful for
before/after comparisons on one machine.

| Endpoint | Median |
| --- | --- |
| `GET /api/quantum/providers` | 4.7 ms |
| `GET /api/quantum/verification` | 5.2 ms |
| `POST /api/quantum/experiments` (register only) | 5.1 ms |
| `POST /api/quantum/benchmarks` (MaxCut, 4 nodes, 1024 shots) | 33.5 ms |
| `POST /api/quantum/patterns/discover` (96 prices, 4 qubits, top 2) | 85.1 ms |

`POST /api/quantum/experiments/{id}/run` is dominated by the experiment itself:
about 0.8 s for a 2-qubit VQC with 40 parameter-shift epochs and milliseconds for
QAOA on small graphs. Those numbers belong to
`docs/quantum/QUANTUM_BENCHMARKS.md`, not to an API budget.

## Phase 4 research layer

Measured in-process (no HTTP), median of 5 runs, 500-bar series, this container:

| Operation | Median |
| --- | --- |
| `behaviour.build_profile` (500 bars) | 1.8 ms |
| `backtest.evaluate` (six checks, `trend.sma_cross`) | 7.8 ms |
| Hybrid QAOA 16 nodes via classical fallback | 109 ms |
| QAOA 10 nodes on the statevector simulator | 83 ms |

The backtest figure scales with the walk-forward window count and the
sensitivity grid, not with series length alone. Re-measure before quoting a
change; these are baselines, not improvements.

## Phase 4C / 4D validation and worker layer

Measured in-process on a clean SQLite test database in this container: median of
5 runs (7 for the HTTP rows), 500-bar series except the HTTP rows, which used 20
datasets of 300 bars:

| Operation | Median |
| --- | --- |
| `datasets.validate_series` (500 bars) | 0.1 ms |
| `datasets.content_hash` (500 bars) | 0.4 ms |
| `datasets.ingest` first version (500 bars, insert) | 12.2 ms |
| `datasets.ingest` identical content (dedupe path) | 1.2 ms |
| `readiness_summary` (7 divisions, 1 dataset) | 2.1 ms |
| `ReplaySession.run` (500 bars, `trend.sma_cross`) | 163 ms |
| `risk_scenarios.run_risk_scenarios` (24 scenarios) | 22.7 ms |
| `security_checks.run_security_checks` (11 checks) | 85.3 ms |
| `GET /api/validation/summary` (20 datasets, 7 divisions) | 27.7 ms |
| `GET /api/system/divisions` | 7.2 ms |
| worker idle pass (heartbeat, no due job) | 6.2 ms |

Replay dominates because it re-evaluates the strategy per bar; see
`TECHNICAL_DEBT.md` item 19. `MAX_REPLAY_BARS = 2000` bounds a single run at
roughly 2.5 s.

Worker pass, `python scripts/worker.py --once --seed-validation` against a fresh
database (wall time per job from `job_runs.duration_ms`):

| Job | Duration |
| --- | --- |
| `validation-risk-scenarios` | 44.5 ms |
| `validation-security` | 206.1 ms |
| `research-quantum-scaling` (sizes 4, 6, 8, 10; 128 shots) | 1411.2 ms |
| `ops-daily-report` | 21.2 ms |

Quantum scaling, classical versus statevector simulator, from the recorded run:

| Nodes | Classical | Simulator | Peak RSS delta |
| --- | --- | --- | --- |
| 4 | 0.036 ms | 186.7 ms | 782 kB |
| 6 | 0.037 ms | 301.3 ms | 19.6 kB |
| 8 | 0.012 ms | 365.9 ms | 23.0 kB |
| 10 | 0.014 ms | 531.2 ms | 68.8 kB |

The simulator is 4 to 5 orders of magnitude slower than the classical solver at
these sizes and matches its optimum. No quantum advantage is claimed; every row
is stored with `is_hardware = false`.

## Budgets to hold

| Metric | Budget |
| --- | --- |
| `GET /api/healthz` p95 | < 10 ms |
| Authenticated read p95 | < 25 ms |
| Mother Brain evaluate p95 | < 30 ms |
| Login p95 | < 150 ms |
| Frontend bundle (gzip JS) | < 250 kB |
| Quantum provider/verification read p95 | < 30 ms |
| Pattern discovery p95 (96 prices) | < 250 ms |
| Full six-part backtest p95 (500 bars) | < 100 ms |
| Behaviour profile p95 (500 bars) | < 25 ms |
| Validation summary p95 (7 divisions, 20 datasets) | < 40 ms |
| Dataset ingest (500 bars) | < 30 ms |
| Replay 500 bars | < 250 ms |
| Risk scenario suite (24) | < 60 ms |
| Security check suite (11) | < 150 ms |
| Worker idle pass (no due job) | < 20 ms |

Current values are within every budget.
