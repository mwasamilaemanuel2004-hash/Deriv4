# Stage 3.2 — account-scoped execution and universal connection-method inventory

**Branch:** `phase-8.7` · **PR:** #16 (draft; not merged)  
**Scope:** harden live account isolation and inventory provider connection methods without creating another provider registry.

## 1. Baseline and implementation boundary

Stage 3.2 extends the existing Phase 4 account store, the single `VENUES` catalogue, the existing execution gateway, and the existing risk authority. It does not create a second credentials store, provider registry, scheduler, execution gateway, or risk engine.

The provider catalogue now contains the 35 named providers from the project directives and earlier inventory. All provider identities and method requirements are represented in `backend/app/accounts/venues.py`; `provider_matrix.py` derives its output from that catalogue.

The connection catalogue API returns provider-specific method evidence for API/REST, WebSocket, OAuth2, FIX, SDK, terminal, MCP and NO_API. The Connections UI displays each as `IMPLEMENTED`, `NOT_IMPLEMENTED` or `UNAVAILABLE`. For MT5, terminal and provider-approved NO_API are implemented in code, REST/API is unavailable, and MCP remains not implemented. A method is never offered merely because another provider supports it.

| Provider group | Catalogue entries |
|---|---|
| Crypto exchanges (16) | Binance, OKX, Bybit, Coinbase, MEXC, Kraken, KuCoin, Gate.io, Bitget, HTX, Crypto.com Exchange, BingX, Deribit, Bitfinex, WhiteBIT, Phemex |
| Forex / CFD brokers (13) | OANDA, Exness, Weltrade, IC Markets, Pepperstone, FXCM, XM, FP Markets, Tickmill, Admirals, HFM, AvaTrade, RoboForex |
| Platforms / other routes (6) | Deriv, MetaTrader 5, cTrader, MT4 (OUT_OF_SCOPE), IBKR, DSE |

MT4 remains documented as `OUT_OF_SCOPE` for audit only and is filtered from the selectable Connections API/UI; MetaTrader 5 is the only MetaTrader terminal offered.



## 2. Account isolation

| Requirement | Implementation / evidence |
| --- | --- |
| Select an exact broker connection | Live order requests accept `connection_id`; `resolve_account_context` resolves the owner's connection and builds its account-scoped adapter. |
| Map each TradingAccount to one exact BrokerConnection | Migration `0032_trading_accounts_connection_scope.py` removes the one-account-per-user constraint and adds a unique owner/connection pair. Legacy rows remain unbound rather than being guessed. Successful verification creates/updates the mapped TradingAccount and returns `trading_account_id`. |
| Keep trading account and broker connection IDs distinct | Risk approval stores both IDs. Revalidation uses the TradingAccount ID for portfolio state and the BrokerConnection ID for connection/reconciliation binding; both must match the same owner and connection. |
| Bind approval to exact connection | Approval hash and revalidation reject a different connection, even when user/provider are the same. |
| Prevent ambiguous provider selection | Readiness and health require explicit selection when multiple same-provider/environment connections exist. |
| Scope health per connection | Migration `0031_connection_scoped_live_state.py` adds `connection_id` to `ConnectionHealth` and updates the uniqueness rule. |
| Scope live activation per connection | The same migration binds `LiveActivation` to `BrokerConnection.id`; deleting the connection cascades its activation. |
| Handle old rows safely | Legacy rows are backfilled only when exactly one matching connection exists. Ambiguous health becomes UNKNOWN; ambiguous or orphaned active activation is disabled. |
| Avoid false adapter readiness | Readiness checks the account-scoped adapter availability, not only the process-global gateway registry. A regression test covers this distinction. |

Account-state synchronization also selects `TradingAccount.connection_id` exactly; it never selects the first account for a user. Mixed assets are never summed into a fabricated exposure. Crypto cash-only snapshots require one quote asset, a successful signed open-orders read with no open orders, and no unexplained locked quote funds; non-quote assets remain `DATA_REQUIRED` until priced. MT5 risk snapshots require provider equity plus complete positions and pending orders whose profit currency matches the account currency; remaining pending-order notional is included. Cross-currency or incomplete positions/orders remain visible as read data while the risk engine stays `DATA_REQUIRED`.

## 3. Provider and connection methods

The single catalogue exposes the provider's documented connection route separately from whether MWASA has implemented it.

