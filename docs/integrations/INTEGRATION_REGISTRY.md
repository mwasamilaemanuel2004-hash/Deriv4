# Integration Registry

Module: `app/integrations/`. Every adapter implements `IntegrationAdapter`
(`app/integrations/contracts.py`) and returns an `AdapterDescriptor` with honest
capability states plus an `AdapterHealth` snapshot.

`GET /api/system/integrations` returns the descriptor list for any user with
`system.read`. `POST /api/system/integrations/{provider}/probe` requires
`system.operate` and returns `409 ProbeNotSupported` for adapters that cannot be
probed.

## Required contract per adapter

- Connection status.
- Authentication status.
- Permission status.
- Data freshness.
- Provider errors.
- Rate limits.
- Retry policy.
- Health status.

## Registry as shipped

| Provider | Kind | Capabilities | Probe | Status |
| --- | --- | --- | --- | --- |
| `deriv` | broker | connection, auth, market_discovery, tick_subscription, historical_data, proposals, contract_execution, settlement_reconciliation: IMPLEMENTED; TESTED for discovery/ticks/candles (offline conformance) | Yes | WebSocket v3 answered **HTTP 530** (Cloudflare origin error) and REST v1 answered **401** from this deployment on 2026-12-21. Request payloads are validated against Deriv's own JSON Schemas. See `docs/integrations/DERIV.md`. |
| `coinbase` | crypto exchange (public market data) | public_market_data, market_discovery, rest_candles, public_trades, ticker_stream: IMPLEMENTED; private_account, order_execution: UNAVAILABLE | Yes | Real (public endpoints, no credentials) |
| `okx`, `kraken`, `kucoin`, `bitget`, `gateio`, `mexc`, `htx`, `cryptocom`, `bitfinex`, `binance_vision`, `binance_us`, `bitstamp`, `gemini`, `bitvavo`, `poloniex`, `bingx` | crypto exchanges (public market data) | connection: TESTED (each answered a real candle request on 2026-12-21); public_market_data, rest_candles: IMPLEMENTED; private_account, order_execution: UNAVAILABLE | Yes | Real (public endpoints, no credentials) |
| `binance` | crypto exchange | connection: UNVERIFIED; order_execution: UNAVAILABLE | Yes | **HTTP 451** from this host: regional restriction. The data mirror (`binance_vision`) works. |
| `bybit` | crypto exchange | connection: UNVERIFIED; order_execution: UNAVAILABLE | Yes | **HTTP 403** (CloudFront country block). Adapter and parser exist and are tested; the venue is unreachable from here. |
| `lbank` | crypto exchange | connection: UNVERIFIED; order_execution: UNAVAILABLE | Yes | `kline.do` answers 10003 "Illegal parameter" for every documented type while `ticker.do`/`depth.do` succeed. |
| `exness_mt5` | forex broker | all UNAVAILABLE | No | Not implemented |
| `oanda` | forex broker | all UNAVAILABLE | No | Not implemented |
| `fxcm` | forex broker | all UNAVAILABLE | No | Not implemented |
| `interactive_brokers` | multi-asset broker | all UNAVAILABLE | No | Not implemented |
| `dse` | stock exchange | all UNAVAILABLE | No | Not implemented |
| `ultron_mcp` | automation | job_scheduling: UNVERIFIED; job_execution, result_ingestion: UNAVAILABLE | No | Contract only |

`UnavailableAdapter` returns `ConnectionState.UNAVAILABLE` and raises
`ProbeNotSupported`. It never reports a connection.

`PublicMarketAdapter` (17 reachable venues) and `CoinbaseAdapter` are the providers
whose capabilities are IMPLEMENTED without a credential. All of them read public
candle endpoints only, report `authenticated=False`, and declare `order_execution`
and `private_account` as UNAVAILABLE, so a working feed can never be read as a trading
connection. The row shape of each venue is data in `VENUES` (KuCoin returns close
before high, Gate.io puts the open at index 5, Poloniex puts the timestamp at index 9),
and `tests/test_public_market.py` pins each shape with a row captured from the venue.
See `docs/integrations/MULTI_VENUE_MARKET_DATA.md`.

