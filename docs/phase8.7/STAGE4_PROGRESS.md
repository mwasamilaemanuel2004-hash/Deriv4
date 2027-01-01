# Stage 4 — execution gateway and provider sandbox progress

**Branch:** `phase-8.7`  
**State:** `IMPLEMENTED / TESTS_ADDED / CI_UNVERIFIED` — not closed.

This report records the Stage 4 hardening added after the Stage 3.2 account-scope work. It does not promote a provider capability to VERIFIED.

## Implemented

- `SANDBOX` is now distinct from `PAPER`: paper fills remain simulated; sandbox authorization routes only through the selected provider's sandbox adapter.
- Sandbox orders require an explicit provider, owned demo/sandbox `TradingAccount`, and exact owned `BrokerConnection`. A live account cannot be used as a sandbox account.
- The gateway refuses sandbox execution without an account-scoped adapter and rejects a live connection in sandbox mode (and vice versa).
- Binance account adapters choose `testnet.binance.vision` for `demo` / `sandbox` connections and `api.binance.com` only for live connections.
- Risk approval binding records the actual broker environment (for example `demo`), rather than confusing it with the execution mode string `sandbox`.
- Gateway reconciliation now passes the requesting user, exact connection, and account-scoped adapter. This prevents real-provider reconciliation from falling into the unscoped process-level path.
- Reconciliation persists the user, exact connection, broker environment, and sweep timestamps; it rejects a connection that does not belong to the requesting user/provider.
- Strict gateways require a bound, single-order risk approval for sandbox as well as live execution.
- Sandbox mode retains the emergency-stop, risk approval, expiring authorization, positive-size, champion-strategy and fresh-provider-quote gates.

## Regression coverage added

- Sandbox authorization is required and sandbox decisions explicitly route to the provider.
- Zero-size sandbox orders are refused.
- Missing sandbox account context is refused.
- Binance demo connections select the testnet endpoint.
- A fake sandbox adapter is exercised through the authoritative gateway; repeating the same idempotency key must not submit twice, and reconciliation stays scoped to the same user/account/connection.
- The API refuses sandbox submissions without explicit provider/account/connection selection.

These are local fixture tests. They prove wiring and fail-closed behaviour only; they are not Binance testnet or broker evidence.

## Still open

1. Run the complete CI workflow on the current exact branch head, including compile, Ruff, mypy, Bandit, dependency audit, all backend tests, frontend checks, secret scan and Docker/API contract.
2. Fix any failures found by that run; do not infer a pass from earlier commits.
3. Supply an owner-controlled Binance testnet account (or another provider sandbox) and capture authenticated submit/status/cancel/fill evidence before adding any `VERIFIED_SANDBOX_SUBMISSION` claim.
4. Complete provider-specific lifecycle/reconciliation tests for each supported adapter. MT5 still needs the isolated Windows worker and broker-demo evidence documented in `MT5_TERMINAL_GATEWAY.md`.
5. Close Stage 4 only when the fake-gateway acceptance suite is green on the exact head and the provider matrix accurately reports external evidence as `DATA_REQUIRED` where absent.

## Safety boundary

No provider is declared connected because it appears in the catalogue. No real order has been placed by these changes. No live capability is promoted. `main` remains untouched, PR #16 remains draft, and no merge is authorised.

## SA Grade implementation log — 2027-01-01

The Stage 4 bar is raised from "feature implemented" to production-grade correctness,
security, resilience and evidence. No provider is promoted from fixture evidence.

### First defect found and corrected

The account-scoped worker wrapper called `ExecutionGateway.reconcile` without
`user_id` or `connection_id`, although the gateway deliberately refuses an
unscoped provider reconciliation. It also created a second reconciliation row
around a gateway path that already persists the canonical run.

- **FIXED / COMMITTED:** pass the exact owner and connection scope into the gateway.
- **FIXED / COMMITTED:** use the gateway's persisted run as the single canonical
  successful record; create one failed record only when the provider call fails or
  the gateway fails to persist its result.
