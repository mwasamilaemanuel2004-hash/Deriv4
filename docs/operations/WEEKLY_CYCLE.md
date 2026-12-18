# Weekly rest and restart cycle

The platform needs a week with an edge to it: a moment when short-term risk is
taken off the table, a day of quiet study, and a disciplined restart. This
document describes what is implemented, and — just as important — what is not.

Code: `backend/app/schedule/` (`policy`, `cycle`, `plan`, `sessions`),
`backend/app/api/schedule.py`, migration `0013` (`positions.horizon`),
panel line in `frontend/src/CapitalPanel.tsx`.

## Policy

| Field | Default |
| --- | --- |
| timezone | `Africa/Dar_es_Salaam` (EAT, UTC+3) |
| shutdown | Friday 18:00 |
| restart | Saturday 18:00 |
| close short-term | yes |
| preserve long-term | yes |
| version | 1 |

Times are wall-clock in the policy timezone, because the operator's Friday 18:00
is a wall-clock fact rather than a fixed UTC offset. The policy lives in code
(`DEFAULT_POLICY`) so a change is a reviewed diff with a version bump, not a
silent settings edit.

## Phases — `GET /api/schedule`

| Phase | Meaning |
| --- | --- |
| `trading` | normal operation; short-term entries allowed |
| `rest` | from the shutdown until the restart: no new short-term entries |
| `restart` | the restart window is being processed |

The phase is derived from the clock and the policy on every call. Nothing is
cached, so a clock correction cannot leave the system believing it is in a phase
it is not. `seconds_until_transition` is returned with every response.

## Position classification — `positions.horizon`

| Value | Shutdown behaviour |
| --- | --- |
| `short_term` | a close is *considered*; it happens only when the venue is open and the gate permits |
| `long_term` | preserved; reported with its weekend exposure flags |
| `unclassified` | **never closed automatically** — the plan asks for a classification |

Classification is explicit, never inferred from `opened_at`. Age is not intent.
The migration backfills every existing row as `unclassified`, which is the safe
direction: nothing is closed on the strength of a guess.

`POST /api/schedule/classify` sets it (requires `system.operate`).

## The shutdown plan — `GET /api/schedule/shutdown-plan`

One row per open position, with an action and the reason:

| Action | Meaning |
| --- | --- |
| `close_ready` | the venue is open and the execution gate would permit a close; **nothing was submitted** |
| `market_closed` | the venue is closed, so a close cannot be confirmed |
| `not_permitted` | the gate refused, with the unmet checks quoted (for example `authorization`, `live_trading_enabled`) |
| `preserved` | long-term, or the policy keeps short-term positions |
| `needs_classification` | no horizon recorded |
| `already_closed` | nothing to do |

The permission check runs the real gate (`app.execution.modes.authorize`) with
`live_enabled=False`, so the reason shown is the reason the platform would
actually give. With live trading disabled — the default — every short-term close
reports `not_permitted` and quotes `live_trading_enabled`. That is the honest
answer, not a simulated success.

The response carries `note: "Assessment only. No order was submitted, cancelled
or closed by this endpoint."`

## What is implemented

| Item | Status |
| --- | --- |
| Policy, phase derivation, next transition | IMPLEMENTED, TESTED |
| Explicit horizon classification + migration | IMPLEMENTED, TESTED |
| Shutdown assessment with real gate reasons | IMPLEMENTED, TESTED |
| Plan exposed in the dashboard panel | IMPLEMENTED, TESTED |

## What is not implemented — stated plainly

| Item | Status | Why |
| --- | --- | --- |
| Submitting the closing orders | NOT IMPLEMENTED | needs a verified execution adapter per venue and owner authorization; the gate currently refuses every live close |
| Cancelling pending short-term entry orders | NOT IMPLEMENTED | same dependency |
| Provider-confirmed closure verification and reconciliation | NOT IMPLEMENTED | no live adapter to reconcile against |
| Long-term position risk report (margin, funding, gap, liquidation) | PARTIAL | only the weekend-loss flag is computed; margin and funding need provider state |
| Scheduled job that runs the shutdown at 18:00 EAT | NOT IMPLEMENTED | needs a persisted phase cursor and a notification decision so the worker does not alert every hour |
| Weekly intelligence report (§9) | NOT IMPLEMENTED | depends on verified trade history that does not exist yet |
| Settings UI to edit the schedule | NOT IMPLEMENTED | policy changes stay a reviewed code change until the admin portal exists |

## Rest mode is not shutdown

During `rest` the platform keeps monitoring risk and sending critical alerts; it
simply stops opening new short-term risk. Nothing in this module disables
monitoring, alerting or the Risk Guardian.
