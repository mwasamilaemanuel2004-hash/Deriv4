# MT5 terminal gateway — deployment and acceptance contract

**Scope:** MetaTrader 5 only. MetaTrader 4 is explicitly out of scope.

## Current state

- Catalogue entry: present as `mt5`.
- Credential fields: broker server, numeric account login, trading password.
- Connection method: terminal / provider-approved no-API bridge.
- API-side account-verification client and signed reference bridge code: `IMPLEMENTED`; the bridge has not been deployed on a Windows MT5 host in this environment.
- Account authentication against a real broker demo account: `DATA_REQUIRED` until the owner supplies a broker-issued demo login and the Windows host is available.
- Account reads (balance/equity/margin/permissions), quotes, symbol discovery, positions, pending orders and historical orders/deals have bridge request handlers; only account verification is wired into the existing connection service.
- Market and pending order, pending cancellation, position close and history bridge operations are implemented with preflight/volume checks. The account-scoped adapter can read symbol rules, order status, cancellation outcomes and fills from history, but deliberately has no order submitter and claims no verified execution capabilities.
- No MT5 balance, position, order or fill is fabricated. A configured credential is not a connected account.

## Required host

The official `MetaTrader5` Python package controls a running MetaTrader 5 terminal. It is not a generic remote REST API and must not be treated as one.

1. A dedicated, hardened Windows x64 host (Windows Server or a supported Windows workstation) with the broker's official MT5 terminal installed.
2. The exact broker server name and a broker-issued demo account login and trading password.
3. A Python runtime supported by the installed MetaTrader5 package, with the package installed on that same Windows host.
4. A dedicated OS service identity, encrypted secret storage, restricted outbound network access, host monitoring and controlled terminal updates.
5. One isolated terminal session / gateway worker per broker account. A worker must not reuse another user's terminal session or credentials.
6. An authenticated, encrypted application-to-gateway channel. Do not expose the terminal or an unauthenticated bridge directly to the public internet.

## Required adapter lifecycle

- Initialize the installed terminal with the configured terminal path, login, password and broker server.
- Verify terminal connectivity and authenticated account identity; compare login/server/environment to the requested connection.
- Read account balance, equity, margin, free margin and account trading permissions from MT5.
- Discover symbols and read symbol trading mode, digits, point, tick size, volume minimum/maximum/step, contract size, allowed order types and trading sessions.
- Read current quotes/ticks, positions, pending orders, historical orders and deals.
- Run MT5's order pre-check and broker volume min/max/step validation before market or supported pending-order submission.
- Cancel pending orders and close positions by exact provider ticket; position modification remains unimplemented.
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

- `backend/app/mt5_bridge.py` sends the selected connection's login/password/server in every HMAC-signed request, rejects missing credentials, requires HTTPS for remote hosts, and parses monetary values as finite Decimals.
- `integrations/mt5_bridge/bridge.py` verifies the request signature before any terminal call, initializes the terminal with the request's login/password/server, verifies the returned login/server, and serializes access to the process-global MT5 terminal with a lock.
- The bridge has handlers for account state, quotes, symbols, positions, pending orders, market and pending submission, pending cancellation, position close, and historical order/deal reads.
- `app/accounts/venues.py` wires the read-only `Mt5Client` into the existing connection verification service. This can verify account identity and read account data when deployed with a real Windows terminal.
- `app/execution/providers/__init__.py` builds an account-scoped MT5 read/status/cancel/fill adapter with no submitter and an empty capability-claim set. It is not eligible for live routing. The bridge's reference order handlers are not connected to the gateway's order submission lifecycle.

This is **not yet a production multi-account execution adapter**:

- The bridge re-authenticates each request and serializes the terminal singleton, but it is still one process-global terminal instance. Production multi-account deployment must use isolated workers/session routing per `BrokerConnection.id` or prove an equivalent isolation boundary.
- The bridge reference includes pending-order submission, pending cancellation, position close and history reads, but the integrated execution adapter still lacks the full lifecycle, fee/swap capture, durable ticket mapping and reconciliation.
- The market-order handler is reference code only and is not connected to the execution gateway or risk approval lifecycle.
- A mocked bridge test proves request signing and refusal logic only; it does not prove a Windows host, broker login or provider sandbox.

The catalogue may therefore report the MT5 account-verification connection path as implemented while keeping order execution NOT_IMPLEMENTED and provider authentication DATA_REQUIRED until the owner deploys a Windows host and completes broker demo acceptance. Do not set `supports_orders=True` or mark MT5 VERIFIED based only on the reference bridge.
