# Stage 1.3 report — live execution capability, readiness ladder and activation

Branch `phase-8.7`, PR #16 (draft). Base `phase4-pr11-integration`. Started from `b862575`.

The owner directive for this stage was explicit: live trading is a required capability, and the three literal
invariants (`order_gateway == "simulated_only"`, `mother_brain_routes_orders == False`,
`live_trading_enabled == False`) must stop being hardcoded and become accurate capability-based controls.

## 1. What the hardcoded invariants actually were

| Literal | Where it lived | What it really meant |
| --- | --- | --- |
| `"order_gateway": "simulated_only"` | `app/api/system.py::execution_policy_snapshot` | only the simulator was in the factory's adapter tuple |
| `"mother_brain_routes_orders": False` | same function | no configuration existed for Mother Brain live routing |
| `"live_trading_enabled": False` | `app/config.py` default + reported by the snapshot | deployment switch, already configurable |

The first two were descriptions of the factory, written by hand. They are now computed from the factory itself.

## 2. Files inspected

`app/execution/{factory,gateway,router,contracts,adapters/simulated}.py`, `app/execution/live_gateway.py`,
`app/execution/{binance,bybit}_adapter.py`, `app/api/{system,execution,governance}.py`, `app/config.py`,
`app/accounts/{connections,venues}.py`, `app/security/{crypto,audit}.py`, `.github/workflows/ci.yml` (the inline
contract check), stage 1 and 1.2 code and reports.

## 3. Files changed

| File | Change |
| --- | --- |
| `app/execution/adapters/live.py` | new — `LiveVenueAdapter`, `ack_for`, `claims_from_evidence` |
| `app/execution/readiness.py` | new — the seven live states and the gate ladder |
| `app/execution/factory.py` | rewritten — live adapter registry, `build_gateway`, `describe_gateway` |
| `app/api/system.py` | `execution_policy_snapshot()` computed from `describe_gateway()` |
| `app/api/connections.py` | `GET .../live-readiness`, `POST .../live-activation` |
| `app/models.py`, `migrations/versions/0026_live_activation.py` | `LiveActivation` per account |
| `app/config.py` | `mother_brain_live_routing` (default False, no longer a literal in code) |
| `.github/workflows/ci.yml` | contract now asserts the capability rules instead of the literals |
| `tests/test_stage1_3_live.py` | new — 21 tests |

## 4. The readiness ladder, as implemented

`LIVE_BLOCKED` → `LIVE_CAPABLE` → `LIVE_CONFIGURED` → `LIVE_VERIFIED` → `LIVE_READY` → `LIVE_ACTIVE`, with
`LIVE_DEGRADED` when health is stale or degraded. Eight gates are reported individually:

| Gate | Passes when |
| --- | --- |
| `provider_implemented` | the `VenueSpec` declares order support |
| `deployment_allows_live` | `LIVE_TRADING_ENABLED` is true in this process |
| `adapter_registered` | the provider is in the gateway's adapter tuple |
| `credentials_stored` | an encrypted credential exists for this user/venue/environment |
| `trading_permission` | the credential is `READ_TRADE` or `FULL_TRADING` |
| `authentication_verified` | health is `CONNECTED` and not stale |
| `order_submission_verified` | the adapter declares `verified_order_submission` **with evidence** |
| `activation_stored` | a `LiveActivation` row exists, active, set by the owner |

An API key alone reaches `LIVE_CONFIGURED` at most — never `LIVE_VERIFIED`, never `LIVE_ACTIVE`.

## 5. What live execution can and cannot do today

- The factory **can** register a real venue: `register_live_adapter("binance", ...)` and
  `LIVE_TRADING_ENABLED=true` puts `binance` in `registered_gateways` and flips the reported mode to `multi_venue`
  (tested).
- The router **still refuses** a live intent while the adapter declares no `verified_order_submission`; the refusal
  names the reason rather than pretending (tested).
