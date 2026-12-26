# Capital Intelligence: what an account may attempt

Status: **IMPLEMENTED and TESTED**, not wired into Mother Brain's decision loop (`CIS-03`).

## 1. The defect this fixed

`app/capital/tiers.py` bounded capital at four overlapping bands: 1-10, 10-50, 50-100, 100+.
Ten appeared in two bands, fifty in two, a hundred in two. Where two readers can disagree
about which band an account is in, they can disagree about its risk budget. Nothing above 100
changed behaviour at all, so a 150 account and a 900,000 account followed the same rules.

`app/capital/classes.py` is now the authoritative classification. The legacy tiers remain for
existing callers and tests; they are a coarser view of the same money, not a second authority.

## 2. The nine classes

Contiguous, top-inclusive, bottom-exclusive, so every amount lands in exactly one class.
A test walks 1..1,199 plus fractional and large amounts and asserts exactly one match each.

| Class | Range | Risk/trade | Max concurrent | Min edge/cost | Multi-strategy |
|---|---|---:|---:|---:|---|
| A | 1-50 | 0.5% | 1 | 4.0x | no |
| B | 51-120 | 0.75% | 2 | 3.5x | no |
| C | 121-500 | 1.0% | 3 | 3.0x | no |
| D | 501-1,000 | 1.0% | 4 | 2.5x | no |
| E | 1,001-10,000 | 1.0% | 6 | 2.0x | yes |
| F | 10,001-50,000 | 1.0% | 8 | 2.0x | yes |
| G | 50,001-250,000 | 1.0% | 10 | 1.75x | yes |
| H | 250,001-1,000,000 | 1.0% | 12 | 1.5x | yes |
| I | above 1,000,000 | 1.0% | 16 | 1.5x | yes |

Risk per trade never rises above 1%, and Class A is 0.5%. The directive is explicit: a larger
account buys diversification and better execution, not more risk per trade. Concurrency and
the strategy universe grow; the risk budget does not.

Levels inside A and B, where behaviour changes fastest:

| Level | Range | Behaviour |
|---|---|---|
| A1 | 1-20 | preserve first: one instrument, one idea |
| A2 | 21-30 | one idea, evidence before a second |
| A3 | 31-50 | wider universe, same 0.5% risk per trade |
| B1 | 51-89 | instrument choice driven by cost |
| B2 | 90-120 | two ideas only when uncorrelated |

## 3. The verdicts, and why WAIT is an answer

`app/capital/eligibility.py` composes three questions and returns one verdict with reasons:

1. **Can the venue take the order?** Reuses `plan_micro_trade` from `app/execution/micro.py`
   rather than re-deriving floors. Fails as `NOT_FEASIBLE: VENUE_FLOOR`.
2. **Can the account survive the stop?** Sizes from the class risk budget, aligned down to the
   quantity step. Fails as `NOT_FEASIBLE: RISK_SIZING_BELOW_LOT` when one lot exceeds the
   budget. Quantity is the minimum of the risk-sized and capital-sized order, so an account
   can never be sized beyond what it can pay for.
3. **Is the edge a multiple of the cost?** Class threshold against the round trip (fees both
   sides, slippage both sides, spread once). Below it, `WAIT: EDGE_BELOW_COST`.

`BLOCKED: POSITION_CAP` comes first when the account already holds the class maximum.

On a micro account WAIT and NOT_FEASIBLE are the normal answers. A system that trades anyway
is not "aggressive"; it is paying spread to discover what the arithmetic already said.

A `TRADE` verdict is a permission to ask Hard Risk, not an order. Nothing in these modules
touches the gateway, and no verdict overrides Hard Risk.

## 4. Currency

Capital is a `Decimal`, never a float, and a currency is never inferred. `convert` requires an
`FxRate` with a timezone-aware timestamp and refuses a rate older than the staleness budget
(300 s by default), a zero or negative rate, a same-currency pair, and a rate dated in the
future. Mixing USD, USDT and TZS without a timestamped rate is refused rather than assumed.

## 5. Evidence

`tests/test_capital_intelligence.py`: 25 tests, 31 subtests. Every boundary the directive names
(1, 20, 21, 30, 31, 50, 51, 89, 90, 120, 121, 500, 501, 1,000, 1,001, 10,000, 10,001,
50,000, 50,001, 250,000, 250,001, 1,000,000, 1,000,001), a no-double-classification sweep,
FX refusals, and the four verdicts including a micro account that may trade one position.

## 6. Not done

- `CIS-03`: Mother Brain does not yet consult `assess` before authorising a trade.
- `CIS-04`: no persistence of class transitions, so the audit trail of "why this account
  changed behaviour" does not exist yet.
- `CIS-05`: capital growth is not measured net of fees, funding and slippage; until it is,
  promotion between classes must be triggered by observed equity, not by a P&L claim.
