# Capital, sessions and the pre-trade checklist

Three questions an operator asks before any order, answered with arithmetic
instead of optimism:

1. Is this hour the right one for this market?
2. Can this balance afford this instrument at this risk?
3. Does this trade pass the rules I said I would follow?

Code: `backend/app/capital/` (`tiers`, `sessions`, `feasibility`, `suitability`,
`checklist`), API `backend/app/api/capital.py`, panel `frontend/src/CapitalPanel.tsx`.

Nothing in this package places an order, changes a limit or overrides the Risk
Guardian. The checklist is advisory; the Guardian's veto and the execution gate
remain the only things that can stop a trade.

## 1. Sessions — `GET /api/capital/sessions`

Windows are stored in UTC and shown in EAT (UTC+3). Each market reports one of
`preferred`, `open`, `always_open`, `closed`.

| Division | Venue hours (UTC) | Preferred window (UTC) | Preferred window (EAT) |
| --- | --- | --- | --- |
| Forex | Sun 21:00 – Fri 21:00 | 07:00–16:00 | 10:00–19:00 |
| Metals | Sun 23:00 – Fri 22:00 | 12:00–17:00 | 15:00–20:00 |
| Indices | 13:30–20:00 Mon–Fri | 13:30–15:30 | 16:30–18:30 |
| US stocks | 14:30–21:00 Mon–Fri | 14:30–16:30 | 17:30–19:30 |
| Crypto | round the clock | 12:00–16:00, 21:00–23:00 | 15:00–19:00, 00:00–02:00 |
| Commodities | 13:00–19:00 Mon–Fri | 13:00–17:00 | 16:00–20:00 |
| Deriv synthetics | round the clock | 07:00–16:00 Mon–Fri | 10:00–19:00 |

Two honest caveats, both encoded in the module:

- **The synthetics window is a discipline rule, not a market property.** A
  synthetic index has no participants and no session; the note says so.
- **The venue decides, not this table.** Holidays and daylight-saving shifts are
  not modelled. The windows are a planning aid; the broker's clock is the truth.

## 2. Capital and objectives — `GET /api/capital/plan`

`amount` is classified into a tier (A: 1–10, B: 10–50, C: 50–100, D: above 100).
Each tier returns its focus and its caution — for example, that at micro size a
single spread can exceed a 1% risk budget.

With `target` and `days`, the endpoint returns the compound rate the target
demands and a verdict:

| Verdict | Meaning |
| --- | --- |
| `feasible` | the required annual rate is at or below 100% |
| `aggressive` | between 100% and 300% a year |
| `not_feasible` | above 300% a year — refused as unreachable without ruin risk |
| `invalid` | target below start, zero days, non-positive numbers |

The response carries `note: "This is arithmetic on the objective, not a
forecast."` No strategy, model or agent in the platform may promise the rate.

## 3. Suitability — `POST /api/capital/suitability`

Given equity, a risk fraction and an instrument's `min_stake`, `spread_cost` and
`commission`, the answer is `suitable` or not, with the arithmetic in `reasons`.
A $5 account risking 1% has a $0.05 budget; a $0.35 minimum stake is refused
because the smallest trade already costs seven times the budget.

## 4. Pre-trade checklist — `POST /api/capital/checklist`

| Rule | Fails when |
| --- | --- |
| `risk_per_trade` | risk exceeds 1% of equity |
| `daily_stop` | today's loss has reached the configured daily limit |
| `reward_to_risk` | reward is below 2× risk |
| `trades_per_day` | the day's trade count has reached the cap (default 3) |
| `no_martingale` | the stake is larger than the previous stake |
| `session` | the market is not in its preferred or always-open state |

A rule whose input is missing reports `unknown`, never `pass`: if no daily loss
limit is configured, `daily_stop` says it cannot be checked. That distinction is
the difference between "safe" and "not measured".

## Status

| Item | Status |
| --- | --- |
| Tier classification, feasibility, suitability, checklist | IMPLEMENTED, TESTED |
| Session windows | IMPLEMENTED, TESTED (holidays and DST NOT MODELLED) |
| Capital panel in the dashboard | IMPLEMENTED, TESTED |
| Currency conversion between USD, USDT, USDC and broker currencies | NOT IMPLEMENTED — no verified rates, so the API does not pretend |
| Wiring the checklist into the order path as a soft gate | NOT IMPLEMENTED — the Guardian remains the only gate |
| Strategy↔horizon matching | NOT IMPLEMENTED |
