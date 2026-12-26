# HMACA audit — the directive against the code

This document answers one question per section of the HMACA directive: what
exists in this repository today, where is it, and what is missing. It is written
to be checked, not believed: every claim names a module or a route, and the
capability view described in section 3 can be queried to see the same facts
computed live.

Status vocabulary, used strictly:

| Status | Meaning |
|---|---|
| IMPLEMENTED | Code exists and a probe or test exercises it. |
| PARTIAL | Code exists for part of the section; the rest is named below. |
| ABSENT | No code. The reason is stated. |

Nothing in this repository contacts a language model, a broker, or a market data
provider at request time unless an operator configured one. Where a section
depends on such a provider, the audit says UNAVAILABLE rather than pretending.

## Section 2 — the six levels

| Level | Status | Where |
|---|---|---|
| L0 Mother Brain | IMPLEMENTED | `app/orchestration/mother_brain.py`, one implementation, no duplicate |
| L1 executives | ABSENT | Mother Brain reaches L2 supervisors directly; recorded as a weakness on `agent.intelligence` |
| L2 departments | IMPLEMENTED | twelve teams in `app/hmaca/teams.py`, one per department with code |
| L3 experts | PARTIAL | the roles exist as policies in `app/orchestration/agent_policy.py`; each is deterministic code behind a tool, not a separately running model |
| L4 workers | IMPLEMENTED | `app/workers/` — job kinds, leases, retries, budgets, audit |
| L5 tools | IMPLEMENTED | backend APIs, database, worker queue, data sources, CI; no LLM provider is wired |

The rule that matters is enforced: a supervisor cannot delegate to an agent that
reports to a different supervisor (`Supervisor.delegate` refuses), so the
hierarchy is a constraint rather than a diagram.

## Section 3 — team discovery, audit and verification

**IMPLEMENTED.** Two views, both computed per request:

* `GET /api/hmaca/teams` — `app/hmaca/discovery.py` runs every probe and derives
  the status. A team with a failing probe is DEGRADED; a team whose supervisor is
  not a registered agent is BLOCKED whatever its probes say.
* `GET /api/hmaca/capabilities` — `app/hmaca/capability.py` reports the
  directive's seventeen fields for every team.

The seventeen fields, and where each one comes from:

| Field | Source | How it is obtained |
|---|---|---|
| team_id | declared | `teams.py`, plus a measured count of module paths that exist |
| department | declared | `teams.py` |
| supervisor | measured | is the named agent in `POLICIES`? |
| purpose | declared | `teams.py` |
| agents | measured | policy row per declared agent |
| tools | measured | `AgentPolicy.allowed_tools` |
| permissions | measured | dataset grant, sizing ceiling, approval flag, budgets |
| input_contracts | declared | `teams.py` |
| output_contracts | declared | `teams.py` |
| dependencies | declared | plus a check that each names a real team |
| task_lifecycle | measured | job kinds checked against the live worker registry; retry and timeout per agent |
| health | measured | the probes that just ran |
| performance | measured | wall time of this team's probes in this call |
| test_coverage | measured | test files that import the team's modules |
| last_verified_at | measured | the moment the probes ran |
| known_weaknesses | declared | `teams.py` |
| improvement_history | declared | `teams.py` |

Nine fields are measured, eight are declared, and the response says which is
which on every field. That ratio is the honest state of the audit: the machine
can check who an agent reports to and whether a job kind exists; it cannot check
whether a purpose statement is true.

Probes guard the measured half (`monitoring.capability_fields_are_live`): a
renamed job kind or a deleted test module fails the probe instead of quietly
leaving a stale string in a table.

## Section 4 — testing and improvement cycle

**PARTIAL.** The cycle DISCOVER → INSPECT → TEST → VALIDATE → EVALUATE runs: the
registry discovers, the probes inspect and test, and the findings list is the
weakness record. The second half — PROPOSE IMPROVEMENT → SIMULATE → APPROVE →
IMPLEMENT → REGRESSION TEST → VERIFY — is a human workflow: the proposal is a
pull request, the simulation is CI, the approval is review, the regression test
is the suite. No component writes code.

Findings are traceable: each carries a code, a severity, the team, and the file
that evidences it.

## Section 5 — adaptive coordination

**PARTIAL.** `MotherBrain` chooses a decision command per context (TRADE, WAIT,
REDUCE, EXIT, PAUSE, BLOCK, SWITCH_STRATEGY, EMERGENCY_MODE) and delegates to
fixed plans in `app/orchestration/supervisor.py`. Those plans are fixed: there is
no goal decomposition that builds a task tree from an objective, and no dynamic
selection of model, cost or parallelism. The budgets exist per agent (tokens,
timeout, retries) and are enforced by `agent_runtime`.

