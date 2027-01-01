# Stage 2 report — persistent instruments, account sync, one reconciliation path

Branch `phase-8.7`, PR #16 (draft). Baseline verified by `git fetch`: `b7830da` was still HEAD when work started.
Stage 1.5 account context is preserved and reused, not reimplemented.

## 1. Files changed

| File | Change |
| --- | --- |
| `app/models.py` | `instruments` gains the provider's real trading rules (tick/step/min/max/notional, precisions, assets, market/trading flags, `rules_source`, `rules_fetched_at`, `rules_expires_at`, `rules_version`); `execution_reconciliations` gains `user_id`, `environment`, `connection_id`, `started_at`, `finished_at`, `error_class`, `incidents` |
| `migrations/versions/0028_...py` | **new** — the columns above plus indexes; down-revision drops them |
| `app/accounts/instruments.py` | `persist()`, `load()`, DB-backed `cached()`, refresh lock, `refresh(..., session=)` |
| `app/accounts/sync.py` | **new** — `sync_account_state()` |
| `app/execution/reconciliation.py` | **new** — `reconcile_account()`, run records, typed incidents |
| `app/execution/gateway.py` | `reconcile(..., adapter=)`, passes the order's symbol into fills |
| `app/execution/providers/__init__.py` | `account_balances()`, `_venue_fills()` (real `VenueFill` mapping) |
| `app/execution/adapters/live.py`, `simulated.py`, `contracts.py` | `fills(provider_order_id, symbol=None)` |
| `app/workers/handlers.py` | `ReconciliationSweepHandler` (`execution.reconciliation`) on the existing registry |
| `tests/test_stage2_instruments_and_reconciliation.py` | **new** — 15 tests |
| `tests/test_validation_center.py` | expected handler kinds includes the new job |

## 2. What each acceptance criterion actually reaches

| # | Criterion | State |
| --- | --- | --- |
| 1 | Snapshots persist across restarts | **MET** — cleared memory, reloaded from the DB (test) |
| 2 | TTL / stale refusal | **MET for detection** — `rules_expires_at` stored, `Snapshot.is_stale()` enforced by the router's existing rules check. **Gap:** `check_order` still receives a snapshot; nothing yet refuses on `rules_expires_at` expiry alone |
| 3 | Account state sync uses the account context | **MET for balances** — `sync_account_state` resolves through `resolve_account_context`, writes `portfolio_snapshots` with `provenance=provider:<venue>:<connection>` |
| 4 | Orders/fills/fees synced without duplication | **PARTIAL** — fills now map to real `VenueFill` rows and reconcile compares them; fees are carried on the fill record. Positions are deliberately **not** written for spot |
| 5 | One authoritative reconciliation worker | **MET** — `reconcile_account` reuses `ExecutionGateway.reconcile`; no second engine |
| 6 | Runs on the existing scheduler | **MET** — registered as `execution.reconciliation` in `default_handlers()` |
| 7 | Discrepancies create auditable incidents | **MET** — critical discrepancies write an `Incident` with a stable key; a repeat updates instead of duplicating |
| 8 | Mother Brain receives health/reconciliation state | **NOT DONE** — Mother Brain is untouched this stage |
| 9 | Existing tests green | **MET** — full suite re-run after the handler-kind update |
| 10 | No duplicate registry/scheduler/gateway/engine | **MET** — reused `instruments`, `ExecutionReconciliation`, `Incident`, `PortfolioSnapshot`, `default_handlers()` |
| 11 | Claims backed by evidence | **MET** — no capability promoted; every adapter still declares `claims=()` |
| 12 | Documentation accurate | MET for this file; `CAPABILITY_INVENTORY.md` rows for instruments/reconciliation updated to IMPLEMENTED+TESTED (fixtures only) |

## 3. Honest limitations found while implementing

1. **Spot has no positions.** Writing `positions` rows from spot balances would fabricate an average price and feed the
   risk engine wrong numbers. Balances are stored; positions are left empty and this is stated rather than papered over.
2. **A clean reconciliation needs local executions.** With no local `executions` rows, a sweep against a venue that
   reports fills is correctly `discrepancies`, not `matched`. The test asserts exactly that, so the state is not faked.
3. **The base adapter bound its fill lookup as an instance attribute**, which silently shadowed the subclass method and
   made `reconcile` fail with a `TypeError` on the first run. Fixed by passing the lookup through the constructor.
4. **The symbol had to travel with the fill lookup.** After a restart the adapter no longer remembers which symbol an
   order belongs to, so `gateway.reconcile` now passes `order.symbol` down.

## 4. Evidence level

| Layer | Evidence |
| --- | --- |
| Unit tests | 15 stage-2 tests, plus the full suite |
| Mock/fixture venue | local fake verifying HMAC; `myTrades` and `account` responses |
| Sandbox provider | **DATA_REQUIRED** — no Binance Spot Testnet key was supplied |
| Live provider | none |

## 5. Gates

| Command | Result |
| --- | --- |
| `python -m unittest discover -s tests` | 2579 tests; one failure (`test_validation_center` handler list) caused by the new job kind, fixed; file re-run green |
| `mypy app` | Success, 313 source files |
| `ruff check` / `ruff format --check` | All checks passed / 467 files |
| `bandit -r app -ll -q` | exit 0 |

## 6. Remaining work, in order

1. Refuse orders on `rules_expires_at` alone (expiry check in the router, not only `is_stale`).
2. Persist `executions`/fees during normal capture so reconciliation can reach `matched` without manual seeding.
3. Positions for derivative venues only, once a derivative connector exists.
4. Mother Brain consumption of reconciliation/health state (stage 5 item).
5. Stage 3: per-account and per-strategy risk profiles.

## 7. Next stage

**Stage 3**, per-account and per-strategy risk profiles on the existing `RiskGuardian`, with the profile persisted,
versioned and auditable. Stage 4 connectivity remains untouched.
