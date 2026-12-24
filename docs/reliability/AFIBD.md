# AFIBD: failure intelligence, not a prettier error page

Status: **IMPLEMENTED and TESTED** for diagnosis, discipline and incident recording.
Not verified: connector verification against live providers, notification transport and
persistent agent performance history (see §5).

## 1. The distinction the whole engine exists for

A losing trade is not a system failure, and a system failure is not a trade to win back. Five
outcomes look identical on a P&L chart and require opposite responses:

| Class | Example | Response |
|---|---|---|
| `NORMAL_EXPECTED_LOSS` | loss inside the validated envelope | monitor; change nothing |
| `MARKET_REGIME_MISMATCH` | regime quality 0.2 for this strategy | reduce new exposure |
| `STRATEGY_DEGRADATION` | out-of-sample Sharpe fell 0.8 | pause, review, no re-optimise |
| `EXECUTION_FAILURE` | slippage 25 bps against 2 expected | reconcile state, no retry |
| `DATA_FAILURE` | feed 600 s stale | block new entries |
| `AI_REASONING_FAILURE` | decision with no evidence, or contradictions | preserve evidence, human |
| `RISK_BREACH` | hard limit reported exceeded | block additional risk, human |
| `INFRASTRUCTURE_FAILURE` | position mismatch, errors | isolate, reconcile |
| `UNDETERMINED` | beyond the envelope, no fault recorded | observation mode, human |

Precedence is fixed and tested: breach > infrastructure > reasoning > data > execution >
degradation > regime mismatch > normal. `UNDETERMINED` carries **zero confidence** and never a
plausible-sounding cause. An invented root cause is worse than "I do not know", because it gets
acted on.

## 2. The response can never raise risk

`AutoAction` is an allowlist: monitor, reduce exposure, pause a strategy, reconcile, block
entries, preserve evidence, isolate, block additional risk, observation mode. `FORBIDDEN_ACTIONS`
is separate and unconditional: increase risk, increase leverage, martingale, revenge trade,
enable live, override kill switch, modify production code, deploy an unvalidated model. Every
diagnosis is checked against it before it is returned, and a test sweeps eight scenarios
asserting the intersection is empty.

There is no "recover the loss" path. A pause is a valid response; it is usually the correct one.

## 3. Behavioural discipline

`app/reliability/discipline.py` models the seven-level instruction hierarchy. Two rules carry
the weight:

1. **A lower level cannot widen a higher-level restriction.** `raise_risk`,
   `enable_live_trading` and `override_kill_switch` are owner-only, whatever level asks.
2. **A refusal must explain itself**, naming every violated condition at once: out of scope,
   market unsupported, strategy unapproved, data unreliable, capital-class constraint, risk
   limit, missing stop.

An empty instruction set, or one without the security and legal instruction, is a
configuration error rather than a silent pass.

## 4. Integration, not duplication

Incidents use the existing registry (`app/governance/incidents.raise_incident`), so there is
one incident table and one emergency-stop flag. There is no second Mother Brain, risk engine or
monitoring stack. The diagnosis payload (`as_dict`) is stored as the incident detail, so the
evidence, alternatives and chosen actions travel with the incident.

## 5. What is not done, stated plainly

| Part of AFIBD | State |
|---|---|
| P1 failure detection across 15 components | partial: gate and gateway refusals emit codes; agent inactivity and scheduler misses are not wired |
| P2 loss diagnostics | **done** (this module) |
| P3 response classification | **done**, with the forbidden-action invariant |
| P4 incident records | **done** via the existing registry; automated recovery not implemented |
| P5 instruction adherence | **done** for the check; persistent operational memory not wired |
| P6 anti-AI-mistake | partial: evidence-first and deterministic checks exist (`assess`, kernel, gate); contradiction detection is recorded, not adjudicated |
| P7 learning from mistakes | not started: no reproducible-test-per-incident artefact yet |
| P8 connector verification | partial: statuses exist (`READ_ONLY`, `UNVERIFIED`); no live verification run |
| P9 notifications | not started: severity mapping exists, transport does not |
| P10 agent performance history | not started |
| P11 safe automatic response | policy defined; only `MONITOR` and `OBSERVATION_MODE` are safe to automate today |

Acceptance criteria 1, 2, 3, 4, 5, 8, 12 have reproducible tests. 6, 7, 9, 10, 11 require the
work above and should not be claimed.

## 6. Evidence

`tests/test_reliability_losses.py`: 20 tests, 13 subtests. Includes the "no fake cause" case,
the forbidden-action sweep, the lower-level-cannot-raise-risk case, and an incident written to
and read back from the existing registry.

## 7. One command that checks everything added

`backend/scripts/verify_session_capabilities.py` runs 16 module imports, 8 registry entries
with their test files, and a real decision path through each engine (kernel book walk,
classification, dynamic risk, eligibility TRADE and WAIT, the authorisation gate, loss
diagnosis, and a refused risk increase).

Latest run: **0 failures**, kernel backend `native`.

```
PASS  import app.capital.dynamic_risk
PASS  registry execution.authorization_gate with its test file
PASS  kernel walks the book
PASS  eligibility says WAIT when the edge does not clear costs
PASS  a normal loss is not a failure
PASS  a lower level cannot raise risk
modules: 16, capabilities: 8, failures: 0
```
