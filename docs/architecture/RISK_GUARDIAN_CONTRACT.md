# Risk Guardian Contract

Module: `app/orchestration/risk_guardian.py`.

Risk Guardian is an independent authority with veto power. It is a leaf module:
it imports only `app.enums`. Nothing in `markets` or `integrations` can be
imported by it, and no orchestration code can import around it because
`BrainDecision` refuses to construct an executing decision under a veto.

## Inputs

`RiskContext` (all amounts in account currency, `Decimal`):

| Field | Scope |
| --- | --- |
| `equity` | Account |
| `proposed_size` | Trade |
| `daily_pnl` | Account |
| `drawdown_pct` | Portfolio |
| `gross_exposure` | Portfolio |
| `correlated_exposure` | Portfolio / correlation |
| `consecutive_losses` | Strategy |
| `open_positions` | Portfolio |
| `market_open` | Market |
| `kill_switch` | Account / operator |
| `bot_paused` | Bot |
| `strategy_approved` | Strategy |

## Limits

`RiskLimits` defaults:

| Limit | Default | Behaviour |
| --- | --- | --- |
| `max_drawdown_pct` | 10% | Block, scope portfolio |
| `daily_loss_limit` | not configured | Block when configured and breached |
| `max_consecutive_losses` | 5 | Block |
| `max_exposure_pct` | 20% | Block when fully consumed, reduce otherwise |
| `max_position_size_pct` | 5% | Reduce to the cap |
| `max_correlated_exposure_pct` | 30% | Block |
| `allow_new_positions` | true | Block when false |

`None` means "not configured", never "unlimited". `validate()` raises
`RiskConfigurationError` for non-positive limits, so a misconfigured deployment
fails loudly instead of silently allowing everything.

## Verdicts

`RiskVerdict`:

| Verdict | Meaning | `veto` |
| --- | --- | --- |
| `ALLOW` | No breach | false |
| `REDUCE` | Only the position-size cap was breached; `approved_size` is the cap | false |
| `BLOCK` | At least one hard breach | true |
| `EMERGENCY_STOP` | Kill switch | true |

`approved_size` is `0` for `BLOCK` and `EMERGENCY_STOP`.

Every breach is a `RiskBreach(scope, code, message, limit, observed)` where scope
is one of `ACCOUNT`, `PORTFOLIO`, `MARKET`, `STRATEGY`, `BOT`, `TRADE`. The
decision is deterministic and fully explained by `reasons`.

## Ordering (first match wins)

1. Kill switch -> `EMERGENCY_STOP`.
2. Non-positive equity -> `BLOCK`.
3. `allow_new_positions` false -> `BLOCK`.
4. Market closed -> `BLOCK`.
5. Bot paused -> `BLOCK`.
6. Strategy not approved -> `BLOCK`.
7. Drawdown limit -> `BLOCK`.
8. Daily loss limit -> `BLOCK`.
9. Consecutive losses -> `BLOCK`.
10. Exposure / correlated exposure -> `BLOCK` (or reduce if capacity remains).
11. Position size cap -> `REDUCE`.

## Emergency stop

`kill_switch=True` is final. `MotherBrain` maps it to `EMERGENCY_MODE`, and an
operator `PAUSE` cannot downgrade it (tested).

## Live execution

Risk Guardian does not know about `LIVE_TRADING_ENABLED`. That flag is enforced
in two other places: `POST /api/trades` and `ExecutionPolicy`. A future gateway
must check it again. This is deliberate defence in depth, not duplication of
policy in Risk Guardian.

## Phase 2 work

- Persist each assessment to `risk_assessments` with the decision id.
- Feed `drawdown_pct`, exposure and consecutive losses from real positions.
- Add per-strategy and per-bot limit sets from the database.
- Add correlation matrices once more than one division is live.