- **TESTS ADDED / COMMITTED:** assert one canonical row, owner/connection context,
  and one failed row plus incident on provider failure.
- **FIXED / COMMITTED:** order refresh now resolves its adapter from the order's
  original owned broker connection; it no longer falls back to a process-global
  provider adapter.
- **TEST ADDED / COMMITTED:** a sandbox follow-up regression test fails if refresh
  attempts the process-global adapter path.
- **FIXED / COMMITTED:** provider reconciliation now refuses calls that omit either
  the requesting owner or the exact `connection_id`; the simulator remains the only
  intentionally process-scoped exception.
- **TESTS ADDED / COMMITTED:** provider reconciliation rejects missing owner scope
  and missing connection selection before querying or calling a provider.
- **CI:** UNVERIFIED on the current head. The workflow is active, but no Actions run
  or status check is currently attached to the new commits. Do not infer a pass.

Commits:
- `b6538b68b76a2dc9ec9126a1e11be90222b07e9e` — account-scoped single-record reconciliation.
- `b1a9829d20183ba95ef445a09f18cbceecd18b62` — reconciliation regression assertions.
- `7894ab8b2b18085a55de155f7b6a489b3e11f40b` — account-scoped refresh adapter resolution.
- `9a4dc5a2ab60a92bee168953b560c93d71105b89` — refresh isolation regression test.
- `1f1ef0e1fe8b5cec5a7ee485406e5c2bef305375` — provider reconciliation requires owner + connection scope.
- `2321129545e1c573267966f2a90be58c2989b006` — missing-scope regression tests.

### SA Grade acceptance gates for the remaining Stage 4 work

| Gate | Required evidence | State |
|---|---|---|
| Account isolation | Exact owner + account + connection + environment on submit, status, cancel, fills and reconciliation; cross-owner negative tests | PARTIAL — reconciliation fix committed; full lifecycle audit remains |
| Order lifecycle | Submit, unknown outcome, status, partial/full fill, cancel/fill race, idempotent retry and reconciliation contract tests per adapter | DATA_REQUIRED / PARTIAL |
| Sandbox isolation | Demo/testnet credentials and endpoint selection; no live credential/endpoint leakage; provider-side test evidence | FIXTURES ONLY; provider evidence DATA_REQUIRED |
| Failure safety | Timeout, rate-limit, auth loss, malformed response, duplicate request and partial outage tests; fail closed without invented zero state | PARTIAL |
| Security | Credential redaction, least-privilege scopes, replay protection, request signing, SSRF/endpoint controls, audit completeness | IMPLEMENTED IN PART; independent review and tests required |
| Reliability | Bounded retries only for safe reads, no blind retry of money-moving requests, reconciliation recovery and idempotency under concurrency | PARTIAL |
| Observability | Structured lifecycle events, traceable correlation IDs, latency/error metrics and actionable incident state | PARTIAL |
| Quality pipeline | Exact-head compile, Ruff, mypy, Bandit, dependency audit, full backend suite, frontend checks, secret scan and Docker/API contract | CI_UNVERIFIED |
| External verification | Authenticated provider sandbox submit/status/cancel/fill evidence; MT5 Windows worker + broker demo where applicable | DATA_REQUIRED |

A gate may be marked VERIFIED only when its evidence is reproducible on the exact
commit and the evidence source is recorded. A local fake adapter can prove routing
and refusal behaviour; it cannot prove a real provider accepts or fills an order.

### Next implementation order

1. Complete the account-scoped lifecycle audit and adversarial tests.
2. Harden adapter lifecycle semantics, especially uncertain submission outcomes,
   cancel/fill races, provider error classification and idempotent recovery.
3. Add deterministic fault-injection and concurrency tests without real funds.
4. Run and inspect the complete CI pipeline on the exact head; fix all failures.
5. Capture provider sandbox evidence only after the owner supplies sandbox credentials.
6. Close Stage 4 only after all code gates pass; retain external gates as DATA_REQUIRED
   where credentials or provider-hosted infrastructure are unavailable.

