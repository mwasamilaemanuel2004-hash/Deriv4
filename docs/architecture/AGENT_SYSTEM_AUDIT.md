# Agent system audit

What the agent layer actually is, measured from the registry and the test suite on
2026-12-21, not from the intention of the design. The question behind this audit was
"test the whole agent system": a system is tested when each part has a test and the
parts are proven to compose, so this document separates the two.

## 1. The parts, and where they live

| Layer | Module | Declared state | Tests |
|---|---|---|---|
| Mother Brain (pipeline + decisions) | `app/orchestration/mother_brain.py` | contract, exercised by tests | `test_mother_brain.py` (15), `test_mother_brain_research.py` (8) |
| Risk Guardian (veto authority) | `app/orchestration/risk_guardian.py` | **VERIFIED** (`risk.guardian_veto`) | `test_risk_guardian.py` (12), `test_risk_metrics.py` (15) |
| Agent policy (what an agent may call) | `app/orchestration/agent_policy.py` | **VERIFIED** (`agent.policy_enforcement`) | `test_agent_policy.py` (25) |
| Agent runtime (executes a task) | `app/orchestration/agent_runtime.py` | tested | `test_agent_runtime.py` (19), `test_api_agent_runtime.py` (11) |
| Supervisor (who may task whom) | `app/orchestration/supervisor.py` | tested | `test_supervisor.py` (11) |
| Super agent (modes, objectives, bots) | `app/super_agent/*` | tested | 5 files, 84 tests |
| Trade review (second opinion) | `app/agent_team.py` | tested | `test_agent_team.py` (8) |
| Generalist (question → read-only answer) | `app/intelligence/generalist.py` | **TESTED** (`platform.generalist_composition`) | `test_generalist.py` (24) |

**253 tests** across these 16 files. They are part of the full suite, so a change that
breaks an agent fails CI, not a review.

## 2. The invariants the tests actually assert

These are the properties worth naming, because they are the ones an "AGI" claim would
have to preserve:

1. **A decision cannot trade after a veto.** `test_decision_cannot_trade_after_veto` and
   `test_decision_cannot_permit_execution_under_veto` construct a vetoed context and
   assert that the decision is not TRADE and does not permit execution.
2. **An operator cannot request a trade.** `test_operator_cannot_request_trade` — the
   operator's command vocabulary is limited to pausing and stopping.
3. **An operator command cannot override an emergency stop.**
   `test_operator_command_cannot_override_emergency_stop`.
4. **Live trading is blocked by policy, not by configuration luck.**
   `test_live_environment_is_blocked_by_policy` runs the pipeline with a live
   environment and asserts a BLOCK.
5. **An oversized intent is reduced, not filled.** `test_oversized_intent_is_reduced_not_traded`.
6. **A supervisor cannot task an agent from another chain**, and the assistant is never
   taskable (`test_supervisor.py`).
7. **A step outside the agent's grant is refused by the runtime**, not merely by the
   policy table.
8. **The generalist refuses anything that acts.** Every capability in
   `READ_ONLY_CAPABILITIES` is read-only; anything else is reported `refused` with the
   reason. `test_generalist.py` asserts the allowlist contains only registry-known
   capabilities, which is why adding `research.evidence_surface` required a registry
   entry with its own tests.

## 3. Where the parts compose

The pipeline is `DATA → INTELLIGENCE → STRATEGY → HARD RISK → EXECUTION`, and the tests
above compose it in one direction only: evidence in, a decision out, with the risk
authority holding a veto at the last gate. The composition is a single object graph
(`MotherBrain` holds a `RiskGuardian`), not a message bus, so there is no second path
that could bypass the veto.

The honest limit: **composition is tested for the veto and for the decision vocabulary,
not for a full market-to-execution run against a live venue**, because no venue is
connected in the test environment. A green suite therefore proves the guard rails, not
that a trade would fill.

## 4. What the agent layer does not do

- **It does not place orders in tests.** `propose_order` is refused by policy in every
  test that touches it, and the execution gateway is exercised through its own quote
  and acknowledgement tests.
- **It does not learn from its own P&L at runtime.** The learning track
  (`app/learning/`) trains offline and is evaluated in `app/research/study.py`; nothing
  in the decision path mutates a model during a trading session. That is deliberate:
  online learning without a holdout is how a system convinces itself.
- **It does not call an LLM in the decision path.** `app/llm/` exists for narration and
  research assistance; the Mother Brain's stages are deterministic functions of the
  context, which is why the tests can assert exact decisions.

## 5. Gaps this audit found

| Gap | Evidence | Status |
|---|---|---|
| No end-to-end test from a live venue to a filled contract | no venue credentials in CI | open, blocked on credentials (see `docs/integrations/INTEGRATION_REGISTRY.md`) |
| No runtime model adaptation | by design | documented, not a bug |
| Agent cost/latency per decision not benchmarked | no measurement recorded | open |
| Operator UI for the decision vocabulary | the API exposes decisions; the dashboard does not show them | open, Phase 5 |
