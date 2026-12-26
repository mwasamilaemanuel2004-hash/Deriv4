# Test Strategy

## Layers

| Layer | Tool | Where | Runs in CI |
| --- | --- | --- | --- |
| Backend unit | `unittest` | `backend/tests/test_risk_guardian.py`, `test_mother_brain.py`, `test_market_divisions.py`, `test_integrations.py`, `test_security.py` | yes |
| Backend integration | `unittest` + `TestClient` | `backend/tests/test_api_system.py`, `test_quantum_api.py`, `test_api_news.py` | yes |
| Quote timestamp integrity | `unittest` | `backend/tests/test_quote_integrity.py` | yes |
| News and event intelligence | `unittest` | `backend/tests/test_news_intelligence.py` | yes |
| Quantum simulator correctness | `unittest` | `backend/tests/test_quantum_simulator.py` | yes |
| Quantum providers and honesty | `unittest` | `backend/tests/test_quantum_providers.py` | yes |
| Quantum ML | `unittest` | `backend/tests/test_quantum_qml.py` | yes |
| Quantum optimisation | `unittest` | `backend/tests/test_quantum_optimization.py` | yes |
| Research engine and validation | `unittest` | `backend/tests/test_quantum_research.py` | yes |
| Price series and metrics | `unittest` | `backend/tests/test_research_metrics.py` | yes |
| Backtest proof protocol | `unittest` | `backend/tests/test_research_backtest.py` | yes |
| Market behaviour profiles | `unittest` | `backend/tests/test_market_behaviour.py` | yes |
| Risk measurement and Guardian limits | `unittest` | `backend/tests/test_risk_metrics.py` | yes |
| Lab scheduler and cycle runner | `unittest` | `backend/tests/test_research_scheduler.py` | yes |
| Research API and permissions | `unittest` + `TestClient` | `backend/tests/test_research_api.py` | yes |
| Hybrid quantum routing | `unittest` | `backend/tests/test_quantum_hybrid.py` | yes |
| Validation panel | Vitest + Testing Library | `frontend/src/ValidationPanel.test.tsx` | yes |
| Worker runtime, queue, retries, dead letter | `unittest` | `backend/tests/test_worker_runtime.py` | yes |
| Dataset ingestion, versioning, readiness | `unittest` | `backend/tests/test_validation_center.py` | yes |
| Replay determinism, no look-ahead, resume | `unittest` | `backend/tests/test_validation_center.py` | yes |
| Risk scenarios and security checks | `unittest` | `backend/tests/test_validation_center.py` | yes |
| Validation centre API and permissions | `unittest` + `TestClient` | `backend/tests/test_api_validation.py` | yes |
| Credential redaction | `unittest` | `backend/tests/test_security_redaction.py` | yes |
| Operations panel | Vitest + Testing Library | `frontend/src/OperationsPanel.test.tsx` | yes |
| Worker drains a job inside the stack | Docker Compose | `.github/workflows/ci.yml` `stack` job | yes |
| Research evidence in Mother Brain | `unittest` | `backend/tests/test_mother_brain_research.py` | yes |
| Provider connectivity, honest failures, champion history and retention | `unittest` + a local WebSocket server | `backend/tests/test_evidence_integrity.py` | yes |
| Deriv probe endpoint records real state | `unittest` + `TestClient` | `backend/tests/test_api_system.py::ProbeTruthTests` | yes |
| Champion demotion permissions and evidence | `unittest` + `TestClient` | `backend/tests/test_api_intelligence.py::ChampionGovernanceApiTests` | yes |
| Database migration | `unittest` + Alembic CLI | `backend/tests/test_migrations.py` | yes |
| TOTP vectors (RFC 6238, SHA-1/256/512) | `unittest` | `backend/tests/test_totp.py` | yes |
| Second factor: enrolment, challenge, replay refusal, lockout, recovery codes, disable, admin reset | `unittest` + `TestClient` | `backend/tests/test_mfa.py` | yes |
| Administrator: user listing, role updates, self-demotion guard, MFA reset | `unittest` + `TestClient` | `backend/tests/test_admin.py` | yes |
| Agent runtime bounds, refusals, cancellation, retries, no order created | `unittest` | `backend/tests/test_agent_runtime.py` | yes |
| Agent runtime routes and permissions | `unittest` + `TestClient` | `backend/tests/test_api_agent_runtime.py` | yes |
| Agent runtime and security workspaces | Vitest + Testing Library | `frontend/src/AgentsPanel.test.tsx`, `SecurityPanel.test.tsx`, `AdminPanel.test.tsx` | yes |
| Existing behaviour regression | `unittest` | `backend/tests/test_agent_team.py` (unchanged) | yes |
| Frontend unit | Vitest + jsdom | `frontend/src/api.test.ts` | yes |
| Frontend component | Vitest + Testing Library | `frontend/src/SystemPanel.test.tsx`, `ResearchPanel.test.tsx` | yes |
| Type checking | `mypy`, `tsc -b` | `backend/app`, `frontend/src` | yes |
| Linting | `ruff`, `eslint` | both | yes |
| Static security | `bandit -ll` | `backend/app` | yes |
| Dependency audit | `pip-audit` | `backend/requirements.txt` | yes |
| Deployment | Docker Compose | `.github/workflows/ci.yml` `stack` job | yes |
| Performance | `scripts/benchmark.py`, `scripts/quantum_benchmark.py` | manual | no |
| Quant indicators (MA family, crossovers, ATR) | `unittest` | `backend/tests/test_quant_indicators.py` | yes |
| Volatility estimators and GARCH(1,1) recovery | `unittest` | `backend/tests/test_quant_volatility.py` | yes |
| Pricing models, Greeks and numerical convergence | `unittest` | `backend/tests/test_quant_stochastic.py` | yes |
| Option payoffs, strategy analysis and Greeks | `unittest` | `backend/tests/test_quant_options.py` | yes |
| Portfolio risk and allocation | `unittest` | `backend/tests/test_quant_portfolio.py` | yes |
| Kalman filter and Gaussian HMM | `unittest` | `backend/tests/test_quant_regimes.py` | yes |
| Microstructure and cost model | `unittest` | `backend/tests/test_quant_microstructure.py` | yes |
| Capability registry honesty | `unittest` | `backend/tests/test_quant_registry.py` | yes |
| Capability API and permissions | `unittest` + `TestClient` | `backend/tests/test_api_quant.py` | yes |
| Coinbase public adapter: parsing, transport retries, paging, stream reconnect, division mapping, OHLCV storage | `unittest` + local HTTP and WebSocket servers | `backend/tests/test_coinbase_adapter.py` | yes |

