# Provider intelligence

Status date: 2026-12-15. Read alongside `docs/integrations/INTEGRATION_REGISTRY.md`
(what adapters exist in code) and `backend/app/integrations/provider_facts.py`
(what each provider publishes, with the source that proves it).

This document separates three questions that are easy to conflate:

1. **Does an adapter exist in the code?** → the integration registry.
2. **What has the provider published, and did a public endpoint answer?** → the
   provider-facts registry and this document.
3. **Can this platform place a verified order there?** → nothing here says yes.
   No execution capability is verified for any provider.

## 1. Research coverage and its limits

The research was run from a sandbox whose egress IP is in the United States
(Google Cloud, Iowa). That single fact changes how the results must be read:

- **Binance** answered `api.binance.com` with `{"code":0,"msg":"Service
  unavailable from a restricted location according to 'b. Eligibility'…"}`.
- **Bybit** answered `api.bybit.com` with a CloudFront page: "The Amazon
  CloudFront distribution is configured to block access from your country".
- **FXCM** returned HTTP 403 for the homepage.

These are real observations, but they are observations about a **US** origin.
They say nothing about access from Tanzania, and nothing about whether an
account could be opened. Access status for the owner's jurisdiction is
`UNVERIFIED` for every provider on this page.

Three further limits, stated so nobody reads more into the tables than exists:

- **Fee tables are JavaScript-rendered.** Only Kraken's fee page and IBKR's
  commission page produced readable text. Binance, OKX, Bybit, Exness, IC
  Markets, Pepperstone and Alpaca fee schedules could not be captured in this
  session and are marked `UNVERIFIED`, with the URL to check.
- **No authenticated call was made** to any provider: no API key, no account, no
  sandbox login.
- **No spread, slippage or latency measurement was taken.** A spread is only
  meaningful with an instrument, a timestamp and a market condition; none of the
  three exists here, so no spread number is published.

## 2. Verified facts

Every row was produced in this session and can be re-run with the command shown.

| Provider | Fact | Value | Source | Checked |
| --- | --- | --- | --- | --- |
| Coinbase | `BTC-USD` tick size | `0.01` | `GET https://api.exchange.coinbase.com/products/BTC-USD` | 2026-12-15 |
| Coinbase | `BTC-USD` quantity step | `1e-08` | same | 2026-12-15 |
| Coinbase | product status | `online` | same | 2026-12-15 |
| OKX | `BTC-USDT` tick size | `0.1` | `GET https://www.okx.com/api/v5/public/instruments?instType=SPOT&instId=BTC-USDT` | 2026-12-15 |
| OKX | `BTC-USDT` lot step / minimum | `1e-08` / `0.00001` | same | 2026-12-15 |
| Kraken | `XBTUSD` price decimals | `1` (tick `0.1`) | `GET https://api.kraken.com/0/public/AssetPairs?pair=XBTUSD` | 2026-12-15 |
| Kraken | `XBTUSD` lot decimals / minimum | `8` / `0.00006` | same | 2026-12-15 |
| Kraken | instant buy/sell fee | `1%`; custom orders `1.5%`; small trades up to `$2` | `https://www.kraken.com/features/fee-schedule` | 2026-12-15 |
| Kraken | perpetual futures fee | `0.25%` of notional to open, `0.25%` of closed notional to close | same | 2026-12-15 |
| Kraken | stocks | commission-free in the US and EEA (11,000+ / 7,000+ US-listed) | same | 2026-12-15 |
| Interactive Brokers | US stocks and ETFs | `USD 0.005` per share, minimum `USD 1.00` | `https://www.interactivebrokers.com/en/pricing/commissions-home.php` | 2026-12-15 |
| Deriv | API surface | REST and WebSocket, OAuth 2.0, demo/real/public sockets, legacy options trading with a migration-status page | `https://developers.deriv.com/docs/` | 2026-12-15 |
| DSE | official services | market data services, list of fees, trading participants, clearing/settlement depository, daily market reports, CMSA oversight | `https://dse.co.tz/` | 2026-12-15 |

Interpretation notes:

- Kraken's instant-trade fee embeds a spread Kraken may retain, so `1%` is not
  the whole cost of an instant trade.
- Kraken Pro spot fees are volume-tiered on a separate page; the `0.25%` perps
  figure is the standard product fee, not a Pro tier.
- IBKR's `0.005/share` is one published schedule; IBKR also offers fixed and
  tiered structures. Market-data subscriptions are separate and not captured.
- Deriv's documentation proves the API exists. It does not prove this deployment
  can reach it: B1 records HTTP 520 from the platform's network path.

## 3. Comparison matrix

States are per capability. `—` means not verified.

| Provider | Market | Instruments | Public data | Account API | Execution | Fees | Min size | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Coinbase | crypto | spot | verified metadata | unavailable | unavailable | — | `1e-08` step | PARTIALLY_VERIFIED |
| OKX | crypto | spot | verified metadata | no adapter | no adapter | — | `0.00001` | PARTIALLY_VERIFIED |
| Kraken | crypto, perps, stocks | spot, perps, US/EEA equities | verified metadata | no adapter | no adapter | verified (§2) | `0.00006` | PARTIALLY_VERIFIED |
| Binance | crypto | — | restricted from probe origin | no adapter | no adapter | — | — | RESTRICTED |
| Bybit | crypto | — | restricted from probe origin | no adapter | no adapter | — | — | RESTRICTED |
| Interactive Brokers | stocks, forex, futures | US equities (fee page) | — | no adapter | no adapter | verified (US equities) | 1 share | UNVERIFIED |
| DSE | stocks | listed securities | official reports only | no public order API advertised | not verified | fee list exists, amounts not captured | — | UNVERIFIED |
| Deriv | synthetics, forex, commodities | contract products | WebSocket public | adapter exists, connectivity fails | adapter present, no live path | — | stake-based | DISCONNECTED |
| Exness / IC Markets / Pepperstone | forex, metals, indices | CFDs | — | no adapter | no adapter | — | — | CANDIDATE |
| OANDA | forex, indices | CFDs | — | no adapter | no adapter | — | — | CANDIDATE |
| FXCM | forex | CFDs | blocked (403) | no adapter | no adapter | — | — | UNVERIFIED |
| Alpaca / Tradier | US equities | equities, crypto | — | no adapter | no adapter | — | — | CANDIDATE |

