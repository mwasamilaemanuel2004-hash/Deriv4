# Stage 1.4 report — per-account live execution, credentials, connectivity honesty

Branch `phase-8.7`, PR #16 (draft), base `phase4-pr11-integration`.
Baseline inspected: `8f94413`. Work delivered on top of it: `fbc4a3f` (green) plus this commit.

## 1. What the inspection found (no stage repeated)

| Area | Actual state at `8f94413` |
| --- | --- |
| `app/execution/factory.py` | simulator always registered; live venues only when `LIVE_TRADING_ENABLED`; `describe_gateway()` computed (stage 1.3) |
| `app/execution/adapters/live.py` | `LiveVenueAdapter` with no claims by default; raises on unwired submit/status/cancel/fills |
| `app/execution/gateway.py` | deterministic pipeline, `_check_mode` refuses live when the deployment switch is off |
| `app/binance.py` | **process-level keys** — the real blocker |
| `app/accounts/connections.py` | encrypted store, rotation, audit, `permission` per credential |
| `app/accounts/venues.py` | 17 `VenueSpec`s, one catalogue |
| `app/accounts/provider_matrix.py` | per-capability rows with evidence strings; no connection-method information |
| `app/orchestration/risk_guardian.py` | `RiskLimits` already covers drawdown, daily/weekly loss, exposure, position size, correlated exposure, consecutive losses, VaR, concentration, execution-failure rate |
| MT5 | **not implemented** — only names in `markets/registry.py` and a gap note in `quant/registry.py` |
| MCP | **not implemented** — a single `ultron_mcp_url` config value; no client, discovery or auth |
| Browser / desktop connectors | **not implemented** — vocabulary (`ConnectionMethod.BROWSER`) only |

## 2. Files changed

| File | Change |
| --- | --- |
| `app/execution/credentials.py` | new — `live_credential_provider`, `trading_credential`, `ResolvedCredential` |
| `app/execution/providers/binance.py` | new — signed submit/status/cancel/fills/account with classified errors |
| `app/execution/providers/__init__.py` | new — `BinanceAccountAdapter`, `build_live_adapter` per account |
| `app/security/withdrawal.py` | new — server-side withdrawal prohibition |
| `app/orchestration/delegation.py` | `WITHDRAW` never grantable; `TRANSFER_FUNDS` separately authorized (`Refusal.SEPARATELY_AUTHORIZED`) |
| `app/accounts/provider_matrix.py` | `connection_methods(spec)`, exposed per row |
| `app/api/connections.py`, `app/api/system.py` | readiness/activation routes, computed execution snapshot |
| `.env.example`, `docker-compose.yml` | `LIVE_TRADING_ENABLED=true`, `MOTHER_BRAIN_LIVE_ROUTING=true`; hardcoded `"false"` removed |
| `tests/test_stage1_4_credentials.py` | new — 28 tests |
| `docs/phase8.7/CAPABILITY_INVENTORY.md` | new — capability register with evidence |

## 3. Per-account credentials (1.4A)

- Resolution key is `(user_id, venue, environment, label | connection_id)`, backed by the existing encrypted store.
- **Ambiguity is an error.** A user with two Binance accounts and no selector gets
  `CredentialUnavailable("ambiguous_account")` naming both labels. This was a real defect: the first implementation used
  `.first()`, which would have silently chosen an arbitrary account.
- `READ_ONLY` cannot become a trading credential (`credential_read_only`).
- No fallback to deployment settings exists anywhere in the path.
- Secrets never leave the module: errors carry codes and labels only; tests assert the stored key and secret do not appear
  in any response body.
- Rotation and revocation already existed (stage 1.2) and are reused.

## 4. Binance Spot adapter (1.4B)

Implemented against the real spot contract: `POST /api/v3/order`, `GET /api/v3/order`, `DELETE /api/v3/order`,
`GET /api/v3/myTrades`, `GET /api/v3/account`, with HMAC-SHA256 over the canonical query string and `X-MBX-APIKEY`.

- Errors are classified: `insufficient_funds`, `authentication_failed`, `invalid_symbol`, `invalid_precision`,
  `rate_limited`, `venue_error`.
- No order id in the response ⇒ `ExecutionContractError` ("outcome unknown"), never a fabricated ack and never a retry.
- Partial fills map to `OrderState.PARTIALLY_FILLED` with `remaining_quantity = origQty - executedQty`.
- Instrument rules come from the existing stage 1.2 metadata cache; a stale snapshot yields `None`, so the router refuses
  rather than guessing precision.
- Client order id = the intent's idempotency key, so a re-submission is the venue's problem to deduplicate.

**Evidence level: MOCK/FIXTURE ONLY.** The tests run against a local fake that recomputes the HMAC and rejects a wrong
signature. That proves the wiring, the isolation and the contract shape. It is **not** provider evidence. No sandbox
credential has been supplied, so `providers_with_verified_capability` remains `[]` and every adapter still declares
`claims=()`.

## 5. Universal connectivity (1.4C/1.4D)

`provider_matrix.connection_methods(spec)` reports every method the platform knows about, per provider:

