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
| `deriv` | broker | connection, auth, market_discovery, tick_subscription, historical_data, proposals, contract_execution, settlement_reconciliation: IMPLEMENTED; TESTED for connection/discovery/ticks | Yes | Real |
| `binance` | crypto exchange | all UNAVAILABLE | No | Not implemented |
| `okx` | crypto exchange | all UNAVAILABLE | No | Not implemented |
| `bybit` | crypto exchange | all UNAVAILABLE | No | Not implemented |
| `coinbase` | crypto exchange | all UNAVAILABLE | No | Not implemented |
| `exness_mt5` | forex broker | all UNAVAILABLE | No | Not implemented |
| `oanda` | forex broker | all UNAVAILABLE | No | Not implemented |
| `fxcm` | forex broker | all UNAVAILABLE | No | Not implemented |
| `interactive_brokers` | multi-asset broker | all UNAVAILABLE | No | Not implemented |
| `dse` | stock exchange | all UNAVAILABLE | No | Not implemented |
| `ultron_mcp` | automation | job_scheduling: UNVERIFIED; job_execution, result_ingestion: UNAVAILABLE | No | Contract only |

`UnavailableAdapter` returns `ConnectionState.UNAVAILABLE` and raises
`ProbeNotSupported`. It never reports a connection.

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
