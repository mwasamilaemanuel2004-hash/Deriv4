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
| `app/execution/sizing.py` | `ContractSpec`, `SizingKind`, `SizingOutcome`, `size_position`: the sizing stage, including which constraint bound the size |
| `app/execution/evidence.py` | `Evidence`, `collect`: kill switch, proof gate and quote age, read from the database |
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

## Evidence, Hard Risk, routing, then sizing

These stages run in this order, and none of them trusts the caller.

### 1. Evidence (`app/execution/evidence.py`)

The gateway reads three facts from the database before risk is asked anything:

| Fact | Source | Effect in `sandbox` / `live` | Effect in `paper` |
| --- | --- | --- | --- |
| Operator kill switch | `system_flags.emergency_stop` | `RiskContext.kill_switch` → `emergency_stop` | same |
| Strategy proof standing | `strategy_champions` for (division, symbol) | not the champion → `strategy_approved=False` → `block` | recorded only |
| Quote age | `intent.quote_at` | undated, stale (>60 s) or future-dated → `data_fresh=False` → `block` | recorded only |

The caller may tighten these flags but never loosen them: `kill_switch` is
OR-ed, `strategy_approved` and `data_fresh` are AND-ed. A strategy can pause
itself; only the operator's flag row can clear the kill switch, and only a
promoted champion can satisfy the proof gate. Everything the gateway saw is
stored on the order in `orders.evidence`, so a paper order can never be mistaken
for a proven one.

### 2. Hard Risk (`app/orchestration/risk_guardian.py`)

The gateway calls `RiskGuardian.evaluate` itself and treats the result as final:

- `verdict` of `block` or `emergency_stop`, or `approved_size <= 0` → the order is
  recorded as `rejected` with code `risk_blocked` and the guardian's reasons.
- `approved_size` is a notional cap. It is handed to sizing, not applied here.
- The gateway does not accept a risk verdict from the caller.

### 3. Routing (`app/execution/router.py`)

Routing runs before sizing because the venue decides the contract mechanics. A
size computed for one venue's specification and submitted to another is a wrong
number, so the gateway asks the router which venue will accept the order, then
sizes with exactly that venue's `InstrumentRules`. An order no venue will accept
is refused as `no_eligible_venue` before any sizing arithmetic runs.

### 4. Sizing (`app/execution/sizing.py`)

Every formula belongs to `app/markets/sizing.py`; this stage only chooses one and
records what it did. The venue declares the contract mechanics in
`InstrumentRules.spec` (`spot`, `cfd`, `forex`, `futures`, `deriv_stake`).

- With a spec, a stop price and `risk_fraction`: the quantity is whatever loses at
  most `risk_fraction × equity` if the stop is hit, then capped by the approved
  notional and by the requested quantity. `sizing_method = risk_budget`,
  `verification = venue_spec`, and `estimated_risk` is the money at risk.
- Without a spec or a stop: `approved_notional / price`, floored to the quantity
  step. `sizing_method = notional_cap`, `verification = notional_cap`,
  `estimated_risk = null`. The record says the risk is unknown rather than
  implying it was measured.
- A budget that cannot buy the venue minimum is refused
  (`risk_cap_below_minimum`). A minimum is never satisfied by rounding up.
- `method` names the formula that ran; `binding` names the constraint that
  produced the final quantity. A risk-budget size trimmed by the notional cap is
  `method=risk_budget`, `binding=notional_cap`; a strategy request below both is
  `binding=requested`. The two differ often enough that reporting only the
  formula would misdescribe the number.
- Everything is stored in `orders.sizing_method` and `orders.sizing_detail`
  (method, binding, inputs, formula, rounding, units, estimated risk, notes).

The simulator declares a `spot` spec for `BTC-USD` (one unit is one base unit)
and none for the other instruments, so those fall back to the notional cap and
say so.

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
| POST | `/api/execution/orders` | `trade.write` | 201 even when refused, with `accepted: false` and reasons; the mode field is accepted as `mode` or `execution_mode`, and an unknown field is 422 rather than silently ignored |
| GET | `/api/execution/orders/{id}` | `trade.read` | 404 for another user's order |
| POST | `/api/execution/orders/{id}/refresh` | `trade.write` | poll the venue, capture new fills |
| POST | `/api/execution/orders/{id}/cancel` | `trade.write` | 409 when the order is not working |
| POST | `/api/execution/reconcile` | `trade.write` | writes a reconciliation record |
| GET | `/api/execution/costs` | `trade.read` | measured fees and slippage, or `no_fills` |

Refusal codes returned to a caller: `live_disabled`, `mode_not_executing`,
`risk_input_unavailable` (422), `account_not_found` (404), `order_not_found`
(404), `order_not_cancellable` (409), plus the gateway's order-level reasons
(`risk_blocked`, `mode_gate`, `no_eligible_venue`, `duplicate_order`,
`position_mismatch`, `venue_rejected`, `risk_cap_below_minimum`,
`sizing_input_invalid`, and the builder's codes).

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
- No market calendar, so `market_open` stays `true`. A closed-market check
  needs a per-instrument schedule that no provider has supplied yet.
- No bot pause source: the `bots` table is not consulted, because no bot row is
  yet tied to an `agent_id` that submits intents.
- No execution failure-rate history: `execution_failure_rate` is accepted by the
  risk engine but nothing computes it from past orders.
- No adapter supplies `quote_at` yet, so strict modes refuse every order for a
  stale quote. That is the intended fail-closed behaviour until a provider
  timestamps its prices.
- The frontend panel is read-only: it shows venues, orders, sizing records and
  evidence, and cannot submit an order.

## Tests

| File | Covers |
| --- | --- |
| `tests/test_execution_contracts.py` | rule validation, capability claims, every lifecycle edge, routing in each mode, GTD, cost tiebreak |
| `tests/test_order_builder.py` | 26 builder refusals and acceptances, alignment, stop direction, bracket completeness |
| `tests/test_execution_gateway.py` | full pipeline, event history, fills, positions, risk veto, risk cap, duplicates, idempotency, timeout, cancel, reconciliation, close-position |
| `tests/test_api_execution.py` | authentication, roles, ownership isolation, refusal codes, costs, event history |
| `tests/test_execution_sizing_evidence.py` | sizing formulas per contract kind, the notional fallback, the requested-size cap, the binding constraint, kill switch, proof gate, quote age, caller flags that can only tighten |
| `tests/test_migrations.py` | 0008 and 0009 upgrade and downgrade |