`CoinbaseAdapter` is also registered and documented separately. It reads public endpoints only, reports
`authenticated=False`, and declares `order_execution` and `private_account` as
UNAVAILABLE, so a working feed can never be read as a trading connection. See
`docs/integrations/COINBASE.md` for the endpoint list, mapping rules and recorded
evidence.

## Research data archives

These are not trading adapters. They are licensed archives the study harness
(`app/data/archive.py`, `app/research/study.py`) fetches files from, and they are
recorded here because a study is only as trustworthy as the licence behind its data.

| Source | Provider | Licence | Status (2026-12-21) | Evidence |
| --- | --- | --- | --- | --- |
| `hf_yllvar_fx` | Yllvar, HistData-derived (Hugging Face) | CC-BY-4.0 | **VERIFIED**, 1135 files, M1–D1 | EURUSD H1 downloaded, 100,008 bars, SHA-256 recorded |
| `hf_3ltrashpanda_crypto` | community crypto OHLCV (Hugging Face) | CC-BY-4.0 | **UNAVAILABLE** | the parquet is a Git LFS pointer; the LFS endpoint answered `403 AccessDenied` |
| `coinbase.candles` (live) | Coinbase Exchange public API | public market data | **VERIFIED** for public candles | 8,760 BTC-USD 1h bars fetched, no credential used |
| `deriv_synthetic_history` | Deriv | platform terms | **DATA_REQUIRED** | no verified history captured; research use refused by the registry |

The fetch path enforces three things before a byte is used: the source must be
registered, its licence must permit research use, and the URL must be https (loopback
is allowed only so the tests can use a local server). The file's size and SHA-256 are
recorded in every report.

## Unverified sources

| Candidate | Status | Evidence |
| --- | --- | --- |
| Weltrade (`weltrade.com`) | **UNAVAILABLE** | no documented public trading API: `https://weltrade.com/api` answers 401 and there is no developer portal. The only supported route is an MT5/MT4 terminal on an authorised account and a Windows-capable host. Full probe in `docs/integrations/WELTRADE_API_INVESTIGATION.md`. |
| `welltrader.com` (spelling variant) | **UNAVAILABLE** | resolves to 208.91.197.27 and did not answer HTTPS within 20 s; it is not the broker's domain and was not treated as one. |
| TikTok / social video | **out of scope** | no lawful programmatic ingestion; taught claims enter by transcription with a recorded origin (`docs/research/TAUGHT_SKILLS.md`) |

## Quantum providers (Phase 3)

Quantum providers use their own contract (`app/quantum/contracts.py`), not the
`IntegrationAdapter` one, because a simulator has no authentication, rate limit
or data freshness. `GET /api/quantum/providers` returns the same honesty rules in
quantum terms: `state` (`connected`/`unavailable`), `simulator`
(`verified`/`unavailable`) and `hardware` (`verified`/`unknown`).

| Provider | Kind | State | Simulator | Hardware | Notes |
| --- | --- | --- | --- | --- | --- |
| `deriv4.statevector` | simulator | connected | verified | unknown | Exact local simulation; the only provider used in this build |
| `qiskit.aer` | simulator | unavailable | unavailable | unknown | Adapter present; activates only if `qiskit` and `qiskit-aer` are installed |
| `ibm.quantum` | hardware | unavailable | unavailable | unknown | Requires `QISKIT_IBM_TOKEN`, `QISKIT_IBM_CHANNEL` |
| `aws.braket` | hardware | unavailable | unavailable | unknown | Requires AWS credentials and the Braket SDK |
| `dwave.annealer` | hardware | unavailable | unavailable | unknown | Requires `DWAVE_API_TOKEN`; annealing in this build is classical |

`POST /api/quantum/providers/{provider}/probe` requires `quantum.operate` and
returns `409` for a hardware provider, with the missing credential names as the
reason. No probe attempts a network call without credentials.

## Deriv adapter

`app/integrations/deriv_adapter.py`:

