# Stage 1.5 report — gateway account context

Branch `phase-8.7`, PR #16 (draft). Baseline inspected: `be659dd` (verified still current via `git fetch` before work).
Scope of this commit: **Stage 1.5 only**. Stages 2, 3, 4, 4.1, 4.2, 4.3, 5, 6, 7 are **not** implemented here; their
state is recorded below with honest labels so the next stage starts from the truth.

## 1. What was inspected

`app/execution/gateway.py` (submit/route/transmit), `factory.py`, `credentials.py`, `providers/`, `adapters/live.py`,
`readiness.py`, `router.py`, `app/accounts/connections.py`, `app/orchestration/risk_guardian.py`, `app/models.py`
(`Order`).

Finding, confirmed by reading the code rather than the previous report: `ExecutionGateway.submit` routed through
`self.router`, built once from process-scoped adapters. `user_id` reached the order row but **never** reached adapter
selection. That was the whole gap.

## 2. Files changed

| File | Change |
| --- | --- |
| `app/execution/context.py` | **new** — `AccountContext`, `ScopedAccount`, `resolve_account_context()` |
| `app/execution/gateway.py` | `submit(..., account=...)`; `_account_scope()` validation; per-account router; persists connection refs |
| `app/execution/providers/__init__.py` | `build_live_adapter` accepts `label` / `connection_id` |
| `app/models.py` | `Order.connection_id`, `connection_label`, `connection_method` |
| `migrations/versions/0027_order_connection_refs.py` | **new** — the three columns and an index |
| `tests/test_stage1_5_gateway_context.py` | **new** — 17 tests |

## 3. How the context works

```
resolve_account_context(session, user_id=..., venue=..., environment=..., strategy_key=..., label|connection_id=...)
  → venue exists and can trade                     (venue_not_implemented / venue_cannot_trade)
  → environment is known and can serve the mode    (unknown_environment / environment_mismatch)
  → credential resolves from the owner's store     (credential_missing / ambiguous_account / credential_read_only)
  → build_live_adapter(...) for that one account
  → ScopedAccount(context, adapter)
```

`ExecutionGateway.submit(..., account=scoped)` then:

1. refuses **live** intents with no account (`account_context_required`) — sandbox/paper keep using the registered
   simulator, exactly as before;
2. refuses a context belonging to another user (`account_owner_mismatch`), another provider (`venue_mismatch`) or
   another strategy (`strategy_mismatch`);
3. routes through a router containing **only** that account's adapter, so one user's adapter can never serve another;
4. writes `connection_id`, `connection_label`, `connection_method` on the order and nothing secret.

Order of operations matters: every refusal above happens before a `Order` row exists, so a misconfigured account has
nothing to transmit.

## 4. Evidence level

| Item | Evidence |
| --- | --- |
| Unit tests | `tests/test_stage1_5_gateway_context.py` — 17 passed |
| Mock/fixture venue | local HTTP fake recomputing HMAC (stage 1.4 harness reuse) |
| Sandbox provider | **DATA_REQUIRED** — no Binance Spot Testnet key was supplied |
| Live provider | **none** |
| End-to-end live submit | **not executed**: it requires a verified capability claim, which only a real provider response can produce |

`test_a_fixture_claim_makes_the_same_adapter_routable` proves the wiring by attaching a claim explicitly labelled
`"fixture: local fake venue, not a provider response"`. That test does not promote any capability in the product.

## 5. Gates

| Command | Result |
| --- | --- |
| `python -m unittest discover -s tests` | **Ran 2564 tests, OK (skipped=5)**, exit 0, 643.10s |
| `mypy app` | Success, 311 source files |
| `ruff check` / `ruff format --check` | All checks passed / 464 files formatted |
| `bandit -r app -ll -q` | exit 0 |

Note for the record: my first version required an account context for `SANDBOX` too and broke five existing
`test_execution_sizing_evidence` tests. The rule now applies to `LIVE` only, which preserves the existing architecture
instead of bending the tests to the new rule.

## 6. Remaining blockers, by stage

| Stage | State | Exact missing piece |
| --- | --- | --- |
| 1.5 | **IMPLEMENTED + TESTED** | a real sandbox order needs a Binance Spot Testnet key pair (`DATA_REQUIRED`) |
| 2 | **NOT_IMPLEMENTED** | persistent instrument snapshots, market-data transport, balance/position/fill sync, reconciliation worker — none built; no migrations, no scheduler changes |
| 3 | **NOT_IMPLEMENTED** | per-account and per-strategy risk profiles; `RiskLimits` is still process configuration; leverage limits live in `markets/sizing.py` |
| 4 (universal connectivity) | **NOT_IMPLEMENTED** | local connector, MT5/MT4 bridge, cTrader, WebSocket transport, FIX, browser automation, desktop automation, MCP client, OAuth — all `NOT_IMPLEMENTED` with reasons in `provider_matrix.connection_methods()` |
| 4.1 (connection UI) | **NOT_IMPLEMENTED** | UI shows provider-level methods only; per-account method display is not built |
| 4.2 (provider coverage) | **PARTIAL** | 17 `VenueSpec`s audited; 18 catalogued-only providers have no connector and are reported as such |
| 4.3 (funding) | **NOT_IMPLEMENTED** | no funding adapter exists; `capabilities_for` correctly reports no funding scope; withdrawal remains prohibited |
| 5 (Mother Brain) | **PARTIAL** | pipeline exists and consumes gateway/risk; it does not yet receive connection method or reconciliation state because those are not produced |
| 6 (testing) | **PARTIAL** | existing suites green; connector-specific contract/fault-injection suites cannot exist before the connectors do |
| 7 (installation) | **NOT_IMPLEMENTED** | no connector installers; no packaging evidence |

## 7. Dependency order (supersedes the earlier inconsistency)

An earlier plan listed stage 2 as "next" while the 1.4 report named gateway wiring as next. Resolved:

1. **Stage 1.5** — gateway context ✅ this commit.
2. **Stage 2** — persistent data, account sync, reconciliation (next).
3. **Stage 3** — per-account/strategy risk.
4. **Stage 4** — universal connectivity, one method at a time, each with its own evidence.
5. Stages 5–10 continue without repeating stages 1, 1.2, 1.3, 1.4 or 1.5.

## 8. Exact next task

Stage 2, in this order: (a) persist instrument snapshots with TTL and stale refusal, replacing the in-memory cache in
`app/accounts/instruments.py`; (b) account-state sync (balance, positions, open orders, fills) writing through the
existing models; (c) one reconciliation path on the existing scheduler comparing local rows with provider rows and
raising incidents on mismatch. Stage 2 must not create a second scheduler, a second instrument registry or a second
reconciliation engine.