## What the Coinbase adapter tests prove

`backend/tests/test_coinbase_adapter.py` (50 tests) drives the real transport
code against local servers, so the suite stays offline and deterministic.

- Symbol spellings normalise to `BASE-QUOTE`; an unrecognisable symbol is sent
  through rather than guessed at.
- Epoch and ISO-8601 timestamps both normalise; an unparseable one raises instead
  of defaulting to "now".
- Candle rows are re-ordered oldest-first, exact duplicates counted, contradictory
  duplicates rejected, malformed rows rejected, and gaps reported without being
  filled.
- `4xx` other than `429` is not retried; `5xx` is retried a bounded number of
  times; a timeout is reported as retryable; a non-JSON body is an error.
- A non-http(s) `base_url` is refused before any request is made.
- The candle window is clamped to the provider clock and paged past the 300-row
  limit, and the assembled window has no gaps.
- A healthy probe reports product counts, clock offset and `authenticated=false`;
  a failing probe reports `disconnected` with the provider's own error text.
- The descriptor never claims `private_account` or `order_execution`.
- Ticks are built from trades, oldest first, and an empty trade list is reported
  as unusable rather than as fresh.
- The stream normalises tickers, counts heartbeats, ignores other products,
  reconnects after a close, reconnects after silence, and raises instead of
  spinning when reconnection fails repeatedly.
- `source_for("crypto")` returns the Coinbase source while `forex` still raises
  `DataUnavailable`.
- Ingestion stores OHLCV, round-trips it, deduplicates identical content, changes
  the hash when only the high changes, rejects a payload whose closes disagree
  with its candles, and leaves close-only ingestion unchanged.
- The worker paths are exercised end to end: `ops.provider_check` records
  `connected` or `disconnected` plus exactly one incident, and `data.backfill`
  stores a verified version or records the provider as unreachable.

## What the Phase 4C/4D tests prove

### Worker runtime

- A due job is claimed exactly once; a job that is not due is not claimed.
- A scheduled job runs again when its cadence arrives (regression for jobs that
  used to stop after one run).
