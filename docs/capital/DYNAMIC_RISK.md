# Dynamic risk: adjustable during good conditions, never above the class ceiling

Status: **IMPLEMENTED and TESTED**; gateway gate wired (`EXE-02`) and eligibility enforced
before an order row exists (`CIS-03`).

## 1. Why a fixed risk figure is wrong

A fixed risk-per-trade is the safest default and the wrong answer in every state of the world.
When volatility is extreme, the regime is unproven, drawdown is accumulating or the feed is
stale, the correct budget is smaller. When conditions are clean, the correct budget is the
class base — not more.

So the multiplier moves between **0.25x and 1.0x** of the class budget:

| Condition | Multiplier |
|---|---|
| regime quality < 0.5 | x0.5 |
| regime quality < 0.75 | x0.75 |
| volatility percentile > 0.9 | x0.5 |
| volatility percentile > 0.8 | x0.75 |
| drawdown >= 20% from peak | x0.25 |
| drawdown >= 10% from peak | x0.5 |
| feed older than 60 s | **halted** (budget 0) |
| stacked conditions | floor at x0.25, never zero |

Reason strings (`REGIME_UNPROVEN`, `VOLATILITY_EXTREME`, `DRAWDOWN_SEVERE`, `DATA_STALE`,
`FLOOR_APPLIED`) travel with the decision, so a smaller order can be explained later.

## 2. The ceiling is not negotiable

The multiplier never exceeds 1.0x. "Risk should go higher when the market is good" is a
legitimate wish, and the honest answer is: **to the class base, and no further without a Hard
Risk limit change approved by the owner**. A market condition is not a mandate to raise a risk
limit. `assess(..., risk_budget_override=...)` refuses any override above the class budget,
so the ceiling cannot be bypassed by calling the sizing path directly.

## 3. The gate

`app/execution/authorization.py` composes three authorities:

1. `budget_for` — today's budget from the class and the conditions.
2. `assess` — the TRADE / WAIT / NOT_FEASIBLE / BLOCKED verdict at that budget.
3. `pretrade_check` (the C++ kernel) — tick grid, notional cap, price collar.

Only then is an order authorised. `ExecutionGateway` accepts an optional `authorizer`; when
present, a refusal raises `GatewayError("authorization_denied", codes)` **before** an order
row is written, so a failed screen has nothing to reach a venue with. With no authoriser
configured, existing behaviour is unchanged.

## 4. What the tests prove

`tests/test_execution_authorization.py`, 16 tests and 4 subtests, against the real gateway and
the real simulator:

| Claim | Test |
|---|---|
| a refused order leaves no order row and no venue submission | `test_a_refused_order_never_reaches_the_venue_or_the_ledger` |
| an authorised order passes the gate and reaches the ledger | `test_an_authorised_order_passes_the_gate_and_reaches_the_ledger` |
| kernel tick-grid and collar refusals surface as codes | `test_a_price_off_the_kernel_tick_grid_is_refused`, collar case |
| stale data blocks before sizing | `test_stale_data_blocks_before_sizing` |
| budget never exceeds the base and floors at 0.25x | `test_the_effective_budget_never_exceeds_the_class_base` |
| fractional sizes are refused, not rounded | `test_a_fractional_authorised_size_is_refused_rather_than_rounded` |
| a missing stop is a refusal | `test_a_missing_stop_is_a_refusal_not_a_default` |

## 5. Not done

- Hard Risk is unchanged and still runs after this gate; the gate is a floor, not a substitute.
- Mother Brain does not yet pass a live `MarketCondition` — the regime/volatility inputs exist
  as calculators, not as a wired feed (`CIS-03b`).
- No persistence yet of which multiplier applied to which order (`CIS-04`).
