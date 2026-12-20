# Temperament: emotion as a brake

An agent that feels nothing takes every trade its rules permit. An agent with
unmanaged feeling takes the wrong ones: it doubles the size after a loss to get even,
and it raises size after a winning streak because it feels invincible. Both are
well-documented ways to lose an account that had an edge.

`app/intelligence/temperament.py` models the protective half of temperament and
nothing else.

## The invariant

Emotion in this system can only reduce risk.

| Guarantee | How it is enforced |
|---|---|
| A multiplier above 1 is impossible | `TemperamentState.__post_init__` raises unless `0 < size_multiplier <= 1` |
| A position is never enlarged | `applied_to()` returns `min(approved, approved * multiplier)` |
| A strategy that is doing fine is left alone | a calm record returns exactly `1` and no prohibitions |
| Exits are never blocked | the gateway applies prohibitions to entries only |
| Hard Risk always wins | the multiplier is applied to `RiskDecision.approved_size`, so it can only lower a limit that Risk Guardian already set |

A test loops 3000 random input combinations and asserts the multiplier stays inside
`(0, 1]` and that `applied_to(1000) <= 1000`.

## What it reacts to

| Observation | Response |
|---|---|
| drawdown ≥ 2% / 5% / 10% | size × 0.75 / 0.5 / 0.25 |
| 1 / 2 consecutive losses | size × 0.9 / 0.5 |
| 3 consecutive losses | `no_new_entry`: new entries refused until a win is recorded |
| daily loss ≥ 2% of equity | size × 0.5 |
| 4+ consecutive wins | `no_size_increase`: risk may not be raised while the streak lasts |
| volatility ≥ 1.5× baseline | size × 0.75 |

Every input is a fact about what happened. None of them is a forecast, and none of
them can be read as a reason to trade.

## Where it is applied

The execution gateway calls `assess()` inside `_size_order()`, using the values already
carried by `RiskContext` — `drawdown_pct`, `consecutive_losses`, `daily_pnl`, `equity`
and `win_streak`. A refusal is a normal gateway rejection with the code
`temperament_block`, and the reasons appear in `order.sizing_detail["notes"]`.

The tests prove the wiring, not just the module: a risk context with three consecutive
losses produces a rejected order carrying `temperament_block`, and a close order under
the same context is not blocked by it.

## What it deliberately does not do

- It does not generate signals. Feeling cautious is not a reason to trade.
- It does not override Risk Guardian. It is applied to the size Risk Guardian approved.
- It does not model euphoria as permission. A streak forbids raising risk; it never
  grants it.
- It does not infer a win streak that the caller did not supply. `win_streak` defaults
  to zero in `RiskContext`, so the euphoria rule only fires when a caller fills it in.
  That limitation is recorded in the capability registry rather than papered over.

## Why this shape

The request was for an agent with emotions that is careful, chooses wisely and stays
disciplined. Fear that shrinks a position after a drawdown is discipline. Fear that
closes a position because the agent feels bad is noise. Only the first is implemented,
because only the first can be tested, and only the first cannot lose money on its own.
