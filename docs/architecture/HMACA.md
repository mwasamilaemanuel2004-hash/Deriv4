# HMACA — the hierarchy, and how it is verified

HMACA is the multi-agent structure this repository already implements, plus the
machinery that tests it. The important part is the second half: a hierarchy that
describes itself is worth nothing unless something checks the description.

Twelve teams are registered, one per department that has code behind it. The most
recent is `backtesting.department`, which verifies the acceptance ladder rather
than the trading path; see `docs/architecture/BACKTESTING_DEPARTMENT.md`.

`GET /api/hmaca/teams` rebuilds the whole registry on every request. Each status
in the response is computed by running the probes listed with it, so the answer
is the state of the code at that moment, not a claim recorded once and left to
rot.

## Levels

| Level | Role | Implemented as |
|---|---|---|
| L0 | Mother Brain — the only orchestration contract | `app/orchestration/mother_brain.py` |
| L2 | Independent risk authority with veto | `app/orchestration/risk_guardian.py` |
| L2 | Supervisors that own a chain | `app/orchestration/supervisor.py`, policies in `agent_policy.POLICIES` |
| L3 | Experts that read data and propose | same policy table |
| L4 | Assistants that answer but never propose | `buddy` |

There are no L1 executives. Mother Brain reaches the supervisors directly, and
the registry says so in the `agent.intelligence` weaknesses rather than implying
a layer that does not exist.

## The chain check

`Supervisor.delegate()` refuses any assignment to an agent whose policy names a
different supervisor:

```python
plan = TeamPlan(supervisor="market_supervisor", assignments=(Assignment("quant_expert", steps),))
authorize(plan)   # -> Refusal("quant_expert", "quant_expert reports to quant_supervisor, ...")
```

This is what makes the hierarchy real. Without it, "supervisor" is a label on a
row: any caller could task any agent, and the level above an agent would carry no
authority. With it, the org chart in the policy table is enforced at runtime.

`authorize()` is pure — no database, no clock — so the same check guards
delegation and can be probed on every registry request.

## What a delegated task produces

A delegated task runs through the existing `AgentRuntime`, which applies the
per-agent policy and writes the audit trail. The result is always proposals:

- `TaskReport.executed` is `False`, always. A proposal is not a trade.
- Each step's outcome is `proposed`, `refused` or `failed`, with a refusal code.
- A step outside the agent's grant is refused by the runtime even when the
  supervisor authorised the task, because the two checks answer different
  questions: *may this supervisor task this agent* and *may this agent use this
  tool*.

## Shipped plans

| Plan | Supervisor | Agent | Purpose |
|---|---|---|---|
| `market_review` | `market_supervisor` | `market_expert` | read the instrument, propose an intent |
| `risk_view` | `risk_supervisor` | `risk_analyst` | state the independent risk view |
| `research_review` | `quant_supervisor` | `quant_expert` | state what the evidence supports |

They are fixed in code and chosen by name over the API, so a caller cannot invent
an assignment. `POST /api/hmaca/delegate` requires `agents.write`.

## Teams and their evidence

| Team | Supervisor | Probes | Verified scope |
|---|---|---|---|
| `trading.intelligence` | `market_supervisor` | 2 | a veto cannot yield TRADE; execution is permitted only for an approved TRADE |
| `risk.guardian` | — | 3 | kill switch, drawdown veto, clean approval |
| `research.quant` | `quant_supervisor` | 2 | a random walk is not validated; the annualisation factor is recorded |
| `data.intelligence` | — | 2 | licence gate refuses, unknown source refused |
| `bot.operations` | — | 2 | live routing refused, disabled gateway refused |
| `agent.intelligence` | — | 5 | assistant cannot propose, expert needs a supervisor, tool grants, chain checks |
| `quality.assurance` | — | 2 | test suite and CI wiring exist |
| `cyber.defence` | — | 2 | viewer cannot operate, refusals carry a code |
| `infrastructure.reliability` | — | 2 | handlers and scheduler jobs registered |
| `ux.buddy` | — | 2 | routes differ, every route states its limits |
| `monitoring.reporting` | — | 2 | health route mounted, verdicts audited |

`VERIFIED` means the probes passed, and nothing more. Each team carries the scope
it was verified against and the weaknesses that remain.

## Absent departments

The directive names departments that this repository does not have. They are
declared in `app/hmaca/teams.py::ABSENT_DEPARTMENTS` and appear as `info`
findings in every report, so their absence is visible rather than inferred:

- **Learning and Evolution** — nothing collects demo outcomes and scores them.
- **Engineering and System Development** — engineering happens in the repository
  and CI, not as a runtime team.
- **LLM Router** — no language model is configured anywhere; Buddy is rule-based.
- **Self-improvement and self-healing** — no component inspects a failure and
  proposes a change; a scheduler retry is the only automatic action.

## Adding a team

1. Add the module. A team without code is a finding, not a declaration.
2. Add a `Team` to `TEAMS` naming the modules, agents and verification scope.
3. Add at least one probe that runs the code and asserts something a user would
   notice if it broke. A probe that only checks a name exists proves nothing.
4. Run `GET /api/hmaca/teams` and read the status. A `DEGRADED` team is a defect
   report, not a failed build: fix the code or narrow the claim.

## Reading the registry

```bash
curl -s localhost:8000/api/hmaca/teams -H "Authorization: Bearer $TOKEN" | jq '.counts'
curl -s localhost:8000/api/hmaca/teams/risk.guardian -H "Authorization: Bearer $TOKEN" | jq '.probes'
curl -s -X POST localhost:8000/api/hmaca/delegate -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"plan": "market_review", "symbol": "R_100"}'
```

The delegation response is a set of recorded proposals. It is not an execution,
and `executed` is `false` in the payload to say so.
