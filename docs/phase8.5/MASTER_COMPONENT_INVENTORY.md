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

## Panels per line

| Line | Dedicated frontend panels |
| --- | --- |
| Phase 4 | AdminPanel, AgentsPanel, AppearancePanel, CapitalPanel, ConnectionsPanel, ExecutionPanel, IntelligencePanel, OperationsPanel, ResearchPanel, SecurityPanel, StocksPanel, SuperAgentPanel, SystemPanel, ValidationPanel |
| Phase 7/8 | ConnectionsPanel, Dashboard, InstallManager, PlatformPanel |