| Method | Status | Why |
| --- | --- | --- |
| API (REST, key/signed) | `IMPLEMENTED` where `spec.implemented` | shipped connectors |
| WEBSOCKET / FIX / OAuth | `NOT_IMPLEMENTED` | no client exists |
| TERMINAL (MT4/MT5, cTrader) | `NOT_IMPLEMENTED` | no bridge, no local connector |
| BROWSER / DESKTOP | `NOT_IMPLEMENTED` | no authorized-session automation |
| MCP | `NOT_IMPLEMENTED` | a configured URL is not a client |
| MANUAL | `NOT_IMPLEMENTED` | no guided flow |

The distinction the directive demands is preserved: these say **NOT_IMPLEMENTED**, not "impossible" — an official
terminal path may exist for a provider whose API is absent.

## 6. Live readiness (1.4E)

Unchanged ladder, eight gates intact: `LIVE_BLOCKED → LIVE_CAPABLE → LIVE_CONFIGURED → LIVE_VERIFIED → LIVE_READY →
LIVE_ACTIVE`, plus `LIVE_DEGRADED`. Non-API connector gates are **not** added because no connector exists; when one
exists it must add its own gate rather than loosen an existing one.

## 7. Risk Guardian (1.4F)

No second engine was built. `RiskLimits` already implements seven of the eight requested areas deterministically
(max risk per trade via position-size and exposure percentages, daily loss, exposure, position size, correlated
exposure, drawdown, consecutive losses, plus VaR/concentration/execution-failure rate).

Genuine gap: **leverage and margin limits** are enforced in `app/markets/sizing.py` at sizing time, not inside
`RiskGuardian`, and there is no per-account risk profile table yet — limits are process configuration. Both are recorded
in the plan; neither is claimed as done.

## 8. Funding and scopes (1.4G)

Existing `Scope` enum already separates `READ_ACCOUNT`, `READ_BALANCE`, `READ_POSITIONS`, `READ_ORDERS`,
`READ_TRANSACTIONS`, `TRADE`, `MODIFY_ORDERS`, `CANCEL_ORDERS`, `CLOSE_POSITIONS`, `INTERNAL_TRANSFER`, `DEPOSIT`,
`WITHDRAW`, `ACCOUNT_MANAGEMENT`. `capabilities_for` correctly reports **no funding scope supported**, because no
funding adapter exists.

`WITHDRAW` exists as a scope name so an attempt can be refused by name; `app/security/withdrawal.py` denies it, and
`delegation` refuses `Operation.WITHDRAW` unconditionally. There is no withdrawal route, tool, browser workflow or MCP
call anywhere in the repository.

## 9. Withdrawal prohibition tests

`WithdrawalProhibitionTests` (4) cover: detection across API/MCP/desktop/agent vocabulary, deposit and history not being
caught, the tool-and-description guard, and `withdrawal_allowed() is False`. Delegation tests cover
`WITHDRAW` unconstructible and `TRANSFER_FUNDS` refused without separate authorization.

## 10. Test and gate results

| Command | Result |
| --- | --- |
| `pytest tests/test_stage1_4_credentials.py -q` | **28 passed** |
| `python -m unittest discover -s tests` | **Ran 2547 tests, OK (skipped=5)**, exit 0, 638.48s (this commit) |
| `mypy app` | clean |
| `ruff check` / `ruff format --check` | clean |
| `bandit -r app -ll -q` | exit 0 |

CI: **all four checks success on `fbc4a3f`** (`Backend quality and tests`, `Docker stack and endpoint contract`,
`Frontend quality and tests`, `Secret scan`). The commit that adds the ambiguity fix is reported with its own SHA below.

## 11. Real provider responses

**None.** Every venue response in this stage came from a local fake that verifies the signature. Binance Spot Testnet
was not exercised because no sandbox key was provided, and using real money to satisfy an acceptance gate is prohibited
by the directive.

## 12. Remaining blockers

1. **Gateway does not pass user context to `build_live_adapter`.** `ExecutionGateway.execute` routes to process-scope
   adapters; per-account adapters exist but are not yet reached from the gateway. This is the single blocker between the
   current state and a real testnet order.
2. **No sandbox credential.** Binance Spot Testnet keys unlock items 1–9 of §4 immediately.
3. **Per-account risk profiles** do not exist; limits are process configuration.
4. **Leverage/margin limits** live in sizing, not in `RiskGuardian`.
5. **Non-API connectivity is not implemented**: no MT5 bridge, no local connector, no browser automation, no MCP client.
   These are `NOT_IMPLEMENTED`, not "done".
6. **Per-account method display** shows provider-level methods; the per-operation "which method was used" record needs
   the gateway wiring from blocker 1.

## 13. Next concrete task

Wire `user_id`, `account_id` and the selected connection into `ExecutionGateway.execute` so it builds the adapter
through `providers.build_live_adapter(session, user_id=..., venue=..., environment=..., label=...)`, record the method
and credential id on the order row, then run the Binance Spot Testnet lifecycle end to end with an owner-supplied
sandbox key and promote exactly the capabilities that respond.
