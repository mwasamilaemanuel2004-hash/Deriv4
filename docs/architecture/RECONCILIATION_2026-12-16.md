# Reconciliation: register versus implementation (2026-12-16)

The registers were written when parts of the system did not exist. Some entries
have since been closed in code but not in prose, so the documents now understate
the system in two places and overstate it in none. This note records what was
checked, what the code actually does, and what remains true.

Nothing below deletes an earlier statement. The original text stays in
`BLOCKER_REGISTER.md` and `TECHNICAL_DEBT.md`; the closure is appended to it.

## Baseline

| Item | Value |
| --- | --- |
| Branch | `phase4-master-reconciliation` |
| HEAD at the start of this reconciliation | `e8e04a9` |
| Pull request | #5, draft, base `phase4-research-validation` |
| Working tree | clean |
| CI at HEAD | run `49878976040`: backend, frontend, secret scan, Docker stack all green |
| Backend tests | 1203 passed, 110 subtests |
| Frontend tests | 10 files, 62 tests |

## B4 — "Execution is unverifiable — OPEN"

The register says: *"the gateway that would submit an order does not exist yet"*
and *"no route submits an order"*.

**What exists.** Both statements are now false, and were already false at `e8e04a9`.

| Claim in the register | Actual state | Evidence |
| --- | --- | --- |
| No gateway | `app/execution/gateway.py`, 1019 lines, one `submit()` that walks mode check → idempotency → evidence → Hard Risk → routing → sizing → mode authorization → construction → submission → capture → reconciliation | `tests/test_execution_gateway.py`, 38 tests |
| No route submits an order | `POST /api/execution/orders` (201), `POST /api/execution/orders/{id}/refresh`, `/cancel`, `POST /api/execution/reconcile`, `GET /api/execution/venues`, `/costs` | `app/api/execution.py`; routes asserted in the CI Docker contract |
| Live mode returns 409 | Still true, and intended | `test_live_is_refused_while_disabled`; health `live_trading_enabled: false` |
| Cannot be exercised while B1 is open | Still true for the *provider* leg only | Deriv credentials absent |

**What the gateway does that the register does not credit:** idempotency keys
(`test_the_same_key_never_submits_twice`, `test_another_users_key_is_a_conflict`),
duplicate detection inside a window (`test_a_duplicate_order_inside_the_window_is_refused`),
ambiguous timeout recorded as `unknown` rather than failed
(`test_a_timeout_is_unknown_not_failed`), partial fills
(`test_a_partial_fill_is_reported_and_can_complete`), cancel semantics
(`test_a_working_order_can_be_cancelled`, `test_a_refused_cancel_returns_the_order_to_acknowledged`,
`test_a_filled_order_cannot_be_cancelled`, `test_another_users_order_cannot_be_cancelled`),
and reconciliation that detects a deleted fill or a position drift
(`test_a_deleted_fill_is_detected`, `test_a_position_drift_is_detected`).

**What remains true, and must not be confused with the above.** Every one of
those tests runs against `app/execution/adapters/simulated.py`. No order has ever
reached a venue, no fill has been confirmed by a provider, and settlement
reconciliation against a real contract reference is unverified. The register's
*closing evidence* — "an `executions` row reconciled against the provider's
contract reference" — is still the right bar, and it is still unmet.

**Resolution.** B4 is downgraded from "gateway missing" to "provider leg
unverified". The register entry keeps its original text and gains a closure note
that says exactly this.

## B5 — "No alert delivery — OPEN"

The register says: *"No notification adapter is registered"* and *"Responsible
component: none exists yet"*.

**What exists.** `app/alerts/` ships a local sink and an HTTP webhook channel,
with a delivery record per `(dedupe_key, channel)`:

