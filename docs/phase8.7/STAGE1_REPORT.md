# Stage 1 report — provider, capability and connection integration

Branch `phase-8.7`, created from `phase4-pr11-integration` on the owner's Option A authorisation.

## 1. Files inspected

- `backend/app/accounts/venues.py` — the authoritative venue registry: 17 `VenueSpec` entries (deriv, binance, okx,
  bybit, coinbase, mexc, kraken, oanda, exness, weltrade, icmarkets, pepperstone, mt4, mt5, ibkr, dse, ctrader),
  each with `implemented`, `supports_orders`, `keyless_market_data`, `blocker`, `credential_mode` and `as_dict()`.
- `backend/app/api/connections.py` — existing routes: `/catalogue`, `GET ""`, `POST ""`,
  `POST /{venue}/{environment}/verify`, `DELETE /{venue}/{environment}`, `/funded-capital`; permissions
  `account.read` / `account.write`.
- `backend/app/api/capabilities.py` and `backend/app/capabilities/` — **an existing capability registry with an
  activation gate** (`app/capabilities/activation.py`, `contracts.ActivationRefused`, model `CapabilityActivation`).
- `backend/app/security/rbac.py` — role to permission table (viewer holds `account.read`, not `account.write`).
- Phase 8 sources, read only, for the facts they add: `app/providers.py` (324 lines), `app/capabilities.py` (272),
  `app/connections.py` (436), `app/venues.py` (467), `app/funding.py` (223), `app/key_rotation.py` (148).

## 2. Files changed

| File | Change |
| --- | --- |
| `backend/app/accounts/provider_matrix.py` | new, 240 lines — per-venue capability matrix derived from `VENUES` + the test suite |
| `backend/app/api/connections.py` | +18 lines — `GET /api/connections/provider-matrix` added to the existing router |
| `backend/tests/test_provider_matrix.py` | new, 8 tests |

## 3. Existing functionality reused, not replaced

- The venue catalogue: `VENUES` is still the only source of providers. The matrix derives from it; it does not
  restate it.
- The capability registry: `app/capabilities/` keeps its activation gate. Phase 8's `capabilities.py` is **not
  copied** — it is a provider x feature table, not a registry, and copying it under the same name would have created
  the second registry the directive forbids.
- The connections API, its permission model and its tests: unchanged and still passing.

## 4. Integration conflicts discovered

1. **Name collision, not just duplication.** Phase 8's `app/capabilities.py` and Phase 4's `app/capabilities/`
   package cannot coexist. Resolution: the *facts* were ported into `app/accounts/provider_matrix.py` (a data
   derivation), and the registry stayed where it is.
2. **Two provider models.** Phase 8's `providers.py` imports `VENUES` from `app/venues.py` (467 lines, depends on
   `app/store.py`, `app/config.py`). Phase 4 has no `app/store.py`; it has the richer `VenueSpec` in
   `app/accounts/venues.py`. Copying `venues.py` would have shipped a second registry plus its own store. Resolution:
   derive from Phase 4's registry, and list the providers Phase 4 lacks as `CATALOGUED_ONLY` (18 rows) with an
   explicit "no adapter" blocker.
3. **Two connection models.** Phase 8's `connections.py` writes `VenueConnection` through Fernet with its own
   `app/creds.py`; Phase 4 already stores encrypted credentials per user with permission modes. Not ported in this
   slice; Phase 7/8's *health and rotation* behaviour is stage 1.2, and it will extend `app/accounts/connections.py`,
   not replace it.
4. **`VENUES` is a dict, not a list.** Caught by a smoke run before any test: `for spec in VENUES` would have iterated
   keys. Fixed to `VENUES.values()`.

## 5. Architecture decisions

- One catalogue: `VENUES`. One registry: `app/capabilities/`. The matrix is a **view**, never a second source.
- Statuses use the project vocabulary; `VERIFIED`/`ACTIVE` are refused by `validate()` without evidence.
- Nothing is `VERIFIED`: no credential has been supplied, so every sandbox/live row is `DATA_REQUIRED`. The summary
  publishes `providers_with_verified_capability: []` as a fact, not a placeholder.
- Missing capabilities are named (`instruments`, `executions`, `positions`, `reconciliation`, `fees`) with the stage
  that will port them, so the matrix doubles as the port checklist.

## 6. Tests executed and results

| Command | Result |
| --- | --- |
| `pytest tests/test_provider_matrix.py -q` | **8 passed** |
| `pytest -q` (full suite) | **2690 passed, 5 skipped** in 710.51s (`EXIT=0`) — baseline 2682 + 8 new, no regression |

## 7. Capability status after this stage

| Capability | Status | Evidence |
| --- | --- | --- |
| Provider catalogue (single) | TESTED | `VENUES` 17 + 18 catalogued-only = 35 rows |
| Provider capability matrix | TESTED | 8 tests; `validate()` refuses unbacked VERIFIED |
| Provider sandbox connection | DATA_REQUIRED | no credentials supplied |
| Instrument filters | NOT_IMPLEMENTED | port Phase 7/8 Binance filters next |
| Credential rotation / health verdicts | NOT_IMPLEMENTED | stage 1.2 |
| Reconciliation worker | NOT_IMPLEMENTED | stage 2 |

