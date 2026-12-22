# Cross-venue edge, priced after costs

`backend/app/markets/arbitrage.py`

A spread is not a profit. Between seeing one and keeping it, four costs are paid:

| Cost | Source |
|---|---|
| taker fee on the buy | the venue's published fee, in bps |
| taker fee on the sell | the same, on the other venue |
| slippage of walking the book | measured, or a stated assumption |
| exit cost | measured, or a stated assumption |
| safety buffer | subtracted, never assumed away |

`evaluate()` returns `gross_bps`, `cost_bps`, `net_bps`, the shared size, the notional and
the net profit, or a status that names why there is no number:

| Status | Meaning |
|---|---|
| `viable` | net edge is positive after every cost that was passed in |
| `no_edge` | the costs consumed the spread |
| `stale_quote` | a quote is older than 10 s, or undated |
| `unknown_depth` | the size at the quoted price is unknown |
| `negative_size` | the venues share no tradeable size |
| `same_venue` | one venue cannot arbitrage itself |

Two design choices are deliberate:

1. **The defaults are zero, and the result shows what was subtracted.** A caller that has
   not measured slippage gets no hidden allowance for it; `cost_bps` displays exactly what
   was taken off, so a zero there is visibly a claim the caller made.
2. **A refusal carries no profit number.** `net_bps`, `net_profit` and `size` are all `0.0`
   on a refusal, so no downstream screen can render a refusal as an opportunity.

Example, from the tests:

| | Value |
|---|---|
| buy OKX at | 100.10 |
| sell Kraken at | 101.00 |
| gross | 89.91 bps |
| costs (2×10 fee + 2 slippage + 2 exit + 1 buffer) | 25.00 bps |
| net | 64.91 bps |
| size | 3.0 (the thinner side) |
| net profit on 300.30 notional | 1.95 |

Nothing here places an order. A `viable` result is a measurement; the execution gate and
Risk Guardian still decide whether anything is sent.

## Verified against real quotes?

No. This module is tested against constructed books, because a real two-venue book with
depth has not been captured yet. The public tickers measured in
`docs/integrations/CONNECTIVITY_EVIDENCE.md` give a top-of-book price but not the size
behind it, and sizing an edge from a price without depth is exactly what this module
refuses to do. Wiring `venue_probe` to capture bid/ask **and** size is the next step, and
until then the capability is declared `TESTED`, not `VERIFIED`.
