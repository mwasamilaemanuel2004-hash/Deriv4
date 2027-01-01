# MT5 terminal gateway — deployment and acceptance contract

**Scope:** MetaTrader 5 only. MetaTrader 4 is explicitly out of scope.

## Account and credential isolation

A successful connection verification creates or updates one `TradingAccount` row bound to the exact
`BrokerConnection.id`. Migration `0032_trading_accounts_connection_scope.py` allows multiple accounts per user while
leaving legacy unbound rows untouched. Live orders and risk approvals reject a TradingAccount whose connection ID
does not match the selected connection.

## Current state

- Catalogue entry: present as `mt5`.
- Credential fields: broker server, numeric account login, trading password.
- Connection method: terminal / provider-approved no-API bridge.
- API-side account-verification client and signed reference bridge code: `IMPLEMENTED`; the bridge has not been deployed on a Windows MT5 host in this environment.
- Account authentication against a real broker demo account: `DATA_REQUIRED` until the owner supplies a broker-issued demo login and the Windows host is available.
- Account reads (balance/equity/margin/permissions), quotes, symbol discovery, positions, pending orders and historical orders/deals have bridge request handlers. Account verification plus owner-scoped quote, positions and pending-order read endpoints are wired into the existing connection service.
- Market and pending order, pending cancellation, position close, SL/TP modification and history bridge operations are implemented with broker pre-checks and volume/tick constraints. The account-scoped `Mt5AccountAdapter` wires submit, status, cancel and fill-capture methods, but its capability claims are empty; `LiveVenueAdapter` therefore refuses submission before any order reaches the terminal.
- The reference bridge currently serializes requests through one process-global MT5 terminal object and re-authenticates the exact login on each request. This is not yet the required one-worker/terminal-per-account deployment isolation. Production multi-account use remains `BLOCKED` until a dedicated worker/terminal is provisioned per account or an equivalent isolated worker supervisor is implemented and tested.
- No MT5 balance, position, order or fill is fabricated. A configured credential is not a connected account.
- Account sync returns provider-reported cash, equity, margin, positions and pending orders. It writes a risk snapshot only when all open position notionals can be valued in the account currency; cross-currency positions remain `DATA_REQUIRED` rather than being converted with guessed rates.

## Required host

The official `MetaTrader5` Python package controls a running MetaTrader 5 terminal. It is not a generic remote REST API and must not be treated as one.

1. A dedicated, hardened Windows x64 host (Windows Server or a supported Windows workstation) with the broker's official MT5 terminal installed.
2. The exact broker server name and a broker-issued demo account login and trading password.
3. Python 3.11 x64 with the official MetaTrader5 package installed on that same Windows host (`pip install -r integrations/mt5_bridge/requirements.txt`).
4. A dedicated OS service identity, encrypted secret storage, restricted outbound network access, host monitoring and controlled terminal updates.
5. One isolated terminal session / gateway worker per broker account. A worker must not reuse another user's terminal session or credentials. The current reference bridge is serialized but process-global, so it does not yet satisfy this production isolation gate.
6. An authenticated, encrypted application-to-gateway channel. Do not expose the terminal or an unauthenticated bridge directly to the public internet.

## Required adapter lifecycle

- Initialize the installed terminal with the configured terminal path, login, password and broker server.
- Verify terminal connectivity and authenticated account identity; compare login/server/environment to the requested connection.
- Read account balance, equity, margin, free margin and account trading permissions from MT5.
- Discover symbols and read symbol trading mode, digits, point, tick size, volume minimum/maximum/step, contract size, allowed order types and trading sessions.
- Read current quotes/ticks, positions, pending orders, historical orders and deals.
- Run MT5's order pre-check and broker volume min/max/step validation before market or supported pending-order submission.
- Cancel pending orders and close positions by exact provider ticket; SL/TP modification is available at bridge/client level but is not exposed as a dedicated public gateway operation.
- Capture historical deal tickets, execution price, executed volume, commission, swap and timestamps; reconcile local orders/positions with terminal history.
- Persist a stable mapping between internal order IDs and MT5 order/deal tickets.
- Monitor heartbeat, terminal state, account identity, stale data, timeouts, reconnects and worker restarts. A reconnect must re-authenticate and reconcile before execution resumes.

