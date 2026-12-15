# Evidence integrity and operational truth

This document is the register of what the platform can and cannot currently
prove. It exists so that a reader does not have to infer capability from code
that merely exists. Update it whenever a status changes, and cite the evidence.

Status vocabulary, in order of strength:

| Status | Meaning |
| --- | --- |
| `VERIFIED` | Observed working in this deployment, with a recorded result. |
| `TESTED` | Exercised by the test suite against real code paths; not yet observed live. |
| `IMPLEMENTED` | Code exists and is reachable; no verification yet. |
| `EXPERIMENTAL` | Code exists, known incomplete; must not be relied on. |
| `UNVERIFIED` | Cannot be checked here (no access, no data). |
| `STALE` | Previously true, no recent confirmation. |
| `DISCONNECTED` | A provider was reachable before and is not now, with an error on record. |
| `UNAVAILABLE` | No provider exists for this capability. |

## Market data

| Division | Provider | Status | Evidence |
| --- | --- | --- | --- |
| Deriv | Deriv WebSocket (`ws.derivws.com`) | **DISCONNECTED** | HTTP 520 from the Cloudflare edge on every probe, 2026-12-13. See `docs/integrations/DERIV_CONNECTIVITY.md`. |
| Forex | Exness/MT5, OANDA, FXCM | **UNAVAILABLE** | Adapters are descriptors only; no credentials, no SDK, no session. |
| Crypto | Coinbase (public), Binance, OKX, Bybit | **CONNECTED (public data only)** for Coinbase; **UNAVAILABLE** for the rest | Live probe and a 900-bar verified dataset, 2026-12-15: `docs/integrations/COINBASE.md`. No credential is used and no order path exists. |
| Stocks | Interactive Brokers, DSE | **UNAVAILABLE** | Descriptors only. DSE has no public trading API. |
| Commodities | none | **UNAVAILABLE** | No adapter registered. |
| Indices | none | **UNAVAILABLE** | No adapter registered. |
| Metals | none | **UNAVAILABLE** | No adapter registered. |

Consequence: in a fresh deployment `datasets` and `dataset_versions` are empty
until a backfill job runs; `market_behaviour_profiles` is empty; and only the
crypto division has a reachable provider. A research job for any other division
is recorded as `skipped` with the provider error, never filled with synthetic
data. That is the honest state, not a bug to be papered over.

## What is recorded when a collection attempt fails

1. `system_health_snapshots` gains a row with `component = integration:<provider>`,
   `status = disconnected`, and the provider's own error text in `detail.error`.
2. `incidents` gains exactly one open row, `key = provider:<provider>:unreachable`,
   severity `critical`, with the same error text. Repeated failures do not create
   duplicates; the open row is reused.
3. The research task that requested the data becomes `blocked`, with the reason
   in `payload.last_result`. It is not silently re-queued forever.
4. The job run is `skipped` with the reason in its detail. It is not `succeeded`.

## Research and strategy

| Capability | Status | Evidence |
| --- | --- | --- |
| Strategy evaluation gates (six-part proof, leakage, overfit, trade count) | **TESTED** | `tests/test_intelligence.py` |
| Champion promotion with decision history | **TESTED** | `tests/test_evidence_integrity.py`, `strategy_champion_events` |
| Champion demotion by a human, with evidence | **TESTED** | `POST /api/intelligence/champions/{division}/{symbol}/demote` |
| Automatic demotion | **NOT IMPLEMENTED, BY DESIGN** | Drift opens an incident; a person decides. |
| Drift detection against a stored baseline | **TESTED** | `tests/test_intelligence.py` |
| Live trading | **DISABLED** | `live_trading_enabled` is false; live mode returns 409. |

## Execution

| Capability | Status | Evidence |
| --- | --- | --- |
| Order submission | **DISABLED** | No route submits an order. The execution adapter refuses without an authorization and a risk approval. |
| Contract execution against Deriv | **UNVERIFIED** | Cannot be tested while the handshake fails. |
| Settlement reconciliation | **UNVERIFIED** | Depends on execution. |

## Retention and auditability

- A failed or dead-lettered job run is **never** pruned. Retention deletes only
  successful runs older than the window, and only runs with no recorded error.
- Every prune writes an `audit_events` row (`worker.retention.prune`) with the
  number of deleted rows and the retention window, so history cannot shrink
  silently.
- Every champion decision (promote, replace, reinstate, demote) writes a
  `strategy_champion_events` row with actor, reason and evidence.

## How to check this document

```
GET /api/intelligence/summary        # data_integrity counts and provider states
GET /api/system/integrations         # descriptors and declared capabilities
GET /api/governance/state            # execution mode, emergency stop
GET /api/validation/summary          # worker, queue, datasets, blockers
```

The `data_integrity` block in `/api/intelligence/summary` reports row counts and
the newest recorded connectivity per provider. It is a count, not a health claim:
`behaviour_profiles: 0` is the truthful answer while Deriv is down.
