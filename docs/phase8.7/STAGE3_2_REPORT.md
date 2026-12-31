# Stage 3.2 — Unified execution governance

**Commit:** `616efe1` (baseline for this report) · **Branch:** `phase4-pr11-integration`
**Status:** OPEN — the seam is audited and pinned, but not yet closed.

## What exists

Two execution paths, and they do not touch each other.

| Path | Entry | Reaches a broker? |
|---|---|---|
| Simulator | `POST /api/execution/orders` → `ExecutionGateway.submit` (`app/api/execution.py:285`) | **No.** Its own capability payload says so: *"Only the in-process simulator is registered, so no request can reach a broker."* |
| Venue | `app/execution/live_gateway.py` + `BybitAdapter` / `BinanceAdapter` | **Not reachable.** No route, no caller. |

## The gap, stated plainly

Stage 3.2 asks for one authoritative path. Today the safe property holds for the wrong reason: the
venue path is unreachable, not gated. That is the opposite of a governance design — it means the
first person to wire a route gets to choose the rules.

The two paths also use different vocabularies for the same facts: `ExecutionGateway` uses
`GatewayError` codes, the venue path uses `Refusal` plus `SubmissionState`. Nothing maps between
them, so a route that bridged them would silently translate `SUBMISSION_UNKNOWN` into a 4xx.

## What was done

`backend/tests/test_execution_authority.py` pins the seam so it cannot widen by accident:

1. No module under `app/api/` may reference a venue adapter.
2. No module under `app/api/` may reference `live_gateway`.
3. `live_gateway` may be imported by no application module other than itself.
4. The one order route must keep going through `ExecutionGateway`.

These fail on any new bypass, and they fail on the intended fix too — which is the point: closing the
seam is a reviewed change, not a quiet import.

## What closing it requires

1. Decide the direction: either `ExecutionGateway` gains a venue backend, or `live_gateway` becomes
   the only submit path and `ExecutionGateway` keeps validation and risk.
2. Map `Refusal` and `SubmissionState` onto the API error contract without collapsing
   `SUBMISSION_UNKNOWN` into a rejection. A 409 with the state name is acceptable; a 400 "rejected"
   is not.
3. Bind `RiskApproval` to the exact order (user, account, venue, environment, strategy, symbol, side,
   quantity, notional, expiry, single use) and re-validate immediately before submission.
4. Add the route, then delete rule 3 above and replace it with a test that the route calls the venue
   gateway exactly once.
5. Prove it with a fake venue end to end, then a sandbox order.

## Blockers

- None technical. The next step is a design decision about which path owns submission.
- Sandbox verification still needs demo credentials (`BYBIT_DEMO_*`, `BINANCE_TESTNET_*`) and egress.

## Honest status

| Criterion | Status |
|---|---|
| One unified execution authority | **NOT_IMPLEMENTED** |
| No legacy risk bypass | **TESTED** (invariant tests; there is no bypass because there is no route) |
| Account-scoped execution | **TESTED** (both paths check ownership) |
| Mandatory live RiskApproval | **IMPLEMENTED** for the simulator path (`step_up.require`); **NOT_IMPLEMENTED** on the venue path |
| No duplicate order after uncertainty | **TESTED** (gateway guards; see `tests/test_live_gateway.py`) |
