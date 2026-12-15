# Autonomous background intelligence

Phase 4D turns the validation platform into a worker that keeps working when
nobody is watching: it collects data, decides what research is missing, evaluates
strategies against the evidence gates from Phase 4, watches its champions for
drift, records incidents, and holds every order behind a gate that is closed by
default.

This component was filed under "Phase 5" in an earlier revision. Under the
owner-agreed numbering it is Phase 4 operational infrastructure; Phase 5 is the
autonomous intelligence programme and is not implemented.

This document describes what exists, what was measured, and what does not exist
yet. Nothing in it claims a capability that a test does not exercise.

## The loop

```
ops.health (15 min) ─┐
intelligence.director (60 min) ─┤
    ├─ data.gap      → data.backfill        (priority 10)
    ├─ strategy.evaluate → intelligence.champion (priority 40)
    └─ drift.check   → intelligence.drift   (priority 45)
validation.* / research.* (existing Phase 4 jobs, priority 50)
```

All of it runs in the same worker process that already ran Phase 4 jobs. No new
service, queue or scheduler was introduced: `automation_jobs` is the queue,
`job_runs` is the history, `worker_heartbeats` is the liveness signal.

The director never invents a task. Each decision comes from a recorded fact:

| Observation | Task |
| --- | --- |
| The division has an adapter but no stored dataset version | `data.gap` for every known symbol of the adapter |
| The newest dataset version is older than `max_age_minutes` (default 240) | `data.stale` |
| A dataset version is fresh and a strategy key is registered | `strategy.evaluate` |
| A champion exists for a division/symbol | `drift.check` |
| The division has no adapter (`forex`, `crypto`, `stocks`, `commodities`, `indices`, `metals`) | nothing — no fake work is queued |

## Execution modes

`app/execution/modes.py` is the single gate between a decision and a broker.

| Mode | Orders routed | Requirement |
| --- | --- | --- |
| `research` (default) | never | — |
| `backtest` | never | — |
| `paper` | never | Risk Guardian approval + unexpired authorization |
| `sandbox` | never | Risk Guardian approval + unexpired authorization |
| `live` | only when every gate agrees | `LIVE_TRADING_ENABLED=true`, unexpired authorization, Risk Guardian approval, emergency stop clear, positive size |

- The default mode is `research`; it is read from the newest
  `execution_mode_events` row, so it survives restarts.
- A refused change is recorded too (`allowed = false` with the reason). A mode
  change is not an execution authorization: every order still passes the gate.
- `set_mode(live)` refuses while `live_trading_enabled` is false, even for an
  admin holding an authorization. That is the "never enable live trading by
  default" rule, enforced in code and covered by tests.
- The emergency stop is an independent flag (`system_flags.emergency_stop`). It
  blocks live routing regardless of mode, and engaging it opens a critical
  incident.

## Champion / challenger

`app/intelligence/champion.py` wraps the Phase 4 proof, leakage and overfitting
checks and adds two gates of its own. A challenger is promoted only when all six
gates pass:

| Gate | Refuses when |
| --- | --- |
| `proof` | the Phase 4 proof did not reach `validated` |
| `no_lookahead` | the lookahead detector found future information |
| `out_of_sample_positive` | out-of-sample return is not positive |
| `walk_forward` | fewer than half the walk-forward windows are positive |
| `trades` | the sample has fewer trades than the research policy requires |
| `overfit_gap` | in-sample minus out-of-sample return exceeds the allowed gap |

A promoted champion is a **research designation**. `live_eligible` is `False` in
every API response, and `promote_if_eligible` never writes an authorization, a
mode or an order. Replacing a champion updates the single row for that
division/symbol; the history stays in `strategy_evaluations`.

## Drift

`app/intelligence/drift.py` compares a champion's most recent window with the
out-of-sample return that promoted it. It records one `drift_observations` row
per run with `stable`, `degrading` or `insufficient`. A `degrading` verdict opens
a `warning` incident keyed by division/symbol/strategy; a second observation
updates the same incident instead of creating a duplicate.

Drift does not demote a champion automatically. Demotion is a governance action,
because an automatic demotion on a short window is itself a way to fabricate
confidence.

## Governance

