# Arbitrage research and proof gate

Status: **research only**. No arbitrage strategy is implemented, none is
profitable in this repository's evidence, and nothing executes automatically.

## 1. The rule that governs this document

Two prices differing is not an opportunity. An opportunity exists only if, after
every cost, the edge survives at the size that is actually available, at the
latency the platform actually has, and within the provider's rules.

```
Net Edge = Gross Edge
         − trading fees (both legs)
         − spread paid (both legs)
         − expected slippage (both legs)
         − funding / borrowing
         − transfer, network and settlement costs
         − other applicable costs (conversion, custody, withdrawal minimums)
```

If `Net Edge ≤ 0`, there is no trade. If `Net Edge > 0` but the required size is
below the venue minimum, there is still no trade.

## 2. Methods and what each one needs

| Method | Instruments | Data needed | Blocking gap today |
| --- | --- | --- | --- |
| Cross-exchange spot | same asset on two venues | simultaneous bid/ask on both, fees, withdrawal/network fees, transfer time | only one crypto adapter (Coinbase, public data) |
| Triangular | three pairs on one venue | full order book, fees, precision, latency | no order-book adapter |
| Funding-rate | perp + spot (or two perps) | funding rate, interval, fees, margin | no perp adapter, no funding feed |
| Cash-and-carry / basis | spot vs dated future | future price, expiry, financing, margin | no futures adapter |
| Statistical / pairs | two correlated series | history, cointegration test, costs | history exists for one venue only |
| Cross-broker | equivalent CFD/index contracts | both brokers' specs, swap, margin | no forex/CFD adapter at all |
| ETF NAV, options parity, calendar spreads | ETFs, options, futures | NAV, option chain, expiry calendar | no data source |

Not one row has both legs available. That is the honest state: **no arbitrage
method is currently executable**, because no two venues can be quoted and traded
from this platform.

## 3. Cost model the platform will require

Every candidate must be evaluated with all of these, per leg:

- maker/taker fee from the provider's published schedule, at the tier the account
  actually qualifies for;
- half-spread paid on entry and on exit, measured rather than assumed;
- slippage estimate from a stated model (the quant library already provides a
  modelled slippage cost, registered as `partial`);
- funding or swap for the expected holding period;
- transfer cost: withdrawal fee, network fee, deposit fee, and the time the
  transfer takes (capital is idle and exposed while in transit);
- conversion cost if the two legs settle in different currencies;
- minimum order size and step, because a small edge cannot be traded below them.

## 4. Worked break-even example (illustrative, not a market claim)

Two venues quote the same asset. Fee assumptions are chosen for the example, not
taken from a provider:

| Item | Value |
| --- | --- |
| Taker fee, each leg | 0.10% |
| Spread paid, each leg | 0.05% |
| Withdrawal + network cost | 0.20% of the position |
| Expected slippage, each leg | 0.03% |
| Round trip legs | 2 |

```
gross edge needed = 2×0.10 + 2×0.05 + 0.20 + 2×0.03 = 0.66%
```

A price difference below **0.66%** is not tradable under those assumptions, even
though it looks like an opportunity on a price screen. With Kraken's published
`1%` instant-trade fee on one leg alone, the break-even rises above 1.1% before
any transfer cost. This is why the platform must never surface a raw
cross-venue price gap as an opportunity.

## 5. Slippage measurement method (required before promotion)

No provider publishes slippage statistics that this platform has captured, so
slippage is `UNKNOWN`. The measurement procedure, when a sandbox exists:

1. Record the top of book at decision time (`t0`), with a timestamp from the
   venue's own clock where available.
2. Submit the smallest and the median intended size in the sandbox.
3. Record the fill price and fill time; compute
   `slippage_bps = (fill − mid_t0) / mid_t0 × 10,000` per side.
4. Repeat across sessions (Asia, London, New York) and across the size ladder.
5. Report the median and the 95th percentile per venue, per instrument, per
   session. A single observation is an anecdote, not a statistic.

## 6. Proof gate

Every candidate strategy, arbitrage or otherwise, must pass these stages in
order. The platform records which stage a candidate has reached; it never skips.

```
DETECTED
  → COST MODELLED        (all legs, all costs, tier-specific)
  → DEPTH VERIFIED       (size actually available at the quoted price)
  → EXECUTION SIMULATED  (fill model, partial fills, latency, leg risk)
  → OUT-OF-SAMPLE TESTED (walk-forward, no look-ahead, transaction costs)
  → PAPER VALIDATED      (live data, no capital)
  → OWNER APPROVAL       (explicit, per strategy, time-boxed)
```

Today every candidate sits at `DETECTED` at best. Nothing has reached
`COST MODELLED`, because two-leg cost data does not exist for any pair of
providers.

## 7. Prohibited

Not implemented, not recommended, and refused by design:

- latency exploitation or colocation advantages the platform does not have;
- spoofing, wash trading, quote stuffing, layering;
- exploiting provider outages or mispricing caused by a fault;
- any strategy that breaches provider terms or applicable law;
- assuming simultaneous execution across two providers. Leg risk is real: one leg
  can fill and the other can fail, and the platform has no atomic cross-venue
  order.

## 8. What would change the assessment

1. A second crypto adapter with public order-book access (OKX or Kraken are the
   researched candidates with reachable public endpoints).
2. Fee schedules captured at the account tier, for both venues.
3. A measured slippage distribution, per §5.
4. A transfer-cost and transfer-time table, verified with a small real transfer
   (owner authorisation required; this is a capital movement, not a code change).

Until all four exist, the correct output of this subsystem is: *no candidate has
passed the cost stage*.
