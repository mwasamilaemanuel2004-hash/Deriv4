# B4 — Execution Gateway

Status: IMPLEMENTED and TESTED against the in-process simulator. No real venue is
connected, and no code path can place a live order in this release.

## Why it exists

Before B4 the platform could decide (Mother Brain), veto (Risk Guardian) and
record intent (`Order`, `Execution`, `Position` tables), but nothing enforced the
distance between a decision and a venue. B4 adds that distance as a single
component with a fixed order of authority.

```
intent
  -> mode pre-check          refuse research, backtest, disabled live
  -> idempotency             return the stored order for a known key
  -> Hard Risk               independent veto, notional cap
  -> mode authorization      the existing execution gate
  -> router                  pick a venue that has demonstrated the capability
  -> builder                 validate against that venue's rules
  -> submit / capture / reconcile
```

Each step can only refuse. None of them can enlarge an order.

## Modules

| Module | Responsibility |
| --- | --- |
| `app/execution/contracts.py` | `OrderIntent`, `InstrumentRules`, `OrderDraft`, `CapabilityClaim`, `VenueFill`, `SubmissionAck`, `VenueOrderStatus`, `ReconciliationReport`, `VenueError`, `NoEligibleVenue` |
| `app/execution/orders.py` | `OrderBuilder`: validation and notional, never repair |
| `app/execution/lifecycle.py` | the order state machine, the only legal edges |
| `app/execution/router.py` | venue selection, health, published-cost tiebreak |
| `app/execution/gateway.py` | `ExecutionGateway`: submit, refresh, cancel, reconcile |
| `app/execution/adapters/simulated.py` | deterministic simulator, `simulation_only` |
| `app/execution/factory.py` | the one gateway the API uses |
| `app/api/execution.py` | the operator surface |

## Capability claims

An adapter states what it has demonstrated. The router refuses anything else.

| Capability | Meaning |
| --- | --- |
| `simulation_only` | fills are generated in process; nothing leaves the machine |
| `verified_public_data` | public market data has been fetched and checked |
| `verified_account_access` | the account endpoint answered for this credential |
| `verified_sandbox_submission` | an order was accepted by the venue's documented sandbox |
| `verified_order_submission` | an order was accepted by the live venue |
| `restricted` | the venue is not available in this jurisdiction |
| `disconnected`, `unavailable` | no usable connection |

A mode maps to the capability it needs:

| Mode | Capability required |
| --- | --- |
| `paper` | `simulation_only` |
| `sandbox` | `verified_sandbox_submission` |
| `live` | `verified_order_submission` |
| `research`, `backtest` | none — these modes never route |

Today the only registered adapter claims `simulation_only`. A `sandbox` or
`live` order therefore fails with `no_eligible_venue` and a per-venue reason.
That is the correct outcome, not a bug.

## Order lifecycle

```
created -> validating -> risk_approved -> routing -> ready_to_submit
        -> submitted -> acknowledged -> partially_filled -> filled
                              |               |
                              +-> cancel_pending -> cancelled
                              +-> unknown -> (reconciled) -> acknowledged|filled|cancelled|rejected|failed
        rejected / expired / failed are terminal
```

Rules the machine enforces:

- `filled` is only reachable from a state that already knows about fills.
- A submission that times out becomes `unknown`, never `failed`. Only
  reconciliation, which has asked the venue, may resolve it.
- Terminal states have no outgoing edges.
- Every edge is written to `order_events` with actor, reason and detail. Rows are
  append-only; the history is the evidence a state was reached.

## Hard Risk inside the gateway

The gateway calls `RiskGuardian.evaluate` itself and treats the result as final:

- `verdict` of `block` or `emergency_stop`, or `approved_size <= 0` → the order is
  recorded as `rejected` with code `risk_blocked` and the guardian's reasons.
- `approved_size` is a notional cap. If the order is larger, the quantity is
  reduced to `approved_size / price`, floored to the venue's quantity step.
- If the floored quantity is below the venue minimum quantity or minimum notional,
  the order is refused (`risk_cap_below_minimum`). A minimum is never satisfied by
  rounding up: that would exceed the risk the operator approved.

