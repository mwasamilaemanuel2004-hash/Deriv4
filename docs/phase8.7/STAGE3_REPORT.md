# Stage 3 report — persisted, account-aware and strategy-aware risk governance

Branch `phase-8.7`, PR #16 (draft). Baseline verified by `git fetch`: `4cc042a` was HEAD when work started, so Stage 1.5
account context and Stage 2 instrument/reconciliation state are the ones being extended.

## 1. What was inspected and reused

| Component | Reused as |
| --- | --- |
| `app/orchestration/risk_guardian.py` | **The** risk authority. Extended with new limits, new context fields and new hard codes; no second guardian |
| `RiskLimits`, `RiskContext`, `RiskDecision`, `RiskVerdict`, `RiskBreach` | kept; `RiskLimits` gained `max_notional`, `max_open_positions`, `max_daily_trades`; `RiskContext` gained instrument/reconciliation/profile state |
| `ExecutionGateway` | extended with a bound-approval check; no second gateway |
| `app/execution/context.py` (`resolve_account_context`) | account/credential resolution for the gate |
| `app/accounts/instruments.py` (Stage 2) | persisted rules and `rules_expires_at` |
| `ExecutionReconciliation` + `Incident` (Stage 2) | reconciliation state consumed, not re-derived |
| `PortfolioSnapshot` (Stage 2 sync) | provider-sourced equity/exposure |

## 2. Files changed

| File | Change |
| --- | --- |
| `app/models.py` | new `RiskProfile` (append-only, versioned) and `RiskDecisionRecord` |
| `migrations/versions/0029_risk_profiles_and_decisions.py` | **new** — both tables, indexes, unique `(owner_key, version)`, reversible |
| `app/orchestration/risk_profiles.py` | **new** — scopes, `owner_key`, `normalise`, `tighter` merge, `active_profile`, `effective_profile`, `write_profile`, `history`, `limits_from` |
| `app/execution/risk_gate.py` | **new** — `evaluate_order`, `account_state`, `instrument_state`, `reconciliation_state`, `RiskApproval` with SHA-256 binding |
| `app/orchestration/risk_guardian.py` | five new context checks, three new limits, ten new hard codes |
| `app/execution/gateway.py` | `submit(..., approval=)`, `_check_approval`, `require_approval` |
| `tests/test_stage3_risk_profiles.py` | **new** — 27 tests |

## 3. Precedence, as implemented

```
GLOBAL HARD LIMITS -> USER -> ACCOUNT -> STRATEGY -> ACCOUNT+STRATEGY
```

Every numeric limit takes `min`, every flag takes AND, every count takes `min`. A looser lower layer therefore cannot
weaken a stricter higher one — proven by `test_a_looser_account_profile_cannot_weaken_the_user_default`. Environment is
part of `owner_key`, so a demo profile never authorises a live order (`test_demo_and_live_profiles_never_mix`).

## 4. Controls

| Control | State |
| --- | --- |
| max notional, max open positions, max daily trades | **IMPLEMENTED + TESTED** (new limits) |
| daily/weekly loss, drawdown, exposure, position size, consecutive losses | reused from the existing guardian, now profile-driven |
| kill switch / emergency stop | reused; `EMERGENCY_STOP` is the first check and cannot be reached past |
| stale/missing instrument rules | **IMPLEMENTED + TESTED** (Stage 2 `rules_expires_at`) |
| failed / degraded reconciliation | **IMPLEMENTED + TESTED** |
| pending-order exposure | **PARTIAL** — pending notional is summed and added to exposure; no per-symbol netting |
| partial-fill exposure | **PARTIAL** — partially filled orders count as pending at full requested quantity, which over-states rather than under-states |
| spread / slippage limits | **DATA_REQUIRED** — no trusted spread feed exists; not fabricated |
| leverage, margin | **NOT_IMPLEMENTED** — spot-only connector |

## 5. Veto path and binding

`evaluate_order` returns a `RiskApproval` whose `binding_hash` covers user, connection, venue, environment, strategy,
symbol, side, requested quantity and notional, and which expires 60 seconds after issue. `ExecutionGateway.submit`:

- refuses a live intent with no approval when `require_approval=True` (`risk_approval_required`);
- refuses a veto approval before any order row exists (`risk_veto`);
- refuses an approval issued for another order, account or quantity (`approval_binding_mismatch`).

**Honest limit:** `require_approval` defaults to `False` so existing callers keep working; the live-serving gateway must
be constructed with `require_approval=True` (and the app wiring does not yet do so — this is the top follow-up).

## 6. Honest status

| Layer | Status |
| --- | --- |
| Profile persistence, versioning, audit rows | **IMPLEMENTED + TESTED** |
| Precedence and Decimal precision | **IMPLEMENTED + TESTED** |
| Gate evaluation against Stage 2 state | **IMPLEMENTED + TESTED** (fixtures) |
| Gateway approval binding | **IMPLEMENTED + TESTED** |
| Provider/account-verified enforcement | **UNVERIFIED** — no sandbox credentials |
| Live execution evidence | none |
| Profile management API/UI | **NOT_IMPLEMENTED** — `write_profile`/`history` are service-level only |

## 7. Gates

| Command | Result |
| --- | --- |
| full `unittest discover` | 2606 tests, 2 failures both caused by my tests leaking `live_trading_enabled=True`; flag now restored in `tearDown`, affected files green (62 passed) |
| `mypy app` | Success, 315 source files |
| `ruff check` / `format --check` | clean / 470 files |
| `bandit -r app -ll` | exit 0 |
| migration | `0029` applies and reverses |

## 8. Remaining gaps, in order

1. Construct the live gateway with `require_approval=True` and route every live submission through `evaluate_order`.
2. Profile management endpoints with server-side ownership checks and audit events.
3. Reconciliation-aware exposure: net pending per symbol instead of summing gross.
4. Spread/slippage limits once a trusted feed exists (**DATA_REQUIRED**).
5. Stage 4 connectivity, untouched.

**Next: Stage 4** (universal connectivity) only after 1 and 2 are closed.
