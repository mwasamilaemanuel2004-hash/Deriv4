# ADR-0001 — Which code is authoritative for venue connectivity and order execution

- Status: **PROPOSED — awaiting owner approval**
- Date: 2026-12-26
- Branch under consideration: `phase4-pr11-integration` (commit `aa04ac9` + this change)
- Backup: `backup/phase4-before-pr11` (`755b759`)

## Context

The repository contains two divergent implementations of the same responsibility. They share a
common ancestor `648fbfe`; the Phase 4 branch is 112 commits ahead of it, `origin/main` is 6.

| Responsibility | Phase 4 branch | `origin/main` (PR #6–#11) |
|---|---|---|
| Venue registry | `app/accounts/venues.py` — 17 venues, capability matrix, blocker reasons | `app/venues.py` — smaller registry tied to order routing |
| Order execution | **advisory only.** `app/api/system.py` states Mother Brain decisions "are not routed to any broker" | real order routing: `venue_http.py`, `bybit.py`, `mt5_bridge.py`, `main.py` order route |
| Risk authority | `app/execution/…` + governance emergency stop | `main.py` hard limits, hourly cap, execution lock |
| Account ownership | per-user accounts and roles | service-wide venue credentials |
| Security | `app/security/` package | `app/security.py` module (same path, incompatible shape) |
| Schema | 23 migrations, stocks/knowledge/commands/… | different, smaller schema |

A `git merge origin/main` produces **22 conflicts**, including `security.py` reported as *deleted in
HEAD* because this branch replaced it with a package. Resolving those conflicts by picking sides
would silently delete either the Phase 4 schema or the live-order path. The merge was aborted.

## Decision

1. **Phase 4 branch remains the canonical architecture** for intelligence, research, market data,
   risk policy, schema, API surface and frontend. Nothing in it is discarded.
2. **`origin/main` is the only source of a live order path.** This branch has none, so the
   "atomic hourly cap" and "order lifecycle in the gateway" defects have no site here to fix. They
   are real defects of `main`'s implementation, not of this branch.
3. The ported PR #11 modules (`app/venue_http.py`, `app/bybit.py`, `app/mt5_bridge.py`,
   `integrations/mt5_bridge/bridge.py`) stay in this branch **with their defects fixed and tested**,
   because they are the intended adapters for any future live route, and because the fixes are
   correct regardless of which caller arrives later.
4. **No live order route is added until the owner approves one of the options below.** Shipping a
   second execution path now would create exactly the duplicate authority the project forbids.

## Options for the owner

**A. Adopt `main`'s execution layer into this branch (recommended).** Bring `main.py`'s order route,
`locks.py` and its hourly cap forward, re-seated onto this branch's models, users and roles. One
gateway, one lock hierarchy, one ownership model, extended rather than duplicated. Cost: schema and
route reconciliation, then the P1 fixes (cap inside the lock, ownership checks, audit currency).

**B. Declare live execution out of scope for Phase 4.** Keep the advisory gateway, mark the live
connectors `DISABLED` with that reason, and let Phase 5 own execution. Cheapest, and honest, but
Phase 4 closes without live capability.

**C. Reimplement the live path inside `app/execution/`.** Rejected: it duplicates a working
implementation, doubles the audit surface, and is the pattern that produced these two trees.

## Consequences of the current decision (A/B/C not yet chosen)

The following remain **BLOCKED**, with the reason recorded in the capability register rather than
worked around:

| Item | Why blocked |
|---|---|
| P1 hourly cap atomicity | the cap lives in `main.py`, which is not in this tree |
| P1 account ownership for service credentials | no ownership model exists for service-wide credentials in either tree; requires the policy decision above |
| P1/P2 order lifecycle in the gateway | no live order path exists here to host it |
| P2 MT5 bridge health probe | the probe lives with `main`'s venue registry |
| P2 audit currency wiring | depends on the order route; the resolver itself is now implemented and tested |

## What this ADR does not decide

It does not authorise live trading, does not select credentials, and does not merge anything. Live
trading stays disabled (`live_trading_enabled=False`), and no order has been submitted by any code
in this repository.

## Rejected alternative: resolve the 22 conflicts by hand

Rejected. Each conflict is a choice between two working systems; a hand resolution performed while
porting four modules would be reviewed by nobody and would put the schema or the live path at risk
without an owner decision on which one wins.
