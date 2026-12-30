# Master migration plan

The two lines share no commit history, so this is not a merge plan. It is a port plan with gates, ordered so that
nothing is deleted before its replacement is proven.

## Decision the owner has to make first

There are two candidate homes for the unified system:

| Option | What it means | Cost | Risk |
| --- | --- | --- | --- |
| **A. Phase 4 line becomes the base** | Port Phase 7/8 features (catalogue, connections, credentials, health, rotation, funding refusals, reconcile scheduler, key rotation, intelligence endpoints, capability matrix, live readiness, Binance filters) into `phase4-pr11-integration`'s modular layout | High: ~15 modules to re-home, two test suites to keep green | Medium: the Phase 4 line is 10× larger and currently has failing tests in a clean environment (see evidence), so its baseline must be stabilised first |
| **B. Phase 7/8 line becomes the base** | Port Phase 4 modules (execution gateway, governance, agent policy, quant/rag/llm, alembic, native shell) into `app/` | Medium: Phase 4 modules expect `app/api/*`, alembic and a different settings module | High: dropping to the smaller line means re-validating 2,600+ tests of behaviour that does not exist there yet |

**Recommendation: A, gated on stabilising the Phase 4 baseline first.** It keeps the larger body of verified
behaviour and the stronger schema mechanism. It is also the only option where Phase 7/8 work is *added* rather than
ported into a smaller home.

This branch does **not** execute either option. Choosing one is an architecture decision and the directive reserves
it for owner approval.

## Staged plan

| Stage | Work | Gate |
| --- | --- | --- |
| 0 | Record the baseline (this phase): branch table, component inventory, duplication register, test evidence | Nothing merged |
| 1 | Stabilise the chosen base: every test green in a clean environment, or each failure explained and classified | Owner sees a green run |
| 2 | Port one capability at a time, each with its tests and an adapter, never a copy-paste of the old module | New tests plus the old tests both pass |
| 3 | Reconcile the two intelligence entry points under one route prefix; keep one implementation per concept | Route inventory reviewed |
| 4 | Reconcile execution: one gateway, adapters behind one contract, simulator as one adapter among many | Demo order through the gateway against a fake venue |
| 5 | Adopt alembic for the unified schema with a baseline migration, keeping `ensure_schema_upgrades` as a no-op guard | Migration up and down tested on a copy |
| 6 | Re-run the full verification matrix, then ask for approval to promote | Report signed off |

## What must never happen during migration

- No `git merge` of the two roots without an explicit decision; a silent `--allow-unrelated-histories` merge would
  produce a tree nobody can review.
- No deletion of either test suite before its replacement has equivalent coverage.
- No dropping of tables or financial records.
- No second Mother Brain, gateway, catalogue, scheduler or reconciliation worker "to bridge the gap".
- No live-trading enablement as a side effect of any migration step.

## Per-capability port table

| Capability | Source line | Target module | Dependencies to satisfy | Tests to keep |
| --- | --- | --- | --- | --- |
| Provider catalogue + capabilities | phase 8 | `app/providers.py`, `app/capabilities.py` | none (pure data) | `test_phase8_live_readiness.py` |
| Connections, encryption, health, rotation | phase 8 | `app/connections.py`, `app/key_rotation.py` | `settings.token_encryption_key`, `users` table | `test_phase7_connections.py`, `test_key_rotation.py` |
| Funding refusals | phase 8 | `app/funding.py` | catalogue | `test_phase7_funding.py` |
| Reconciliation + scheduler | phase 8 | `app/reconcile.py`, `app/reconcile_scheduler.py` | order audit table, lifespan hook | `test_reconcile.py`, `test_phase7_*` |
| Live readiness gates | phase 8 | `app/live_readiness.py` | connections + capabilities + settings | `test_phase8_live_readiness.py` |
| Binance instrument filters | phase 8 | `app/binance_spot.py::SymbolRules` | none (pure) | `test_binance_filters.py` |
| Performance / detectors / diagnosis | phase 8 | `app/{performance,detection,diagnosis}.py` | order audit, ticks, trades | `test_phase8_intelligence.py` |
| Execution gateway + factory | phase 4 | `app/execution/` | must register every adapter, not the simulator alone | phase 4 execution tests |
| Governance / agent policy | phase 4 | `app/governance.py`, `app/agents_policy.py` | risk vocabulary must match `live_readiness` | phase 4 governance tests |
| Quant / RAG / LLM router | phase 4 | `app/quant/`, `app/rag/`, `app/llm/` | provider credentials for model checks | phase 4 quant tests |
| Alembic migrations | phase 4 | `backend/migrations/` | baseline for Phase 7/8 tables | new migration tests |