| Method | Current status |
| --- | --- |
| REST/API | Implemented only for providers with an actual account client; other providers remain unavailable or not implemented. |
| WebSocket | Deriv's existing authorization route is classified as WebSocket, not REST; crypto-exchange WebSocket routes are catalogued but their stream clients remain NOT_IMPLEMENTED. |
| STREAM | OANDA's persistent pricing stream is distinguished from WebSocket and remains NOT_IMPLEMENTED. | 
| OAuth 2.0 | cTrader and cTrader-based brokers are identified as OAuth2-required; their authorization/token lifecycle remains NOT_IMPLEMENTED. |
| Official SDK | Reported only where the provider catalogue documents it; no generic SDK claim is made. |
| FIX | Listed only where a provider's route documents FIX; adapter implementation remains NOT_IMPLEMENTED. |
| Terminal / desktop bridge | MT5 account bridge and account-scoped adapter code are IMPLEMENTED; the host is UNAVAILABLE here and the adapter has no verified capability claims, so it is NOT_ROUTABLE. Other broker terminal routes remain NOT_IMPLEMENTED pending provider-approved isolated workers. |
| Provider-approved NO_API | MT5's documented terminal route and account verification are IMPLEMENTED, but its order adapter remains unverified and NOT_ROUTABLE. This is not a bypass. Other providers without a documented provider-approved no-API route are UNAVAILABLE. |
| Browser | No provider-specific browser connector is implemented. |
| MCP | No provider MCP client/dispatch integration is implemented; a URL or generic MCP label is not treated as a working connection. |

The matrix separates account reads, market data, instrument metadata, order submission, order lookup, cancellation, balances, fills, positions, reconciliation, fees, swap/funding costs and account funding transfers. Provider catalogue order support does not automatically become execution capability. MT5 deal swap/funding costs and account funding history are implemented; perpetual funding-rate market data and deposits/withdrawals/transfers remain `NOT_IMPLEMENTED`, with withdrawals disabled.

MT5 quotes, positions and pending orders are also exposed through owner-scoped `GET /api/connections/{venue}/{environment}/quote`, `/positions` and `/pending-orders`. The MT5 catalogue now declares Forex, Crypto, Stocks, Commodities, Indices and Metals; actual availability is limited to the selected broker's returned symbols and parsed contract rules. Both endpoints require an explicit `connection_id` and provider verification no older than 15 minutes; providers without an implemented reader return `capability_not_implemented` rather than an empty or invented snapshot.

## 4. MT5 — not MT4

MT4 is explicitly OUT_OF_SCOPE. MT5 is catalogued with its actual credential shape: numeric broker login, trading password, and exact broker server.

The API-side MT5 bridge client validates these fields per selected connection, sends them in the signed request, requires HTTPS for remote bridge hosts, and provides typed account, quote, symbol, position, order and market-order response parsing. The reference Windows bridge verifies a 32+ character HMAC secret, a 60-second timestamp, a one-time nonce persisted in SQLite across restarts, and a maximum 1 MiB request body before terminal calls. It initializes and checks the requested login/server, enforces demo/live account mode, serializes access to the MT5 terminal singleton, validates broker tick size and lot constraints, and runs `order_check` before market/pending order handlers. Symbol rules also enforce broker `trade_mode` (disabled, long-only, short-only, close-only or full) and `order_mode` flags before the gateway accepts a side or order type. Market/pending submissions carry a deterministic client-order identity to prevent duplicate terminal orders after an uncertain response. It exposes account, quote, symbol, position, pending-order, cancellation, close-position and historical order/deal handlers. The API client now exposes account, quote, symbol, position, order, pending-order, cancellation, close-position, position SL/TP modification and historical order/deal calls; mutating actions are not automatically retried; market/pending requests carry a client-order ID so the Windows bridge can find an earlier order before submitting a duplicate. The account-scoped MT5 execution adapter now wires market/pending submission, order status, cancellation and fill capture through the selected connection. Verified account reads persist balance, equity, used margin, free margin and trade-permission flags as structured connection details; failed verification clears stale account metrics. Its capability claims remain empty; runtime health is inherited only from a fresh probe of the selected connection. The execution router refuses MT5 orders until broker-demo lifecycle evidence is accepted. Close-position and SL/TP modification are available at bridge/client level but are not yet exposed as dedicated gateway operations. Readiness reports whether the environment-specific bridge URL and HMAC secret are configured.