## 7b. CI gate repair (pre-existing failures on the base branch, found by PR #16)

The first CI run on this branch failed the `Backend quality and tests` job. I replicated every step of that job
locally rather than guessing, and the failures were **all pre-existing on `phase4-pr11-integration`**, not caused by
this stage:

| Gate | Before | Cause | Fix |
| --- | --- | --- | --- |
| `mypy app` | 2 errors, `app/quant/stochastic.py:217`, `app/quant/volatility.py:247` | `float` literal then `np.float64` assigned to the same name | explicit `float(...)` casts and a `q: float` annotation; behaviour unchanged for scalars |
| `bandit -r app -ll -q` | exit 1, `B310` at `app/venue_http.py:58` | `urllib.urlopen` on a configured URL with no scheme restriction | added `_ALLOWED_SCHEMES` guard that raises `VenueHttpError` for anything but http(s), plus a justified `# nosec B310` |
| `ruff format --check` | 2 files unformatted (one of them mine) | — | formatted |

After the repair: `mypy app` clean (302 files), `ruff check` clean, `ruff format --check` clean (450 files),
`bandit` exit 0.

## 7c. Second full run, exactly as CI runs it

`python -m unittest discover -s tests` → **Ran 2475 tests, OK (skipped=5)**, 658.98s, `EXIT=0`.
(`pytest -q` collects 2690 because of parametrised cases; both runs are green.)

## 7d. Docker contract job: the real cause was a migration header, not the stack

`Check API health, routes and execution policy` failed. The stack built and started; the inline contract script then
found the migration graph inconsistent. Cause, reproduced locally against the same assertion:

- `0024_execution_slots.py` declared `revision = "0024"` / `down_revision = "0023"` **without type annotations**, while
  the contract script only parses `revision: str = "..."` / `down_revision: str | None = "..."`.
- `0002_platform_foundation.py` used single quotes, which the same parser also ignores.
- Consequence: the script saw 23 of 24 migrations, computed head `0023`, and refused the live `schema_revision` of
  `0024`.

Fixed by normalising three headers to the enforced style (values unchanged, no schema change). After the fix the
assertions pass locally: `missing routes: []`, `migration heads: ['0024'] == schema_revision 0024`, health 200.

Also worth recording for stage 3: the same contract asserts `execution.order_gateway == "simulated_only"` and
`mother_brain_routes_orders is False`. Replacing the simulator-only factory is therefore a deliberate invariant change
that must be reviewed and updated in this contract, not slipped in.

## 8. Remaining blockers

- Owner credentials for one exchange sandbox (Binance testnet is the cheapest) to move `DATA_REQUIRED` to `VERIFIED`.
- Phase 8's adapters (`binance_spot.py` filters) reference `app/venues.py`; they need re-homing onto Phase 4's
  `VenueClient` protocol in stage 1.2 before filters can be claimed.

## 9. Next stage

**1.2** — port the credential health/rotation and instrument-filter behaviour from Phase 7/8 onto
`app/accounts/connections.py` and `app/accounts/venues.py`. Acceptance: health rows appear in the matrix as
`IMPLEMENTED`/`TESTED`, the full suite stays green, and the matrix's `instruments` row becomes `TESTED`.


## 10. Stage 3.2 — live connection isolation hardening (2027-01-01)

The Stage 3.1 review found that the account-scoped execution context and risk approval bind a concrete
`BrokerConnection.id`, but the existing live activation and health records are still keyed by
user/provider/environment. That mismatch must not authorize one of several same-provider accounts.

Changes on `phase-8.7`:

- `backend/app/execution/readiness.py`: removed the unordered `.first()` connection selection. Readiness now
  enumerates all matching connections and exposes `connection_selection_unambiguous`; two or more connections
  for the same owner/provider/environment force `LIVE_BLOCKED`.
- `backend/app/execution/gateway.py`: before a live order, checks that exactly one owned connection exists for
  the selected provider/environment and that its ID equals the scoped account context. Ambiguous accounts are
  rejected before an order row is written.
- `backend/tests/test_stage3_1_risk_enforcement.py`: added a regression test that creates a second same-provider
  account and asserts the gateway refuses it, creates no order, and readiness reports `LIVE_BLOCKED`.
- `backend/app/accounts/venues.py`: marked the standalone MT4 catalogue entry explicitly out of scope. The
  requested terminal target is MT5 only.
- `backend/app/accounts/provider_matrix.py`: corrected the terminal-method detail to describe MT5's Windows
  terminal + official Python package requirement, not a combined MT4/MT5 bridge.

This was the initial conservative guard. The follow-up below implements connection-specific health and activation
with explicit API selection, so multiple same-provider accounts can be isolated rather than permanently blocked.
Existing health/activation rows are not silently reassigned.

