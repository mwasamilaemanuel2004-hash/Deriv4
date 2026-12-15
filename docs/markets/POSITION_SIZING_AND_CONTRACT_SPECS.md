# Position sizing and contract specifications

Code: `backend/app/markets/sizing.py`. Tests:
`backend/tests/test_position_sizing.py` (34 reference cases). The module computes
a size from a risk budget; it never approves a trade. Hard Risk
(`app/orchestration/risk_guardian.py`) keeps the veto and can reduce or zero the
size afterwards.

## 1. Why one formula is wrong

A "lot" is not a universal unit. Sizing the same way across markets produces
orders that are 100× too large (a forex lot is 100,000 units) or rejected by the
venue (a crypto order below the step size). The module therefore has one function
per market shape, each taking that market's contract specification.

Shared rules, enforced everywhere:

1. Size comes from the risk budget: `equity × risk_fraction`.
2. Quantities are rounded **down** to the provider's step, never up.
3. When the smallest valid order exceeds the budget, raise `RiskBudgetError` —
   never quietly increase the risk.
4. All arithmetic is `Decimal`. A float anywhere would reintroduce binary
   rounding into a money calculation.
5. Margin must be covered by equity, or the trade is refused.

## 2. Forex

A standard lot is 100,000 units of the base currency. Pip value per lot is:

```
pip_value = contract_size × pip_size × quote_to_account_rate
```

For EURUSD with a USD account: `100,000 × 0.0001 × 1 = 10 USD` per pip per lot.

Size:

```
lots = floor_to_step( (equity × risk_fraction) / (stop_pips × pip_value), lot_step )
```

Worked example, all inputs stated:

| Input | Value |
| --- | --- |
| Equity | 10,000 USD |
| Risk | 1% → 100 USD |
| Stop | 20 pips |
| Pip value | 10 USD per lot |
| Lot step | 0.01 |

`100 / (20 × 10) = 0.5` → **0.50 lots**. A 20-pip loss costs 100 USD.

Same account, 30-pip stop: `100 / 300 = 0.3333…` → **0.33 lots**, because the
step rounds down. The realised risk is 99 USD, not 100.

Same account, quote currency at 0.5 of the account currency: pip value halves to
5 USD, so `100 / 100 = 1.00 lot`.

If the budget buys less than `min_lot`, the trade is rejected. With 100 USD
equity and a 1% risk, the budget is 1 USD, which buys 0.005 lots: below the 0.01
minimum, so `RiskBudgetError`, not a 0.01-lot order that risks 2× the budget.

## 3. CFDs and indices

A CFD has a tick size and a tick value. Risk per unit is
`stop_ticks × tick_value`.

```
quantity = floor_to_step( budget / (stop_ticks × tick_value), quantity_step )
```

Example: equity 10,000, risk 1% (100 USD), 50 ticks of stop, 0.10 USD per tick →
`100 / 5 = 20` units, rounded to the 0.1 step → **20.0**.

## 4. Crypto

### Linear (spot, USDT-margined perpetuals)

Risk per unit is the stop distance in quote currency.

```
quantity = floor_to_step( budget / |entry − stop|, quantity_step )
notional = quantity × entry × contract_multiplier
```

Example: equity 10,000, risk 1%, entry 30,000, stop 29,700 → `100 / 300 =
0.3333…` → **0.33333333 BTC** at a 1e-08 step (the Coinbase `base_increment`).
The realised risk is 99.999999 USD.

Shorts use the same absolute distance: entry 30,000, stop 30,300 gives the same
size.

The minimum notional is checked after sizing. A budget that produces a notional
below the exchange minimum is rejected, because the exchange will reject it
anyway.

### Inverse (coin-margined)

Each contract is worth `contract_multiplier` units of the quote currency, so the
loss per contract is `multiplier × |1 − stop/entry|`.

Example: 100-USD contracts, entry 30,000, stop 29,700 → loss per contract
`100 × 0.01 = 1 USD` → a 100 USD budget buys **100 contracts**. Notional for the
margin check is `100 × 100 = 10,000 USD`.

## 5. Futures

Whole contracts only:

```
contracts = int( budget // (stop_ticks × tick_value) )
```

Example: equity 50,000, risk 1% (500 USD), 10 ticks of stop, 12.50 USD per tick
→ `500 / 125 = 4` contracts. With a 13-tick stop: `500 / 162.5 = 3.07` → **3**
contracts, never 4.

Initial margin must be covered, or the trade is refused. Maintenance margin and
rollover are inputs the caller must supply from the exchange's contract
specification; the module does not invent them.

## 6. Deriv

A Deriv contract's stake **is** the maximum loss, so the budget is the stake:

```
stake = floor_to_step( budget, stake_step ), bounded by [min_stake, max_stake]
```

Example: equity 1,000, risk 2% → **20.00 USD** stake at a 0.01 step. A budget
below the 0.35 minimum stake is rejected.

Durations, tick requirements and payout tables are contract-specific and are not
modelled here; they belong to the contract specification that B1 blocks.

## 7. Risk measures

| Measure | Formula | Note |
| --- | --- | --- |
| Risk budget | `equity × risk_fraction` | fraction in (0, 1]; `2` is rejected as a percentage |
| Notional | `quantity × price × multiplier` | |
| Margin | `notional / leverage` | leverage must be positive |
| ATR stop distance | `atr × multiple` | |
| Volatility-adjusted size | `floor_to_step(budget / (atr × multiple), step)` | |
| Portfolio exposure | `(Σ|qᵢ|·pᵢ, Σqᵢ·pᵢ)` | gross and net |
| Correlated risk | `√(a² + b² + 2abρ)` | two legs, ρ ∈ [−1, 1] |
| Risk of ruin | `(1/(1+edge))^((1−f)/f)` | fixed-fractional approximation |

Risk of ruin assumptions, stated because the number is meaningless without them:
independent trades, constant win rate, constant payoff, no fees, no slippage. It
is a sanity check on risk per trade, not a forecast. With no edge it returns 1.

## 8. What the platform does not know yet

- No real broker contract specification is loaded for forex, metals,
  commodities or indices, so those divisions cannot size a trade.
- Futures margin, rollover and delivery rules are caller-supplied.
- Deriv contract specifications (durations, barriers, payout) are blocked by B1.
- The sizing module is not wired into an execution path, because no execution
  path exists (B4). Wiring it before the gateway would create a second
  enforcement point, which the architecture forbids.