**MT5 is not production-ready or live-routable yet.** The bridge has not been deployed against a real Windows host and broker demo account. Its process-global terminal still needs an accepted per-connection worker/session isolation boundary. The account-scoped MT5 adapter now has submit, status, cancel and fill-capture handlers, but deliberately has no capability claims. Its runtime health is connection-scoped and remains unknown/degraded without a fresh successful probe. It is not routable and cannot pass the live capability gate. Provider demo evidence, account-session isolation acceptance and full reconciliation evidence remain required. The deployment also needs:
- a hardened Windows x64 host with the broker's official MT5 terminal and the official MetaTrader5 Python package;
- one isolated worker/session per broker account, with authenticated encrypted app-to-host transport;
- account identity checks against login/server/environment;
- symbol and contract constraints, trading sessions, margin and permission reads;
- pending/market order lifecycle, order lookup/cancel/close/modify where supported;
- deals/fills, fees/swap, positions, reconciliation and durable ticket mapping;
- heartbeat, timeout, reconnect and re-authentication/reconciliation before resuming execution;
- broker demo evidence before any live capability promotion.

Until these acceptance gates pass, MT5 account verification and the account-scoped adapter code are IMPLEMENTED, but the host remains UNAVAILABLE in this deployment. The adapter has no capability claims, so provider execution is UNVERIFIED / NOT_ROUTABLE; broker authentication remains DATA_REQUIRED. No terminal connectivity or balance is fabricated.

## 5. Live safety and risk governance

- Live execution remains opt-in at deployment level; default configuration is disabled.
- The gateway requires a server-issued, short-lived, one-order risk approval.
- Risk approval is bound to owner, TradingAccount, BrokerConnection, provider, environment, strategy, symbol, side, quantity and notional.
- The approval is revalidated against fresh account state, instrument rules and reconciliation state before submission, and atomically consumed once.
- The live account context independently requires an owned, CONNECTED broker connection, a provider verification no older than 15 minutes, and the provider-reported `can_trade=true` flag; user-granted `READ_TRADE` / `FULL_TRADING` permission alone is insufficient.
- Explicit per-connection live activation is required after readiness; it is audited and can be paused.
- MT5 deal `swap` is captured as a fill funding cost. Account deposits, withdrawals and transfers remain NOT_IMPLEMENTED; withdrawal execution is prohibited.
- Binance and MT5 now have provider-specific account-scoped adapter code. Binance intentionally claims no VERIFIED submission capability until provider sandbox evidence is supplied and accepted. MT5 wires submit/status/cancel/fill methods but keeps `claims=()`; regardless of connection health, the router refuses submission before the terminal bridge is called. Other provider catalogue entries do not become live adapters merely because their provider APIs exist.

## 6. Current provider coverage

The catalogue covers the named crypto exchanges, forex/CFD brokers, terminal providers, stock broker route and DSE route. Catalogue membership is not connectivity.

- Existing account clients cover the providers explicitly marked implemented in `VENUES`.
- Binance and MT5 have account-scoped execution adapter code; neither currently has verified order-submission evidence and neither is live-routable.
- Deriv authorization uses its existing WebSocket client; an execution adapter still requires its own complete provider lifecycle.
- cTrader OAuth2, FIX, MCP, browser automation, and additional provider-specific adapters remain NOT_IMPLEMENTED unless the matrix says otherwise.
- IBKR requires a TWS/IB Gateway host and API-enabled account.
- DSE access requires licensed market data and a licensed broker-integrated trading interface; no direct public retail API is assumed.

## 7. Validation

