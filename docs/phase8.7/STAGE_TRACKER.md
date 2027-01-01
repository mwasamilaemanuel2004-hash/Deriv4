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

**Latest CI evidence:** On source commit `627433de45fd7f577fec257b8b408b176bb2cd5e`, Stage 7 dedicated job passed compile, Ruff, 8 SEC adapter tests, 18 News API tests and 29 Mother Brain/system API tests; frontend quality/tests and secret scan also passed. Full backend job still fails at repository-wide Ruff lint (38 findings in existing non-Stage-7 files), so type-check, Bandit, dependency audit and full backend tests do not run; Docker stack job is skipped. Recheck after each new commit.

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
| 7 | News intelligence | PARTIAL / SEC_ADAPTER_IMPLEMENTED / CORRECTION_LINKAGE_IMPLEMENTED / MOTHER_BRAIN_NEWS_INTEGRATED / SOURCE_HEALTH_API_UI_IMPLEMENTED / TARGETED_CI_VERIFIED / DATA_REQUIRED | `STAGE7_PROGRESS.md`; bounded SEC adapter, operator-only collection route, existing pipeline/store, audit-backed source freshness, correction supersession, persisted news assessment in Mother Brain and System Panel health display; 8 adapter + 18 News API + 29 Mother Brain/system API tests pass; frontend quality/tests and secret scan pass | Real deployment fetch with configured CIK/User-Agent; macro/FX, crypto and exchange feeds; stale-feed/rate-limit boundary tests; clear 38 repository-wide Ruff findings and complete full backend/stack CI |
| 8 | Learning & evaluation | PARTIAL / PROVENANCE GATE IMPLEMENTED / TESTS_ADDED | `STAGE8_PROGRESS.md`; existing learning engine plus worker-side verified dataset/hash/source/symbol/division gate for champion and drift; focused regression tests added | Run exact-head tests; connect actual trained artifact hashes where produced; complete evaluation→review→promotion/rollback→drift trace and full CI |
| 9 | Platform builds | PARTIAL / PWA CONTRACT CHECK IMPLEMENTED / CI_PENDING | `STAGE9_PROGRESS.md`; PWA identity, SVG icon, offline shell and new deterministic manifest/icon/API-cache contract script wired into frontend CI | Run exact-head PWA check; browser installability audit; platform icon variants; reproducible signed Android/iOS/Windows/macOS artifacts and physical-device installation evidence |
| 10 | Buddy multi-domain skills | PLANNED / PARTIAL | `STAGE10_PROGRESS.md`; existing catalogue/router extended with explicit deterministic domain classification and honest `skill_status`; regression tests added | Extend one catalogue with typed skill lifecycle/probes; implement bounded domain skills; fault isolation and approval scopes; Buddy Skills UI; test each domain; betting remains BLOCKED pending jurisdiction/legal gate |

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

1. **CI:** Stage 7's dedicated job, frontend checks and secret scan passed on source commit `627433de45fd7f577fec257b8b408b176bb2cd5e`; full backend CI remains blocked by 38 repository-wide Ruff findings outside Stage 7. Any later code commit remains CI_UNVERIFIED until retested.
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