- `LiveVenueAdapter.submit` raises rather than fabricating an acknowledgement when no submitter is wired (tested).
- `status`, `cancel` and `fills` raise until they are verified; nothing returns an empty success.
- Mother Brain routes orders only when **both** `LIVE_TRADING_ENABLED` and `MOTHER_BRAIN_LIVE_ROUTING` are true.

## 6. Tests and exact results

| Command | Result |
| --- | --- |
| `pytest tests/test_stage1_3_live.py -q` | **21 passed** |
| `pytest tests/test_stage1_{2,3}*.py tests/test_provider_matrix.py -q` | **59 passed** |
| `python -m unittest discover -s tests` | **Ran 2526 tests, OK (skipped=5)**, 702.22s, exit 0 |
| `mypy app` | clean, 306 files |
| `ruff check` / `ruff format --check` | clean, 457 files |
| `bandit -r app -ll -q` | exit 0 |

CI on `8f94413`: **Backend quality and tests, Docker stack and endpoint contract, Frontend quality and tests and Secret
scan all success** — the contract job ran the new capability assertions against a live stack, not just the unit suite.

Defects found and fixed while building: the adapter was missing the abstract `fills()` method (so registration silently
failed through the factory's guard); `claims_from_evidence` accepted empty evidence; the router raises
`NoEligibleVenue`, not a capability-specific error, which the test now asserts precisely.

## 7. CI contract change — and why it is not a weakening

The inline contract in `.github/workflows/ci.yml` previously asserted the three literals. It now asserts:

- `live_activation_required is True` — always;
- `"simulated" in registered_gateways` — always, so paper mode never needs a network;
- when `live_trading_enabled` is false: mode is `simulated_only`, `live_gateways` is empty, and Mother Brain does not
  route orders;
- when it is true: mode is one of `simulated_only`/`multi_venue`, and Mother Brain still does not route unless
  `mother_brain_live_routing` is on.

For the default deployment this is strictly stronger than before, because it also checks that no live venue is
registered. It removes the hardcoding the owner objected to without removing the guarantee.

## 8. Security findings

- No secret appears in readiness, activation or system payloads; asserted by tests that search the response bodies for
  the literal key and secret.
- Activation requires `account.write`, the typed confirmation `LIVE:<venue>:<environment>`, and a current `LIVE_READY`
  state; a viewer is refused with 403.
- Every activation change is written to the audit log with the actor and note.
- Account isolation: another user's readiness reports `credentials_stored: false`.

## 9. Provider verification evidence

**Still none.** No sandbox credential has been supplied, so no adapter declares `verified_order_submission`, no account
can pass `order_submission_verified`, and `providers_with_verified_capability` remains `[]`. Nothing in this stage
produced a real order, a real fill or a real provider response.

## 10. Remaining blockers

1. **Per-account credentials are not yet wired into the live adapter.** `app/binance.py` reads process settings for its
   keys; a per-account adapter needs a credential provider keyed by `(user_id, venue, environment)`. Until then even a
   verified adapter would submit on the deployment's own key, which is exactly the confusion this stage avoids. This is
   the single largest remaining gap and it is deliberate: wiring it requires the owner's decision on which key model is
   acceptable.
2. **No order status / cancel / fill adapters.** `status`, `cancel`, `fills` raise; partial fills, cancellations and
   reconciliation against a real venue are therefore unproven.
3. **Risk limits are enforced upstream** by the existing Hard Risk pipeline; this stage did not add per-account numeric
   limits (max risk per trade, daily loss, exposure) because that belongs to the Risk Guardian, not to the gateway.
4. Sandbox credentials for one venue would unlock steps 1-2 verification immediately.

## 11. Stage 1.4 recommendations

1. Add a credential provider: `live_credential_provider(user_id, venue, environment) -> Mapping[str,str]` backed by
   the existing encrypted store, and pass it to the adapter per order — then re-run readiness with real evidence.
2. Implement `status`/`cancel`/`fills` against Binance spot, with sandbox evidence recorded as capability claims.
3. Wire per-account risk limits into Risk Guardian, with the eight limits the directive lists.
4. Only after 1-3: move a single account to `LIVE_ACTIVE` with owner approval and a tiny notional, and record the first
   real provider evidence.
