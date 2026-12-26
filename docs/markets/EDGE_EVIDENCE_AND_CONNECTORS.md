# Edge evidence, and the RNG question

Two questions are answered here, both with measurements rather than claims:

1. Can this platform beat Deriv's synthetic indices?
2. How many independent paths to a market does it actually hold?

## Deriv synthetics: no edge is available, and that is testable

Deriv synthetic indices are drawn from a certified random number generator. There is
no order flow, no participant to be wrong and no information in the previous tick. The
house edge is in the payout structure, so no entry rule converts it into a positive
expectation. Martingale does not change that: it converts a small frequent gain into a
rare total loss, and the account cannot survive the tail.

A claim like that should be provable, so `app/markets/rng.py` measures it. Given a
return series it runs four standard tests:

| Test | What it catches |
|---|---|
| Wald–Wolfowitz runs test on the sign | too few runs (trending) or too many (reverting) |
| lag-one autocorrelation with its t statistic | serial dependence in the return |
| Lo–MacKinlay variance ratio | the same, aggregated over q periods |
| chi-square on the final quoted digit | a generator that favours some digits |

The verdict is one of three, and the third is not a quiet yes:

| Verdict | Meaning |
|---|---|
| `no_edge_detected` | the sample was large enough to look, and the random-walk hypothesis survived |
| `edge_detected` | at least one test rejected it at p < 0.001 — worth investigating, not yet worth trading |
| `insufficient_evidence` | the sample was too small to separate an edge from luck |

### Why the detector can be trusted

A module that always answers "no edge" would produce the same verdict on a market that
genuinely had one, so its answer would carry no information. The tests therefore inject
an edge and require detection:

- an alternating series (`+1, -1, +1, ...`) is reported as `edge_detected`;
- a strongly autocorrelated series is reported as `edge_detected`;
- a digit distribution with 37.5% zeros is reported as `edge_detected`;
- three independently seeded random walks are reported as `no_edge_detected`;
- 120 observations are reported as `insufficient_evidence`, not as a yes.

Only after the detector demonstrably detects does the "no edge on synthetics" verdict
mean anything.

### The policy

`deriv_synthetic_policy()` states what the platform may do with a generator-driven
market:

- `edge_eligible: false`
- permitted: fixed-fraction sizing with a hard daily loss limit, a stop on every
  position placed before entry, volatility-scaled size, and refusal to trade;
- forbidden: martingale or any size increase after a loss, claims of predicting the
  next tick or digit, presenting a synthetic backtest as evidence of future profit,
  raising leverage to recover a drawdown.

Synthetic indices remain available for execution as a **risk** instrument, with the
account's survival as the objective. They are never presented as a **forecast**.

## Connector redundancy: two independent venues, or nothing

`app/markets/connectors.py` counts paths instead of assuming them.

| Connectors in a division | Reported |
|---|---|
| none | not ready: no connector is implemented |
| one, verified for orders | not ready: a second independent venue is required |
| two connectors, same venue | not ready: they fail together |
| two, one data-only | not ready: the data path cannot send an order |
| two distinct venues, each verified for orders | ready |

Live readiness therefore requires two *distinct venues* that have each demonstrated
`VERIFIED_ORDER_SUBMISSION`. Reading a price is not permission to send an order, and a
backup connector to the same venue is not a backup.

### The current report

`default_connector_registry()` reflects what this repository has implemented:

| Division | Connectors | Live ready |
|---|---|---|
| Deriv | `deriv-websocket` (public data; order submission unconfirmed) | no |
| Crypto | `coinbase-market-data` (public data) | no |
| Forex, Stocks, Commodities, Indices, Metals | none | no |

No division is live-ready. That is the correct report, and it stays correct until two
venues per division have each been verified against a real account. Adding a connector
means implementing an adapter, demonstrating the capability against the venue, and
registering the evidence — in that order.