The gateway does not accept a risk verdict from the caller.

## Idempotency and duplicates

- `orders.idempotency_key` is unique. A repeated key returns the stored order with
  `replayed: true`; nothing is submitted twice. A concurrent insert that loses the
  race is rolled back and replayed.
- A key belonging to another user is `idempotency_conflict`, not a replay.
- Separately, a second order for the same account, symbol, side and strategy that
  is still working (or was just filled) within 60 seconds is refused as
  `duplicate_order`.

## Fills, positions and reconciliation

- Fills are captured from the venue, not assumed from the intent. Each fill is
  stored once, keyed by `provider_execution_id`.
- `verification_status` is `simulated` for the simulator and `venue_reported` for a
  real venue. Nothing is labelled verified without venue evidence.
- Positions are updated from fills. With no fills there is no position.
- `reconcile` compares stored fills against the venue and reports
  `missing_fill`, `unknown_fill`, `quantity_mismatch`, `unknown_order` and
  `position_mismatch`. Each run is persisted in `execution_reconciliations`.
- Balances are not reconciled: the platform holds no internal balance ledger, and
  inventing one to make the comparison pass would be worse than admitting the gap.

## API

| Method | Path | Permission | Notes |
| --- | --- | --- | --- |
| GET | `/api/execution/venues` | `trade.read` | adapters, health, what each mode can reach |
| GET | `/api/execution/orders` | `trade.read` | own orders only |
| POST | `/api/execution/orders` | `trade.write` | 201 even when refused, with `accepted: false` and reasons |
| GET | `/api/execution/orders/{id}` | `trade.read` | 404 for another user's order |
| POST | `/api/execution/orders/{id}/refresh` | `trade.write` | poll the venue, capture new fills |
| POST | `/api/execution/orders/{id}/cancel` | `trade.write` | 409 when the order is not working |
| POST | `/api/execution/reconcile` | `trade.write` | writes a reconciliation record |
| GET | `/api/execution/costs` | `trade.read` | measured fees and slippage, or `no_fills` |

Refusal codes returned to a caller: `live_disabled`, `mode_not_executing`,
`risk_input_unavailable` (422), `account_not_found` (404), `order_not_found`
(404), `order_not_cancellable` (409), plus the gateway's order-level reasons
(`risk_blocked`, `mode_gate`, `no_eligible_venue`, `duplicate_order`,
`position_mismatch`, `venue_rejected`, and the builder's codes).

## Risk inputs and their provenance

`equity`, `drawdown_pct` and exposure are either read from the latest
`portfolio_snapshots` row for the account or supplied by the caller. The response
labels the source as `portfolio snapshot <id>` or `caller_supplied`. A caller
supplied equity is unverified input and is recorded as such; it is not a measured
balance. When neither exists the request is refused with
`risk_input_unavailable`.

## What is not built

- No real venue adapter. Deriv, Binance, Coinbase, OANDA and IBKR remain
  `unavailable` for execution until a submission is demonstrated against the
  provider's own sandbox.
- No scheduler: `refresh` and `reconcile` are called by the operator or a future
  worker. Until then a working order is only updated when something asks.
- No balance ledger, therefore no balance reconciliation.
- No partial-cancel, no replace/amend, no bracket-leg tracking beyond the parent
  order.
- No frontend surface. The gateway is reachable through the API and the OpenAPI
  document.

## Tests

| File | Covers |
| --- | --- |
| `tests/test_execution_contracts.py` | rule validation, capability claims, every lifecycle edge, routing in each mode, GTD, cost tiebreak |
| `tests/test_order_builder.py` | 26 builder refusals and acceptances, alignment, stop direction, bracket completeness |
| `tests/test_execution_gateway.py` | full pipeline, event history, fills, positions, risk veto, risk cap, duplicates, idempotency, timeout, cancel, reconciliation, close-position |
| `tests/test_api_execution.py` | authentication, roles, ownership isolation, refusal codes, costs, event history |
| `tests/test_migrations.py` | 0008 upgrade and downgrade |
