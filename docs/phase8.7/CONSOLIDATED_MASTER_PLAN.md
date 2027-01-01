# Consolidated master plan — one list, everything in its place

Written 2026-12-30 after reading all three unique directives (the two "Super Advanced UI / Mother Brain" PDFs are
byte-identical, md5 `59687b5c…`, so there are three documents, not four), the Phase 8.5/8.6 audit, the four open PRs
and the branch trees.

This file exists because the owner's complaint was correct: work was being proposed in more than one place, and
different documents disagreed about what already exists. **Nothing new gets built until this list is agreed.** No new
branch, no new PR, no fifth opinion.

## 0. Canonical execution tracker

The single stage-by-stage status register is [`STAGE_TRACKER.md`](STAGE_TRACKER.md). Update it with exact commit, test and CI evidence whenever a stage changes. This master plan remains the scope and architecture source; the tracker is the current delivery-status source. If they disagree, record the discrepancy and reconcile it rather than silently choosing a status.

## 0. Rules this plan follows

1. One branch, one PR per stage. Not one PR per idea.
2. A capability is listed once. If it exists, the row says where — with a file path and a test count.
3. Status vocabulary is the project's: PLANNED, IMPLEMENTED, TESTED, VERIFIED, ACTIVE, DEGRADED, BLOCKED, FAILED,
   DISABLED, UNAVAILABLE, UNVERIFIED, STALE, DATA_REQUIRED, NOT_IMPLEMENTED.
4. Action vocabulary is the directive's: REUSE, FIX, EXTEND, INTEGRATE, OPTIMISE, CREATE, BLOCKED.
5. No merging, no deleting, no live activation without the owner's written word.

## 1. Facts that end the disagreements

| Question argued about | Verified answer | Command |
| --- | --- | --- |
| Do the branches share history? | **Yes.** `phase-7` and `phase-8` descend from `main` (`8203907`). `phase4-pr11-integration` diverged from `648fbfe`; main is 6 commits ahead of that base, Phase 4 is 122. | `git merge-base main <b>`, `git rev-list --left-right --count main...<b>` |
| Does Phase 8 contain Phase 4? | **No.** Phase 4: 301 `app/*.py`, 147 test files. Phase 8: 43 and 24. | `git ls-tree -r` |
| Is RAG missing everywhere? | **No.** Phase 4 has `backend/app/knowledge/{rag,embeddings,router}.py` and `tests/test_knowledge_arbitrage.py`. Line A has none. | `git ls-tree -r origin/phase4-pr11-integration \| grep knowledge/` |
| Does a single execution gateway exist? | **No, on neither line.** Phase 4's factory registers only `default_simulated_venue()`; Line A routes orders through signed adapters with no gateway object. | `factory.py` source |
| Which suite is green? | Phase 8: 229 passed / 2 skipped. Phase 4: 2682 passed / 5 skipped (isolated venv, valid Fernet key). | `pytest -q tests` on each |

Corrections I owe the record: the "unrelated roots" headline and the "RAG absent" row were both wrong. Both are fixed
in `docs/phase8.5/`.

## 2. Where every capability actually lives

Status is about the code as it exists today, not about ambition.

