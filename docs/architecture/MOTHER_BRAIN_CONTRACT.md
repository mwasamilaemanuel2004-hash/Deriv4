# Mother Brain Contract

Module: `app/orchestration/mother_brain.py`. Endpoint:
`POST /api/system/mother-brain/evaluate` (permission `trade.read`).

Mother Brain is the single orchestration contract. There is exactly one
implementation and it is advisory in Phase 1: it decides, it does not route
orders.

## Pipeline

```
DATA -> INTELLIGENCE -> STRATEGY -> [RESEARCH] -> HARD RISK -> EXECUTION
```

The `RESEARCH` stage is optional and only appears when the caller supplies
`ResearchEvidence`. It sits after `STRATEGY` and before `HARD RISK`, so research
can never be evaluated after the risk authority.

Each stage appends a `StageResult(stage, passed, detail)`. Evaluation stops at
the first failing stage, so the response always explains the earliest blocker.

| Stage | Gate |
| --- | --- |
| DATA | `DataQuality.usable` must be true |
| INTELLIGENCE | `MarketIntelligence` present, `regime != "unknown"`, `confidence >= min_intelligence_confidence` |
| STRATEGY | `StrategyIntent` present, direction `long`/`short`, size > 0, `confidence >= min_strategy_confidence` |
| RESEARCH (optional) | Evidence is absent, experimental, or validated and agreeing |
| HARD RISK | `RiskGuardian.evaluate()` returns `ALLOW` (any veto blocks; `REDUCE` stops at reduce) |
| EXECUTION | `ExecutionPolicy.permits()` |

Defaults: `min_intelligence_confidence = 0.55`, `min_strategy_confidence = 0.60`
(`MotherBrainConfig`).

## Research evidence

`ResearchEvidence(source, status, agrees_with_intent, confidence, detail)`:

| Status | Effect |
| --- | --- |
| `validated`, agrees | adds `confidence * 0.10` to the strategy confidence, capped at 1.0. It can satisfy the strategy gate; it can never satisfy the risk gate. |
| `validated`, contradicts | forces `WAIT` with "Validated research evidence contradicts the strategy intent." |
| `experimental` | recorded in the stage list with `boost=0`; no effect on the decision |

Bounds are enforced in code: `MAX_EVIDENCE_BOOST = 0.10`, and
`ResearchEvidence.__post_init__` rejects a confidence outside `[0, 1]`.
`tests/test_mother_brain_research.py` asserts that evidence cannot override a
risk veto, cannot permit execution without a gateway, and cannot lift a decision
when it is experimental.

## Commands

`DecisionCommand` (`app/enums.py`):

| Command | When |
| --- | --- |
| `TRADE` | All five stages passed and policy permits routing |
| `WAIT` | Data, intelligence or strategy gate not satisfied, or policy forbids routing (always the case in Phase 1) |
| `REDUCE` | Risk Guardian returned `REDUCE`; `approved_size` carries the reduced size |
| `PAUSE` | Risk veto caused by daily loss, drawdown or consecutive losses; also an operator command |
| `BLOCK` | Risk veto for market, bot, exposure or correlation reasons |
| `EXIT` | Operator command only |
| `SWITCH_STRATEGY` | Operator command only |
| `EMERGENCY_MODE` | Kill switch, or an operator command; always wins |

Operator commands accepted: `PAUSE`, `EXIT`, `EMERGENCY_MODE`,
`SWITCH_STRATEGY`. `TRADE` is rejected with `ValueError` because an operator
cannot declare that all gates passed. An operator `PAUSE` never overrides an
`EMERGENCY_MODE`.

## Invariants enforced in code

`BrainDecision.__post_init__` raises `RiskOverrideError` when:

1. `risk.veto` is true and the command is `TRADE`, or
2. `execution_permitted` is true for any command other than `TRADE`, or
3. `execution_permitted` is true while `risk.veto` is true.

It also raises `ValueError` when `stages` is empty, so a decision always shows
its reasoning.

These are constructor invariants, not conventions: a future gateway cannot
construct an executing decision that skipped the Risk Guardian.

## Execution policy

```python
ExecutionPolicy(gateway_enabled, live_allowed, environment, demo_allowed)
```

- `gateway_enabled=False` -> no routing, `WAIT`.
- `environment="live"` and `live_allowed=False` -> `WAIT` with "Live execution is
  disabled by platform policy."
- `environment="demo"` and `demo_allowed=False` -> `WAIT`.

The HTTP endpoint always builds the policy from server configuration; the client
cannot send `live_allowed`. In Phase 1 the endpoint sets `gateway_enabled=False`
because no gateway exists, so `execution_permitted` is always `false` and the
command is `WAIT` with the reason "Execution gateway is disabled." even when Risk
Guardian approves the intent. That is the honest result: nothing is routed.

The `TRADE` command is exercised by unit tests that construct
`ExecutionPolicy(gateway_enabled=True, ...)` directly, which is the contract a
Phase 2 gateway will consume.

## Relationship to the existing execution path

The only order path is `POST /api/trades` (manual) and
`POST /api/agents/demo-cycle` (demo, which delegates to the manual path). Mother
Brain does not call either. `GET /api/system/health` reports
`mother_brain_routes_orders: false` so the UI cannot imply otherwise.

## Phase 2 seam

A gateway must:

1. Call `MotherBrain.decide()` with real data quality, intelligence, strategy and
   risk context.
2. Refuse anything where `decision.execution_permitted` is false.
3. Re-check `LIVE_TRADING_ENABLED`, the per-account acknowledgement and stake
   bounds at the gateway, not only in the caller.
4. Persist `orders`, `executions`, `risk_assessments` rows and an audit event.
5. Never be importable from `risk_guardian.py`.
