# Multi-venue public market data

Status: **implemented and tested** (`app/integrations/public_market.py`,
`tests/test_public_market.py`, 24 tests). Read-only. No credentials, no accounts, no
order paths.

## Why one parser and a table, not twenty adapters

The venues disagree about the row layout, and the disagreements are not cosmetic:

| Venue | Row order as returned | Timestamp |
|---|---|---|
| KuCoin | `[ts, open, **close**, high, low, volume]` | seconds |
| Gate.io | `[ts, quoteVolume, **close**, high, low, **open**, baseVolume, closed]` | seconds |
| Coinbase | `[ts, **low, high, open**, close, volume]` | seconds |
| Poloniex | `[low, high, open, close, volume, …, ts at index 9]` | milliseconds |
| Bitfinex | `[ts, open, **close**, high, low, volume]` | milliseconds |
| LBank | `[ts, open, **close**, high, low, volume]` | milliseconds |
| Binance / MEXC / Bitget / BingX / Bybit | `[ts, open, high, low, close, volume, …]` | milliseconds |
| HTX / Crypto.com / Bitstamp | named fields | seconds |

A parser written from Binance's shape silently swaps two of the four prices on six of
these venues. That is worse than having no parser, because the study still runs and the
report still prints numbers.

So each venue's shape is **data** (`RowMap`: index or key per field, plus the timestamp
unit), the parser is shared, and every candle is validated before it is returned:
positive prices, `high` ≥ max(open, close), `low` ≤ min(open, close), non-negative
volume, strictly increasing timestamps after de-duplication. Rows that fail are counted
and dropped; if most rows fail on a payload of four or more, the whole response is
refused instead of returning a misleading handful.

The tests use **rows captured from the venues themselves**, so an upstream reordering
fails a test rather than inverting prices in a report.

## What answered, from this deployment (2026-12-21)

17 venues returned real candles and parsed with zero rejected rows:

| Venue | Pair used | Candles | Notes |
|---|---|---|---|
| OKX | BTC/USDT | 5 | newest-first |
| Kraken | BTC/USDT | 721 | rows under a pair key, `XBT` mapping |
| KuCoin | BTC/USDT | 100 | no limit parameter |
| Bitget | BTC/USDT | 5 | |
| Gate.io | BTC/USDT | 5 | |
| MEXC | BTC/USDT | 5 | Binance-shaped |
| HTX | BTC/USDT | 5 | lowercase symbol required |
| Coinbase | BTC/USDT | 350 | |
| Crypto.com | BTC/USDT | 5 | |
| Bitfinex | BTC/**USD** | 5 | `tBTCUSD`; USDT pair returned empty |
| Binance (data mirror) | BTC/USDT | 5 | `data-api.binance.vision` |
| Binance.US | BTC/USDT | 5 | separate venue, separate accounts |
| Bitstamp | BTC/USDT | 5 | lowercase path symbol |
| Gemini | BTC/USDT | 5 | ignores the limit, returns up to 500 |
| Bitvavo | BTC/**EUR** | 5 | `BTC-USDT` is not a listed market |
| Poloniex | BTC/USDT | 5 | timestamp at index 9 |
| BingX | BTC/USDT | 5 | `1h`, not `60m` |

## What did not answer, recorded as such

| Venue | Status | Meaning |
|---|---|---|
| Binance (`api.binance.com`) | **HTTP 451** | "Service unavailable from a restricted location" — the trading API needs a host in a supported jurisdiction and an account there. The data mirror works, so reading is possible while trading is not. |
| Bybit | **HTTP 403** | CloudFront: "blocked access from your country". The adapter and its parser exist and are tested against a captured row; the venue is not reachable from here. |
| LBank | **error 10003** | `kline.do` answers "Illegal parameter" for every documented type while `ticker.do` and `depth.do` succeed: the venue is up, its candle endpoint is not usable as documented. |
| AscendEX | **HTTP 403** | S3 `AccessDenied` on the documented bar endpoint. |
| CoinEx | **HTTP 503** | Service temporarily unavailable. |
| WhiteBIT | **HTTP 404** | The documented v4 kline path does not exist at that URL. |

An unreachable venue is `UNVERIFIED`, never `CONNECTED`. The integration registry shows
all 20 crypto entries with `order_execution: UNAVAILABLE` — a working feed is not a
trading connection.

## What this does and does not buy

It buys **redundancy of reading**: if one venue is down, twelve others still answer, and
the same validation applies to each. It also makes the parser auditable: a new venue is
a table entry plus a captured row in a test.

It does **not** buy execution. No key is held, no account is linked, no order is signed.
The connector coverage report says exactly that: 20 crypto connectors, 0 venues that can
submit an order, division not live-ready.

## Adding a venue

1. Request its candle endpoint once and copy a real row.
2. Add a `VenueSpec` with the observed index/key per field and the timestamp unit.
3. Add the row to `FIXTURES` in `tests/test_public_market.py` with the expected candle.
4. If it does not answer from this deployment, set `reachable=False` and record the
   status code — do not leave it looking connected.
