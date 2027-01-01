# Stage 5 — Mother Brain and agent authority audit

**State:** `DEGRADED / INTEGRATION_REQUIRED` — not closed.  
**Scope:** #1/#2/#3 from the consolidated master plan. This is a source-level audit, not a claim that the Mother Brain controls execution.

## What exists

| Capability | Current implementation | Evidence-based state |
|---|---|---|
| Mother Brain decision contract | `backend/app/orchestration/mother_brain.py` | IMPLEMENTED; deterministic pipeline and veto invariants |
| Mother Brain API | `POST /api/system/mother-brain/evaluate` in `backend/app/api/system.py` | TESTED/read-only |
| Hard Risk authority | `backend/app/orchestration/risk_guardian.py` | IMPLEMENTED; used by Mother Brain and execution gateway |
| Agent policy | `backend/app/orchestration/agent_policy.py` | TESTED; agents cannot receive execution permission |
| Agent runtime | `backend/app/orchestration/agent_runtime.py` and `api/agents_runtime.py` | TESTED; proposal-only, audited and bounded |
| Buddy domain routing | `backend/app/super_agent/buddy.py` | IMPLEMENTED; deterministic trading-intent routing |
| Capability catalogue | `backend/app/super_agent/catalog.py` | IMPLEMENTED; capability probes and opt-in mode |
| Trade-review helpers | `backend/app/agent_team.py` | IMPLEMENTED; subordinate review helper, not a second L0 authority |

## Gaps that prevent Stage 5 closure

1. **Mother Brain is not on the order path.** The current endpoint constructs `ExecutionPolicy(gateway_enabled=False)` and is explicitly read-only. `mother_brain_live_routing` is reported by the system endpoint/factory but does not itself connect the Mother Brain decision to `ExecutionGateway.submit`.
2. **The decision context is caller-supplied.** The endpoint accepts data-quality, intelligence, strategy and risk fields in its request. It does not yet resolve these from trusted provider snapshots, the existing intelligence pipeline, and the selected account.
3. **Risk is not one shared decision instance.** The same `RiskGuardian` implementation is reused, but the Mother Brain endpoint constructs it from request policy values while the execution gateway has its own configured guardian. These decisions are not yet composed as one auditable authority.
4. **Buddy remains a trading-domain router.** The existing catalogue is useful and must be extended, not duplicated. Skill isolation/fault containment and non-trading domains remain Stage 10 work.
5. **The legacy trade-review helper is not the L0.** Keep `agent_team.py` only as a specialist/review capability under the Mother Brain; do not create another orchestration root or duplicate its registry.

## Required implementation sequence

1. Define a trusted `MotherBrainContext` resolver from the same account-scoped provider data, quote provenance, market intelligence, strategy evidence and risk profile used by the gateway.
2. Make the Mother Brain the single decision orchestrator, but preserve the gateway as the only order-submission authority.
3. Compose one final Hard Risk veto. Do not call a second independently configured guardian that can disagree or be weakened by request-supplied limits.
4. Route only a Mother Brain `TRADE` decision to the existing gateway; `WAIT/REDUCE/EXIT/PAUSE/BLOCK/SWITCH/EMERGENCY` must have explicit, tested handling and may never bypass Hard Risk.
5. Keep Buddy/agents proposal-only unless a separately granted, auditable permission is confirmed; no agent may call a broker directly.
6. Add end-to-end tests proving: veto cannot be bypassed, missing/stale data blocks, user/account/connection scope is preserved, and no alternate route submits an order.

## Acceptance

Stage 5 is not complete until the decision trace proves one L0 authority and one final Hard Risk veto across Mother Brain, Buddy, agents and the gateway, with the full suite green on the exact integration head. No live authority is granted by a historical accuracy score or by this audit.


## Stage 5 handoff — current gate and implementation sequence (2027-01-01)

Stage 5 remains `DEGRADED / INTEGRATION_REQUIRED`; the audit above remains authoritative. Stage 4 has additional account-scope, provider-response and coordination hardening, but its exact-head CI is still unverified. Do not treat the Stage 4 external provider requirements as satisfied.