| Object | Table | Behaviour |
| --- | --- | --- |
| Incident | `incidents` | Raised by key; a recurrence updates the open row and keeps the last five observations in `detail.history`. A resolved incident reopens on recurrence. |
| Flag | `system_flags` | Upsert by key; the emergency stop is a flag, not a column on a user row. |
| Mode event | `execution_mode_events` | Every attempt, allowed or refused. |
| Authorization | `execution_authorizations` | Time-boxed (max 168 h), revocable, scoped. |
| Research task | `research_tasks` | Proposed → queued → running → done/skipped, with the job name and priority. |

All of it is reachable through `/api/governance/*` and `/api/intelligence/*`,
guarded by `governance.read` / `governance.operate` / `intelligence.read` /
`intelligence.operate`. Granting an authorization requires `admin.users`.

## Acceptance matrix

| Requirement | State | Evidence |
| --- | --- | --- |
| Worker runs continuously | IMPLEMENTED, VERIFIED in the Docker stack | `docker compose` `worker` service runs `--loop --seed`; CI asserts a recorded validation run, a research task and an operations snapshot |
| Priority ordering | IMPLEMENTED, TESTED | `tests/test_worker_priority.py::test_lower_priority_number_is_claimed_first`, `..._end_to_end` |
| Lease reclaim after a crash | IMPLEMENTED, TESTED | `tests/test_worker_priority.py::test_expired_lease_is_failed_and_rearmed`, `test_live_lease_is_not_reclaimed` |
| History retention | IMPLEMENTED, TESTED | `tests/test_worker_priority.py::test_prune_history_keeps_recent_runs`, `test_prune_history_keeps_running_rows` |
| Automatic data-gap detection | IMPLEMENTED, TESTED | `tests/test_intelligence.py::test_missing_dataset_is_a_data_gap`, `test_fresh_dataset_is_not_a_stale_task`, `test_old_dataset_is_stale` |
| No work for divisions without an adapter | IMPLEMENTED, TESTED | `tests/test_intelligence.py::test_division_without_adapter_produces_no_tasks` |
| Idempotent dispatch | IMPLEMENTED, TESTED | `tests/test_intelligence.py::test_dispatch_enqueues_and_is_idempotent` |
| Champion/challenger gates | IMPLEMENTED, TESTED | `tests/test_intelligence.py::ChampionTests` (status matches gates, rejection, promotion, incumbent defence, supersession) |
| Champions are never live-eligible | IMPLEMENTED, TESTED | `ChampionTests::test_validated_challenger_becomes_a_champion_but_not_live`, `tests/test_api_intelligence.py` summary assertion |
| Drift monitoring and incidents | IMPLEMENTED, TESTED | `tests/test_intelligence.py::DriftTests` |
| Incidents, flags, emergency stop | IMPLEMENTED, TESTED | `tests/test_governance.py` |
| Execution modes and the live lock | IMPLEMENTED, TESTED | `tests/test_execution_modes.py` (16 cases) |
| Governance API | IMPLEMENTED, TESTED | `tests/test_api_intelligence.py` (11 cases) |
| Health snapshots per division | IMPLEMENTED, TESTED in the stack | `ops.health` handler; CI asserts a `system_health_snapshots` row |
| Live market data collection | DISCONNECTED in this sandbox | The Deriv feed is unreachable; the lab and backfill jobs return `skipped` with the provider error and no dataset is invented |
| Learning that retrains parameters | NOT IMPLEMENTED | Promotion selects among registered strategies; it does not fit model parameters |
| Hyperparameter search | NOT IMPLEMENTED | Only the registered strategy keys are evaluated |
| Multi-agent coordination | NOT IMPLEMENTED | No message bus, no agent-to-agent protocol. The director is a deterministic planner, not an LLM agent |
| Alert delivery (email/Slack) | NOT IMPLEMENTED | Incidents are rows and API responses; nothing is pushed |
| Automatic champion demotion | NOT IMPLEMENTED (deliberate) | Drift opens an incident for a human decision |

## What "self-learning" means here, precisely

The platform learns which registered strategy is worth following on which symbol,
using recorded out-of-sample evidence, and it notices when a promoted strategy
stops behaving as it did when it was promoted. That is model selection and
monitoring, not machine learning: no weights are fitted, no gradient is taken, no
new strategy is synthesised. Anything stronger would need a training pipeline,
a model registry and a much larger evidence base than the platform currently has,
so it stays out of Phase 4D rather than being faked.
