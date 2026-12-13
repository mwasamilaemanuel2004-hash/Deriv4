# Deriv4

Deriv4 is a self-hostable Deriv trading workspace with a React dashboard, FastAPI service, PostgreSQL database, and Docker Compose deployment. It supports manually submitted demo/live Rise/Fall contracts and optional demo-only agent execution through Deriv's WebSocket API. Live agent orders are never submitted automatically.

> **Trading risk:** Live trades use real funds and can lose the full stake. Start with a demo account. Live order submission is disabled by default (`LIVE_TRADING_ENABLED=false`); when enabled, the server still requires an explicit acknowledgement before each live trade and enforces `MAX_TRADE_STAKE` in the account's currency.

## Run locally with Docker

Requirements: Docker Engine and Docker Compose v2.

1. Copy `.env.example` to `.env`.
2. Set `POSTGRES_PASSWORD` to a long random value. Generate the application secrets:

   ```sh
   python -c 'import secrets; print(secrets.token_urlsafe(48))'
   python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
   ```

   Put the first value in `JWT_SECRET`, and the Fernet value in `TOKEN_ENCRYPTION_KEY`. Keep `.env` private and backed up; losing the encryption key makes stored Deriv tokens unreadable.
3. Start the stack:

   ```sh
   docker compose up --build -d
   ```
