# Master duplication register

Each row is one concept implemented twice, on two lines that share no history.

| Concept | Line A (main / phase 7 / phase 8) | Line B (phase 4) | Decision needed |
| --- | --- | --- | --- |
| Execution authority | `app/venues.py` adapters called from `app/main.py` order route | `app/execution/{gateway,live_gateway,factory}.py` | Two execution paths. The phase4 factory registers only the simulator (`get_gateway()` builds `ExecutionGateway(adapters=(default_simulated_venue(),))`), so its own comment is accurate: no request can reach a broker there. The phase7/8 line does reach brokers through signed adapters. Neither is a superset. |
| Intelligence entry point | `app/intelligence_api.py` (performance, detectors, incidents, capabilities) | `app/intelligence.py` + `app/api/intelligence.py` | Different scope and different names for overlapping ideas. Must not both be mounted under `/api/intelligence`. |
| Risk / governance | Gates inside `agent_team.py`, `live_setup.py`, `live_readiness.py` | `app/governance.py` + `app/api/governance.py` | Two vocabularies for the same authority. Risk Guardian veto exists on both sides under different names. |
| Agent policy | Reviewer roles inside `agent_team.py` | `app/agents_policy.py` + `app/api/agents_policy.py` | Policy registry missing from the phase7/8 line. |
| Provider registry | `app/providers.py` (35 rows) + `app/capabilities.py` (16 capabilities) | execution adapters in `app/execution/adapters.py` | Phase 4 has adapters without a catalogue; phase 7/8 has a catalogue with honest statuses. Integration must join them, not pick one. |
| Reconciliation | `app/reconcile.py` + `app/reconcile_scheduler.py` | reconciliation inside `app/execution/` and `app/api/` | Both compare local vs venue state; only the phase7/8 one has a scheduler wired to the app lifespan. |
| Schema management | `create_all` + `ensure_schema_upgrades()` (idempotent ALTERs) | `alembic` + `backend/migrations/` | Two migration mechanisms. Alembic is the stronger one and cannot be adopted without a baseline migration of the phase7/8 tables. |

## Rules this register enforces

- No concept gets a third implementation.
- Where both sides work, integration means one adapter layer and one contract, not a copy.
- Where only one side works, the other side's *interface* is kept and its implementation is replaced by a port,
  with regression tests from both sides kept.