`CANDIDATE` is not a compliment: it means a provider is worth researching, and
nothing more.

## 4. Market by market

### 4.1 Cryptocurrency

- Three venues answered public metadata requests from the probe origin (Coinbase,
  OKX, Kraken); two refused it (Binance, Bybit).
- The one venue with an adapter is Coinbase, and it is public-data only: the
  descriptor marks `private_account` and `order_execution` unavailable, and the
  crypto division registers no execution adapter.
- Perpetual futures exist on Kraken with a published `0.25%` open/close fee; no
  adapter exists, and funding, liquidation and mark-price rules were not captured.
- Order-book depth, funding rates and outage history are all `UNKNOWN`.

### 4.2 Forex

- No broker was verified beyond a reachable homepage. Exness, Pepperstone and IC
  Markets serve marketing pages whose account specifications are rendered by
  JavaScript.
- Nothing on this page may call a broker "ECN" or "non-dealing-desk": that is a
  claim about an execution model and no evidence was gathered.
- What the platform can say today: forex has **no adapter**, no verified spread,
  no verified commission and no verified swap schedule. The division reports
  `unavailable`.

### 4.3 Stocks and DSE

- IBKR publishes a per-share commission; that is a cost fact, not an access fact.
- The DSE publishes market data services, a fee list, trading participants and a
  central depository, but no public order-entry API is advertised. Portfolio
  tracking for DSE must start from user-registered holdings and be labelled so.
- Fractional shares, corporate actions and dividend handling were not researched.

### 4.4 Metals, commodities and indices

- Access to gold, silver, oil, gas, agricultural products and index exposure is
  almost always through CFDs or futures on a broker that also offers forex.
- No broker-specific contract specification was verified, so the three divisions
  remain `unavailable` with no provider attached.
- Futures specifications (multiplier, tick value, initial and maintenance margin)
  are required before any sizing can be trusted; the sizing module accepts them
  as inputs and refuses to guess.

### 4.5 Deriv synthetic indices

- The developer documentation confirms the API families (REST, WebSocket, OAuth
  2.0, public/demo/real sockets) and a legacy options-trading surface with a
  migration-status page.
- The product catalogue (volatility indices, Boom/Crash, Jump, Step, Range
  Break), durations, payout structure and tick history are **not** captured here.
  Each product needs its own verification.
- Connectivity from this deployment still fails (B1). The adapter exists and the
  descriptor marks contract execution `tested`, but no live order path is wired
  and `LIVE_TRADING_ENABLED` is false.

## 5. Costs, spreads, slippage and execution

The cost model must be fed, not guessed:

```
round_trip_cost = entry_fee + exit_fee + spread_paid + expected_slippage
                  + funding_or_swap + transfer_or_settlement
```

| Cost | Known | Unknown |
| --- | --- | --- |
| Crypto spot fee | Kraken instant `1%`, custom `1.5%` | Binance, OKX, Bybit, Coinbase schedules |
| Crypto perps fee | Kraken `0.25%` per side | funding rates, liquidation penalties |
| Equities commission | IBKR `0.005`/share, min `1.00` | market-data subscription, exchange and regulatory fees |
| Forex spread/commission | nothing | every broker |
| Swap / overnight financing | nothing | every broker |
| Slippage | nothing | every venue |

Slippage policy: a provider that does not publish slippage statistics is
`UNKNOWN`, and the platform must measure it before promoting a strategy that
depends on tight spreads. The measurement method is in
`docs/markets/ARBITRAGE_RESEARCH_AND_PROOF_GATE.md` §5.

Execution quality (requotes, partial fills, rejections, latency) is `UNKNOWN`
for every provider. No claim is made.

## 6. Adapter readiness per division

| Division | Adapter | Public data | Execution | Evidence |
| --- | --- | --- | --- | --- |
| crypto | Coinbase | implemented, exercised against the live API | none | dataset `842a6422…`, 900 bars |
| deriv | Deriv | implemented (WebSocket, ticks, proposal) | adapter present, no live path | B1 open, HTTP 520 |
| forex | none | — | — | division `unavailable` |
| stocks | none | — | — | DSE/IBKR are research only |
| metals | none | — | — | — |
| commodities | none | — | — | — |
| indices | none | — | — | — |

Mother Brain consumes these states; it does not invent them. Hard Risk still
evaluates every proposed action independently of any provider claim.

## 7. What would move a provider forward

A provider moves from `CANDIDATE` to `PARTIALLY_VERIFIED` when:

1. a public endpoint answers from a network path the platform will actually use,
   and the response is recorded with a timestamp;
2. the instrument specification is captured (tick, step, minimum, multiplier);
3. the fee schedule is captured from the official page, with the tier named.

It moves to `VERIFIED_PUBLIC_DATA` only after a scheduled ingestion has produced
a dataset with a reproducible hash. Execution stays `UNAVAILABLE` until a sandbox
order is placed and reconciled, which requires owner authorisation, a sandbox
account and no live capital.
