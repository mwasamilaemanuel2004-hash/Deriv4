# Super Agent Modes

Super Agent Mode is a **bundling and gating layer** over services that already
exist. It does not add a second Mother Brain, a second risk engine, a second
execution path or a second database. Every capability it exposes is a probe on
code that was already in the repository, and every mode is a set of those
capabilities plus a token entitlement.

Implemented in `backend/app/super_agent/` and exposed at `/api/super-agent/*`.

## What a mode is, and what it is not

A mode answers one question: *what intelligence work may this account ask for?*
It never answers *what may this account trade?* — that is a role permission
(`trade.write`, `trade.live`), the execution authorization table, Hard Risk and
the B4 gateway.

Two structural guarantees:

1. `super_agent_entitlements` has no column that can hold a financial
   permission. The boundary is schema-level, not a validation rule that could be
   relaxed by a later change.
2. No capability in the catalogue submits an order. `execution_review` reads the
   gateway; it cannot write to it.

## Modes

| Mode | Token level | Adds | Opt-in |
| --- | --- | --- | --- |
| Standard agent | 1 | Market intelligence, strategy research, bot assistance, Buddy routing | — |
| ×100 Market Agent | 2 | Market intelligence, strategy research, bot supervision | — |
| Super Agent | 3 | Objective planning, task orchestration, portfolio and risk intelligence, quantum research and quantum finance, security and compliance | — |
| Super Agent Trader | 3 | Execution review on top of Super Agent | **explicit** |

Modes nest: `standard ⊂ market_x100 ⊂ super_agent ⊂ super_agent_trader`. A level
buys a bundle; it does not buy a different engine.

`super_agent_trader` requires an explicit `opt_in_modes` entry even at level 3,
so a level cannot silently acquire the ability to read execution state.

## Capability states

Every capability is reported with a state derived from two inputs: whether the
code that provides it is importable and callable, and whether the entitlement
grants it.

| State | Meaning |
| --- | --- |
| `active` | The providing code is present and tested |
| `degraded` | The code is present but the capability is partial (recorded as such) |
| `blocked` | The entitlement does not grant it |
| `unavailable` | A required service is not configured |
| `not_implemented` | The probe failed: the code is absent |

The probe is a real import and attribute check (`app/super_agent/catalog.py`).
If a module is removed or renamed, the capability drops to `not_implemented` on
the next request rather than continuing to advertise itself. `tests/test_super_agent_catalog.py`
proves this by replacing a probe with one that returns `False`.

Mode state is the weakest state of its capabilities: a mode containing one
partial capability reports `degraded`, not `active`.

## Token levels and limits

An entitlement row (`super_agent_entitlements`) records:

- `token_level` (1–3) and the modes it permits;
- `opt_in_modes` for modes that require an explicit opt-in;
- `bot_ids` — an empty list delegates every bot the user owns, a non-empty list
  narrows delegation to those bots;
- `max_objectives_per_day` and `max_bot_reviews_per_hour`;
- `expires_at`, `revoked_at`, `granted_by` and a reason.

Limits are enforced from recorded rows, not from an in-memory counter:
objectives are counted from `super_agent_objectives` created today, bot reviews
from `super_agent.bot_review` audit rows in the last hour. A restart cannot reset
a budget, and a second process cannot double it.

Revocation and expiry are checked on every request; both produce stable denial
codes (`entitlement_revoked`, `entitlement_expired`, `no_entitlement`,
`mode_not_permitted`, `objective_limit_reached`, `review_limit_reached`,
`bot_not_found`, `bot_not_delegated`).

## Objectives

An objective is a recorded plan, not a running job.

```
goal → classify(kind) → plan(tasks, owners, approvals, stop conditions)
     → feasibility (if a financial target was given) → awaiting_approval → approved
```

- Tasks have named owners (`l1_analyst`, `l2_specialist`, `l3_expert`, `human`),
  dependencies, budgets and success criteria. The plan is validated for cycles.
- Any objective that would change money or a strategy carries tasks owned by
  `human` that require approval.
- **The owner cannot approve their own objective.** Approval requires a second
  account with `governance.operate`.
- `evidence.executor` is always `none`. No autonomous executor runs an objective
  in this release, and the API says so in the response rather than leaving it to
  documentation.

## Financial targets