The Stage 5 implementation must use this order:
1. Build a trusted context resolver from provider/account-scoped snapshots, instrument freshness, the existing market intelligence output, strategy evidence and the effective risk profile. Caller-supplied confidence/equity/data flags are not trusted authority.
2. Reuse the existing account-bound `RiskApproval` / Risk Guardian result as the final veto. Do not instantiate a weaker second risk configuration or allow research/news/LLM confidence to override it.
3. Add a decision trace linking Mother Brain stages, selected agents, provenance, risk decision ID, account/connection/environment and final gateway outcome.
4. Route only a validated `TRADE` intent through the existing `ExecutionGateway`; all other commands must have explicit semantics and tests. The gateway remains the only component that can submit orders.
5. Test missing/stale data, provider disconnect, market gaps, news shocks, strategy disagreement, stale risk profile, kill switch, duplicate intent, cross-account attempts and provider timeout. Keep live routing disabled until the provider-specific gates pass.

No Stage 5 live authority is enabled by this handoff. The current `/mother-brain/evaluate` endpoint remains advisory/read-only and accepts caller-supplied context; it must not be represented as a trusted execution decision.


### Stage 5 implementation started — single-risk-decision seam

- `d1c10c1` — `BrainContext` can now receive an already-evaluated authoritative `RiskDecision`. Mother Brain reuses that exact object for the Hard Risk stage and does not instantiate/evaluate a second guardian when the decision is supplied.
- `76c2055` — tests assert both approved and vetoed account-bound risk decisions are reused unchanged, and fail if Mother Brain attempts a second risk evaluation.

This closes only the duplicate-risk-evaluation seam. It does **not** yet put Mother Brain on the order path or make the current caller-supplied `/mother-brain/evaluate` endpoint trusted. The next integration must resolve trusted market/strategy context and pass `RiskApproval.decision` from the existing account-scoped Risk Gate into Mother Brain before the existing gateway. The gateway remains the only order submitter.


### Stage 5 risk-authority regression extension
- `a057f6a` adds an operator/emergency-path regression proving the same injected authoritative RiskDecision is reused and the kill-switch emergency outcome cannot be replaced by a second guardian evaluation.
- Stage 5 remains PARTIAL: trusted market/strategy context resolution and actual gateway-path integration are not implemented yet.


### Risk decision trace linkage
- `004aa65` adds `risk_decision_id` to the Mother Brain context/decision response so the same account-bound Risk Gate record can be linked to the decision trace.
- `57e0c47` tests that the persisted risk record ID survives into the Mother Brain decision output.
- The API/order-path caller has not yet been wired to supply this ID; this is a trace contract, not proof of execution integration.


### Single process-wide Mother Brain for advisory evaluation
- `5250b92` removes per-request `MotherBrain(RiskGuardian(request_policy))` construction from `/mother-brain/evaluate`; it now uses the existing process-wide `mother_brain` singleton.
- Request policy limits remain accepted for compatibility but cannot instantiate or weaken the platform Risk Guardian.
- The response and audit record explicitly label the context as `caller_supplied_advisory`, the authority as `mother_brain_process_singleton`, and the result as advisory-only.
- `70b3b24` tests the returned authority labels and proves a request cannot raise its own max-position limit to override the process Risk Guardian.
- This is still a read-only advisory endpoint, not a trusted market context resolver or an order-path integration.


### No synthetic risk context
- `185587f` makes the Mother Brain risk context optional only when an authoritative RiskDecision is supplied. If neither exists, the decision fails closed instead of inventing a placeholder risk context.
- `b52f614` tests reuse of the exact authoritative approval with no second context and refusal when both sources are absent.


### Stage 5 decision trace increment — 2027-01-01

- `154ecb0` adds a per-evaluation correlation ID to the existing Mother Brain advisory endpoint. The same ID is stored in the existing `RiskAssessment.inputs` and actor-attributed audit event; no second trace store or orchestration registry was introduced.
- The read-only `GET /api/system/mother-brain/traces/{correlation_id}` endpoint returns only the requesting user's own Mother Brain audit event, with strict correlation-ID validation and a bounded lookup.
- `e24a39d` adds regression tests for successful trace retrieval, cross-user 404 isolation and malformed IDs.
- This trace records the advisory decision and its provenance label. It does not yet contain trusted provider snapshots, selected account/connection, the Risk Gate's persisted decision ID, or a gateway outcome.

**Current Stage 5 state:** `PARTIAL / IMPLEMENTED + TESTS_ADDED / CI_UNVERIFIED`. The remaining critical blocker is still trusted account-scoped context plus exact RiskApproval-to-MotherBrain-to-gateway integration. No live authority is enabled.


- `85952b8` strengthens the trace regression by asserting the correlation ID is persisted in the existing `RiskAssessment.inputs` record as well as the actor-attributed audit event. Test is added; execution remains UNVERIFIED pending exact-head CI.