- Success advances `next_run_at` by the cadence and records duration.
- `skipped` is recorded without a retry; a handler exception is retried with
  backoff and then dead-lettered after `max_attempts`.
- A run left `running` by a dead worker is reclaimed and failed.
- Stored errors are redacted before they reach the database.
- The heartbeat counts completions and failures and reports `absent` with no row.

### Datasets

- Ingest creates version 1 with provenance; identical content is deduplicated;
  changed content creates version 2 with a parent link.
- Duplicates, ordering violations, gaps and non-positive prices fail the quality
  report; oversized history is refused.
- `version_series` round-trips the stored sample.
- Freshness gate refuses data older than twice the cadence and readiness reports
  `stale`, not `verified`.

### Replay

- Two runs produce the same decision digest and equity.
- Different bars produce a different digest.
- No look-ahead is proven by perturbing the future.
- A checkpointed run resumes to the same digest as an uninterrupted run.
- Costs reduce equity; an unbounded window is refused.

### Evidence integrity

- A recorded provider disconnection replaces per-symbol backfill intents with one
  `provider.connectivity` task; a dispatch enqueues `ops.provider_check` and no
  backfill.
- A failed backfill stores the provider's own error text, opens exactly one
  critical incident, and marks the research task `blocked`. A division with no
  provider is never blamed on one.
- `ops.provider_check` against an unreachable endpoint records `disconnected` and
  leaves the incident open; against a local WebSocket server that answers
  `active_symbols` it records `connected` and resolves the incident with
  `resolved_by = ops.provider_check`.
- Retention keeps `failed` and `dead_letter` runs and any run with an error,
  deletes only successful old runs, and audits the deletion.
- Promotion, replacement, reinstatement and demotion each write a
  `strategy_champion_events` row; a demotion needs a written reason and at least
  two degrading observations inside the window; a re-promotion reuses the scope
  row instead of violating the unique constraint.

### Probe evidence

`ProbeEvidenceTests` (`tests/test_api_system.py`) asserts that a probe leaves a
record that can be audited later: the response and the stored
`system_health_snapshots` row share one `correlation_id`, the row carries the
endpoint, the latency, `probe_version` and the authentication state, and one
probe writes exactly one observation row even when it fails.

### Risk scenarios and security checks

- The suite runs, never fails silently, and marks unexercised scenarios `blocked`
  rather than `passed`.
- Execution scenarios (RS-12 … RS-15) stay blocked while no gateway exists.
- Checks that need an external tool report `unverified`.
- Live trading is off and Mother Brain does not route orders.

### Validation API

- Reads need `system.read`; queueing and cancelling need `system.operate`.
- `POST /api/validation/run` enqueues and never executes inline.
- Unknown kinds are 422; cancelling an unknown job is 404.
- Division readiness reports `no_adapter` for the six divisions without an
  adapter, and never reports a fabricated connection.

## What the Phase 4D tests prove

### Worker priority, leases and retention

- Lower priority numbers are claimed first, including end-to-end through
  `run_until_idle` (`tests/test_worker_priority.py`).
- A claim records `claimed_by` and `lease_expires_at`; an expired lease fails the
  orphaned run, re-arms the job and leaves a live lease untouched.
- `prune_history` deletes only finished runs older than the window and never
  touches a running row.

### Research director

- A division with no adapter produces no task; Deriv produces one task per
  symbol that has never been ingested.
- A fresh dataset removes the gap and queues an evaluation; a dataset older than
  the window becomes `data.stale`.
- An unknown strategy key queues nothing.
- `dispatch` is idempotent: a second survey re-uses the same jobs and tasks.

### Champion / challenger

- `status` is `validated` if and only if every gate passed, and the gate names are
  stable.
- A rejected evaluation is never promoted; a validated one becomes a champion
  with `live_eligible: false`.
- A challenger that does not beat the incumbent by the margin is refused and the
  incumbent keeps the title; a better challenger replaces it in place, with one
  row per division/symbol.

### Drift

- A missing baseline is `insufficient`; a negative recent window against a
  positive baseline is `degrading`.
- A `degrading` observation opens exactly one incident across repeated runs; a
  `stable` observation opens none.

### Governance and execution modes

- Raising the same incident key twice keeps one row; a resolved incident reopens
  on recurrence and keeps the previous observation in `detail.history`.
- The emergency stop sets the flag, records the actor and opens a critical
  incident; flags are upserted.
