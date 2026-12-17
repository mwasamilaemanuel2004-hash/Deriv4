# Weltrade

Weltrade is a selectable platform. It is not a connected one, and this document
says exactly what that means.

## What exists

| Layer | State | Where |
|---|---|---|
| Platform entry in selection | **selectable** | `GET /api/platforms`, `app/platforms/selection.py` |
| Account types and environments | declared | `app/platforms/weltrade.py` |
| Instrument categories | declared, with zero symbols | `app/platforms/weltrade.py` |
| SyntX families | declared, seven | `app/platforms/weltrade.py` |
| Symbol discovery | **not possible** | needs an authorized MT5 terminal |
| Contract specifications | **none asserted** | needs an account |
| Market data | **none** | no dataset registered for any Weltrade category |
| Backtesting | **not possible** | no data |
| Demo execution | **not possible** | no bridge |
| Live execution | **disabled** | live trading is disabled in this build |

`GET /api/platforms/weltrade` returns `CONFIGURATION_REQUIRED`, `symbols_known:
0`, `specs_asserted: 0`. Those numbers are the honest state, and the probe
`platforms.weltrade_asserts_nothing` fails if either ever becomes non-zero without
a connection behind it.

## Account types

`micro`, `pro`, `raw_spread`, `cent`, `syntx` — the types a Weltrade account can
hold. Which of them a client can open depends on the entity and the region, so the
list is offered as a question, not as an entitlement.

Environments: `demo` and `real`, kept separate. A demo account must be connected
and validated before a real account is considered, and the two must never share a
credential entry.

Trading platforms: `mt4` and `mt5`. Both are MetaTrader terminals. **Neither is a
REST or WebSocket trading API**, and this repository does not pretend otherwise.

## Instrument categories

| Category | Division | Kind | What it is |
|---|---|---|---|
| `weltrade.forex` | forex | CFD | the broker's currency contracts |
| `weltrade.metals` | metals | CFD | gold, silver and other metal CFDs |
| `weltrade.indices` | indices | CFD | index CFDs (US Tech 100, S&P 500, Dow 30, DAX 40, Nikkei 225) |
| `weltrade.commodities` | commodities | CFD | energy and other commodity CFDs |
| `weltrade.crypto_cfd` | crypto | CFD | crypto CFDs |
| `weltrade.shares` | stocks | CFD | share CFDs |
| `weltrade.syntx` | deriv | synthetic | broker-generated synthetic instruments |

Every one is a contract with the broker. **None is exchange-traded**, and the
`is_derivative_of_external_underlying` flag says which ones reference something
the broker does not hold.

Three distinctions that the code enforces rather than describes:

1. **An index CFD is not an index.** `US Tech 100` is not NDX, not NQ, not QQQ.
   It has the broker's hours, the broker's financing charge, no expiry, no roll
   and no dividend. A backtest of NDX does not transfer to it.
2. **A crypto CFD is not a coin.** No wallet, no withdrawal, no spot ownership,
   and the financing charge is not an exchange funding rate.
3. **SyntX is not Deriv synthetic indices.** The price-generation rules, tick
   behaviour and payout structure differ. `deriv_synthetic_strategy_reuse_allowed()`
   returns `False` and is not configurable, so a Deriv synthetic strategy cannot be
   applied to SyntX without independent data and an independent backtest.

## SyntX families

`FX Vol`, `SFX Vol`, `PainX / GainX`, `FlipX`, `SwitchX`, `BreakX`, `TrendX`.

A documented family is not an available symbol. Availability, contract
specification and history are per account, and all three are `UNVERIFIED` here.
Where history does not exist, the instrument is `DATA_REQUIRED` or
`BACKTEST_UNAVAILABLE`; it is never modelled from another instrument's series.

## The path to a real integration

1. **Choose the bridge.** MT5 offers a documented Python integration through a
   running terminal (`MetaTrader5` package). MT4 has no official one; any EA or
   bridge is third-party and must be reviewed before it touches credentials.
2. **Read the account, then the symbols.** Server, currency, leverage, margin
   mode, symbol list, contract size, tick size, volume step, minimum volume,
   stop level, swap and commission all come from the terminal, not from a
   brochure.
3. **Record the specifications** as `InstrumentSpec` values with
   `source="weltrade:<server>:<login>"`, so `asserted` becomes true only because
   something was read.
4. **Capture history before backtesting.** Without a validated series per symbol,
   the coverage matrix reports `DATA_REQUIRED` and the department refuses the
   campaign.
5. **Demo before real.** A demo account with a recorded fill is the only thing
   that can move an execution path past `PAPER_ELIGIBLE`.

None of steps 1–5 has been done in this deployment. There are no credentials, no
terminal and no account.

## Security rules that already hold

- Credentials are never placed in prompts, logs, reports or frontend code.
- The platform entry has `integration_provider=None`: there is no adapter to
  probe, so nothing can report it connected.
- No endpoint under `/api/platforms` writes. A platform becomes connected when its
  adapter's probe says so, not when a user marks it connected.
- `execution_permitted` is `False` for every platform, division and symbol,
  including Deriv.

## What would be dishonest, and is therefore absent

- A symbol list copied from a marketing page and presented as account symbols.
- Contract sizes or spreads from a different broker or account tier.
- A SyntX backtest built on Deriv synthetic data.
- A "connected" badge without a probe.
- An index CFD priced from index futures history without saying so.
