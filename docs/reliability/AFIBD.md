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

## 5. Coverage after the completion pass

| Part of AFIBD | State | Where |
|---|---|---|
| P1 failure detection | **done for 15 components, 12 codes** | `watchdog.evaluate` |
| P2 loss diagnostics | **done** | `losses.diagnose` |
| P3 response classification | **done**, forbidden-action invariant | `losses`, `readiness.plan_response` |
| P4 incident reports | **done**, 15-field report + completeness | `governance_ops.IncidentReport` |
| P5 instruction adherence | **done** (check + hierarchy) | `discipline` |
| P6 anti-AI-mistake | **done for contradictions**; confidence separation partial | `readiness.adjudicate` |
| P7 learning from mistakes | **done**: no lesson without a test, no retraining under 20 trades | `governance_ops.Lesson` |
| P8 connector readiness | **done as a contract**: 15 checks, auth is not readiness | `readiness.ConnectorChecks` |
| P9 notifications | **done**: six questions, dedupe, grouping, escalation | `watchdog.Notifier` |
| P10 accountability | **done**: agent and strategy scorecards, activity is not merit | `governance_ops` |
| P11 safe automatic response | **done**: downward-only plans, refuse partial success | `readiness.plan_response`, `execute` |

### What is still not verifiable, and why

* **Live connector verification (P8 in practice).** The contract exists and refuses to call
  authentication readiness, but no read-only verification run has been made against Deriv,
  Binance, OKX, Bybit, Coinbase, MT5, OANDA or IBKR. Without credentials and a demo
  environment this cannot be claimed.
* **Automated recovery execution (P4/P11 in production).** `execute()` is implemented and
  refuses to report a partial recovery, but no worker consumes the plans yet.
* **Notification transport (P9 delivery).** Formatting, dedupe and escalation are tested; there
  is no email, chat or webhook sender wired.
* **Agent performance persistence (P10 storage).** Scorecards are computed, not yet stored.

Acceptance criteria 1, 2, 3, 4, 5, 7, 8, 9, 10, 11, 12 now have reproducible tests. 6 (live
connector identification) is contract-only until a read-only verification run exists.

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

Extended evidence: `tests/test_reliability_extended.py`, **32 tests and 9 subtests**, covering
the watchdog (silence, missed tasks, stale data, errors, latency, resources, drift), the
six-question message, dedupe/escalation, incident completeness, lessons, scorecards,
contradiction adjudication, connector readiness and safe response.
