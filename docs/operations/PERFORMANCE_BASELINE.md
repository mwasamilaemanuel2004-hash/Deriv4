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

Current values are within every budget.
