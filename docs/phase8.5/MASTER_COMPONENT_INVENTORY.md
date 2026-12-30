# Master component inventory (corrected)

Presence per branch, read from git trees. `yes` = at least one file of that component exists on that branch.
RAG was reported absent in the first version; that was a marker error (`app/knowledge/` was not in the pattern
list). Phase 4 has `backend/app/knowledge/{rag,embeddings,router}.py` plus tests.

| Component | main | p7-universal-connectivity | p8-trading-intelligence | phase3-quantum-integration | phase4-research-validation | phase4b-quant-research | phase4-coinbase-marketdata | phase4-master-reconciliation | phase4-pr11-integration |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Mother Brain / desk reviewers | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Quant engine | — | — | — | — | — | yes | — | yes | yes |
| RAG / knowledge | — | — | — | — | — | — | — | yes | yes |
| LLM router | — | — | — | — | — | — | — | yes | yes |
| Execution path | yes | yes | yes | — | yes | yes | yes | yes | yes |
| Execution gateway object | — | — | — | — | — | — | — | yes | yes |
| Provider catalogue | — | yes | yes | — | — | — | — | — | — |
| Connections / credentials | — | yes | yes | — | — | — | — | — | — |
| Reconciliation | — | yes | yes | — | — | — | — | — | — |
| Reconcile scheduler | — | yes | yes | — | — | — | — | — | — |
| Intelligence API (phase 8) | — | — | yes | — | — | — | — | — | — |
| Intelligence engine (phase 4) | — | — | — | — | yes | yes | yes | yes | yes |
| Governance | — | — | — | — | yes | yes | yes | yes | yes |
| Agent policy | — | — | — | — | — | — | — | yes | yes |
| Alembic migrations | — | — | — | yes | yes | yes | yes | yes | yes |
| Native / terminal shell | — | — | — | — | — | — | — | yes | yes |
| Frontend panels | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| PWA | — | yes | yes | — | — | — | — | yes | yes |
| Android | — | — | — | — | — | — | — | — | — |
| Desktop | — | yes | yes | — | — | — | — | — | — |

## Buddy and skill infrastructure (authoritative, measured)

| Component | Path | Line | Reality |
| --- | --- | --- | --- |
| Capability catalogue + probes | `backend/app/super_agent/catalog.py` | Phase 4 | 12 `Capability` values, `AgentMode` bundles, per-capability status with an import probe, `FINANCIAL_PERMISSIONS` fenced |
| Buddy routing | `backend/app/super_agent/buddy.py` | Phase 4 | deterministic `classify_request` / `route_request`, 8 trading intents, `Route.requires_approval` + `limitations` |
| Objectives / planning / entitlements | `backend/app/super_agent/{objectives,planning,entitlements,feasibility,bots,quantum_claims}.py` | Phase 4 | bounded task lifecycle |
| Mother Brain / Risk Guardian | `backend/app/orchestration/{mother_brain,risk_guardian,supervisor,delegation,agent_policy,agent_runtime}.py` | Phase 4 | L0 orchestration + veto |
| Connector framework | `backend/app/markets/connectors.py`, `scripts/report_connector_coverage.py` | Phase 4 | with a coverage report |
| Skill registry for non-trading domains | — | none | **does not exist** anywhere |
| Aviator / betting, e-commerce, media, gaming skills | — | none | **do not exist** anywhere |

## Panels per line

| Line | Dedicated frontend panels |
| --- | --- |
| Phase 4 | AdminPanel, AgentsPanel, AppearancePanel, CapitalPanel, ConnectionsPanel, ExecutionPanel, IntelligencePanel, OperationsPanel, ResearchPanel, SecurityPanel, StocksPanel, SuperAgentPanel, SystemPanel, ValidationPanel |
| Phase 7/8 | ConnectionsPanel, Dashboard, InstallManager, PlatformPanel |