| # | Capability | Where it lives today | Status | Action | Stage |
| --- | --- | --- | --- | --- | --- |
| 1 | Mother Brain / desk orchestration | A: `agent_team.py`; B: `orchestration/`, `agents_policy.py` | IMPLEMENTED on both, two of them | INTEGRATE (one survives) | 5 |
| 2 | L0–L5 hierarchy, Buddy harness | B partial (`AgentsPanel`, policy runtime) | DEGRADED | EXTEND | 5 |
| 3 | Decision pipeline + Risk Guardian veto | A: `live_setup.py`, `live_readiness.py`; B: `governance.py` | IMPLEMENTED twice, unjoined | INTEGRATE | 5 |
| 4 | Execution gateway (single authority) | B: `app/execution/{gateway,live_gateway,factory}.py` (simulator only) | DEGRADED | EXTEND + INTEGRATE adapters from A | 4 |
| 5 | Signed venue adapters | A: `binance_spot`, `bybit`, `okx`, `kraken`, `oanda`, `mt5_bridge`, `deriv` | TESTED (fake venues) | INTEGRATE behind #4 | 4 |
| 6 | Instrument filters / pre-trade checks | A: `binance_spot.SymbolRules`, `check_order` | TESTED | EXTEND to bybit/okx/kraken/oanda | 4 |
| 7 | Provider catalogue (35) + capability matrix (16) | A: `providers.py`, `capabilities.py` | TESTED, **zero VERIFIED** | INTEGRATE into B | 1 |
| 8 | Connections, encrypted credentials, health, rotation | A: `connections.py`, `key_rotation.py` | TESTED | INTEGRATE into B | 1 |
| 9 | Permission scopes + funding refusals | A: `connections.py`, `funding.py` | TESTED | INTEGRATE | 1 |
| 10 | Reconciliation + scheduler | A: `reconcile.py`, `reconcile_scheduler.py`; B: inside execution/api | TESTED (A) | INTEGRATE, keep A's scheduler | 2 |
| 11 | Live readiness gates (22) | A: `live_readiness.py` | TESTED | INTEGRATE + wire to B's capital | 3 |
| 12 | Performance statistics / detectors / diagnosis | A: `performance.py`, `detection.py`, `diagnosis.py` | TESTED | INTEGRATE | 3 |
| 13 | Quant engine (regimes, vol, portfolio) | B: `app/quant/` | TESTED (in B's suite) | REUSE | — |
| 14 | RAG / knowledge | B: `app/knowledge/` | IMPLEMENTED, no API route, no panel | EXTEND (API + UI) | 6 |
| 15 | LLM router | B: `app/llm_router.py` | IMPLEMENTED, no provider response verified | EXTEND + VERIFY | 6 |
| 16 | News / sentiment | B: news API + `ResearchPanel` | IMPLEMENTED, feeds disconnected, no panel | EXTEND | 7 |
| 17 | Backtesting / walk-forward | A: `backtest.py`; B: `backtesting/`, `ValidationPanel` | IMPLEMENTED | REUSE | — |
| 18 | Learning / drift / champion-challenger | B: intelligence + governance endpoints | IMPLEMENTED, unproven | EXTEND | 8 |
| 19 | Frontend workspace | B: 14 panels; A: 5 components | B broader; A stronger API client | INTEGRATE A's client into B | 6 |
| 20 | Market-first Home, nav, bonus UX (UI directive) | neither | NOT_IMPLEMENTED | CREATE (in B's frontend) | 6 |
| 21 | PWA / Android / desktop | both, source only | IMPLEMENTED, no device test | VERIFY builds | 9 |
| 22 | Schema migrations | B: alembic; A: `create_all` + `ensure_schema_upgrades` | B stronger | INTEGRATE with baseline migration | 2 |
| 23 | Betting domain (phase 8.7 addendum) | nowhere | NOT_IMPLEMENTED | CREATE — separate bankroll, legality gate (**BLOCKED** until jurisdictions are stated) | 10.3 |
| 26 | Buddy skill registry | B: `super_agent/catalog.py` (capabilities + probes) | IMPLEMENTED for trading capabilities | EXTEND — skills beside capabilities, one registry | 10.1 |
| 27 | Buddy domain routing | B: `super_agent/buddy.py` (8 trading intents) | IMPLEMENTED, single-domain | EXTEND — add domains, keep deterministic | 10.2 |
| 28 | Skill isolation guard | patterns in `orchestration/delegation.py` | NOT_IMPLEMENTED | CREATE | 10.2 |
| 29 | E-commerce / media / gaming domains | none | NOT_IMPLEMENTED | CREATE | 10.4–10.6 |
| 30 | Buddy Skills panel | B: `SuperAgentPanel.tsx` | IMPLEMENTED for objectives | CREATE panel, REUSE API client | 10.8 |
| 24 | Provider sandbox verification | nowhere | DATA_REQUIRED | needs owner credentials | gated |
| 25 | Live trading | nowhere | BLOCKED | owner authorisation only | gated |

## 3. The one order of work

Stages are sequential. Each ends with a green run on the integration branch and a report — no stage is "done" because
files exist.

| Stage | Scope | Gate to pass |
| --- | --- | --- |
| 0 | This plan, the corrections, the inventory refresh | Owner reads and approves the base (Option A) |
| 1 | Port #7, #8, #9 from Line A into a `phase-8.7` branch off `phase4-pr11-integration`, with `test_phase7_connections.py` + `test_phase8_live_readiness.py` alongside | Both suites green together |
| 2 | Port #10, #22: one reconciliation path, alembic baseline for the ported tables | Migration up/down on a DB copy |
| 3 | Port #11, #12: readiness gates and intelligence endpoints behind B's routers | Route inventory shows one `/intelligence`, one readiness route |
| 4 | #4/#5/#6: put Line A's adapters behind B's gateway; kill the simulator-only factory | One demo order through the gateway against a fake venue, with idempotency test |
| 5 | #1/#2/#3: one Mother Brain, one risk veto, Buddy harness extended from B | Decision trace test: veto cannot be bypassed |
| 6 | #14/#15/#19/#20: RAG route + panel, LLM router health from real responses, A's API client into B, market-first Home | UI/API matrix complete, no fake green |
| 7 | #16: news feeds or honest "no feed" state | Stale/unavailable states shown, never invented |
| 8 | #18: learning loop with point-in-time evidence and rollback | Replay test, no look-ahead |
| 9 | #21: build and install evidence per platform | Source / build / package / install / device reported separately |
| 10 | Buddy multi-domain skills: registry extension, domain routing, betting / e-commerce / media / gaming / general skills, Buddy Skills UI — see `ADDENDUM_BUDDY_SKILLS.md` | per-skill tests, isolation fault injection, Mother Brain regression |
| — | #23 betting, #24 sandbox, #25 live | Each behind its own gate and owner decision |

Stage 10 details, and the classification of all 15 addendum requirements, are in `ADDENDUM_BUDDY_SKILLS.md`. The
short version: the skill substrate already exists (`super_agent/catalog.py` + `buddy.py` on the Phase 4 line), so the
work is EXTEND on the registry and Buddy routing, CREATE for the four new domains and the isolation guard. Nothing in
stage 10 touches the trading execution path.

## 4. Work that must not be redone

So nobody re-implements what already exists and passes:

- Phase 7: connection health, credential rotation, reconciliation + scheduler, funding refusals, MT5 heartbeat,
  key rotation — 181 tests at the time, still green inside the 229.
- Phase 8: performance metrics, detectors, incident diagnosis, capability matrix, live readiness, Binance filters —
  51 tests of the 229.
- Phase 4: 2682 tests covering its architecture. Any port must keep them green, not replace them.

If a future session proposes building any of these again, this list is the answer.

## 5. Decisions only the owner can make

1. **Base = Option A (Phase 4) ?** My recommendation, and the audit's. Until answered, Stage 1 does not start.
2. **Sandbox credentials** for one exchange (Binance testnet is cheapest) so `DATA_REQUIRED` can become VERIFIED.
3. **Betting domain**: legality, age, jurisdiction and whether it ships at all. It cannot share trading capital.
4. **What happens to PR #12, #13, #14, #15**: my proposal — #12 closed as superseded, #13 and #14 kept as the
   evidence of Phase 7/8 work (already green), #15 becomes the plan of record for this branch. No PR is merged.

## 6. The single sentence this plan protects

One Mother Brain, one gateway, one catalogue, one scheduler, one risk veto — and every claim about them backed by a
file path and a green test.

---

## Authoritative state, 2026-12-30 (`phase-8.7` @ `8f2b357` + stage 1.4 work)

This section supersedes any earlier stage list that still describes stage 1, 1.2 or 1.3 as future work.

| Stage | Scope | State | Evidence |
| --- | --- | --- | --- |
| 1 | one provider catalogue, one capability registry, honest provider matrix | **COMPLETE** | commit `da56e26`, CI green `57e9c53` |
| 1.2 | connection health, credential rotation, instrument filters | **COMPLETE** | `ad4c577`, CI green; 30 tests |
| 1.3 | live capability ladder, activation, no hardcoded invariants | **COMPLETE** | `8f94413`, CI green; 21 tests |
| 1.4 | per-account credential provider (with ambiguity rejection), Binance signed client, withdrawal prohibition, honest connection-method report | **COMPLETE (code + fixtures)** | `fbc4a3f` CI green; 28 tests in `tests/test_stage1_4_credentials.py` |
| 1.5 | gateway user/account context, per-account adapter routing, order connection refs | **COMPLETE (code + tests)** | `STAGE1_5_REPORT.md`; 17 tests | 
| 2 | persistent instrument rules, balance sync, one reconciliation path on the existing scheduler | **PARTIAL — code + fixtures** | `STAGE2_REPORT.md`; 15 tests |
| 3 | per-account and per-strategy risk, autonomous live execution, incidents | blocked on 1.4 evidence | — |
| 4 | universal connectivity: OAuth, WebSocket, FIX, MT4/MT5, cTrader, browser, MCP, funding | not started | — |
| 5 | multi-provider model routing, RAG, advanced quant | partial (`app/llm`) | — |
| 6 | market-first UI, diagnostics | partial | — |
| 7 | Buddy autonomous operations | partial (`super_agent`) | — |
| 8 | full-system verification, sandbox and controlled live verification | not started | — |

### Acceptance criteria for stage 1.4

1. A live adapter is built from the account owner's encrypted credential, never from process settings. — met, tested
   (two adapters carry two different keys against a signature-verifying fake venue).
2. A read-only credential cannot produce a trading adapter. — met, tested.
3. Submit, status, cancel and fills are implemented against the real Binance contract shape, with errors classified. —
   met, tested against a fake that recomputes the HMAC.
4. A submission with no order id is an unknown outcome, never a success. — met, tested.
5. Withdrawal is refused server-side through every vocabulary, and deposit/history are not caught by the guard. — met.
6. `LIVE_TRADING_ENABLED=true` and `MOTHER_BRAIN_LIVE_ROUTING=true` are the deployment defaults. — met in
   `.env.example` and `docker-compose.yml`; the Python default stays `False` so a deployment without the variable is
   still safe, and this is reported rather than hidden.
7. No capability claim is made without provider evidence. — met: `claims=()` everywhere, `providers_with_verified_capability == []`.

### The single remaining blocker to real orders

`ExecutionGateway.execute` builds orders from an `OrderIntent` and routes to adapters registered at process scope; it
does not yet carry `user_id` down to `providers.build_live_adapter`. Wiring that one call is the next task, and it is
deliberately not faked here: an adapter without its owner's credential must not exist.

### Stage 1.4 closing state

Delivered: `app/execution/credentials.py` (explicit account selection, `ambiguous_account` refusal), `app/execution/providers/`
(Binance spot submit/status/cancel/fills/account, per-account adapters), `app/security/withdrawal.py`,
`provider_matrix.connection_methods()`, deployment defaults set to `LIVE_TRADING_ENABLED=true` /
`MOTHER_BRAIN_LIVE_ROUTING=true`.

Not delivered, and not claimed: gateway user-context wiring, sandbox provider evidence, per-account risk profiles,
leverage limits inside RiskGuardian, MT5 bridge, local connector, browser/desktop automation, MCP client.

**Stage 1.4 continuation is closed by stage 1.5:** `ExecutionGateway.submit` now requires an account context for live
intents, routes through that account's own adapter, and persists `connection_id` / `connection_label` /
`connection_method` on the order (migration 0027). The Binance sandbox lifecycle remains `DATA_REQUIRED` until a testnet
key pair is supplied.

**Next: stage 2** — persistent instrument snapshots with TTL, account-state synchronisation, and one reconciliation path
on the existing scheduler. Stage 2 does not create a second scheduler, registry or reconciliation engine.

### Stage 2 closing state

Persisted instrument rules, provenance-stamped balance sync, and one account-scoped reconciliation path registered as
`execution.reconciliation` on the existing worker registry. Not done: expiry-only order refusal, execution/fee
persistence during capture, derivative positions, Mother Brain consumption of reconciliation state.

**Next: stage 3** — per-account and per-strategy risk profiles inside `RiskGuardian`, persisted and versioned.

### Stage 3 closing state

Risk profiles persist per user, account, strategy and account+strategy with append-only versions and a deterministic
"stricter wins" merge. `evaluate_order` is the gate: it reads Stage 2 instrument expiry and reconciliation state, calls the
existing RiskGuardian, and issues an approval bound to one order for 60 seconds. Not done: management API/UI, live
gateway wired with `require_approval=True`, net pending exposure, spread limits.

**Next: stage 4** after the two wiring gaps above are closed.

### Stage 3.1 closing state

Live approval enforcement is now server-side: the process gateway is built with `require_approval=True`, the API issues
approvals through `evaluate_order`, and submission revalidates snapshot freshness, instrument rule expiry and
reconciliation state before atomically claiming the approval. Profiles have a management API with ownership, audit and
hard-limit protection, plus a Risk Management panel. Exposure counts fills once and states its uncertainty.

Still open: provider verification (no credentials), net exposure across sides, spread/slippage limits (DATA_REQUIRED).
**Next: stage 4** (universal connectivity).



---

## 7. Latest stage handoff — 2027-01-01 (supersedes earlier stage-status tables)

| Stage | Current state | Evidence-based close condition |
|---|---|---|
| 1–3.2 | COMPLETE for the accepted code scope; retain each report's provider/data caveats | Do not reopen or rebuild; preserve their APIs, migrations and tests |
| 4 — universal connectivity and account-scoped execution safety | **PARTIAL / IMPLEMENTED + TESTS_ADDED / CI_UNVERIFIED** | Exact-head full CI; provider matrix remains honest for OAuth2, FIX, MCP, browser, cTrader and provider-specific routes; sandbox credentials and MT5 Windows host/demo evidence remain DATA_REQUIRED |
| 5 — Mother Brain and agent authority | **IN_PROGRESS / PARTIAL** | Trusted context resolver, same account-bound RiskApproval on the order path, one L0 decision trace, gateway-only submission, full veto/fault tests |
| 6 — RAG, LLM routing and market-first UI | PLANNED / PARTIAL substrate exists | RAG provenance/ACL tests, real provider response health and failover, grounded model routing, UI/API contract |
| 7 — news feed ingestion | PARTIAL / DATA_REQUIRED | Authenticated official news/calendar feeds; unavailable/stale states must block or dampen explicitly |
| 8 — learning and evaluation loop | PARTIAL / PLANNED | Point-in-time replay, leakage prevention, candidate/champion rollback and drift tests |
| 9 — platform build/install | PARTIAL / PLANNED | Separate source/build/package/install/device evidence for Android, iOS, desktop and web |
| 10 — Buddy multi-domain skills | PARTIAL / PLANNED | Extend the existing registry only; per-skill permissions, isolation/fault injection and Mother Brain regression |

### Stage 4 implementation increments since the previous table
- Account-scoped reconciliation and refresh; ambiguous submit/cancel states; malformed fills and provider failures become visible discrepancies.
- Provider status/cancel responses are validated against the exact persisted provider order; NaN/infinity are rejected in fills, statuses, positions and balances.
- Objective-driven coordination selects the existing market, quant, risk and backtesting supervisor chains; tasks share a durable correlation ID and are owner-scoped.
- Existing AgentsPanel exposes the coordinated review and owner-scoped trace.
- Exact-head CI has not been obtained. The latest available CI run is stale and failed backend lint before type/security/dependency/backend-test/Docker jobs. No new run is attached to the latest connector-authored head.

### Stage 5 implementation increments since the previous table
- Mother Brain can reuse the exact authoritative RiskDecision supplied by the existing Risk Gate; no second guardian evaluation occurs when that object is present.
- The persisted Risk Gate decision ID can travel in the Mother Brain decision trace.
- The existing /mother-brain/evaluate endpoint now uses the one process-wide Mother Brain singleton. Caller policy fields cannot construct or weaken the process Risk Guardian, and the response explicitly marks caller-supplied context as advisory.
- Still not implemented: trusted market/strategy/news context resolution and Mother Brain routing into the existing ExecutionGateway. The current endpoint remains read-only. No agent or LLM can bypass Hard Risk or submit directly.

**Governance:** PR #16 remains draft/open/unmerged. Temporary verification PR #17 was closed without merge. main remains untouched. Do not mark Stage 4 or Stage 5 VERIFIED until exact-head CI and the stated evidence gates pass.


## SA Grade continuation log — 2027-01-01 (latest verified source state)

### Stage 4 — provider and coordination hardening
- `4cf33bd`: include the registered backtesting supervisor in objective decomposition; previously it could appear in the selected list but was omitted from generated plans.
- `440cb5e`: validate status/cancel responses against the exact persisted provider order ID and validate provider quantities before state transitions.
- `440cb5e`: provider position-read exceptions become critical reconciliation discrepancies rather than empty portfolios.
- `5bffc8b` and `c27be1f`: add regression coverage for foreign order responses and position-read failures.
- `2dbdd99`: latest recorded branch head before the Mother Brain trace increment. Full CI remains unverified on the exact tip.

### Stage 5 — Mother Brain trace and authority
- `154ecb0`: add a durable per-evaluation correlation ID to the existing Mother Brain advisory endpoint, existing risk-assessment JSON and actor-attributed audit record.
- `154ecb0`: add owner-scoped read-only trace retrieval with strict ID validation and bounded lookup.
- `e24a39d`: add regression tests for trace retrieval, cross-user isolation and malformed IDs.
- This is an observability increment only. It does not satisfy trusted context resolution or connect Mother Brain to the order gateway. Mother Brain remains advisory/read-only.

### Remaining stage gates — do not mark complete without evidence

| Stage | Current state | Next concrete closure work |
|---|---|---|
| 4 — connectivity/execution safety | PARTIAL / CI_UNVERIFIED / DATA_REQUIRED | Exact-head full CI, provider-specific sandbox evidence, MT5 Windows demo host, remaining adapters and external authentication evidence |
| 5 — Mother Brain authority | PARTIAL / IMPLEMENTED + TESTS_ADDED / CI_UNVERIFIED | Trusted account-scoped context resolver; pass exact RiskApproval and record ID; one L0 trace; gateway-only route; veto, stale-data, duplicate and cross-account tests |
| 6 — RAG/LLM/UI | PARTIAL | ACL/provenance-safe RAG; configured provider health/failover; frontend E2E and API contract checks |
| 7 — news | PARTIAL / DATA_REQUIRED | Official authenticated feeds, timestamp/point-in-time handling, source failure and stale-news tests |
| 8 — learning/evaluation | PARTIAL / PLANNED | Point-in-time replay, leakage/overfit controls, champion/challenger promotion gates, rollback and drift fault tests |
| 9 — platform packaging | PARTIAL / PLANNED | Reproducible Android/iOS/web/desktop builds, signing, install and physical-device evidence |
| 10 — Buddy skills | PARTIAL / PLANNED | Extend the existing registry, not duplicate it; least-privilege per skill, sandboxing, timeouts, fault isolation, approval and Mother Brain regression |

**Current governance:** PR #16 remains open/draft/unmerged. No changes to `main`. Exact-head CI has not been observed for the latest connector-authored commits. Tests are added but not claimed as passed. External provider and physical-device evidence remains DATA_REQUIRED.


### Stage 6 — UI trace visibility increment
- `cf7f81f` adds a typed API client for the owner-scoped Mother Brain trace.
- `3ff9e69` adds the trace lookup and explicit provenance/authority display to the existing SystemPanel.
- `29c5690` adds frontend regression tests for trace rendering and malformed correlation IDs.
- `e048ea0` records the Stage 6 gate and limitations in `STAGE6_PROGRESS.md`.
- Stage 6 remains PARTIAL: no fresh frontend test/typecheck/build evidence, no RAG ACL/provenance gate, no real LLM provider failover evidence, and no browser E2E.