### Evidence status

| Item | Status | Evidence / limitation |
| --- | --- | --- |
| Ambiguous readiness selection | IMPLEMENTED | `_connections()` returns all matching connection rows; no implicit first-row selection |
| Ambiguous live execution | IMPLEMENTED | gateway checks one matching connection and exact scoped ID before order creation |
| Regression test | IMPLEMENTED | test added; CI result for the new head is pending |
| MT5 terminal | UNAVAILABLE | no Windows terminal host or authenticated broker demo session in this deployment |
| MT4 | DISABLED / OUT_OF_SCOPE | user scope is MT5, not MT4 |
| MCP / FIX / OAuth2 / WebSocket / browser / desktop bridges | NOT_IMPLEMENTED unless a provider-specific adapter says otherwise | catalogue metadata is not a connection or execution proof |
| Provider sandbox/live verification | DATA_REQUIRED | no owner-provided provider credentials or terminal host; no live claims made |

The schema/API migration now makes `ConnectionHealth` and `LiveActivation` connection-specific, including a
conservative migration for legacy rows, with explicit `connection_id` selection on readiness, health probe,
activation and execution. Same-provider multi-account live use is permitted only when the selected connection has
its own verified health, activation and execution evidence.


### Stage 3.2 follow-up — connection-scoped schema and API

The conservative guard has now been extended into the schema and API, rather than leaving multi-account trading permanently
blocked:

- Migration `0031_connection_scoped_live_state.py` adds `connection_id` foreign keys to `connection_health` and
  `live_activations`, replaces provider-only uniqueness with connection-scoped uniqueness, and adds indexes.
- Legacy rows are backfilled only when exactly one matching owned `BrokerConnection` exists. Ambiguous health rows
  are reset to `UNKNOWN`; ambiguous/orphaned active activations are deactivated. No old activation is assigned to
  an arbitrary account.
- `health.probe/current` and readiness now resolve one exact connection. Provider-only health probes return a
  selection-required conflict when more than one connection exists.
- Readiness and live-activation APIs accept `connection_id`; the gateway verifies ownership/provider/environment
  and requires an active activation for that exact connection.
- Existing single-connection clients retain automatic selection; multiple connections require an explicit ID.

The new regression coverage checks that an activation on a secondary connection cannot authorize an order from the
primary connection, and that readiness requires an explicit selection when two same-provider accounts exist.
CI is being rerun against the latest branch head; the final status is pending until all backend migration/unit tests
and frontend checks complete.


### Stage 3.2 follow-up — MT5 and no-API scope

- The catalogue now declares MT5's exact credential shape (broker server, login, trading password) without marking
  MT5 connectable. MT4 is explicitly out of scope.
- The provider matrix includes a distinct `NO_API` method. Providers with a documented terminal/MT5 route show it as
  `NOT_IMPLEMENTED` until the broker-approved bridge is deployed and tested; providers without a documented no-API
  route show it as `UNAVAILABLE`. No generic browser/desktop fallback is fabricated.
- Reviewed existing `backend/app/mt5_bridge.py` and `integrations/mt5_bridge/bridge.py`. They are a signed
  account/quote/market-order prototype, not a production multi-account adapter. They lack positions, pending-order
  lifecycle, cancellation, historical deals/fills and reconciliation, and currently use process-level account
  credentials rather than per-connection isolation. The acceptance contract is documented in
  `docs/phase8.7/MT5_TERMINAL_GATEWAY.md`.
- `.env.example` keeps `LIVE_TRADING_ENABLED=false` and `MOTHER_BRAIN_LIVE_ROUTING=false`. Live trading remains
  an explicit deployment opt-in; enabling the code path does not bypass account, provider, hard-risk or activation gates.


### Stage 3.2 follow-up — connection-centre UI

The existing `ConnectionsPanel` now accepts a connection label when storing credentials, lists multiple saved accounts for the
selected provider/environment, and lets the owner select the exact stored account before verification or disconnect.
The health-probe action passes that account's `connection_id`, so the UI no longer silently targets the first same-provider
account. Frontend regression coverage checks that the selected secondary account is used for both verification and health.


### Stage 3.2 follow-up — modern connection-method inventory

The authoritative method enum and provider matrix now distinguish REST/API, OAuth2, official SDK, WebSocket, FIX,
terminal, browser, MCP, manual and provider-approved no-API paths. Each method is still labelled `NOT_IMPLEMENTED`
unless a real provider-specific connector exists. cTrader is explicitly classified as OAuth2-required; it is not
mislabelled as a no-API terminal integration.


The Connections Centre also loads readiness for the selected connection and exposes a typed-confirmation activation
action only when the server reports `LIVE_READY`; an active connection can be paused independently. Switching the
selected account clears the typed confirmation, and both actions send that account's exact `connection_id`.

- Deleting a broker connection now cascades its live activation record, so an orphaned active switch cannot remain after
  its account is removed; health history is retained but unbound via `SET NULL`.