- `research` and `backtest` never route orders; `paper` and `sandbox` need risk
  approval and an unexpired authorization; `live` needs the configuration flag,
  risk approval, an authorization and a clear emergency stop.
- Expired and revoked authorizations stop execution; a zero size is refused.
- `set_mode(live)` is refused by default and every decision, allowed or refused,
  is recorded.
- The APIs enforce `intelligence.read/operate`, `governance.read/operate` and
  `admin.users` for authorization grants.

### Phase 4B numerical validation

The quant tests are the only place in the repository where a model's numbers are
checked against something external to the code:

- Published Black-Scholes values for the standard 100/100/5%/20%/1y case, plus
  put-call parity as an exact identity.
- Cross-method convergence: the binomial tree and the Crank-Nicolson PDE must
  approach the closed-form price as their grids refine, and Monte Carlo must agree
  within its own reported interval.
- Parameter recovery: GARCH(1,1) is fitted to a series simulated with known
  parameters and must recover the persistence and unconditional volatility; the
  Gaussian HMM must recover two simulated regimes with better than 75% state
  accuracy.
- Analytic agreement: two-asset minimum variance matches its closed-form
  solution, and risk parity reproduces inverse-volatility weights for
  uncorrelated assets.
- Registry integrity: every `implemented` entry must name a module and a test file
  that exist; every `not_implemented` entry must name no implementation at all.

These tests do not prove that any model is profitable, and they do not touch live
market data. `docs/quant/NUMERICAL_VALIDATION.md` records the reference values and
the tolerances, including the cases where the first expectation written in the
test was wrong and the mathematics was right (the ATM straddle delta, the
interpolated VaR quantile).

The full-suite count is not repeated here. It rots the moment a test is added;
`docs/architecture/PR5_MERGE_READINESS_AUDIT.md` records the number with the
commit it was measured on.

## Test environment

`backend/tests/support.py` is imported before any `app.*` module. It:

- forces `DATABASE_URL` to a per-process SQLite file under `/tmp` (ignoring an
  inherited value),
- sets `ENVIRONMENT=test`, `LIVE_TRADING_ENABLED=false` and high rate limits,
- generates a Fernet key if none is set,
- exposes `fresh_database()`, `legacy_database()`, `alembic()` and
  `database_tables()`.

Every test module that needs a database calls `fresh_database()` in
`setUpClass`, so module order does not matter.

## What the tests prove

### Risk Guardian

- Clean context allows; position-size breach reduces to the cap.
- Daily loss, drawdown, consecutive losses, exposure, correlated exposure, closed
  market, paused bot, non-positive equity all block with the correct scope.
- Kill switch returns `EMERGENCY_STOP`.
- Invalid limit configuration raises `RiskConfigurationError`.

### Mother Brain

- Happy path returns `TRADE` with all five stages in order.
- Unusable data, unknown regime, missing intent, live policy, risk veto, closed
  market and kill switch each produce the expected command and never permit
  execution.
- Oversized intent returns `REDUCE`, not `TRADE`.
- Operator `PAUSE` is honoured; operator `TRADE` is rejected.
- Operator `PAUSE` cannot downgrade `EMERGENCY_MODE`.
- `BrainDecision` raises `RiskOverrideError` when constructed to bypass a veto.

### Divisions

- Seven divisions declared; only Deriv is `IMPLEMENTED`.
- Cross-division market data, strategy and execution components are rejected.
- Duplicate registration is rejected.

### Integrations

- All required providers are registered.
- Non-Deriv providers report `UNAVAILABLE` and refuse probes.
- Ultron never reports connected and refuses probes.
- A Deriv health probe against an unreachable endpoint reports `DISCONNECTED`
  with an error and no permissions (no network required).

### Security

- Password hash round trip; invalid hash rejected without raising.
- Token envelope round trip; legacy unprefixed values decrypt; rotation works;
  corrupt tokens raise `HTTPException`.
- JWT round trip; tampered tokens raise `InvalidTokenError`.
- Rate limiter blocks after the limit and is per identity and per bucket.
- RBAC: default role, admin permissions, trader lacks `audit.read`,
  `require_permission` raises 403.
- Audit redaction replaces sensitive keys.

### API integration