A target is answered with arithmetic, not encouragement
(`backend/app/super_agent/feasibility.py`):

- required growth, required monthly and annual return, and the gross return
  needed after a configured cost assumption;
- a verdict from `already_met`, `modest`, `aggressive_unproven`,
  `unsupported_by_evidence` to `invalid_input`;
- `risk_of_ruin` is `null` unless a measured edge (win rate, payoff ratio, risk
  fraction, sample size) is supplied. The platform does not invent a
  probability of success.
- No verdict means "achievable". `modest` says the arithmetic is not
  extraordinary, and states that this is not evidence that it is achievable.

## Bot supervision

`POST /api/super-agent/bots/{id}/review` reviews a bot from its recorded state:

- no strategy version, no evaluation history, a rejected evaluation, a high risk
  fraction, or a live flag — each becomes a finding with a code;
- a proposal is produced for some findings and always carries
  `requires_authorization: true`;
- the review never writes to the bot. It reads; a human applies.

Insufficient history yields `insufficient_evidence` and no proposals. A bot with
no evaluations is never described as performing.

## Quantum claims

`GET /api/super-agent/quantum/claims` validates claims against recorded
benchmarks and runs (`backend/app/super_agent/quantum_claims.py`):

- an advantage claim needs at least three independent records over **one**
  specification, with no classical result scoring better;
- a speedup claim needs every run to be faster;
- an accuracy claim needs exact agreement with the classical objective;
- a hardware claim needs a hardware run whose backend reported `available`.

Runs are classified as `quantum_hardware`, `quantum_simulator`,
`quantum_inspired_classical` or `unverified`. A simulator run can never support a
hardware claim, and no claim is accepted from an empty record set.

## Buddy routing

`GET /api/super-agent/buddy/route?q=...` classifies a request and reports whether
the caller's entitlement covers it. It does not act on the request. A financial
objective is routed to the objective flow, which is where the approval gate and
the feasibility arithmetic live.

## Endpoints

| Method | Path | Permission | Notes |
| --- | --- | --- | --- |
| GET | `/api/super-agent/catalog` | `super_agent.read` | Modes, states, entitlement, limits |
| POST | `/api/super-agent/entitlements` | `admin.users` | Grant; audited |
| POST | `/api/super-agent/entitlements/{id}/revoke` | `admin.users` | Revoke; audited |
| GET | `/api/super-agent/objectives` | `super_agent.read` | Own objectives only |
| POST | `/api/super-agent/objectives` | `super_agent.operate` | Needs an entitlement and a permitted mode |
| POST | `/api/super-agent/objectives/{id}/approve` | `governance.operate` | Never the owner |
| POST | `/api/super-agent/objectives/{id}/cancel` | `super_agent.read` | Own objectives only |
| GET | `/api/super-agent/bots` | `super_agent.read` | Own bots, delegation flags |
| POST | `/api/super-agent/bots/{id}/review` | `super_agent.operate` | Read-only review |
| GET | `/api/super-agent/buddy/route` | `super_agent.read` | Routing only |
| GET | `/api/super-agent/quantum/claims` | `super_agent.read` | Claim validation |
| GET | `/api/security/crypto-inventory` | `system.read` | Post-quantum inventory |

Request bodies reject unknown fields (`extra="forbid"`), so a client cannot smuggle
`live_trading: true` into an objective.

## Database

Migration `0010_super_agent` adds two tables and alters nothing:

- `super_agent_entitlements` — grants, limits, expiry, revocation;
- `super_agent_objectives` — goal, kind, plan, feasibility, approval state.

Both are covered by `tests/test_migrations.py::test_super_agent_migration_is_reversible`.

## Not implemented

| Item | State | Why it is named here |
| --- | --- | --- |
| Autonomous objective execution | not implemented | `evidence.executor` is `none`; a scheduler that acts on objectives needs the Hard Risk path, not a shortcut around it |
| Multi-account capital allocation | not implemented | Needs the portfolio division and an approved allocation policy |
| Strategy promotion by Super Agent | not implemented | `compare_candidate` returns a verdict; promotion stays with the champion flow |
| Token-level billing | not implemented | Entitlements are granted by an administrator, not purchased |
| Buddy conversational memory | not implemented | Buddy routing is a classifier, not a conversation |
