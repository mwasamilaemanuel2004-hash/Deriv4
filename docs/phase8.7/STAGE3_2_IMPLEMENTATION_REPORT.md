# Phase 8.7 — Stage 3.2 Implementation Report

**Branch:** `phase-8.7`  
**PR:** #16 (draft)  
**Main:** untouched; no merge performed.

## Result

**Implementation work is substantially wired; provider verification is not complete.** The code distinguishes an implemented adapter from a provider-verified live capability. No provider is marked ACTIVE or VERIFIED without evidence from its own sandbox/live environment.

## Implemented

### Provider catalogue and connection methods
- The existing `VENUES` catalogue remains the single provider registry; the secondary catalogue was removed.
- Provider method support is derived from each provider's declared requirements, not inferred from a generic flag.
- The method matrix distinguishes REST/API, WebSocket, OAuth2, FIX, official SDK, terminal, provider-approved no-API, MCP and manual paths.
- No-API/terminal is listed only where the provider catalogue documents a terminal route. It is not forced onto API-only providers.
- Deriv is classified as WebSocket rather than REST.
- Catalogue presence, adapter implementation, sandbox authentication, live authentication, order submission, order status, fills, positions, reconciliation and funding remain separate capability states.

### Connection and account isolation
- Health, live activation, risk approval and stored orders are bound to the exact `connection_id`.
- Live/sandbox context requires a fresh successful health probe.
- Health verification, credential rotation and revocation can select an exact connection ID; ambiguous label selection fails closed.
- A live/sandbox order follow-up (refresh/cancel) resolves the adapter from the order's persisted connection, not a process-global provider adapter.
- Reconciliation is owner-scoped and refuses to combine orders from multiple connections unless a connection is selected.
- Successful provider verification creates/links the corresponding `TradingAccount`. Credential rotation cannot silently rebind an existing connection to a different provider account identity.
- The gateway uses the selected account adapter's health evidence, not the global gateway's health map.

### MT5 (MT5 only; MT4 is not used)
- An account-scoped MT5 adapter is wired through the existing execution-provider path.
- The Windows terminal bridge authenticates the exact login/server on each signed request and checks that the real/demo trade mode matches the selected environment.
- Bridge requests use timestamped HMAC signatures and single-use nonces; remote bridge URLs must use HTTPS.
- Market and supported pending orders run broker volume min/max/step checks, tick-size checks and MT5 `order_check` before `order_send`.
- Stable client order IDs map to deterministic MT5 magic/comment values; retries return the original ticket and conflicting reuse of the same ID is rejected.
- Account, quote, symbol specification, positions, pending orders, historical orders/deals, pending cancellation, position close and position modification bridge operations are present.
- Historical deal data includes provider tickets, volume, price, commission, swap and timestamps for reconciliation.

## Explicit capability status

| Capability | Current status | Evidence boundary |
|---|---|---|
| Provider catalogue and method matrix | IMPLEMENTED | Derived from the single venue registry |
| MT5 account client and bridge code | IMPLEMENTED | Code and mocked bridge tests; no real terminal proof |
| MT5 account-scoped execution adapter | IMPLEMENTED | Adapter is wired, but verified capability claims remain empty |
| MT5 demo authentication | DATA_REQUIRED | Requires a deployed Windows terminal and broker demo login |
| MT5 live authentication | DATA_REQUIRED | Requires owner-authorized live login and explicit activation |
| MT5 verified order submission | UNVERIFIED | No broker-demo execution evidence; router must refuse it |
| MT5 verified fill/reconciliation | DATA_REQUIRED | Needs provider demo history and reconciliation evidence |
| Provider funding integration | NOT_IMPLEMENTED | Funding data/transfers are not integrated; withdrawals remain disabled |
| MCP/FIX/OAuth2/SDK paths | NOT_IMPLEMENTED where declared | A method being catalogued is not a working client |
| Other broker/exchange execution adapters | Per-provider matrix | Only adapters actually wired in code are IMPLEMENTED; no blanket connected claim |

## Remaining external acceptance gates

1. Deploy the bridge on a secured Windows host with the official MetaTrader 5 terminal and official `MetaTrader5` Python package.
2. Configure the bridge URL, a strong secret, durable writable nonce database and HTTPS for remote access.
3. Verify at least one owner-authorized broker demo account; exercise account identity, symbol metadata, market/pending submission, cancel/close, fills, reconnect and reconciliation.
4. Verify a fresh provider-derived portfolio snapshot before allowing risk approval. Account connection alone is not sufficient evidence of equity or exposure.
5. Record provider evidence before adding any `VERIFIED_ORDER_SUBMISSION`, `VERIFIED_ORDER_STATUS`, `VERIFIED_FILL_CAPTURE`, `VERIFIED_POSITION_ACCESS` or `VERIFIED_RECONCILIATION` claim.

Until those gates pass, live order routing remains blocked by design. Do not enable a live capability from code presence or historical backtest performance alone.

## CI evidence

The last recorded workflow run for the older commit failed at Ruff because the removed secondary catalogue name `CATALOGUED_ONLY` was still referenced in the summary. The current branch summary no longer references it (`catalogued_only: 0`). **There is no fresh CI result for the latest branch head in the available workflow history**, so the latest code must not be described as CI-verified.

## Change control

PR #16 remains draft. `main` has not been modified or merged. No credentials or secrets are included in this report.