## Acceptance gates

A Windows-host unit test with mocked MT5 calls can test parsing and refusal logic, but it cannot prove a broker connection or live trading. Before the provider matrix may promote MT5 capabilities:

- [ ] Windows gateway build and service deployment verified.
- [ ] Demo login and account identity verified against the broker's MT5 server.
- [ ] Symbol metadata and trading constraints verified against the broker.
- [ ] Demo market and pending order submission verified.
- [ ] Order lookup, cancellation, deal/fill capture and position sync verified.
- [ ] Restart/reconnect and stale-state reconciliation tested.
- [ ] Account isolation and credential redaction/security tests passed.
- [ ] Owner explicitly enables live activation for that exact connection after all hard-risk gates pass.

Until those gates have provider evidence, MT5 must remain non-routable for live execution. A terminal bridge is not permission to bypass broker terms, MFA, account permissions or provider controls.


## Existing bridge code reviewed

The repository now contains an account-verification bridge implementation:

- `backend/app/mt5_bridge.py` sends the selected connection's login/password/server and demo/live environment in every signed request, rejects missing credentials and weak HMAC secrets, requires HTTPS for remote hosts, signs timestamp + one-time nonce + body, and parses monetary values as finite Decimals.
- `integrations/mt5_bridge/bridge.py` verifies HMAC, a 60-second timestamp window and a durable SQLite-backed one-time nonce before any terminal call, rejects oversized request bodies, initializes the terminal with the request's login/password/server, verifies the returned login/server and demo/live mode, and serializes access to the process-global MT5 terminal with a lock.
- The bridge has handlers for account state, quotes, symbols, positions, pending orders, market and pending submission, pending cancellation, position close, SL/TP modification, and historical order/deal reads.

The platform exposes verified MT5 quotes, positions and pending orders through `GET /api/connections/mt5/{environment}/quote?connection_id=...&symbol=...`, `/positions?connection_id=...` and `/pending-orders?connection_id=...`. Read-only account balance operations are available through `/funding-history?connection_id=...` (365-day history); no deposit, transfer or withdrawal action is exposed. The catalogue exposes MT5 under Forex, Crypto, Stocks, Commodities, Indices and Metals; only symbols actually returned by the selected broker terminal with valid instrument rules can pass execution preflight. These are read-only endpoints, owner-scoped and require provider verification no older than 15 minutes; non-MT5 providers return `capability_not_implemented` until their own position/order readers exist. Market/pending submissions use a deterministic client-order identity so uncertain retries cannot silently create a duplicate.
- `app/accounts/venues.py` wires the `Mt5Client` into the existing connection service for account verification, quote reads, positions and pending-order snapshots when deployed with a real Windows terminal.
- `app/execution/providers/__init__.py` builds an account-scoped `Mt5AccountAdapter` from the selected encrypted connection. It wires market/pending submit, status, cancel and fill capture, plus explicit close/SL-TP helper methods. Its `claims=()` and disconnected health keep it ineligible for live routing; the gateway refuses submission before the bridge is called.

This is **not yet a production multi-account execution adapter**:

- The bridge re-authenticates each request and serializes the terminal singleton, but it is still one process-global terminal instance. Production multi-account deployment must use isolated workers/session routing per `BrokerConnection.id` or prove an equivalent isolation boundary.
- The adapter reads historical deal commission/swap and derives filled/remaining quantities from provider history. Remaining acceptance work is a real broker-demo test of the complete lifecycle, per-connection terminal-worker isolation, verified position synchronization and automated reconciliation.
- The adapter submit method is wired behind the execution gateway, but empty capability claims mean the router refuses it before provider submission; no live order is sent.
- A mocked bridge test proves request signing and refusal logic only; it does not prove a Windows host, broker login or provider sandbox.

The catalogue may report MT5 account verification and account-scoped adapter code as IMPLEMENTED while keeping provider execution UNVERIFIED / NOT_ROUTABLE and provider authentication DATA_REQUIRED until the owner deploys a Windows host and completes broker demo acceptance. Do not promote MT5 to `VERIFIED` or allow live routing based only on the reference bridge. `supports_orders` records the provider's order capability; the empty adapter claims and missing broker-demo evidence remain the hard execution gate.
