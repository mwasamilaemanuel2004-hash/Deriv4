# PHASE 8.7 — Canonical Stage Tracker

**Branch:** `phase-8.7`  
**PR:** [#16](https://github.com/mwasamilaemanuel2004-hash/Deriv4/pull/16) — OPEN / DRAFT / NOT MERGED  
**Last source inspection:** 2027-01-01  
**Purpose:** one evidence-based view of Stages 0–10. This tracker records source state and acceptance evidence; it does not promote a capability because a file or test exists.

## Status rules

- **IMPLEMENTED** — code or documentation exists in the inspected branch.
- **TESTS_ADDED** — regression tests exist, but their execution on the current head is not established.
- **TESTED** — a test run is evidenced for the stated commit.
- **VERIFIED** — the complete acceptance gate has reproducible evidence, including external evidence where required.
- **PARTIAL** — some deliverables exist; one or more required gates remain open.
- **DATA_REQUIRED / BLOCKED / UNAVAILABLE / NOT_IMPLEMENTED** — use the exact reason in the row; never silently treat these as success.

**Latest exact-head CI evidence (run 53141776561, code HEAD `df8c2ce16eca8170272737a9780b5935a24435fa`):** Stage 7 dedicated job passed 62 tests (8 SEC + 5 ECB + 20 News API + 29 Mother Brain/system); Stage 8–10 focused job passed 12 tests (7 dataset provenance + 1 evaluation API + 4 Buddy); frontend lint, typecheck/build, bundle scan, PWA contract and tests passed; secret scan passed. Full backend compile, repository-wide Ruff lint, mypy, Bandit and pip-audit all passed. The full backend unit/integration test step was still running when this tracker update was prepared; Docker stack is gated behind that result.

## Stage overview

| Stage | Scope | Current state | Evidence in branch | Remaining acceptance gate |
|---|---|---|---|---|
| 0 | Consolidated plan and baseline reconciliation | IMPLEMENTED / OWNER REVIEW | `CONSOLIDATED_MASTER_PLAN.md`, `CAPABILITY_INVENTORY.md`, research/gap map | Owner confirms the integration baseline and resolves any discrepancies still visible in the tracker |
| 1 | Connections, provider catalogue, credentials, permissions and readiness foundation | IMPLEMENTED / HISTORICAL CI EVIDENCE | Stage 1–1.5 reports; single provider registry and account-scoped connection work | Re-run full suite on exact current head; verify external provider credentials and provider-side evidence separately |
| 2 | Reconciliation, schema and instrument state | COMPLETE — AGREED SCOPE | `STAGE2_REPORT.md` and the agreed Stage 2 delivery evidence | Complete for the scope already agreed. Do not reopen or expand this stage unless a concrete regression or newly approved requirement is found. |
| 3 | Risk profiles, readiness and intelligence integration | IMPLEMENTED / HISTORICAL CI EVIDENCE | Stage 3, 3.1 and 3.2 reports; account-bound approvals, profile API/UI and execution gating | Exact-head full CI; provider sandbox evidence remains DATA_REQUIRED; no live authority inferred |
| 4 | Connectivity & execution | PARTIAL | `STAGE4_PROGRESS.md`; scoped reconciliation, adapter resolution, provider-response validation and regression tests | Complete lifecycle/adversarial audit; exact-head CI; owner-provided sandbox evidence; MT5 isolated Windows worker and broker-demo evidence |
| 5 | Mother Brain authority | PARTIAL | `STAGE5_AUDIT.md`; singleton advisory endpoint, shared RiskDecision seam, risk-decision linkage, correlation trace and owner-scoped trace read | Trusted account/market/strategy context resolver; reuse exact account-bound RiskApproval; route validated TRADE only through existing gateway; test veto, stale data, kill switch, duplicate and cross-account paths |
| 6 | RAG, LLM & frontend | PARTIAL | `STAGE6_PROGRESS.md`; typed trace API and SystemPanel trace view/tests | ACL/provenance-safe RAG API/UI; model provider health, timeout/rate-limit/failover; market-first Home; frontend unit/E2E/build checks on exact head |
| 7 | News intelligence | PARTIAL / SEC + ECB ADAPTERS IMPLEMENTED / API TESTS_ADDED / DEPLOYMENT_DATA_REQUIRED | `STAGE7_PROGRESS.md`; bounded SEC EDGAR and official ECB RSS adapters; operator-only collection routes; existing pipeline/store; audit-backed freshness; correction linkage; Mother Brain assessment integration; dedicated CI now includes 8 SEC + 5 ECB adapter + 20 News API + 29 Mother Brain/system tests (62 total; exact-head job passed) | Real deployment fetches for SEC and ECB; additional crypto/exchange feeds; exact-head lint/full backend/stack CI; source health must stay unavailable until live fetch proof |
| 8 | Learning & evaluation | PARTIAL / DATASET PROVENANCE GATE IMPLEMENTED / 8 FOCUSED TESTS PASSED | `STAGE8_PROGRESS.md`; verified status, quality report, recomputed SHA-256, source/symbol/division lineage, and dataset retrieval/quality/timestamp evidence persisted with strategy evaluations and exposed by API; champion and drift workers reject invalid evidence | Connect actual trained model artifact hashes where artifacts are produced; complete evaluation→review→promotion/rollback→drift trace and verify with full backend suite |
| 9 | Platform builds | PARTIAL / PWA CONTRACT + FRONTEND BUILD VERIFIED | `STAGE9_PROGRESS.md`; PWA manifest/icon/offline-cache contract passed; frontend lint, typecheck/build, bundle-secret scan and UI tests passed | Browser installability audit on deployed HTTPS origin; platform-specific raster icons; reproducible signed Android/iOS/Windows/macOS artifacts and physical-device installation evidence |
| 10 | Buddy multi-domain skills | PARTIAL / DOMAIN CATALOGUE + API + UI TESTED | `STAGE10_PROGRESS.md`; canonical typed skill catalogue, runtime probes, route availability, approval boundaries, API exposure, frontend UI; 4 focused Buddy tests passed | Implement isolated action handlers for each enabled domain with scopes, audit, fault isolation and approval; betting remains BLOCKED pending jurisdiction/legal review |

## Stage 10 substage tracker

| Substage | Scope | Current state | Acceptance evidence |
|---|---|---|---|
| 10.1 | Extend existing skill catalogue, lifecycle, probes, permissions and isolation guard | PLANNED / EXISTING SUBSTRATE | Missing-module probe, enable/disable isolation, permission boundary and injected failure tests |
| 10.2 | Deterministic Buddy domain routing and skill selection | PLANNED / EXISTING ROUTER | Routing table and trace prove domains cannot cross into trading execution |
| 10.3 | Betting skill and separate bankroll | BLOCKED / JURISDICTION DATA REQUIRED | Legal/jurisdiction gate, separate data and bankroll, simulator tests; no claim that random games are predictable |
| 10.4 | E-commerce/dropshipping and connector reuse | PLANNED | Fake-provider contract tests; purchase/publish actions require explicit approval |
| 10.5 | Media/video skill | PLANNED / PROVIDER DATA REQUIRED | Honest UNAVAILABLE state when no generation provider is configured |
| 10.6 | Gaming/game-development skill | PLANNED | Sandboxed project build/test loop and fault containment |
| 10.7 | General research, coding, documents, automation and education skills | PLANNED | Per-skill tests, scoped permissions, bounded execution and audit |
| 10.8 | Buddy Skills UI | PLANNED | UI/API tests for installed, unavailable, disabled, permission, history and error states |
| 10.9 | Mother Brain and full regression | PLANNED | Mother Brain trace and Hard Risk veto unchanged; full suite green on exact head |

## Cross-stage blockers that must remain visible

1. **CI:** historical Stage 7, frontend and secret checks passed on `627433de45fd7f577fec257b8b408b176bb2cd5e`; later commits add ECB and Stages 8–10 work. Exact-head CI is pending. The earlier full backend lint findings are under cleanup; do not treat old green jobs as current verification.
2. **External provider proof:** catalogue presence, mock adapters and fixture tests do not prove provider authentication, accepted orders, fills or funding data.
3. **MT5:** Windows host, isolated per-connection worker and broker demo account are still required. MT4 is out of scope.
4. **Mother Brain:** traceability and singleton advisory evaluation do not yet prove trusted context or order-path authority.
5. **News/LLM:** source and model feeds must be configured and their responses measured; no synthetic feed/model success.
6. **Platform delivery:** source code, build, package, signing, installation and physical-device test are separate evidence states.
7. **Buddy:** no second registry or second Mother Brain; financial execution stays behind the existing gateway and Hard Risk veto. The new domain catalogue is descriptive/probe-backed; it does not claim that non-trading skills execute.
8. **Exact-head validation:** Stage 8 evidence gate, Stage 9 PWA contract check and Stage 10 catalogue/API/UI tests were committed after the last evidenced CI run; all are CI_PENDING until the new workflow run completes.

## Update protocol

For every stage increment, record: commit SHA, exact files changed, tests added, tests actually executed, CI run URL/status, external dependencies, unresolved blockers and next acceptance test. Update this tracker in the same branch after evidence is available. Do not mark a stage VERIFIED based on plans, code presence, mock-only tests or older CI.

**Repository safety:** keep PR #16 draft and unmerged; do not modify `main`, delete branches or activate live trading without explicit owner approval.
