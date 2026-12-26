# Capability activation

A capability is not usable because its code exists. This document describes the
mechanism that enforces that sentence, and the state of every skill in the
repository today.

## Two questions, two answers

| Question | Answered by | Where |
|---|---|---|
| Does this work? | the probes and the tests | `GET /api/hmaca/teams`, `GET /api/capabilities` |
| May this component use it, for this market, at this scope? | a recorded approval | `capability_activations`, `POST /api/capabilities/{id}/activate` |

The first is `VERIFIED` at best. The second is `ACTIVE`, and `ACTIVE` exists only
as a database row naming who granted it and when.

## The fourteen states

`DISCOVERED`, `PLANNED`, `IMPLEMENTED`, `TESTED`, `TRAINING`, `VALIDATING`,
`VERIFIED`, `APPROVAL_REQUIRED`, `ACTIVE`, `DEGRADED`, `DATA_REQUIRED`,
`BLOCKED`, `UNAVAILABLE`, `REJECTED`.

A skill reaches them like this:

```
declared VERIFIED ──► evidence present? ──no──► DEGRADED
                          │yes
                          ├─ needs a licensed feed and the market has no decision-grade source ──► DATA_REQUIRED
                          ├─ declared UNAVAILABLE / BLOCKED / REJECTED / DATA_REQUIRED ──► that state
                          ├─ an approval row exists for this market ──► ACTIVE
                          └─ otherwise ──► APPROVAL_REQUIRED
```

There is no path from a declaration to `ACTIVE`. The state is computed on every
request from the filesystem, the data registry and the activation table, so it
cannot go stale in the way a hand-written status can.

## Scopes

| Scope | Meaning | Gate |
|---|---|---|
| `read` | another component may read and reuse the skill | skill VERIFIED, market compatible |
| `research` | may be used in research runs and backtests | as above; a feed-dependent skill also needs a decision-grade source |
| `execution` | may inform a sized, approved intent | as above, and the skill must be declared `execution_allowed` |
| `live` | never granted | refused unconditionally |

A backtest result can earn `research`. It cannot earn `execution`, and nothing
earns `live` in this build.

## Refusals

Every one of these is a `409` with the reason, before anything is written:

1. unknown skill, scope or market;
2. the skill is not declared compatible with that market;
3. the owner team is the approver — no capability approves itself;
4. the module or a named test is missing (`DEGRADED`);
5. the skill is `UNAVAILABLE`, `REJECTED`, `BLOCKED` or `DATA_REQUIRED`;
6. `execution` scope for a research-only skill;
7. `research` or `execution` for a feed-dependent skill in a market with no
   decision-grade source;
8. the same grant twice;
9. `live` scope, always.

## Market-specific, not global

Approval is per market. `quant.indicators` activated for forex is
`APPROVAL_REQUIRED` for metals, and revoking forex leaves crypto active. This is
the rule that a Forex skill is not thereby a Metals skill, expressed as data
rather than as a paragraph.

## The skills, and why each is where it is

Fourteen skills are declared. Thirteen name a module and at least one test; one
names nothing, on purpose.

| Skill | Owner | State today | Why |
|---|---|---|---|
| `market.behaviour_profile` | trading.intelligence | APPROVAL_REQUIRED ×7 | MBPI profile; verified by probe |
| `quant.indicators` | research.quant | APPROVAL_REQUIRED ×7 | deterministic; tested |
| `quant.volatility` | research.quant | APPROVAL_REQUIRED ×7 | estimator named on the result |
| `quant.regimes` | research.quant | APPROVAL_REQUIRED ×7 | descriptive label, not a forecast |
| `options.greeks` | research.quant | APPROVAL_REQUIRED ×7 | maths only; `execution_allowed=false` |
| `options.live_chain` | research.quant | DATA_REQUIRED ×2 | no licensed chain; nothing estimated in its place |
| `risk.guardian_veto` | risk.guardian | APPROVAL_REQUIRED ×7 | independent veto |
| `risk.position_sizing` | bot.operations | APPROVAL_REQUIRED ×7 | deterministic, refuses unsizable budgets |
| `data.quality_validation` | data.intelligence | APPROVAL_REQUIRED ×7 | licence and quality gate |
| `backtesting.acceptance_ladder` | backtesting.department | APPROVAL_REQUIRED ×7 | evidence, never permission |
| `backtesting.benchmark` | backtesting.department | APPROVAL_REQUIRED ×7 | buy-and-hold comparison |
| `backtesting.demo_evidence` | backtesting.department | APPROVAL_REQUIRED ×7 | FIFO-matched fills |
| `agent.policy_enforcement` | agent.intelligence | APPROVAL_REQUIRED ×7 | tool and dataset grants |
| `llm.routing` | agent.intelligence | UNAVAILABLE ×7 | no provider is configured |

Totals on a fresh database: **84 APPROVAL_REQUIRED, 2 DATA_REQUIRED, 7
UNAVAILABLE, 0 ACTIVE.** Nothing is activated until a person activates it, which
is the point.

## Using it

```bash
TOKEN=...   # an admin account

curl -s localhost:8000/api/capabilities | jq '.counts'
curl -s localhost:8000/api/capabilities/quant.indicators | jq '.markets_detail'
curl -s -X POST localhost:8000/api/capabilities/quant.indicators/activate \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"market": "forex", "scope": "research", "note": "read-only research use"}'
curl -s -X POST localhost:8000/api/capabilities/quant.indicators/revoke \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"market": "forex", "scope": "research"}'
```

A revoke writes `revoked_at`; the row stays. The history of who activated what
cannot be erased by a later revoke, and `GET /api/capabilities/activations`
returns every grant ever made.

## Adding a skill

1. Write the code and a test that exercises it.
2. Add a `Skill` to `app/capabilities/registry.py` naming the module and the test.
   Set `execution_allowed=True` only if the skill is safe to inform an order, and
   `requires_decision_data=True` only if it consumes a registered dataset rather
   than a series the caller supplies.
3. Run `GET /api/capabilities`. A skill whose files are missing reports
   `DEGRADED`, and the probe `capabilities.need_an_approval` fails.
4. Ask an admin to activate it for the markets where it has evidence. Nobody
   activates their own capability.

## What this does not do

* It does not make a skill correct. `VERIFIED` means a probe and a test exist;
  the test may be weak, and the probe says which claim it checked.
* It does not evaluate intelligence capabilities against market data. That is the
  system capability evaluation suite, which is not built yet and is recorded as
  such in `REAL_DATA_AND_CAPABILITY_GAP_REGISTER.md`.
* It does not gate code paths at runtime. A caller that ignores the registry can
  still import the module. Enforcement is at the API boundary and in the
  orchestrators that consult it; a hard in-process gate would need every call
  site to pass through a facade, which is a larger change than this stage.