## Section 6 — universal LLM router

**ABSENT.** No provider is configured anywhere. A router with nothing to route
between would be a shell that reports UNAVAILABLE for every model, which is worse
than no router: it would look like infrastructure. What exists instead is the
contract a router would have to satisfy — `AgentPolicy` grants tools and budgets
per agent, `agent_runtime` enforces them, and the audit trail records every
verdict. When a provider is configured, the router belongs here, and it must
distinguish connected / available / request succeeded / output validated, as the
directive requires.

## Section 7 — Buddy

**PARTIAL.** `app/super_agent/buddy.py` classifies a request into an intent and
routes it to the smallest mode that can serve it, stating limitations. It is
rule-based, not a model: it cannot answer a general question outside its
patterns. It never claims to have performed an external action, because it has
no tools that could. Scheduled morning, midday and night reports are ABSENT; there
is no durable delivery record to hang them on.

## Section 8 — market-specific learning

**PARTIAL.** Divisions exist with distinct instruments and specifications
(`app/markets/`, `docs/architecture/MARKET_DIVISIONS.md`) and behaviour profiles
are computed per division. The demo learning loop — OBSERVE → COLLECT → VALIDATE
→ CLASSIFY → ANALYSE → HYPOTHESIS → BACKTEST → WALK-FORWARD → DEMO → EVALUATE →
LEARN → IMPROVE — stops at EVALUATE: `app/backtesting/demo.py` measures recorded
demo fills against the backtest that predicted them, and nothing turns the result
into a parameter change. That is deliberate: an automatic change to a live
parameter is exactly the action the directive reserves for owner approval.

## Section 9 — backtesting and strategy evolution

**IMPLEMENTED** for the ladder the repository can run offline: in-sample,
out-of-sample holdout, walk-forward, regime split, Monte Carlo, multiple-testing
correction (deflated Sharpe, PBO), cost and slippage assumptions, reproducibility
by series fingerprint, buy-and-hold benchmark, and champion/candidate comparison.
See `docs/architecture/BACKTESTING_DEPARTMENT.md`. Costs that the data cannot
support (funding, order flow) are declared UNAVAILABLE rather than assumed.

## Section 10 — skills and behaviour

**PARTIAL.** A skill registry exists in the sense that every agent capability is
declared with its tools, datasets, budgets and approval flag, and every capability
is probed. It is not a general skill marketplace: there is no evaluation dataset
per skill, no version history, and no promotion workflow. Behaviour metrics that
can be measured are: probe pass rate, latency (`app/observability/latency.py`),
task completion and failure counts (`app/workers/runtime.py`).

## Section 11 — self-guiding, self-improvement, self-healing

| Part | Status | Detail |
|---|---|---|
| Self-guiding | PARTIAL | the registry's findings are the work list; nothing ranks them automatically |
| Self-improvement | ABSENT | no component proposes a code or strategy change and tests it in isolation |
| Self-healing | PARTIAL | `app/workers/recovery.py` |

`recovery.py` is the governed version of what the worker loop already did
silently on every tick:

* `assess(session)` diagnoses without writing: queue depth, due jobs, worker
  heartbeat, stale runs, expired leases, history past retention. Its counts use
  the same predicates as the repairs, so the estimate can be compared with what
  `apply` then does.
* `apply(session, actions=...)` runs only the three repairs in `ALLOWED` —
  reclaim stale runs, reclaim expired leases, prune finished history — and audits
  each one. An order, a position, a risk limit, the trading mode, the audit trail
  and a secret rotation are named in `FORBIDDEN` and refused before anything runs.

The pass is reachable at `POST /api/hmaca/recovery/assess` (`system.read`) and
`POST /api/hmaca/recovery/apply` (`system.operate`, which only the admin role
holds). It does not restart a failed handler, reconnect a data client, or
activate a fallback: those are operator actions, and the team's known weaknesses
say so.

## Sections 12 to 20

The directive text available to this audit ended inside section 11. Sections 12
onward (frontend, security operations, reporting cadence, delivery and rollout)
are therefore not audited here; the existing evidence for those areas is in
`docs/architecture/TARGET_ARCHITECTURE.md`, `docs/security/SECURITY_ARCHITECTURE.md`
and `docs/operations/DEPLOYMENT.md`.

## What this audit does not claim

* Twelve teams is not twenty. The departments named in the directive without
  code are listed in `ABSENT_DEPARTMENTS` with a reason, so absence is data.
* A VERIFIED team is verified for its declared scope only. The scope is printed
  with the status, and the probes that produced it are listed beside it.
* `test_coverage` counts test files that import a team's modules. It is not line
  coverage and does not prove the tests are good.
* `performance` times the probes, not the team's work.
