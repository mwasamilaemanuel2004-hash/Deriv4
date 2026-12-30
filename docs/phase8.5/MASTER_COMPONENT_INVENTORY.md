# Master component inventory

Presence of each component per branch, read from the git tree. `yes` means at least one file of that component
exists on that branch; it says nothing about whether it works (see the evidence file).

| Component | main | phase3 | phase4 research | phase4b quant | phase4 coinbase | phase4 master | phase4 pr11 | phase7 | phase8 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Mother Brain / desk reviewers | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Quant engine | — | — | — | yes | — | yes | yes | — | — |
| RAG | — | — | — | — | — | — | — | — | — |
| LLM router | — | — | — | — | — | yes | yes | — | — |
| Execution path | yes | — | yes | yes | yes | yes | yes | yes | yes |
| Execution gateway (module) | — | — | — | — | — | yes | yes | — | — |
| Provider catalogue | — | — | — | — | — | — | — | yes | yes |
| Connections / credentials | — | — | — | — | — | — | — | yes | yes |
| Reconciliation | — | — | — | — | — | — | — | yes | yes |
| Reconcile scheduler | — | — | — | — | — | — | — | yes | yes |
| Intelligence API (phase 8) | — | — | — | — | — | — | — | — | yes |
| Intelligence engine (phase 4) | — | — | yes | yes | yes | yes | yes | — | — |
| Governance | — | — | yes | yes | yes | yes | yes | — | — |
| Agent policy | — | — | — | — | — | yes | yes | — | — |
| Alembic migrations | — | yes | yes | yes | yes | yes | yes | — | — |
| Native / terminal shell | — | — | — | — | — | yes | yes | — | — |
| Frontend connections panel | — | — | — | — | — | yes | yes | yes | yes |
| PWA | — | — | — | — | — | yes | yes | yes | yes |
| Android | — | — | — | — | — | — | — | — | — |
| Desktop (Tauri) | — | — | — | — | — | — | — | yes | yes |

## What this means per line

| Line | Authoritative for | Not present there |
| --- | --- | --- |
| `main` + `phase-7` + `phase-8` | Deriv desk, provider catalogue + connections, encrypted credentials, health/rotation, funding refusals, reconciliation scheduler, key rotation, performance/detection/diagnosis, capability matrix, per-account live readiness, Binance instrument filters | `app/execution/` gateway module, `app/api/*` routers, governance, agents policy, alembic migrations, native shells |
| `phase4-pr11-integration` | Modular API surface, execution gateway + live gateway + factory, governance, agent policy, quant/rag/llm modules, alembic migrations, native shell | Provider catalogue, connection/credential model, Phase 7 health/funding/key-rotation, Phase 8 intelligence endpoints |
