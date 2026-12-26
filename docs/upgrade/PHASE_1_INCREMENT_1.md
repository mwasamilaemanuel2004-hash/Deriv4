# Phase 1 Increment 1 — Truth Fixes

The first implemented increment after the Phase 0 audit. It changes no trading
behaviour: every change makes an existing statement match the code, or makes a
scenario exercise the code that already exists.

## What changed

| Gap | Change | File |
| --- | --- | --- |
| MW-001 | Architecture limitations are computed from the division registry, the venue router and the quantum registry | `backend/app/api/system.py` |
| MW-002 | RS-12…RS-15 drive the real gateway against the deterministic simulator on a throwaway in-memory database | `backend/app/validation/risk_scenarios.py` |
| MW-003 | Debt items 10, 20, 21, 22 rewritten against the code | `docs/architecture/TECHNICAL_DEBT.md` |
| MW-004 | Health components declare `required`; an `unknown` required component degrades overall status | `backend/app/api/system.py` |
| MW-005 | SEC-11 no longer claims a CI job that does not exist | `backend/app/validation/security_checks.py` |
| MW-006 | SEC-10 names the blocking CI step instead of describing it as missing | `backend/app/validation/security_checks.py` |

Supporting changes: `AGENTS.md` records the new invariants; the CI stack job
asserts the health contract (status vocabulary, the `required` flag, and the
degradation rule).

## Why the risk scenarios changed shape

Before, four scenarios returned `blocked` with the reason "no execution gateway
exists in this release". That was true before B4 and false after it. Keeping the
reason would have been a false statement; deleting the scenarios would have lost
coverage. The implementation drives `ExecutionGateway.submit` with a
`SimulatedVenue` configured for each behaviour:

| Scenario | Behaviour exercised | Assertion |
| --- | --- | --- |
| RS-12 | `FillBehaviour.REJECT` | state `rejected`, zero fills, reason contains `venue_rejected` |
| RS-13 | two submissions, one idempotency key | `replayed` true, one order row |
| RS-14 | `FillBehaviour.ACK_ONLY` then refresh | state stays `acknowledged`, zero fills |
| RS-15 | `FillBehaviour.PARTIAL` | state `partially_filled`, filled quantity below the intent |

The gateway writes orders, fills and audit rows, so each scenario builds its own
in-memory SQLite database from the real metadata and disposes it afterwards. A
validation job therefore never writes to the caller's database, and a test
asserts the order count is unchanged after the suite runs.

The evidence records `venue_capability: simulation_only`. These scenarios prove
gateway behaviour, not broker behaviour; that distinction is now inside the
result rather than in a paragraph someone has to remember.

## Evidence

```
backend: 962 passed, 110 subtests, 2 warnings in 290 s
ruff check app tests migrations: clean (176 files)
ruff format --check: 176 files already formatted
mypy app: clean (117 source files)
risk suite: 24 scenarios, 24 passed, 0 blocked, status "passed"
```

Live stack (rebuilt after the change):

```
GET /api/system/health -> status "degraded"
  database            ok        required=true
  research:scheduler  unknown   required=true    (no lab cycle has run)
  integration:coinbase ok       required=true
  integration:binance unavailable required=false

GET /api/system/architecture -> limitations
  "Market data adapters are registered for: crypto, deriv."
  "Execution adapters are registered for: deriv."
  "Divisions without a data adapter: commodities, forex, indices, metals, stocks."
  "Registered venues: simulated."
  "No registered venue claims verified order or sandbox submission; every order stays inside the simulator."
  "No quantum hardware provider is connected; results come from simulators or quantum-inspired classical methods only."
```

## What this increment does not claim

- The overall status is `degraded` on a fresh deployment **by design**. That is
  the honest reading: a required component has never run.
- The risk suite status is `passed` for gateway behaviour. It is not evidence
  that a broker accepts, rejects or partially fills anything.
- SEC-11 is still `unverified`. Removing a false claim is not adding a control.

## Remaining Phase 1 work

MW-007 (alert delivery), MW-008 (shared rate limiter), MW-009 (health history)
and the secret-scan job behind MW-005. Each is a new component rather than a
correction, so each needs its own increment and tests.
