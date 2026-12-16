# Latency baseline

Measured, not advertised. Every number below came from `backend/scripts/benchmark_latency.py`
on the development container on 2026-12-16, and from the request middleware on the
running Docker stack. Nothing here is compared to an industry claim, because
"low latency" means different things to a colocated feed handler and a REST
broker.

## What is instrumented

`app/observability/latency.py` — a bounded recorder (2000 samples per stage) with
nearest-rank percentiles:

| Stage | Where it is measured |
| --- | --- |
| `http` | every request, at the middleware |
| `end_to_end` | the same request, edge to edge |
| `risk` | `RiskGuardian.evaluate` |
| `persist` | `provenance.store.record` |
| ingest, normalize, intelligence, strategy, order_build, routing, submit, provider_ack | declared, **not yet wired to a call site** |

An empty stage means nothing was measured there. It does not mean the stage is
fast.

## Method

```
cd backend
DATABASE_URL="sqlite://" JWT_SECRET=... TOKEN_ENCRYPTION_KEY=... \
  PYTHONPATH=. ../.venv/bin/python scripts/benchmark_latency.py --iterations 3000
```

Pure in-process functions, 3000 iterations each, single-threaded, warm Python
3.13 on the dev container. These are **internal processing costs only**. They
exclude network, provider acknowledgement, TLS, and the database round trip.

## Results

| Stage | p50 | p95 | p99 | max | mean |
| --- | --- | --- | --- | --- | --- |
| quote_assessment | 0.0035 ms | 0.0037 ms | 0.0064 ms | 0.0198 ms | 0.0036 ms |
| provenance_validation | 0.0015 ms | 0.0023 ms | 0.0027 ms | 0.0163 ms | 0.0016 ms |
| risk_guardian_evaluate | 0.0070 ms | 0.0085 ms | 0.0127 ms | 0.1819 ms | 0.0074 ms |

Reading: the decision path costs single-digit microseconds. A 1 ms budget would
be spent almost entirely on something else — JSON, the network, or the database.
The maximum for risk (0.18 ms) is roughly 25× the p50, which is what a Python GC
pause or a first-call import looks like; it is not a steady-state cost.

## Request latency

`GET /api/system/latency` reports the live view for the process that answers:
samples, p50/p95/p99/max per stage, error rate, and throughput since start.

Observed on the Docker stack during the provenance smoke test (9 requests, one
process, cold start included): HTTP p50 18.2 ms, p95 79.6 ms, max 96.1 ms. That
is the honest end-to-end cost of an authenticated request with a database read —
roughly four orders of magnitude above the decision path. The gap is JSON,
authentication, the ORM and the Postgres round trip, not the trading logic.

Scope, stated in the payload itself: **this process only**. A multi-worker
deployment keeps one buffer per worker and does not aggregate them. Aggregation
would need a shared store, and that is not implemented.

## Bottlenecks identified

| Observation | Consequence |
| --- | --- |
| No stage between `http` and `persist` is instrumented for the trade path | the pipeline's internal split (data → intelligence → strategy → risk → execution) is not yet measurable end to end |
| `persist` includes the commit | it measures the database, not the ORM alone, which is the honest number but varies with load |
| Provider latency is not measured at all | no adapter records connect, subscribe or acknowledgement timings |
| No load generator | throughput figures describe one client, not capacity |

## What is deliberately not claimed

* No SLO in milliseconds. A target is only meaningful once the pipeline stages
  above are wired and measured under load.
* No "ultra-low-latency" claim. Nothing in this system is colocated, and the
  provider round trip dominates everything measured here.
* No improvement claim. There is no before/after pair yet.

## Next measurement steps

1. Wire `ingest`/`normalize` into the market-data path and `strategy` into the
   strategy evaluator.
2. Record provider connect and acknowledgement timings per adapter.
3. Add a repeatable load generator so throughput and p99 under concurrency are
   measured rather than assumed.
4. Aggregate across workers through a shared store before publishing any
   service-wide number.