4. Open [http://localhost:8080](http://localhost:8080), create a Deriv4 login, then connect a Deriv API token. Create the token from your Deriv account settings with the permissions required for account reads and trading. Connect a demo token first.

The database schema is created or migrated when the API starts (Alembic). PostgreSQL data is kept in the `postgres_data` Docker volume. Use `docker compose logs -f api` to inspect API startup or connection errors.

## Configuration

| Variable | Purpose |
| --- | --- |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | PostgreSQL credentials |
| `JWT_SECRET` | Signs Deriv4 login tokens; use at least 32 random characters |
| `TOKEN_ENCRYPTION_KEY` | Fernet key used to encrypt Deriv API tokens at rest |
| `DERIV_APP_ID` | Deriv application ID used for WebSocket connections |
| `MAX_TRADE_STAKE` | Maximum stake allowed per contract, in the connected account's currency |
| `LIVE_TRADING_ENABLED` | Master switch for live orders. Default `false`; `POST /api/trades` returns 403 for live accounts while false |
| `TOKEN_ENCRYPTION_ROTATION_KEYS` | Comma-separated old Fernet keys, used only for decryption during rotation |
| `CORS_ALLOWED_ORIGINS` | Comma-separated browser origins allowed to call the API directly |
| `JWT_EXPIRE_MINUTES` | Session lifetime, default 1440 |
| `RATE_LIMIT_AUTH_PER_MINUTE` | Per-IP limit on login/register, default 10 |
| `RATE_LIMIT_DEFAULT_PER_MINUTE` | Per-user/IP limit on other routes, default 120 |
| `AUDIT_LOG_ENABLED` | Write audit events, default `true` |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW` | SQLAlchemy pool sizing for PostgreSQL |
| `ULTRON_MCP_URL`, `ULTRON_ENABLED`, `ULTRON_TOKEN` | 51Ultron automation contract; disabled and unused in Phase 1 |
| `QISKIT_IBM_TOKEN`, `QISKIT_IBM_CHANNEL` | Optional IBM Quantum credentials for the `ibm.quantum` provider; unset means `unavailable` |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_DEFAULT_REGION` | Optional Braket credentials for `aws.braket`; unset means `unavailable` |
| `DWAVE_API_TOKEN` | Optional D-Wave token for `dwave.annealer`; unset means `unavailable` |

The web container exposes port `8080` on the host and proxies API requests internally. For a public deployment, place it behind HTTPS, restrict host access, use unique production secrets, and configure encrypted backups for both the database and `TOKEN_ENCRYPTION_KEY`.

## Included features

- Email/password registration and login with Argon2 password hashing and signed bearer tokens.
- One connected Deriv account per user; demo/live account mode is checked against Deriv authorization data.
- Encrypted Deriv token storage, account balance display, Rise/Fall contract submission, and recent contract settlement status.
- Live Deriv market discovery across Forex, Synthetic Indices, Stock Indices, Commodities, Cryptocurrencies, and other active categories.
- Server-side market-symbol validation before every contract proposal and live-risk acknowledgement for real-money accounts.
- A five-role agent desk (market availability, quantitative signal, risk, profit-goal, and execution supervision) with user-isolated run history, daily profit targets, and daily loss stops.
- Demo-only agent execution after the user enables it and all market, EV, stake, exposure, and daily-limit gates pass. Live agents provide analysis/signals; live orders remain manual.
- PostgreSQL persistence, service health checks, and Docker Compose orchestration.
- Role-based access control (`admin`, `trader`, `viewer`, `risk_operator`) with a default `trader` role for existing accounts.
- Audit trail for authentication (including denied logins), account changes, agent settings, demo cycles and order submission, with automatic secret redaction.
- Application-level rate limiting, security response headers, and a versioned encryption envelope that keeps existing Deriv tokens readable during key rotation.
- Alembic migrations with a safe adoption path for databases created by earlier releases.
- Seven market division contracts (Deriv, Forex, Crypto, Stocks, Commodities, Indices, Metals). Only Deriv has adapters; the other six report `unavailable` and never appear connected.
- An independent Risk Guardian with veto power and a single advisory Mother Brain (`DATA -> INTELLIGENCE -> STRATEGY -> HARD RISK -> EXECUTION`). Neither routes orders in this phase.
- A System status panel and `/api/system/*` endpoints that report component health, the schema revision, integration capability states and the execution policy.
- A quantum research layer (`app/quantum/`) with an exact statevector simulator, VQC/QNN/QSVM models, QAOA and quantum-inspired optimisation, pattern discovery and a validation engine. Simulator and hardware are reported separately and every result is recorded with its provenance.
- A research centre: seven declared labs (only Deriv has a symbol scope today), reproducible experiment specs, hypotheses with a `proposed`/`validated`/`rejected` lifecycle, and benchmark rows that compare quantum and classical solvers on the same problem.
- A `ResearchPanel` in the dashboard that shows provider honesty, runtime verification status, lab scope and recorded benchmarks.
- A validation layer (`app/research/`) with provenance-carrying price series, four reference strategies, a backtest engine that runs in-sample, out-of-sample, walk-forward, Monte Carlo, cost-stress and sensitivity checks, and a derived `insufficient_data`/`rejected`/`tested`/`validated` status.
- Market Behaviour & Personality Intelligence (`app/markets/behaviour.py`): measured regime, per-bar volatility, autocorrelation, motif frequencies, session behaviour and strategy-family compatibility, versioned per instrument.
- Research risk measurement (`app/orchestration/risk_metrics.py`): historical and parametric VaR, CVaR, drawdown, concentration (HHI), correlation, slippage and execution failure rate, plus optional Guardian limits that stay inactive until configured.
- Five Deriv lab jobs with cadence arithmetic and a manual cycle trigger; a lab that cannot reach a feed reports `skipped_no_data` and writes nothing.
- Hybrid quantum-classical routing (`app/quantum/hybrid.py`): exact simulation up to 10 qubits, verified hardware when connected, otherwise an opt-in classical fallback that is recorded as classical.
- A `ValidationPanel` in the dashboard showing lab schedule, recorded backtests, measured behaviour profiles and honest empty states.
- A background worker (`backend/app/workers/`, `backend/scripts/worker.py`) that owns the job queue: claims one due job at a time with a conditional update, records every run, retries with exponential backoff, dead-letters after three attempts, writes a heartbeat, and recovers runs left behind by a crashed process. It never submits an order.
- Dataset ingestion (`app/data/datasets.py`): quality report, content hash, version lineage, deduplication, a freshness gate and a bounded stored sample. Tick history is not pushed into PostgreSQL.
- Institutional validation (`app/validation/`): deterministic replay with a decision digest and a no-look-ahead proof, 24 risk scenarios and 11 security checks, all recorded with their evidence. Scenarios that need a component which does not exist report `blocked`, and the suite reports `partial` rather than `passed`.
- Division readiness (`app/markets/readiness.py`) computed from adapter and dataset evidence, exposed at `GET /api/system/divisions`.
- A validation centre API (`/api/validation/*`) that only enqueues work, and an `OperationsPanel` in the dashboard showing worker state, queue depth, datasets, division readiness, recorded checks and known blockers.

The agent desk uses transparent statistical/rule-based playbooks in this release; it is not a general-purpose AI prediction system and cannot guarantee a profit target. Configure both a daily UTC settled-profit target and settled-loss stop in the dashboard. These controls use settled P/L from trades opened that UTC day. The target stops new demo entries when reached; it does not cause the system to increase risk to chase a target.

## Public hosting and GitHub automation

The repository includes two GitHub Actions workflows:

- `CI and API health` validates the backend, runs the agent policy tests, builds the frontend, starts the complete Docker stack, and checks API health and market/agent route registration. Live Deriv market availability is checked by the app at runtime.
- `Publish containers` publishes versioned and `latest` API/web container images to GitHub Container Registry on every push to `main`.

To keep the application running on a VPS or cloud host, install Docker Compose, copy `.env.example` to `.env`, set production secrets, pull the published images, and start the stack. An HTTPS reverse proxy is required for public use.

The submitted GitHub links included a `deriv-com/python-deriv-api` repository that is not available at that path. Deriv4 therefore uses the documented WebSocket protocol directly rather than installing an unverifiable package. The app ID and account API token must be valid for your Deriv setup.

## API overview

- `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/auth/me`
- `POST /api/account`, `GET /api/account`, `DELETE /api/account`
- `POST /api/trades`, `GET /api/trades`
- `GET /api/agents/team`, `GET/PUT /api/agents/settings`, `POST /api/agents/scan`, `POST /api/agents/demo-cycle`, `GET /api/agents/runs`
- `GET /api/quantum/providers`, `GET /api/quantum/health`, `GET /api/quantum/verification`, `GET /api/quantum/research-center` (`quantum.read`)
- `POST /api/quantum/experiments`, `POST /api/quantum/experiments/{id}/run`, `POST /api/quantum/experiments/{id}/validate`, `POST /api/quantum/benchmarks`, `POST /api/quantum/patterns/discover`, `POST /api/quantum/hypotheses`, `POST /api/quantum/hypotheses/{id}/validate`, `POST /api/quantum/providers/{provider}/probe` (`quantum.operate`)
- `GET /api/quantum/experiments`, `GET /api/quantum/benchmarks`, `GET /api/quantum/patterns`, `GET /api/quantum/hypotheses` (`quantum.read`)
- `GET /api/research/strategies`, `GET /api/research/backtests`, `GET /api/research/profiles`, `GET /api/research/labs`, `GET /api/research/jobs`, `GET /api/research/risk/{symbol}` (`research.read`)
- `POST /api/research/backtests`, `POST /api/research/profiles`, `POST /api/research/labs/{name}/run` (`research.operate`)
- `GET /api/validation/summary`, `GET /api/validation/runs`, `GET /api/validation/runs/{id}`, `GET /api/system/divisions` (`system.read`)
- `POST /api/validation/run`, `POST /api/validation/jobs/{name}/cancel` (`system.operate`) — enqueue only, never execute inline
- `GET /api/intelligence/summary`, `/tasks`, `/evaluations`, `/champions`, `/drift`, `/champions/{division}/{symbol}` (`intelligence.read`)
- `POST /api/intelligence/survey`, `POST /api/intelligence/evaluate` (`intelligence.operate`) — enqueue only
- `GET /api/governance/state`, `/incidents`, `/authorizations` (`governance.read`)
- `POST /api/governance/incidents`, `/incidents/{id}/acknowledge`, `/incidents/{id}/resolve`, `/emergency-stop`, `/mode` (`governance.operate`)
- `POST /api/governance/authorizations`, `DELETE /api/governance/authorizations/{id}` (`admin.users`)
- `GET /api/healthz`
- `GET /api/system/health` (public), `GET /api/system/architecture`, `GET /api/system/integrations` (`system.read`), `POST /api/system/integrations/{provider}/probe` (`system.operate`), `POST /api/system/mother-brain/evaluate` (`trade.read`), `GET /api/system/audit-events` (`audit.read`)

## Tests and quality gates

```sh
cd backend
../.venv/bin/python -m unittest discover -s tests -v   # unit, integration and migration tests
../.venv/bin/ruff check app tests && ../.venv/bin/mypy app
../.venv/bin/bandit -r app -ll -q && ../.venv/bin/pip-audit -r requirements.txt

cd ../frontend
npm run lint && npm run build && npm test
```

CI runs all of the above, then builds the Docker stack, asserts `/api/healthz`, the OpenAPI routes, the schema revision, the disabled live-trading flag and the security headers, and runs the worker once (`--seed-validation`) to prove a job is claimed, executed and recorded inside the stack. Performance baselines are recorded in `docs/operations/PERFORMANCE_BASELINE.md` and reproducible with `backend/scripts/benchmark.py`.

## Architecture and security documentation

- `docs/architecture/CURRENT_SYSTEM_AUDIT.md`, `TARGET_ARCHITECTURE.md`, `TECHNICAL_DEBT.md`, `EXISTING_FEATURE_INVENTORY.md`
- `docs/architecture/MARKET_DIVISIONS.md`, `MOTHER_BRAIN_CONTRACT.md`, `RISK_GUARDIAN_CONTRACT.md`
- `docs/security/SECURITY_ARCHITECTURE.md`, `docs/security/THREAT_MODEL.md`
- `docs/integrations/INTEGRATION_REGISTRY.md`, `docs/integrations/51ULTRON_MCP.md`
- `docs/operations/DEPLOYMENT.md`, `DISASTER_RECOVERY.md`, `PERFORMANCE_BASELINE.md`, `WORKER.md`
- `docs/quantum/QUANTUM_ARCHITECTURE.md`, `QUANTUM_VERIFICATION.md`, `QUANTUM_BENCHMARKS.md`
- `docs/architecture/RESEARCH_AND_VALIDATION.md`, `HYBRID_QUANTUM.md`, `INSTITUTIONAL_VALIDATION.md`, `AUTONOMOUS_OPERATIONS.md`
- `docs/architecture/BLOCKER_REGISTER.md` (what is not true yet, with evidence)
- `docs/operations/EVIDENCE_INTEGRITY.md` (status register), `docs/integrations/DERIV_CONNECTIVITY.md` (measured provider state)
- `docs/research/RESEARCH_CENTER.md`
- `docs/testing/TEST_STRATEGY.md`, `docs/roadmap/PHASE_2_TO_5.md`

## Phase status (honest summary)

Implemented and tested: security foundation, RBAC, audit, migrations, division
contracts, Risk Guardian, advisory Mother Brain, integration registry, system API
and the system status panel; the Phase 3 quantum research layer, its migration,
API, tests and the research panel; and the Phase 4 validation layer (series,
metrics, strategies, six-part backtest, behaviour profiles, risk measurement,
lab jobs, hybrid routing, research API and the validation panel).

Phase 4C/4D adds the worker, dataset versioning, deterministic replay, the risk
scenario suite, the security check suite and the validation centre. Current
recorded result on a clean database: risk scenarios 24 total, 20 passed, 0
failed, 4 blocked (they need an execution gateway); security checks 11 total, 9
passed, 0 failed, 2 unverified (external tools); quantum scaling 4 sizes on the
simulator with no hardware.

Phase 5 adds the autonomous background layer: a priority-aware worker with leases
and history retention, a research director that queues only justified work
(data gaps, evaluations, drift checks), champion/challenger promotion behind six
evidence gates, drift monitoring that opens incidents, governance objects
(incidents, flags, emergency stop, time-boxed authorizations) and execution modes
where `live` stays locked unless the configuration flag, an unexpired
authorization and Risk Guardian approval all agree. See
`docs/architecture/AUTONOMOUS_OPERATIONS.md` for the acceptance matrix.

Evidence integrity (latest): Deriv is **DISCONNECTED**. Probes against
`ws.derivws.com` and `ws.binaryws.com` return HTTP 520 from the Cloudflare edge
(TCP and TLS succeed), so no market data has been collected, `datasets` and
`market_behaviour_profiles` are empty, and the Phase 4 validation machinery is
**tested but not yet validated against real data**. The platform records that
error, opens one critical incident and stops re-queueing redundant backfills
until a probe returns `connected`. Read `docs/architecture/BLOCKER_REGISTER.md`
before describing any trading capability as working.

Implemented but not enforced: MFA (schema and helpers only).

Not implemented: any broker other than Deriv, the execution gateway (which is why
four risk scenarios stay `blocked`), parameter learning or a model registry, alert
delivery, agent-to-agent coordination, tick history storage, the institutional
frontend router, and quantum hardware. Every hardware provider reports
`unavailable` and `hardware` is `unknown`; all quantum results in this build come
from a classical simulation of a quantum circuit.

Research timings, measured on this machine: a 500-bar behaviour profile takes
1.8 ms and a full six-part backtest 7.8 ms (medians of five runs). Quantum
numbers, measured on this machine, are in
`docs/quantum/QUANTUM_BENCHMARKS.md`. They show QAOA matching the classical
optimum on small problems while being 500x to 1000x slower than exhaustive
search. No quantum advantage is claimed.