| Behaviour | Implementation | Test |
| --- | --- | --- |
| Delivery recorded with evidence | `service._deliver_one`, `AlertDelivery` | `test_a_delivery_is_recorded_with_its_evidence` |
| Deduplication inside a cooldown | `policy.cooldown`, `row.delivered_at` | `test_the_same_condition_is_suppressed_inside_the_cooldown`, `test_it_notifies_again_after_the_cooldown` |
| Retry after a delay, then success | `policy.retry_delay`, `row.next_attempt_at` | `test_a_failure_retries_after_the_delay_then_succeeds` |
| A finite retry budget, then a terminal failure | `policy.max_attempts` | `test_the_retry_budget_is_finite` |
| An unconfigured channel reported as unavailable, not delivered | `ChannelState`, `DeliveryStatus.UNAVAILABLE` | `test_an_unconfigured_webhook_is_recorded_as_unavailable` |
| Severity routing | `policy.route` | `test_the_policy_routes_by_severity` |

**What remains true.** Every test injects a transport. No alert has been
delivered to a real external endpoint, so there is no provider message id in any
record. That is precisely the register's closing evidence, and it is still
missing because no webhook URL has been supplied.

**Resolution.** B5 is downgraded from "no delivery" to "delivery unconfirmed
externally". The owner supplies one webhook URL and one test incident closes it.

## Security claims

| Claim | Verified state |
| --- | --- |
| Committed-secret scanning exists | Yes: the `secrets` job runs `gitleaks/gitleaks-action@v2` with full history. Green on `49878976040`. |
| The shipped bundle is scanned | Not before this increment. Added: `frontend/scripts/check-bundle-secrets.mjs`, run as `npm run check:bundle` after `npm run build`, with five tests that plant a JWT, a database URL, a key block and a secret's own name. |
| Security is therefore complete | No. MFA verification is now enforced at sign-in (it was not on 2026-12-16), but there is no step-up on sensitive routes, no dependency allowlist and no rotation drill. |

The distinction matters: a scanner existing is not a control being exercised. The
new bundle scan fails closed on a planted value; that is the evidence, not the
presence of the script.

## Weekly operations

| Layer | State | Evidence |
| --- | --- | --- |
| Weekly policy (phases, entry windows) | Implemented | `app/schedule/cycle.py`, `phase_at`, `is_short_term_entry_allowed` |
| Planning and assessment | Implemented | `app/schedule/plan.py`, `build`, `summarise` |
| Durable job queue | Implemented | `app/workers/runtime.py`: `automation_jobs` is the queue; a schedule survives a restart |
| Automatic provider-confirmed position closure | Not implemented | Execution is simulated; no venue is connected |

So "weekly operations" is a policy engine plus a durable queue, not an autonomous
trader. Any document that implies otherwise is wrong.

## Data and providers

| Provider | State | Evidence |
| --- | --- | --- |
| Coinbase | Public historical candles ingested: 900 `BTC-USD` 1m bars, dataset hash recorded, status `verified` | `docs/markets/INSTITUTIONAL_TRADING_CAPABILITY_AUDIT.md` |
| Deriv | Disconnected in this environment: no token | `B1` in the blocker register |
| Other five divisions | `UNAVAILABLE`: no adapter | `app/markets/registry.py` |
| Order book, options chain, trade prints | `data_required` | `app/provenance/capabilities.py` |

A reader should not infer from the Coinbase dataset that Deriv data exists, or
from the option-pricing module that an options feed exists.

## Changes made in this reconciliation

1. `docs/architecture/BLOCKER_REGISTER.md`: B4 and B5 gain a closure note; their
   original text is untouched.
2. `docs/architecture/TECHNICAL_DEBT.md`: a dated note under the execution and
   Mother Brain items.
3. `docs/architecture/REQUIREMENT_TRACEABILITY_MATRIX.md`: new, with a status and
   evidence per requirement.
4. Code: `app/orchestration/agent_policy.py` and `app/api/agents_policy.py` with
   `tests/test_agent_policy.py`; `frontend/scripts/check-bundle-secrets.mjs` with
   `frontend/src/bundleSecrets.test.ts` and the CI step that runs it.

## What this note does not claim

- That B4 is closed. It is not: no provider has confirmed anything.
- That B5 is closed. It is not: no external endpoint has received an alert.
- That the remaining register entries are accurate. They have not been re-checked
  in this pass, and the matrix marks them accordingly.