The last fully green run before the latest provider-matrix/readiness/MT5 lifecycle refinements was [CI run #53109594218](https://github.com/mwasamilaemanuel2004-hash/Deriv4/actions/runs/53109594218):
- backend: 2,644 tests passed, zero failures/errors;
- frontend lint, type-check/build, bundle secret scan and tests passed;
- secret scan passed;
- Docker stack, API/route/execution-policy contract, worker validation job and response security-header checks passed.

The later Stage 3.2 refinements include provider catalogue consolidation, method classification, account-scoped readiness, TradingAccount-to-connection mapping, MT5 account/position/order reads, MT5 lifecycle bridge wiring and risk-snapshot valuation. The earlier PR run `53105332462` failed on an older merge SHA (2,637 tests: 3 failures and 26 errors); visible failures included stale connection response field assertions, missing `account_id` arguments in risk tests, and a naive/aware datetime comparison. The current branch contains corrections for those areas, but this is not proof they pass. The latest branch head has no associated CI check-run, so the current changes are **not yet CI-verified**. A full run on the current head is still required.

## 8. Exit status

**Code integration:** IMPLEMENTED / TESTED where covered by fixtures and CI.  
**Provider authentication and live order evidence:** DATA_REQUIRED / UNVERIFIED until owner-supplied sandbox credentials and provider responses exist.  
**MT5 adapter code:** IMPLEMENTED / UNVERIFIED on the current head (fixture tests added; current CI run pending) with empty capability claims; **MT5 provider execution:** UNVERIFIED / NOT_ROUTABLE until Windows host deployment, broker-demo lifecycle evidence, per-account isolation and reconciliation acceptance.  
**MCP, cTrader OAuth2, FIX and other provider adapters:** NOT_IMPLEMENTED until provider-specific implementations and tests exist.  
**MT5 live route:** BLOCKED by empty capability claims; it also requires a fresh successful health probe, broker-demo evidence, per-account worker isolation and reconciliation acceptance.
**Live trading:** NOT_ACTIVE by default; no real provider is marked VERIFIED by catalogue presence or historical test results.

The remaining acceptance dependencies are external or require additional provider-specific adapters; they cannot be honestly closed by documentation or mocked tests. PR #16 remains draft and no merge to `main` is authorised.


## 9. Follow-up hardening after the earlier green run

The following follow-up commits were added after the previously cited green CI run. They are part of the current branch and must be included in the next full CI run; the earlier green run does not validate them:

- `08e4227` — enforce provider-reported trading permission before live context is accepted.
- `e9a4cd1` — expose MT5 position-close support as a distinct capability rather than implying it is a normal order lifecycle operation.
- `7965257` — add a regression test for the MT5 position-close capability boundary.
- `55aecd8` — test that live accounts without provider-reported trade permission are blocked.
- `148d669` — seed fresh provider health in account-scoped context fixtures.
- `4987fca` — reconcile Binance and MT5 adapter readiness claims and remove the stale catalogue-only summary reference.
- `0f848bd` — readiness now rejects a missing connection as an invalid selection, including when no matching connection exists.
- `6d3abe0` — add the missing-connection readiness regression test.
- `48f0ff4` — require a fresh, verified provider connection before live context is accepted.

These changes improve fail-closed behaviour and test coverage. They do not provide external provider verification, a deployed MT5 host, or production connector evidence. No status above is promoted to VERIFIED by these code changes alone.

Additional current-head refinements that must also be included in the next CI run:

- The single \`VENUES\` registry now contains all 35 named providers (16 crypto exchanges, 13 forex/CFD brokers and 6 platform/other routes); the former secondary catalogue is removed. Unimplemented providers have no accepted credential schema and are not presented as connected.
- Connection-method inference now distinguishes REST, WebSocket, OAuth2, SDK, FIX, terminal, MCP, browser, manual and provider-approved NO_API. NO_API is not inferred from a generic "terminal" category; it is advertised only when the provider requirement explicitly documents MT5. cTrader OAuth2 is not incorrectly treated as NO_API.
- MT5 account reads now include quote, positions and pending-order endpoints. Each requires an exact owner-selected \`connection_id\` and provider verification no older than 15 minutes. Providers without their own reader return \`capability_not_implemented\`.
- The provider matrix now separates MT5 \`funding_costs\` (deal swap captured in fills) from account deposits/transfers/withdrawals, which remain NOT_IMPLEMENTED and prohibited for withdrawal execution. A read-only \`GET /api/connections/mt5/{environment}/funding-history?connection_id=...\` returns terminal balance/credit/charge/correction/bonus/interest deal records for the most recent 365 days; it cannot initiate a transfer or withdrawal.
- MT5 catalogues six broker-listed market divisions (Forex, Crypto, Stocks, Commodities, Indices and Metals); only symbols returned by the selected terminal with valid symbol metadata can pass preflight.
- MT5 instrument preflight now reads \`trade_mode\` and \`order_mode\`; disabled/close-only symbols are rejected, and long-only/short-only restrictions are enforced by \`OrderBuilder\` through \`InstrumentRules.allowed_sides\`.
- The Windows bridge enforces a strong HMAC secret, timestamp window, durable one-time nonce, bounded request body, exact login/server/environment checks and deterministic client-order identity for market/pending submissions. It never automatically retries uncertain mutating requests.
- The MT5 bridge package now declares its official Windows-only MetaTrader5 dependency in \`integrations/mt5_bridge/requirements.txt\`; the deployment contract specifies Python 3.11 x64, clock synchronization and durable nonce-store permissions.

These are implementation and fixture-test changes only. The current head still has no CI check-run, so no new test, lint, type-check or migration result is claimed as passed.


**Validation status:** a CI run on the exact current branch head is required before this stage can be closed. The earlier failed run was caused by a stale `CATALOGUED_ONLY` reference in `provider_matrix.py`; that reference has since been removed, but the fix is not considered validated until CI passes on the updated head.
