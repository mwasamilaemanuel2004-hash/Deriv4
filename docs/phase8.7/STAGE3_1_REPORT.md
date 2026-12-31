# Stage 3.1 report — live risk enforcement, risk profile API, exposure, UI

Baseline `48acf81` on `phase-8.7`, verified by `git fetch` before any edit. PR #16 stays draft; `main` untouched.

## 1. Task 1 — live approval enforcement

| Requirement | State |
| --- | --- |
| Live execution requires a valid approval | **IMPLEMENTED + TESTED** — `build_gateway()` now constructs `ExecutionGateway(..., require_approval=True)`, so the gateway this process serves live traffic with refuses a live intent with no approval |
| Server-side, not UI or env-var alone | **IMPLEMENTED** — the requirement lives in the gateway object, and the API route calls `risk_gate.evaluate_order` itself; a client cannot supply or bypass an approval |
| Binding validated (user, account, venue, environment, strategy, symbol, side, quantity, notional) | **IMPLEMENTED + TESTED** — SHA-256 binding, 60 s TTL |
| Missing / expired / mismatched / reused approvals rejected | **IMPLEMENTED + TESTED** — `risk_approval_required`, `approval_expired`, `approval_binding_mismatch`, `approval_consumed` |
| Revalidate risk-critical state immediately before submission | **IMPLEMENTED + TESTED** — `RiskApproval.revalidate` re-reads the snapshot (5-minute TTL), instrument rule expiry and reconciliation state at submit time |
| One approval, one order | **IMPLEMENTED + TESTED** — atomic `UPDATE ... WHERE consumed_at IS NULL`; a five-thread race produced exactly one winner |
| Demo/sandbox unchanged | **PRESERVED** — only LIVE requires an approval; paper and demo paths are untouched |
| Kill switch precedence | **PRESERVED** — `EMERGENCY_STOP` is still the guardian's first check; a veto approval is refused before an order row is created |

**Provider verification: none.** No sandbox credentials exist in this environment, so enforcement is fixture-tested only. It is **not** claimed as provider-verified.

## 2. Task 2 — risk profile API

`app/api/risk.py`, mounted at `/api/risk`:

| Endpoint | Purpose |
| --- | --- |
| `GET /limits` | Global hard limits, read-only, `editable: false` |
| `GET /profiles` | Accessible profiles, newest version per owner |
| `GET /effective` | Effective profile + limits + versions + precedence explanation |
| `POST /profiles` | Append a new version (validated, audited) |
| `GET /profiles/history` | Full immutable version list for an owner |
| `GET /profiles/compare` | Parameter-level diff between two versions of the same owner |
| `POST /profiles/{id}/activate`, `/deactivate` | Append a version with the flag flipped |
| `GET /decisions` | Risk decisions for the caller, with reason codes and consumption state |
| `GET /exposure` | Per-symbol, per-strategy exposure with explicit reasons |
| `GET /status` | One explicit account state: ACTIVE / BLOCKED / DEGRADED / DATA_REQUIRED / UNVERIFIED |

Guarantees: `trade.read` for reads, `account.write` for writes; account ownership checked on every path; other users' profiles return 404; unknown parameters are refused; Decimals are transported as strings; every write records an audit event. Hard limits cannot be relaxed — the merge takes the stricter value, and `_would_weaken` refuses the request if that invariant is ever violated.

## 3. Task 3 — frontend

`src/RiskPanel.tsx` mounted in the dashboard (`#risk`): hard limits (read-only), profiles with version numbers, effective profile with the versions it came from, decision list with reason codes, and per-account state chips. `UNVERIFIED` and `DATA_REQUIRED` render as such; the panel never upgrades a state and never shows a simulated balance as verified. Six tests cover the states.

## 4. Task 4 — exposure

`app/execution/exposure.py`:

- fills read from `Execution` rows, pending from `quantity - filled`, so a fill is never counted twice;
- cancelled/rejected/expired contribute zero pending and are reported separately;
- uncertain states are counted at **full** requested quantity with the reason `uncertain_order_state`;
- unpriced orders are reported in `unpriced_symbols` and never priced by guesswork;
- per-symbol, per-strategy and aggregate exposure are returned together.

Remaining gap: netting across opposite sides of the same symbol is **NOT_IMPLEMENTED**; exposure is gross.

## 5. Task 5 — tests

`tests/test_stage3_1_risk_enforcement.py` — 25 tests (live approval rejection, expiry, wrong account/strategy/symbol/quantity, reuse, concurrency, veto, stale snapshot, exposure maths, API ownership, immutability, hard-limit refusal, decision scoping).
`src/RiskPanel.test.tsx` — 6 tests.

| Gate | Result |
| --- | --- |
| Full backend suite | 2631 tests, one pre-existing API test failed because the new route checked risk before the deployment gate; gate restored ahead of it, affected files green (69 passed) |
| Full frontend suite | 20 files, 128 tests passed |
| mypy | clean, 317 files |
| ruff check / format | clean |
| bandit -r app -ll | exit 0 |
| migrations | `0029`, `0030` apply and reverse |

## 6. Honest capability status

| Item | Status |
| --- | --- |
| Live approval enforcement, server-side | **IMPLEMENTED + TESTED** |
| Provider-verified live enforcement | **UNVERIFIED** — no credentials |
| Risk profile API | **IMPLEMENTED + TESTED** |
| Risk management UI | **IMPLEMENTED + TESTED** (states rendered as reported) |
| Exposure with fills and pending | **IMPLEMENTED + TESTED** |
| Net exposure across sides | **NOT_IMPLEMENTED** |
| Spread/slippage limits | **DATA_REQUIRED** |
| Real fills / provider balances | **DATA_REQUIRED** |

**Next: Stage 4** (universal connectivity), with provider verification still outstanding.
