# MT5 terminal gateway — deployment and acceptance contract

**Scope:** MetaTrader 5 only. MetaTrader 4 is explicitly out of scope.

## Current state

- Catalogue entry: present as `mt5`.
- Credential fields: broker server, numeric account login, trading password.
- Connection method: terminal / provider-approved no-API bridge.
- Adapter and Windows terminal host: `NOT_IMPLEMENTED` / `UNAVAILABLE` in this deployment.
- Sandbox authentication, order submission, fills and reconciliation: `DATA_REQUIRED`.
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
- Run MT5's order pre-check before any submission; then submit market or supported pending orders through the official API.
- Support order status, pending-order cancellation, position close/modify only where the broker and adapter explicitly support them.
- Capture deal tickets, execution price, executed volume, commission, swap and timestamps; reconcile local orders/positions with terminal history.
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

The repository already contains a reference bridge prototype:

- `backend/app/mt5_bridge.py` signs requests and exposes account, quote and market-order client calls.
- `integrations/mt5_bridge/bridge.py` runs beside an installed MT5 terminal and implements signed `/account`, `/quote` and `/order` handlers.

This is useful groundwork, but it is **not yet a production multi-account adapter**:

- The reference bridge reads one login/password/server from process environment variables; it does not yet bind a request to an independently owned `BrokerConnection.id`.
- It does not implement positions, pending-order lifecycle, cancellation, historical deals/fills, or reconciliation.
- It is not wired into `app/accounts/venues.py` or `app/execution/providers/__init__.py`.
- The API-side bridge URL/secret settings are environment-scoped, not per-connection. Reusing one worker across multiple owners would therefore violate account isolation.

The prototype must be upgraded to isolated per-connection workers and the complete lifecycle above before the catalogue can advertise MT5 as connectable or routable. Do not set `implemented=True` or `supports_orders=True` based only on the prototype.
