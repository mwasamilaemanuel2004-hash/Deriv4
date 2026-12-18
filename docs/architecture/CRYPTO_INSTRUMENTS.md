# Crypto instruments

Crypto is one division and four instrument kinds. This document records what each
one is, what data exists for it, and what a backtest must model before its result
means anything.

## The inventory

`app/platforms/crypto.py`, exposed at `GET /api/platforms/{binance,okx,bybit,coinbase}`.

| Instrument | Venue | Kind | Quote | Volume means | Data |
|---|---|---|---|---|---|
| BTC/USDT | binance | spot | USDT | spot base volume | APPROVAL_REQUIRED |
| ETH/USDT | binance | spot | USDT | spot base volume | APPROVAL_REQUIRED |
| SOL/USDT | binance | spot | USDT | spot base volume | APPROVAL_REQUIRED |
| USDC/USDT | binance | spot | USDT | spot base volume | APPROVAL_REQUIRED |
| BTC/USDT:PERP | binance | perpetual, cross | USDT | contracts | DATA_REQUIRED |
| ETH/USDT:PERP | binance | perpetual, isolated | USDT | contracts | DATA_REQUIRED |
| BTC/USDT:PERP | okx | perpetual, cross | USDT | contracts | DATA_REQUIRED |
| BTC/USDT:PERP | bybit | perpetual, cross | USDT | contracts | DATA_REQUIRED |
| BTC/USDT:QUARTERLY | binance | dated future | USDT | contracts | DATA_REQUIRED |
| BTC/USDT:OPTION | binance | option | USDT | contracts | DATA_REQUIRED |

`APPROVAL_REQUIRED` means a decision-grade dataset is registered
(`hf_crypto_3ltrashpanda`) and the instrument can be evaluated once a person
activates the skill for that market. `DATA_REQUIRED` means no dataset is
registered — no funding history, no open interest, no liquidations, no options
chain — so nothing about that instrument can be backtested here.

**No contract value is set.** Contract size, tick size, fees and maintenance
margin differ per venue and per account tier. They are read from an authorized
exchange account; this deployment holds none, so `asserted` is `False` on every
row.

## Why the kinds are fields and not labels

Each kind carries rules that a wrong label would silently break:

| Kind | Funding | Expiry | Liquidation | Volume |
|---|---|---|---|---|
| spot | none, ever | none | none — there is no margin call on an owned asset | base volume |
| perpetual | every interval | none | needs leverage **and** a maintenance margin rate | contracts |
| dated future | none (basis instead) | required | needs margin | contracts |
| option | none | required | premium at risk, not liquidation | contracts |

`validate_spec()` refuses an instrument that contradicts its own kind: spot with a
funding interval, a perpetual without one, a perpetual with an expiry, leverage
without a maintenance margin rate, a dated future without an expiry, a CFD without
an underlying. `crypto.problems()` is empty, and the probe
`platforms.crypto_semantics_hold` fails if it stops being empty.

## What a crypto backtest must model

A spot backtest needs fees and slippage. A perpetual backtest additionally needs:

- funding paid or received at the interval, from a real funding series;
- leverage and a maintenance margin rate, or liquidation cannot be computed;
- the difference between cross and isolated margin — isolated liquidation cannot
  draw on the rest of the account, cross can;
- mark price versus last price, because liquidation is computed on the former;
- contract multiplier and quantity precision, or position size is wrong by orders
  of magnitude.

None of the derivative inputs is registered, so no perpetual result would be
trustworthy today. The taxonomy says so instead of producing one.

## What is not claimed

- **Spot volume is not futures volume.** Every instrument states which one its
  volume column is, and spot says "spot base volume".
- **No order-book, liquidation or long/short data** is registered, so no liquidity
  or flow intelligence is claimed.
- **The same economic instrument on three venues is three instruments.** Fees,
  funding schedules and contract sizes differ, so a Binance result is not an OKX
  result.
- **A stablecoin pair is not a directional instrument.** `USDC/USDT` is in the
  inventory because it is tradable, with a note that a trend strategy on it would
  be measuring noise.

## Next step

The one thing that would make a crypto backtest real: ingest `hf_crypto_3ltrashpanda`
spot bars, run one campaign on BTC/USDT, and let the coverage matrix move that cell
from `DATA_AVAILABLE_UNTESTED` to `TESTED`. Until then, the crypto division has a
registered source and zero evaluations.
