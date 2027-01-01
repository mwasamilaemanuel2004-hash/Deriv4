# Stage 4 — execution gateway and provider sandbox progress

**Branch:** `phase-8.7`  
**State:** `IMPLEMENTED / TESTS_ADDED / CI_UNVERIFIED` — not closed.

This report records the Stage 4 hardening added after the Stage 3.2 account-scope work. It does not promote a provider capability to VERIFIED.

## Implemented

- `SANDBOX` is now distinct from `PAPER`: paper fills remain simulated; sandbox authorization routes only through the selected provider's sandbox adapter.
- Sandbox orders require an explicit provider, owned demo/sandbox `TradingAccount`, and exact owned `BrokerConnection`. A live account cannot be used as a sandbox account.
- The gateway refuses sandbox execution without an account-scoped adapter and rejects a live connection in sandbox mode (and vice versa).
- Binance account adapters choose `testnet.binance.vision` for `demo` / `sandbox` connections and `api.binance.com` only for live connections.
- Risk approval binding records the actual broker environment (for example `demo`), rather than confusing it with the execution mode string `sandbox`.
- Gateway reconciliation now passes the requesting user, exact connection, and account-scoped adapter. This prevents real-provider reconciliation from falling into the unscoped process-level path.
- Reconciliation persists the user, exact connection, broker environment, and sweep timestamps; it rejects a connection that does not belong to the requesting user/provider.
- Strict gateways require a bound, single-order risk approval for sandbox as well as live execution.
- Sandbox mode retains the emergency-stop, risk approval, expiring authorization, positive-size, champion-strategy and fresh-provider-quote gates.

## Regression coverage added

- Sandbox authorization is required and sandbox decisions explicitly route to the provider.
- Zero-size sandbox orders are refused.
- Missing sandbox account context is refused.
- Binance demo connections select the testnet endpoint.
- A fake sandbox adapter is exercised through the authoritative gateway; repeating the same idempotency key must not submit twice, and reconciliation stays scoped to the same user/account/connection.
- The API refuses sandbox submissions without explicit provider/account/connection selection.

These are local fixture tests. They prove wiring and fail-closed behaviour only; they are not Binance testnet or broker evidence.

## Still open

1. Run the complete CI workflow on the current exact branch head, including compile, Ruff, mypy, Bandit, dependency audit, all backend tests, frontend checks, secret scan and Docker/API contract.
2. Fix any failures found by that run; do not infer a pass from earlier commits.
3. Supply an owner-controlled Binance testnet account (or another provider sandbox) and capture authenticated submit/status/cancel/fill evidence before adding any `VERIFIED_SANDBOX_SUBMISSION` claim.
4. Complete provider-specific lifecycle/reconciliation tests for each supported adapter. MT5 still needs the isolated Windows worker and broker-demo evidence documented in `MT5_TERMINAL_GATEWAY.md`.
5. Close Stage 4 only when the fake-gateway acceptance suite is green on the exact head and the provider matrix accurately reports external evidence as `DATA_REQUIRED` where absent.

## Safety boundary

No provider is declared connected because it appears in the catalogue. No real order has been placed by these changes. No live capability is promoted. `main` remains untouched, PR #16 remains draft, and no merge is authorised.