- `/api/healthz` unchanged; OpenAPI still contains the market and agent routes.
- Security headers present on responses.
- Register/login/me; duplicate registration returns 409.
- Denied login writes an audit event with no actor.
- System health reports the schema revision and disabled execution flags.
- Integrations require auth and report honest states.
- Seven divisions in the architecture report.
- Trader gets 403 on audit events and on probes; admin gets 200/409/404.
- Mother Brain endpoint: `TRADE`, `EMERGENCY_MODE` and `WAIT` for live.
- A live account is refused while `LIVE_TRADING_ENABLED=false` before any
  provider call.

### Migrations

- `alembic upgrade head` produces exactly the model schema (table and column
  parity with `Base.metadata`).
- Head revision is `0002`.
- `downgrade 0001` removes only the platform tables; re-upgrade restores them.
- A legacy database without `alembic_version` is adopted: stamped `0001`,
  upgraded, and existing user rows survive.

## Commands

```bash
cd backend && ../.venv/bin/python -m unittest discover -s tests -v
cd backend && ../.venv/bin/ruff check app tests && ../.venv/bin/ruff format --check app tests
cd backend && ../.venv/bin/mypy app
cd backend && ../.venv/bin/bandit -r app -ll -q
cd backend && ../.venv/bin/pip-audit -r requirements.txt
cd frontend && npm run lint && npm run build && npm test
```

## What the quant library tests prove

`backend/tests/test_quant_indicators.py` (66 tests) checks numbers, not
importability.

- DEMA and TEMA match a hand computation on a four-point series and reproduce the
  price on a straight line; both are NaN for every warm-up bar.
- KAMA holds a constant series constant, and its bar-to-bar step is an order of
  magnitude larger in a trend than in chop.
- RSI is 100 on a monotone rise, 0 on a monotone fall and 50 on a flat series, and
  stays inside [0, 100] on a mixed series.
- The stochastic oscillator is 100 when the close is the window high and 0 when it
  is the window low; a window with no range is NaN, not an invented 50.
- MACD of a constant series is zero, and the line starts after the slow window.
- ADX is 100 on a pure trend, +DI and -DI mirror between an uptrend and a
  downtrend, and every value stays inside [0, 100].
- Aroon is 100/0 on a rising series and 0/100 on a falling one.
- Bollinger bands match a hand-computed population deviation, %B is the position
  between the bands, and a constant series has no band width.
- Keltner bands are exactly `multiplier * ATR` from the middle line.
- Donchian upper is never below lower; Ichimoku's spans are displaced, and moving
  a bar moves only the displaced value it feeds.
- VWAP matches a hand computation, restarts at its anchor, and reports NaN rather
  than zero when no volume has traded.
- Every invalid input (short volume, negative volume, anchor outside the series,
  non-positive width) raises `IndicatorError`.
- No indicator revises an earlier bar: `LookaheadTests` recomputes all twenty-two
  indicators after a violent last bar and asserts every value before that bar is
  unchanged. The test fails against a deliberately centred SMA, so it can catch
  look-ahead rather than merely pass.
- ADX starts where the convention says: +DI/-DI at bar 14, ADX at bar 27, pinned
  by `test_adx_starts_at_the_conventional_bar`.

`backend/tests/test_research_sweep.py` (12 tests) checks the search rather than a
result.

- One candidate per valid fast/slow pair; pairs where fast is not shorter are
  skipped.
- The winner is the highest out-of-sample net profit among the candidates the gate
  could measure, and its rank in the in-sample ordering is reported.
- A short series produces no winner at all, instead of a default zero.
- The same seed gives the same report; the report is JSON-serialisable and carries
  the multiple-testing caveats.

`tests/test_quant_registry.py::test_the_documented_registry_matches_the_code` fails
when `docs/quant/CAPABILITY_REGISTRY.md` no longer matches `app/quant/registry.py`.

## Current baseline

| Suite | Result |
| --- | --- |
| Backend (`pytest -q tests`) | 1037 passed, 110 subtests passed |
| Frontend (`npm test -- --run`) | 51 passed (8 files) |
| Static | ruff clean, 188 files formatted, mypy clean (126 files), bandit `-ll` clean |
| Supply chain | `pip-audit` blocking; `gitleaks` secret scan job |

The count is recorded per increment in `docs/upgrade/PHASE_1_INCREMENT_*.md`; a
number in this table is a measurement, not a target.

## Gaps

- No browser end-to-end test (Playwright). The SystemPanel is covered by
  component tests only.
- No load test. `scripts/benchmark.py` measures single-request latency.
- Deriv-dependent paths are not exercised in CI because they need live network
  access and a token. They are covered by unit tests for the failure path only.