- `health()` opens a WebSocket, requests `ping`, and maps the outcome:
  - success -> `CONNECTED`, `data_freshness_seconds` measured from the ping
    response, permissions `("market_data",)` and `authenticated=False` because no
    user token is used for the health probe;
  - `DerivAPIError` -> `DISCONNECTED` with the provider error;
  - transport failure -> `DISCONNECTED` with the exception text.
- `probe()` returns the same health. It is the only probeable adapter.
- `retry_policy`: "Exponential backoff on transport errors; no retry on
  provider rejections." `rate_limit`: Deriv per-connection limits apply.

Market data and execution for Deriv are exposed through
`app/markets/deriv_division.py`, which reuses the existing
`DerivConnection` client rather than adding a second one.

## B2: the next adapter (measured, not yet built)

B2 is open: no division except `deriv` has a live adapter. Before writing one,
the candidate public endpoints were measured from this deployment on
2026-12-13, read-only and without credentials:

| Provider | Endpoint | Result | Usable here |
| --- | --- | --- | --- |
| Coinbase | `GET https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=3600` | **200**, real hourly OHLCV | yes |
| OKX | `GET https://www.okx.com/api/v5/market/candles?instId=BTC-USDT&bar=1H&limit=2` | **200**, `code: "0"`, real candles | yes |
| OANDA | `GET https://api-fxpractice.oanda.com/v3/accounts` | 401 without a token | reachable, needs credentials |
| Binance | `GET https://api.binance.com/api/v3/ping` | **451** (unavailable for legal reasons) | no |
| Bybit | `GET https://api.bybit.com/v5/market/time` | **403**, also with a browser user agent | no |

Proposal, in order of least new surface:

1. **Coinbase (market data only)** — one REST endpoint per request, no
   authentication for public candles, simple numeric arrays, documented public
   rate limits. `probe()` = `GET /time`. This closes B2 with the smallest
   possible risk surface and touches no execution path.
2. **OKX** — the same shape, broader instrument coverage, slightly more complex
   identifiers (`instId`, `bar`).

Both must start as `market_data` only. Execution for either provider is a
separate decision with its own authorization and is **not** part of Phase 4.
A probe returning `connected` plus one stored dataset version is the closing
evidence; a descriptor alone is not.

## Adding an adapter

1. Create `app/integrations/<provider>.py` with `provider`, `descriptor()` and
   `health()`.
2. Implement `probe()` only if a safe, read-only health call exists; otherwise
   leave it out and set `probe_supported=False`.
3. Register it in `build_registry()`.
4. Set each capability to what is actually true. A written but unexercised
   adapter is `UNVERIFIED`, not `IMPLEMENTED`.
5. Add a test asserting the descriptor states and the failure path.
6. Document credentials in `docs/operations/DEPLOYMENT.md`; never commit them.

## Credential handling

Adapters receive credentials as parameters. The registry never stores them.
Per-user broker tokens live encrypted in `trading_accounts.encrypted_token`
(Deriv) or, for future providers, `broker_connections.encrypted_credentials`.
Service-level credentials (API keys for data vendors) must come from the
environment and never from the database or the repository.

## Execution capability (B4)

The registry above answers "can this provider be reached?". The execution gateway
answers a narrower question: "has this provider demonstrated that it accepts an
order?". The two are deliberately separate, because a provider can serve public
market data without being able to trade.

`GET /api/execution/venues` lists the adapters registered with the gateway. Each
one reports its capability claims; a claim without evidence fails validation.

| Provider | Execution capability | Routable modes | Status |
| --- | --- | --- | --- |
| `simulated` | `simulation_only` | `paper` | In-process simulator, no network |
| `deriv` | none claimed | none | Public data and contract proposals only; no submission demonstrated |
| `coinbase` | none claimed | none | Public market data only; `order_execution: UNAVAILABLE` |
| `binance`, `okx`, `bybit` | none | none | Not implemented |
| `exness_mt5`, `oanda`, `fxcm`, `interactive_brokers`, `dse` | none | none | Not implemented |

A provider becomes routable only after an order has been accepted by the
provider's own documented sandbox (`verified_sandbox_submission`) or live venue
(`verified_order_submission`). Until then a sandbox or live order fails with
`no_eligible_venue` and a per-provider reason, which is the honest answer.
