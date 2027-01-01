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

**Current-head CI:** UNVERIFIED. PR #16 reports no completed CI run attached to head `68d1706f2e95100823057ea54267de85bac817da`. Earlier green runs are historical evidence only and do not prove this head.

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
| 7 | News intelligence | DATA_REQUIRED | `STAGE7_PROGRESS.md`; existing news/event contracts, pipeline, persistence and authenticated API; source registry is descriptive and no feed adapter is connected | Implement and verify an official source adapter, prove real feed access and freshness, preserve provenance/corrections, add fault/security/staleness tests and expose honest source health |
| 8 | Learning & evaluation | EXISTING ENGINE; INTEGRATION INCOMPLETE | Existing chronological splits, embargo/leakage checks, training lifecycle, replay, champion/challenger, drift observations and validation handlers; see source files in `backend/app/learning`, `backend/app/validation` and `backend/app/intelligence` | Integrate the existing components into a coherent data→evaluation→review→promotion/rollback→drift workflow; verify point-in-time data lineage, real-data gates, governance and Mother Brain feedback; exact-head CI |
| 9 | Platform builds | PLANNED / PARTIAL | `frontend/package.json` has build/test/lint/typecheck scripts; `frontend/public/manifest.webmanifest` exists but has an empty icon list | Complete PWA installability and asset checks; inspect supported Android/iOS/Windows/macOS packaging route; add reproducible builds, signing and device installation evidence. Do not claim native builds without artifacts. |
| 10 | Buddy multi-domain skills | PLANNED / PARTIAL | `ADDENDUM_BUDDY_SKILLS.md`; existing single trading-intelligence capability catalogue, deterministic Buddy router, entitlements and SuperAgentPanel | Extend existing registry and router; add domain-specific skill lifecycle, permission isolation, fault containment and Buddy Skills UI; implement and test each domain separately; betting remains BLOCKED until jurisdiction/legal requirements are supplied |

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

1. **CI:** no current-head green run is evidenced. Any code added after an earlier green run remains CI_UNVERIFIED until the current head is tested.
2. **External provider proof:** catalogue presence, mock adapters and fixture tests do not prove provider authentication, accepted orders, fills or funding data.
3. **MT5:** Windows host, isolated per-connection worker and broker demo account are still required. MT4 is out of scope.
4. **Mother Brain:** traceability and singleton advisory evaluation do not yet prove trusted context or order-path authority.
5. **News/LLM:** source and model feeds must be configured and their responses measured; no synthetic feed/model success.
6. **Platform delivery:** source code, build, package, signing, installation and physical-device test are separate evidence states.
7. **Buddy:** no second registry or second Mother Brain; financial execution stays behind the existing gateway and Hard Risk veto.

## Update protocol

For every stage increment, record: commit SHA, exact files changed, tests added, tests actually executed, CI run URL/status, external dependencies, unresolved blockers and next acceptance test. Update this tracker in the same branch after evidence is available. Do not mark a stage VERIFIED based on plans, code presence, mock-only tests or older CI.

**Repository safety:** keep PR #16 draft and unmerged; do not modify `main`, delete branches or activate live trading without explicit owner approval.