- No coverage threshold is enforced yet. The suite is broad but coverage is not
  measured in CI.
- The champion/drift tests use a deterministic synthetic series to exercise the
  gate arithmetic. They do not prove profitability on a real market, and they are
  not a substitute for the Deriv-backed lab, which stays `skipped` when the feed
  is unreachable.
- No test drives a second worker process against the same database. Lease
  recovery is tested by constructing the orphaned row, not by killing a worker.

## Policy

- A failing test is never skipped to make CI green. Fix the code or revert the
  change.
- New behaviour requires a test in the same change.
- Tests must not fabricate broker responses: adapters are tested through their
  failure paths or against real endpoints.

## Increment 2 additions

| Area | What is now tested | What is not |
| --- | --- | --- |
| Quote integrity | Eight statuses, boundary, naive stamps, ledger regressions, strict refusal, paper recording, gateway evidence | A real provider stamp (no adapter exists) |
| News engine | Classification, materiality, surprise, scenarios, dedupe, monitor windows, retraction, Mother Brain hold/dampen | Learned classification; persistence; a live source |
| News API | Authentication on every route, honest sources, determinism, operator-only ingest | Alert delivery |

Two invariants deserve their own note because they are easy to break later:

* `test_news_never_increases_confidence` compares a decision with and without
  news; the commands must match.
* `test_paper_order_records_a_reordered_tick` drives the real gateway twice with
  a decreasing provider sequence and asserts the second order records
  `out_of_order`.

## What the agent runtime tests prove

`backend/tests/test_agent_runtime.py` (19 tests) and
`backend/tests/test_api_agent_runtime.py` (11 tests) drive the real runtime against a
real database, with the clock and the executor injected so a timeout and a retry are
deterministic rather than timed. They prove:

- a step outside the grant is refused and the task stops there;
- a refusal is never retried, because the executor is never called;
- an authorized step becomes a proposal and no `orders` row exists afterwards;
- a step past the deadline, a cancelled task, an unexpected exception and exhausted
  retries each end the task with their own status;
- the task row is written before the first step and carries every outcome;
- reading needs `agents.read`, running needs `agents.write`, and a refusal comes back
  as `201` with its code rather than a `4xx`.

The second factor is tested the same way: `tests/test_mfa.py` drives the challenge
route with codes from the real TOTP implementation, and asserts that a replayed code,
a challenge token used as a session, and a wrong code five times are all refused.

## What the data-source and parquet tests prove

`backend/tests/test_data_sources.py` (14 tests, 20 subtests) and
`backend/tests/test_parquet_source.py` (16 tests) prove the gate that stops an
unlicensed dataset reaching a decision, and the reader that refuses the defects a
real provider file carries.

Registry and licence:

- every entry declares a URL, a licence, a licence URL, a check date and a status;
- a `LICENSE_RESTRICTED` source raises `SourceNotPermitted` for `DECISION` and its
  message names the licence, while `RESEARCH` is allowed;
- the `deriv` synthetics are refused with "no verified history" rather than an
  empty result;
- `usable_sources(FOREX, DECISION)` returns only the CC-BY-4.0 set, so a
  "not for trading" mirror cannot appear in a decision path;
- `verify_live()` compares recorded provider metadata with a fetched payload and
  reports a changed file count as a change, tested with an injected fetch so no
  network is needed.

Parquet reader, with fixtures written by pyarrow:

- a clean file loads and reports its shape, source and first timestamp;
- duplicate timestamps and out-of-order rows are dropped, counted and fail the
  gate;
- a hole inside a session is a defect, a weekend is not, and a declared holiday
  turns a weekday gap into a closure — the three cases that separate a data hole
  from a market closure;
- an all-zero volume column labelled `traded` is downgraded to `unavailable` with
  an issue, while the same column labelled `tick_count` keeps its label;
- a naive timestamp is refused unless a timezone is declared;
- a missing column names what the file does contain;
- a bar whose high is below its close is refused by the candle invariants;
- `max_bars` refuses rather than truncates;
- a licence that forbids the purpose stops the read before any row is parsed.

The end-to-end case loads a 600-bar file through the reader and evaluates it with
`bars_per_year=6048`, which also proves the annualisation is threaded into the
in-sample, out-of-sample, walk-forward, stress and sensitivity stages rather than
only into the headline metrics.
