# AGENTS.md

Repository-specific knowledge for agents working on Deriv4 (MWASA AI / ESMH.TRADE).
Phase 1 delivered the institutional foundation, Phase 2 the classical AI layer,
Phase 3 the quantum research layer, Phase 4 the research lab and validation
layer, Phase 4C/4D the background worker, dataset versioning, institutional
validation suite and the validation centre, and Phase 5 the autonomous background
layer (research director, champion/challenger, drift, governance and execution
modes).

## Layout

- `backend/app` — FastAPI application. Entry point `app/main.py`.
- `backend/app/security` — passwords, token crypto, JWT, RBAC, audit, rate limit, headers, MFA.
- `backend/app/markets` — division contracts, registry, Deriv division adapters.
- `backend/app/orchestration` — `risk_guardian.py` (leaf module) and `mother_brain.py`.
- `backend/app/integrations` — provider adapters, the integration registry, and
  `connectivity.py` (the single record of provider state that gates research).
- `backend/app/quantum` — Phase 3 research layer: `contracts`, `simulator`,
  `providers`, `qml`, `optimization`, `patterns`, `research`. Pure numpy; no
  order path, no hardware in this build. Phase 4 added `hybrid.py` (execution
  planning).
- `backend/app/research` — Phase 4 validation layer: `series`, `metrics`,
  `strategies`, `backtest`, `datafeed`, `scheduler`. No order path.
- `backend/app/backtesting/` — the strategy validation department layered over
  `app/research` (it never runs its own engine): `gates` (ordered acceptance
  ladder, always `execution_permitted=false`), `multiple_testing` (deflated
  Sharpe, PBO via CSCV), `regimes` (window-level regime split), `weaknesses`
  (measured findings), `improvements` (champion vs candidate, regressions
  rejected), `coverage` (which instrument is tested, per division),
  `department` (18 logical roles with honest capabilities), and the evidence
  layer that answers what used to be asked of the caller: `provenance` (engine
  version + series fingerprint, checked by `GET /records/{id}/reproduce`),
  `benchmark` (buy-and-hold stored beside every result), `demo` (FIFO-matched
  fills instead of typed demo numbers), `portfolio` (correlation and combined
  drawdown across symbols) and `campaign` (plan + run every cell an ingested
  dataset supports; job kind `backtest.campaign`). `app/api/backtesting.py`
  exposes it (`research.read` / `research.operate`); team `backtesting.department`
  in HMACA. See `docs/architecture/BACKTESTING_DEPARTMENT.md`.
- `backend/app/markets/behaviour.py` — MBPI profiles (regime, volatility,
  autocorrelation, motifs, sessions, strategy compatibility).
- `backend/app/orchestration/risk_metrics.py` — VaR/CVaR/drawdown/concentration
  measurement; feeds optional Guardian limits.
- `backend/app/api/system.py` — system health, architecture, integrations, Mother Brain, audit.
- `backend/app/api/quantum.py` — research API (`quantum.read` / `quantum.operate`).
- `backend/app/api/research.py` — validation API (`research.read` / `research.operate`).
- `backend/app/workers/` — `runtime.py` (queue, claims, retries, dead letter,
  heartbeat), `handlers.py` (job kinds) and `recovery.py` (supervised repairs:
  `assess` writes nothing, `apply` runs only the three allowlisted queue repairs
  and audits each one; `FORBIDDEN` names the money-moving actions it refuses).
  `backend/scripts/worker.py` is the CLI.
- `backend/app/platforms/` — platform selection and instrument identity:
  `contracts.py` (`InstrumentKind`, `InstrumentSpec` whose unset fields are
  unknown rather than typical, `validate_spec` semantics), `crypto.py` (spot,
  perpetual, dated future and option as four instruments, derivatives
  DATA_REQUIRED), `weltrade.py` (selectable, zero symbols asserted, SyntX kept
  distinct from Deriv synthetics) and `selection.py` (platform state read from
  the integration registry; eligibility from datasets and backtest records;
  `execution_permitted` always False). Exposed at `/api/platforms`. See
  `docs/integrations/WELTRADE.md` and `docs/architecture/CRYPTO_INSTRUMENTS.md`.
- `backend/app/capabilities/` — the skill registry and its activation gate:
  `contracts.py` (the fourteen operational states, scopes, the `Skill` contract),
  `registry.py` (fourteen skills, each naming a module and a test) and
  `activation.py` (per-market state from evidence; `ACTIVE` only from a recorded
  approval row; refusals for self-approval, incompatible markets, missing
  evidence, `DATA_REQUIRED` skills and live scope). Exposed at
  `/api/capabilities`. See `docs/architecture/CAPABILITY_ACTIVATION.md`.
- `backend/app/hmaca/` — the hierarchy registry: `teams.py` (one team per
  department with code, plus `ABSENT_DEPARTMENTS`), `probes.py` (executable
  claims), `discovery.py` (status from probes), `capability.py` (the seventeen
  directive fields per team, each labelled measured or declared). Exposed at
  `/api/hmaca/{teams,capabilities,recovery/*,delegate}`. See
  `docs/architecture/HMACA.md` and `docs/architecture/HMACA_AUDIT.md`.
- `backend/app/data/datasets.py` — ingestion, quality report, content hash,
  version lineage, freshness gate.
- `backend/app/validation/` — `replay.py`, `risk_scenarios.py`, `security_checks.py`.
- `backend/app/security/redaction.py` — shared credential redactor.
- `backend/app/markets/readiness.py` — division readiness from evidence.
- `backend/app/markets/quotes.py` — quote timestamp integrity: `assess()` (eight
  statuses) and `QuoteLedger` (provider time/sequence regressions). Used by
  `app/execution/evidence.py`; the verdict is stored on every order.
- `backend/app/news/` — news and event intelligence: `contracts`, `classify`,
  `impact`, `sources`, `pipeline` (pure) and `store` (the only place an
  `EventRecord` meets the database). Deterministic; no adapter fetches anything.
  `app/api/news.py` exposes it. See `docs/intelligence/NEWS_EVENT_INTELLIGENCE.md`.
- `backend/app/capital/` — `tiers`, `sessions`, `feasibility`, `suitability`,
  `checklist`: capital planning and the pre-trade rules. Advisory only — the
  Risk Guardian remains the gate. `app/api/capital.py` exposes it; the dashboard
  panel is `CapitalPanel.tsx`. See `docs/intelligence/CAPITAL_AND_SESSIONS.md`.
- `backend/app/provenance/` — one contract for non-price measurements (`contracts`),
  per-category freshness (`freshness`), refusal-only validation (`quality`),
  capability matrix (`capabilities`), and the three research refusals
  (`readiness`). `app/api/provenance.py`; table `data_observations` (0014).
  Macro/options/order flow are DATA_REQUIRED: no provider is configured.
  See `docs/data/DATA_PROVENANCE.md`.
- `backend/app/observability/latency.py` — bounded recorder, nearest-rank
  percentiles, `GET /api/system/latency` (this process only). Baseline in
  `docs/operations/LATENCY_BASELINE.md`; benchmark in `scripts/benchmark_latency.py`.
- `backend/app/schedule/` — weekly rest cycle: `policy` (Friday 18:00 EAT shutdown,
  Saturday 18:00 restart), `cycle` (phase from the clock, never cached), `plan`
  (shutdown assessment using the real execution gate). `app/api/schedule.py`.
  Position horizon lives on `positions.horizon`; `unclassified` is never closed.
  See `docs/operations/WEEKLY_CYCLE.md`.
- `backend/app/alerts/` — alert delivery (MW-007): `contracts`, `channels`
  (local sink, webhook), `policy` (cooldown, retry budget, severity routing),
  `service` (the `alert_deliveries` writer), `sources` (health, incidents,
  security, material events) and `sweep` (collect → deliver → escalate).
  `app/api/alerts.py` exposes it. Jobs `alerts.sweep` and `news.retention`.
  See `docs/operations/ALERTS.md`.
- `backend/app/api/validation.py` — validation centre API (`system.read` / `system.operate`).
- `backend/app/intelligence/` — Phase 5: `director.py` (survey and dispatch,
  gated on recorded provider connectivity), `champion.py` (six evidence gates,
  promotion, demotion and `strategy_champion_events` history), `drift.py`
  (champion monitoring).
- `backend/app/governance/` — `incidents.py`: incidents, `system_flags`,
  emergency stop. `backend/app/execution/modes.py` is the only execution gate.
- `backend/app/api/intelligence.py`, `backend/app/api/governance.py` — Phase 5 APIs.
- `backend/migrations` — Alembic (`0001_baseline`, `0002_platform_foundation`,
  `0003_quantum_research`, `0004_research_indexes`, `0005_validation_records`,
  `0006_autonomous_operations`, `0007_champion_history`, `0008_execution_gateway`,
  `0009_execution_sizing_evidence`, `0010_super_agent`, `0011_market_events`,
  `0012_alert_deliveries`).
  The current head is
  asserted in `tests/test_migrations.py`, `tests/test_api_system.py` and
  `.github/workflows/ci.yml`; bump all three when adding a migration.
- `backend/tests` — `unittest`; `support.py` must be imported before `app.*`.
- `frontend/src` — React + TypeScript. `SystemPanel.tsx` (Phase 1),
  `ResearchPanel.tsx` (Phase 3), `ValidationPanel.tsx` (Phase 4),
  `OperationsPanel.tsx` (Phase 4C/4D), `IntelligencePanel.tsx` (Phase 5),
  `ExecutionPanel.tsx` (B5, read-only).
- `docs/` — architecture, security, integrations, operations, testing, roadmap,
  `quantum/` and `research/`.

## Commands

```bash
# backend (use the repo venv)
cd backend
../.venv/bin/python -m unittest discover -s tests -v
../.venv/bin/ruff check app tests && ../.venv/bin/ruff format --check app tests
../.venv/bin/mypy app   # CI pins mypy>=1.11,<2; check with that range, not a 2.x install
../.venv/bin/bandit -r app -ll -q
../.venv/bin/pip-audit -r requirements.txt
../.venv/bin/python scripts/benchmark.py
../.venv/bin/python scripts/quantum_benchmark.py

# frontend
cd frontend
npm run lint && npm run build && npm test

# real data: ingest a licence-checked parquet, then run the campaign over it
cd backend
PYTHONPATH=. ../.venv/bin/python scripts/ingest_parquet.py /tmp/fx/EURUSD_D1.parquet \
  --source hf_yllvar_fx --symbol EURUSD --division forex --timeframe D1 \
  --interval 86400 --holidays --tail-bars 5000
PYTHONPATH=. ../.venv/bin/python scripts/run_campaign.py --plan-only
PYTHONPATH=. ../.venv/bin/python scripts/run_campaign.py --seed 0
PYTHONPATH=. ../.venv/bin/python scripts/run_campaign.py --reproduce 1

# worker (one pass, validation jobs only)
cd backend && ../.venv/bin/python scripts/worker.py --once --seed-validation

# stack
docker compose build && docker compose up -d
```

## Real data

- Forex is `TESTED`: EURUSD, GBPUSD and USDJPY at D1 came from `hf_yllvar_fx`
  (CC-BY-4.0) and produced 12 stored backtest records. Evidence, hashes and
  reproduction results are in `docs/architecture/REAL_DATA_CAMPAIGN_EVIDENCE.md`.
- The relational research store refuses a dataset version above 5,000 bars
  (`MAX_STORED_BARS`). Longer history needs a time-series store; do not raise the
  cap to make a file fit.
- `scripts/ingest_parquet.py --tail-bars N` writes a derived file and records the
  derivation in the version's lineage. The raw file is never modified, and no
  candle is ever filled to close a gap.
- `CostModel.funding_bps=None` means funding is *not modelled*, not zero, and every
  report prints `costs.funding_modelled`. Never set funding on spot equity, cash
  forex or cash indices: it would invent a cost that does not exist.
- Stage 4 harness: `app/validation/capability.py`. It fails any component that does
  not beat the majority-class baseline, and synthetic ground truth yields
  `harness_only`, never `verified`. Never tune a component to win its own benchmark.
- Stage 7: `app/learning/` holds splits, features, a deterministic trainer and a
  promotion gate. A model cannot skip a stage, review itself, or deploy without an
  approval and a rollback target. No model is trained on market data or deployed.
- Observed funding lives in `app/research/funding.py`. A `FundingSeries` and a
  constant `funding_bps` cannot both be set; a series needs timestamped bars; an
  incomplete series caps a report below `validated`. Every series in the repo is a
  SYNTHETIC test fixture — no provider is registered, because OKX terms are
  unreviewed (`docs/integrations/OKX_FUNDING_SOURCE_REVIEW.md`).
- Weltrade: no public trading API is documented. The only supported route is an
  MT5 terminal on a Windows-capable host with an authorised account; see
  `docs/integrations/WELTRADE_API_INVESTIGATION.md`.

## Study harness and taught claims (2026-12-21)

- `app/research/study.py` answers three questions in one report: do strategies have
  out-of-sample skill, does the data track carry information, and how does capital size
  change the answer. Two entry points: `run_study(StudyRequest)` fetches a registered
  archive file, `run_study_on_series(request, series, provenance)` studies a series a
  live provider already produced. Both share one code path from `evaluate` onwards, so
  archive and live results are comparable.
- Every report carries `Provenance` (source id, provider, licence, URL, SHA-256, fetch
  time) and a `failures` list. A report without provenance is not a study.
- `data_track.informative` requires log loss to beat `ln 2` as well as accuracy to beat
  the base rate. Accuracy alone flatters a confident, wrong model; the crypto study is
  the example (accuracy 0.5066 vs base 0.4699, log loss 0.6936 vs 0.6931 → not
  informative).
- `capital_curve` is size-invariant by construction because costs are proportional. It
  states that, and it reports `executable` only when a `min_notional` was supplied.
  Market impact is **not** modelled (no traded volume in the bars).
- `app/data/archive.py` enforces three gates before a byte is used: the source must be
  registered, its licence must permit `Usage.RESEARCH`, and the URL must be https
  (loopback allowed so tests can use a local server). It records size and SHA-256, and
  refuses empty files and bodies over `MAX_BYTES`.
- `app/research/claims.py`: a taught rule enters as a `Claim` with a non-blank
  `taught_by`, compiles through `spec()` (which rejects unknown parameters immediately),
  and only a `VALIDATED` walk-forward verdict makes it activatable. `COMMON_CLAIMS` is
  a catalogue of hypotheses, not a strategy list; the generalist reports every entry as
  `UNVALIDATED`.
- Evidence: `docs/research/REAL_DATA_STUDY.md` (measured numbers, both markets, and a
  "what it fails at" section) and `docs/research/TAUGHT_SKILLS.md`.
- Reproduce: `PYTHONPATH=. ../.venv/bin/python /tmp/run_study.py` (FX, ~105 s) and
  `/tmp/run_crypto.py` (crypto, ~8 s). Both are offline jobs, not request handlers.
- `research.evidence_surface` is a registered capability and a read-only generalist
  step. It maps sources and claims; it never reports a study result it did not run.

## Multi-venue market data and micro-capital arithmetic (2026-12-21)

- `app/integrations/public_market.py` reads public candles from 17 exchanges through one
  parser. The row shape of each venue is **data** in `VENUES` (`RowMap`: index or key per
  field plus the timestamp unit), because the venues disagree: KuCoin returns close
  before high, Gate.io puts the open at index 5, Coinbase returns low before high,
  Bitfinex returns close at index 2, and Poloniex puts the timestamp at index 9. A parser
  written from Binance's shape inverts prices on six of them without failing.
- Every candle is validated before it is returned (positive prices, high ≥ max(open,
  close), low ≤ min(open, close), non-negative volume, monotonic timestamps). A payload of
  four or more rows where most rows fail is refused rather than half-returned.
- `tests/test_public_market.py` pins each venue's shape with a row captured from the venue
  itself, so an upstream reordering fails a test instead of corrupting a report.
- Reachability is recorded, never assumed. Binance answers **451** and Bybit **403** from
  this host (regional blocks); LBank's `kline.do` answers `10003` while `ticker.do`
  succeeds. Those venues are `UNVERIFIED` with the status in the descriptor, and
  `binance_vision` (the official public data mirror) is used for Binance data.
- No venue adapter holds a credential or an order path. `order_execution` is
  `UNAVAILABLE` on all 20 crypto connectors, so crypto coverage stays `live_ready=False`
  with 20 connectors and 0 verified order venues. Reading a price is not permission to
  send an order.
- `app/execution/micro.py` answers the small-account question with arithmetic:
  `capital_required(rules, price)` is the smallest capital that clears the venue floor
  with costs included (rounded **up**), and `plan_micro_trade` sizes the largest order a
  capital can send or explains why it cannot. Below a 5 USDT minimum notional a $1 account
  cannot send anything, and the plan says so.
- `MICRO_REFERENCE_RULES` carries Binance, Coinbase and Kraken floors, each with a
  `source` string. They are inputs, not claims: re-read them from the venue's exchange
  information before trading.
- `app/data/multisymbol.py` extracts one symbol from a multi-symbol parquet file into
  standard `time, open, high, low, close, volume` columns and reports a SHA-256. A hidden
  filter inside the loader would be a filter nobody checks, so extraction is explicit.
- Capabilities `market.venue_matrix` and `execution.micro_feasibility` are registered and
  are read-only generalist steps; the connectivity and edge intents now lead with them.
- Evidence: `docs/integrations/MULTI_VENUE_MARKET_DATA.md` (venue table with the status
  each one actually returned) and `docs/research/STOCKS_AND_MICRO_CAPITAL.md` (the
  MIT-licensed stocks study and the capital ladder).

## Chart reading, Deriv transports and schema conformance (2026-12-21)

- `app/markets/chart_reading.py` reads a chart instead of describing one. Thirteen metrics
  from OHLC (Kaufman efficiency ratio, R², ATR-normalised slope, ATR%, volatility
  percentile, range expansion, swing structure, body ratio, two wick shares, momentum
  decay, support and resistance), then a named environment from an explicit table:
  `trending_up`, `trending_down`, `breakout_expansion`, `ranging_quiet`,
  `ranging_volatile`, `exhaustion`, `indeterminate`. Every label carries `agreeing`,
  `conflicting`, `confidence`, `reason` and `invalidation`; a label without its evidence
  is not produced, and disagreement yields `indeterminate` rather than a forced answer.
- It **extends** MBPI rather than duplicating it: `build_profile` describes an instrument
  over its history from closes, `read_chart` describes the current window from full OHLC,
  and the read cross-checks the profile's regime, reporting disagreement and lowering
  confidence. `PLAYBOOK` maps each environment to the families it suits and avoids, so the
  system routes strategies by measured environment instead of by preference.
- Volume is optional and never invented: Deriv candles carry none, so `volume_trend` is
  `None` and the note says why.
- `app/deriv_requests.py` builds every Deriv payload as data, and
  `tests/test_deriv_schemas.py` validates them against the seven JSON Schemas Deriv
  served (`backend/tests/fixtures/deriv_schemas/`). The granularity enum is enforced
  before a socket opens, because Deriv answers a generic `InputValidationFailed` for a
  bad interval. The tests also assert the schemas *reject* bad payloads — a conformance
  test that only passes proves nothing.
- `DerivConnection.candles(symbol, granularity, count)` requests `style: candles` and
  returns a validated `CandleSeries`, so Deriv bars take the same path as every other
  source. Deriv returns `[epoch, open, high, low, close]` with no volume.
- Measured on 2026-12-21: `wss://ws.derivws.com` answered **HTTP 530** (Cloudflare origin
  error) while `GET https://api.derivws.com/trading/v1/options/accounts` answered **401
  Missing authorization header**. `app/integrations/deriv_rest.py` classifies exactly:
  401/403 → `CONFIGURATION_REQUIRED`, 200 → `CONNECTED_READ_ONLY`, 429 → `RESTRICTED`,
  5xx → `UNAVAILABLE`, no answer → `DISCONNECTED`. A 401 is evidence of a live endpoint,
  never of a connection.
- Paths that answered 404 are recorded in `MISSING_PATHS` instead of being guessed, and
  `DerivRestClient.order_path()` returns `implemented: False` with the reason. Inventing a
  plausible order path is how a client looks implemented while every call fails.
- Evidence: `docs/integrations/DERIV.md` and `docs/analysis/CHART_READING.md`.

## Frontend and agent audits (2026-12-21)

- `docs/ui/BUTTON_AUDIT.md`: 37 buttons, 30 with `onClick`, 7 form submits, 0 dead.
  `Dashboard.tsx` had no test file; `frontend/src/Dashboard.test.tsx` now covers
  connect/disconnect/demo-cycle/trade/limits/notice with `fetch` stubbed at the network
  boundary.
- `docs/architecture/AGENT_SYSTEM_AUDIT.md`: the agent layer is 253 tests across 16
  files; the veto, operator, live-block and supervisor invariants are named there.
  Composition is tested for the guard rails, not for a filled contract on a live venue.

## Conventions and invariants

- `app.config.Settings` is instantiated at import time; tests must set env before
  importing `app.*` (see `tests/support.py`).
- `app/health.py` holds `AdapterHealth` to avoid a circular import between
  `app.markets` and `app.integrations`. Import it from there, not from
  `app.markets.contracts` (which only re-exports it).
- `risk_guardian.py` must stay a leaf module (only `app.enums`).
- `BrainDecision` refuses to construct an executing decision under a veto
  (`RiskOverrideError`). Never weaken this.
- Live orders: `LIVE_TRADING_ENABLED` defaults to false and `POST /api/trades`
  returns 403 for live accounts while false. Agents never submit live orders.
- Capability labels are honest: only mark `VERIFIED` after exercising the real
  provider. Non-Deriv providers must report `UNAVAILABLE`.
- Health is derived, never asserted: `/api/system/health` marks each component
  `required` or optional, and an `unknown` required component degrades the
  overall status. Do not add a green placeholder.
- `/api/system/architecture` limitations are computed from the division registry,
  the venue router and the quantum registry. Never reintroduce a hand-written
  capability list; `tests/test_api_system.py` asserts the two agree.
- Risk scenarios RS-12…RS-15 drive the real gateway against the deterministic
  simulator on a throwaway in-memory database, so a validation job never writes
  to the caller's data and the evidence says `simulation_only`.
- Never fabricate balances, trades, P&L or connection status.
- Quote integrity is enforced in `app/markets/quotes.py`. A strict-mode order
  needs `quote.status == fresh`; source, instrument, clock skew and feed ordering
  are checked as well as age. Do not re-introduce an age-only check.
- Event intelligence can only hold or dampen a decision: `NewsAssessment.hold`
  turns TRADE into WAIT and `dampener` multiplies strategy confidence by
  `(1 - dampener)`. Nothing in `app/news` may raise confidence or size, and the
  research boost is applied after dampening. `PipelineStage.NEWS` must stay
  between INTELLIGENCE and STRATEGY.
- A news source is `connected` only when an adapter is authenticated. The
  registry reports `credentials_missing`/`unavailable`; never flip a state to
  make the dashboard look complete.
- Events live in `market_events`, keyed by the fingerprint-derived `event_id`.
  `store.record_event` is the only writer: a duplicate keeps its identity and is
  replaced only by an equal or stronger interpretation. Assessment reads rows
  through `store.recent`, which dates an event by event time, then publication,
  then retrieval — the same precedence the monitor uses.
- `.gitleaks.toml` allowlists test fixtures only. Never add an application path
  or a real secret pattern to it.
- SQLite is used for tests only; migrations must stay portable to PostgreSQL.
- `models.py` uses `mapped_column`; the `role_permissions` `Table` needs
  `Column(...)` (a `MappedColumn` breaks SQLAlchemy).
- Quantum honesty: `RunProvenance.is_hardware` comes from the provider kind, never
  from a caller flag. A hardware provider that is not reachable raises; it never
  returns an optimistic default. `hardware` stays `unknown` until a real backend
  answers a job. Do not add a config switch that claims hardware.
- The Mother Brain `RESEARCH` stage only accepts `validated` evidence, adds at
  most `0.10` confidence, and runs before the risk gate. Never move research
  after risk and never let evidence satisfy a risk veto.
- Quantum results are `experimental` until an independent re-run validates them;
  a discovery is not a trading signal.
- New quantum tables live in migration `0003`; update `QUANTUM_TABLES` in
  `tests/test_migrations.py` if you add one.
- Frontend tests rely on `src/test-setup.ts` calling `cleanup()` after each test.
  Keep it, otherwise duplicate-text queries fail.
- A `PriceSeries` must carry a `source` label. Never relabel fixture data as a
  feed; tests use `test.*` labels.
- A backtest status is derived from the six checks in `backtest.evaluate`, never
  asserted by a caller. `validated` requires every check to pass.
- `research` endpoints must answer `409` with the adapter's reason when no series
  is available. Never substitute synthetic prices.
- Behaviour profiles are versioned: persist a new row and close the previous one
  with `valid_to`; do not overwrite.
- `RiskLimits` optional fields default to `None` (not configured). Keep that
  default so the Guardian behaves exactly as in Phase 1 until limits are set.
- Hybrid quantum routing: a classical fallback is opt-in, recorded as
  `kind=classical` with `classical_fallback=1.0`, and never labelled quantum or
  hardware.
- Migration `0004` only adds indexes. If you add tables, update
  `tests/test_migrations.py` sets and bump the schema revision assertion in
  `tests/test_api_system.py` and `.github/workflows/ci.yml` (currently `0006`).
- The worker is the only place scheduled work executes. API routes enqueue;
  they never run a job inline. Do not add an execution adapter import to
  `app/workers/handlers.py` or to anything under `app/validation/`.
- A finished job must stay claimable (`CLAIMABLE_STATUSES` in
  `app/workers/runtime.py`). Removing `succeeded`/`skipped` silently stops every
  cadence after its first run; the regression test is
  `test_scheduled_job_runs_again_on_its_next_cadence`.
- Job errors are redacted before storage. Keep `redact()` in `_finish`.
- Execution modes: `research` is the default and the only safe default. Live
  routing needs `LIVE_TRADING_ENABLED=true` **and** an unexpired
  `execution_authorizations` row **and** `risk_approved` **and** a clear
  emergency stop. Never weaken one of those four checks to make a test pass; the
  regression tests are in `tests/test_execution_modes.py`.
- A champion is a research designation. `promote_if_eligible` must never write an
  authorization, a mode or an order, and every API response keeps
  `live_eligible: false`.
- The director queues work; it never runs it. New intents must be justified by a
  recorded fact (readiness, dataset age, champion presence), and a division with
  no adapter must produce no task.
- Incidents are keyed and idempotent: raising the same key updates the open row
  and keeps the last five observations in `detail.history`.
- Validation statuses are earned: `passed` means exercised, `blocked` means the
  component does not exist, `unverified` means the tool is missing. Never fold
  blocked or unverified into passed to make a suite green.
- `MAX_REPLAY_BARS` (2000) and `MAX_STORED_BARS` (5000) are deliberate caps. Do
  not raise them to make a large dataset "work"; see `TECHNICAL_DEBT.md`.
- Readiness comes from adapter + dataset evidence (`app/markets/readiness.py`).
  Do not let configuration alone mark a division `verified`.
- The `worker` compose service must keep `LIVE_TRADING_ENABLED=false` and never
  mount broker credentials.

- Coinbase is public market data only (`app/integrations/coinbase.py`). It has no
  key, no account and no order path; `order_execution` and `private_account` are
  UNAVAILABLE in its descriptor and must stay that way. Ticks come from
  `/trades`, never from candle closes. A provider gap is reported, never filled.
- `datasets.ingest(series, candles=...)` hashes all six OHLCV fields. Do not
  "simplify" it back to closes: two versions with the same closes and different
  highs would then collide.
- Live-provider evidence is generated, not written by hand:
  `cd backend && PYTHONPATH=. ../.venv/bin/python scripts/coinbase_evidence.py --count 900 --fresh`
  writes `/tmp/coinbase-evidence.json` and exits non-zero on any failed step.
  Copy the numbers from that artifact into `docs/integrations/COINBASE.md`.
- The Coinbase test suite runs against local HTTP and WebSocket servers
  (`tests/test_coinbase_adapter.py`). Keep it offline; a test that needs the
  public internet will flake in CI.
- Deriv is still down (B1). Re-check it with
  `cd backend && PYTHONPATH=. ../.venv/bin/python scripts/deriv_probe_evidence.py`,
  which records DNS/TCP/TLS/HTTP and the adapter result in one JSON artifact.
  Never close B1 on anything but `state: "connected"` plus a stored dataset.

## Quant library and capability registry

- `app/quant/indicators.py` returns full-length, NaN-padded arrays and a
  `NamedTuple` for every multi-line indicator. The Ichimoku lagging span is
  deliberately not returned: it is future price.
- `docs/quant/CAPABILITY_REGISTRY.md` is generated. After changing
  `app/quant/registry.py` run
  `cd backend && PYTHONPATH=. ../.venv/bin/python scripts/generate_capability_registry.py`;
  `tests/test_quant_registry.py` fails when the document is stale.
- `app/research/sweep.py` searches fast/slow windows with the full proof gate. It
  reports the distribution, the in-sample rank of the winner and the
  multiple-testing caveats. It never returns "profitable"; do not present its
  best candidate as a strategy.
- A capability is `implemented` only when the entry names a module and a test that
  asserts numbers. Adding a function without a test is not a capability.
- Every indicator is in `LookaheadTests`, which recomputes all of them after a
  violent last bar and asserts that no earlier value moved. Keep a new indicator
  in that table, or it has no no-lookahead guarantee.
- ADX follows Wilder's convention: true range starts at the first bar that has a
  previous close, so `+DI`/`-DI` first appear at bar `window` and `ADX` at
  `2*window - 1`. `test_adx_starts_at_the_conventional_bar` pins it. A
  reference implementation that seeds differently will disagree; check the seed
  before calling the library wrong.
- `SystemPanel` says "adapter present" for a registered execution adapter, never
  "Available": an adapter is not a verified order path. Keep that wording.
- `docs/architecture/PR5_MERGE_READINESS_AUDIT.md` is the merge-readiness record.
  Do not restate a test count in prose; record it there with its commit.

## LLM router

- `app/llm/` is the only place a language model is called from. No division gets its
  own client, retry policy or key.
- Availability is evidence, not configuration. A provider is `available` only after a
  request to it succeeded inside the health TTL; a key on its own yields `unverified`.
  `GET /api/system/llm` reports that, and reports a credential as `set` or `null`.
- `LLM_PROVIDERS` names the environment variable holding each credential
  (`api_key_env`); the secret itself never appears in configuration, a repr, a log or
  an audit record. `tests/test_llm_router.py::SecretHandlingTests` enforces it.
- `app/llm/router.py` never computes arithmetic that must be exact. Prices, sizes and
  risk stay deterministic; the router only reasons.
- The router does not train, fine-tune or deploy anything. Model lifecycle is
  `app/learning/lifecycle.py`, and "configured" is never reported as "trained".
- `tests/test_llm_router.py` runs against a real local HTTP server rather than a mock,
  so a passing test means the request path works. Do not replace it with a stub.
- `llm.routing` is declared `TESTED`, not `VERIFIED`: the code path is proven, but this
  deployment has no provider, so nothing has answered here.

## Per-user venue connections

- `app/accounts/venues.py` holds the venue catalogue and the signed clients. Credentials
  are always passed in per call; no client reads a global token, so one user's key can
  never serve another user's request.
- `app/accounts/connections.py` owns the state machine. A stored key is
  `configured_unverified`, never `connected`; only a successful authenticated call inside
  the 24h window makes it `connected`. `insufficient_permission` is a distinct state from
  `revoked`: the key works, the scope does not.
- `funded_capital()` counts only fresh, verified balances, per asset. Do not add a rate
  conversion to make one number; that needs a source and a timestamp.
- Nothing in `app/accounts/` places an order. Execution keeps its own modes, risk gate and
  per-user grant; do not merge the two authorities.
- Tests run against local HTTP servers that recompute the signature, so a passing test
  proves the request shape, not a call to our own function.

## Scale and the generalist layer

- `app/database.py` sizes the pool for many workers: `pool_recycle`, `pool_timeout`,
  `pool_use_lifo`, and a Postgres `statement_timeout`. The rule is
  `workers × (pool_size + max_overflow) ≤ max_connections`; pick one number, not both.
- A page must cost a constant number of statements. `list_orders` fetches fills and events
  with `IN (...)`, not per row: 21 statements for 10 orders became 3. Do not reintroduce a
  per-row query in a list endpoint.
- Migration `0021` adds the composite indexes behind the per-user pages. When adding a
  "my rows, newest first" query, check `EXPLAIN QUERY PLAN` for a temporary B-tree.
- `app/intelligence/generalist.py` composes read-only capabilities only, from an explicit
  allowlist. It refuses anything else by name, reports a missing source as `empty`, and
  every report carries `agi_claim: false`. Do not turn it into an actor, and do not remove
  the disclaimer to make a demo look better.

## Temperament, edge evidence and connectors

- `app/intelligence/temperament.py` is emotion as a brake. `size_multiplier` is in
  `(0, 1]` by construction, it is applied to `RiskDecision.approved_size`, and the
  gateway refuses new entries (never exits) after three consecutive losses. Do not add
  a path that raises size; a test loops 3000 random inputs to keep it that way.
- `win_streak` lives on `RiskContext` and defaults to 0, so the euphoria rule only fires
  when a caller fills it in. That is a known limitation, recorded in the registry.
- `app/markets/rng.py` measures a series before an edge is claimed. `no_edge_detected`
  is only meaningful because `tests/test_market_rng.py` proves the detector detects an
  injected edge. Deriv synthetics are not edge-eligible: never present a synthetic
  backtest as evidence of future profit, and never suggest martingale.
- `app/markets/connectors.py` calls a division live-ready only with two distinct venues
  holding `VERIFIED_ORDER_SUBMISSION`. Two connectors to one venue fail together. No
  division qualifies today; report that rather than adjusting the bar.

## Provider intelligence and sizing

- `app/integrations/provider_facts.py` is the only place a published provider
  fact lives. Every fact needs a `Source` with a URL and a `checked_at` date, and
  `validate()` runs at import, so a verified fact without a value, a fee written
  as a percentage, or a verified access state without a source fails the suite
  immediately. Adding a provider here does **not** add an adapter.
- An empty instrument list means "not verified". Never render it as
  "unavailable" and never infer a connection from a specification.
- Access probes are origin-dependent. A "restricted location" answer from a US
  egress IP says nothing about the owner's jurisdiction; record the origin
  alongside the result.
- `app/markets/sizing.py` sizes from a risk budget, rounds **down** to the
  provider step and raises `RiskBudgetError` when the minimum order exceeds the
  budget. Never "fix" that by rounding up. It is reached only through
  `app/execution/sizing.py`, which the gateway calls after Hard Risk. Do not call
  it from a strategy or an API handler: that would create a second enforcement
  point.

## Execution gateway (B4)

- `app/execution/gateway.py` is the only path from an intent to a venue. Do not add
  a second submission path; extend the gateway.
- The gateway calls `RiskGuardian` itself and treats the result as final. It never
  accepts a verdict from the caller. `approved_size` is a notional cap: reduce the
  quantity and floor it to the venue step, or refuse. A venue minimum is never met
  by rounding up.
- `app/execution/lifecycle.py` owns the legal edges. A timeout becomes `unknown`,
  never `failed`; only reconciliation, which asked the venue, may resolve it.
  `filled` is unreachable from a state that knows nothing about fills.
- Capability claims are evidence, not intentions. `simulation_only` for the
  in-process simulator, `verified_sandbox_submission` for a provider sandbox,
  `verified_order_submission` for live. A provider without the claim for the
  requested mode must fail with `no_eligible_venue` and a per-provider reason.
- `orders.idempotency_key` is unique and a replay must return the stored order.
  Never "retry" a submission by clearing the key.
- Fills come from the venue. Never write an `Execution` row from an intent, and
  never label a fill `venue_reported` unless the venue reported it.
- `order_events` is append-only. The history is the evidence a state was reached.
- Gateway tests use `tests/test_execution_gateway.py` patterns: a fresh database,
  `default_simulated_venue(now=...)`, and an explicit paper authorization. Paper
  orders need an authorization row; that is by design.
- `app/execution/evidence.py` reads the kill switch, the champion for the
  scope and the quote age from the database. The caller's flags can only tighten
  (`kill_switch` OR, `strategy_approved`/`data_fresh` AND); never let a caller
  clear one, and never read them from the request body.
- `sandbox` and `live` fail closed on evidence; `paper` records the same evidence
  in `orders.evidence` without blocking. Do not "simplify" that into enforcing
  everywhere (paper is where evidence is gathered) or nowhere (that would let an
  unproven strategy look proven).
- Sizing records `sizing_method` and `sizing_detail` on every order. A
  `notional_cap` record means the risk is unknown; never present it as measured.
  `sizing_detail["binding"]` names the constraint that decided the quantity
  (`risk_budget`, `notional_cap` or `requested`) and can differ from `method`.
- `OrderRequestBody` forbids unknown fields and accepts the mode as `mode` or
  `execution_mode`. Do not relax that to `extra="ignore"`: a misspelled mode
  would then trade paper instead of failing.
- `SystemPanel`'s integration table resolves the detailed capability keys
  (`websocket_connection`, `public_market_data`, `tick_history`) because only the
  placeholder descriptors publish `connection`/`market_data`. A component test
  that mocks the summary keys passes against a payload the API never returns.

## Super Agent modes (Phase 6 preparation)

- `app/super_agent/` is a bundling and gating layer over existing services. Never
  add a second Mother Brain, risk engine, execution path or database here; add a
  capability that points at the service that already exists.
- `catalog.py` probes the real code (`_has(module, *attributes)`). A capability
  whose probe fails must report `not_implemented`; do not replace a probe with a
  constant `True` to make a mode look complete.
- Mode state is the weakest state of its capabilities. `market_x100` reports
  `degraded` because portfolio intelligence is partial. That is correct; do not
  "fix" it by marking the capability tested.
- `super_agent_entitlements` has no column that can hold a financial permission.
  Keep it that way. Modes are intelligence rights; `trade.write`/`trade.live` stay
  with roles, the authorization table and the gateway.
- Token levels: 1 standard, 2 market_x100, 3 super_agent. `super_agent_trader`
  needs `opt_in_modes`, so a level cannot silently gain execution visibility.
- Limits are counted from recorded rows (`super_agent_objectives` today,
  `super_agent.bot_review` audit rows in the last hour), never from memory.
- An objective is a plan, not a job. `evidence.executor` is `none`; the owner can
  never approve their own objective (`self_approval`), and approval does not imply
  execution.
- `feasibility.py` reports arithmetic and a verdict. Never add a "probability of
  success" without a measured edge; `risk_of_ruin` stays `None` otherwise.
- `bots.review_bot` reads; it never writes to the bot. Proposals carry
  `requires_authorization`.
- `quantum_claims.py` gates claims: three repetitions, one `spec_hash`, no
  classical result scoring better, and hardware claims need an `available`
  backend. A simulator run can never support a hardware claim.
- `app/security/crypto_inventory.py` is the source of truth for the post-quantum
  statement. The application is **not** quantum-safe; no entry may claim
  `pqc_implemented`/`pqc_verified`/`hybrid_mode` without the tests to back it.
- Request bodies in `api/super_agent.py` use `extra="forbid"`. Do not relax it.

## Environment

- Project venv: `/workspace/project/Deriv4/.venv` (Python 3.13). `fastapi` is not
  installed globally.
- Tests create a per-process SQLite file in `/tmp`; an exported `DATABASE_URL` is
  overridden by `tests/support.py`.
- Alembic CLI works from `backend/` and reads `DATABASE_URL` from the environment.

## Appearance

- Styling goes through semantic tokens. `backend/app/appearance/tokens.py` owns the
  palette and the contrast contract; the stylesheet reads `--color-*` variables and
  must not introduce new hardcoded hex values.
- `applyTheme()` also writes the legacy names (`--bg`, `--panel`, `--lime`, `--muted`)
  because the existing sheet still uses them. That aliasing is the migration path.
- `minimal` + dark is the default, so an untouched install looks exactly as before.
- `tests/test_appearance.py` fails the build if any style in either mode has a text
  contrast ratio below 4.5:1. Do not weaken it to add a pretty palette.
- Appearance is presentation only. It must never change a number, a status or a
  trading decision. See `docs/ui/APPEARANCE_SYSTEM.md`.

## Agent policy and bundle hygiene

- `app/orchestration/agent_policy.py` is the only place an agent's mandate is
  declared. A policy grants tools and datasets; `execution_allowed` is a
  property that returns `False` and there is no field that changes that.
- Every shipped policy has `max_proposal_notional == 0`, so an agent cannot size
  an order: a proposal carrying a notional is refused with `size_not_allowed`.
  Sizing stays in `app/execution/sizing.py` behind Hard Risk.
- A policy that holds `Tool.PROPOSE_ORDER` cannot be built with
  `requires_human_approval=False`; the constructor raises.
- `enforce()` writes an audit event for every verdict
  (`agent.proposal.accepted` / `agent.proposal.refused`). Use it, not `check()`,
  at any boundary where an agent's output enters the pipeline.
- `app/orchestration/agent_runtime.py` is the only loop that runs an agent. It
  calls `enforce()` for every step, stops at the first refusal, never retries a
  refusal, and its reports are constant `executed=False`. New agent work enters
  through `AgentTask`; do not add a second loop or a path that skips `enforce()`.
- `POST /api/agents/tasks` returns `201` with `status: refused` when a step is
  outside the grant. Do not turn that into a 4xx: the refusal code is the signal
  an operator needs.
- `frontend/scripts/check-bundle-secrets.mjs` scans `dist/` after the build
  (`npm run check:bundle`, a CI step). It prints the pattern name and the file,
  never the matched value. Add a pattern when a new provider is added.
- The bundle test lives in `frontend/scripts/*.test.mjs` because `tsconfig.json`
  includes only `src`; `vitest.config.ts` and `eslint.config.js` cover
  `scripts/**` explicitly.

## Historical data: registry, licence gate, parquet reader

- `app/data/sources.py` is the registry of external datasets. Each entry records
  what the provider published on `verified_at` (file count, last modified,
  licence), not what a recommendation claimed. `require_usable(id, purpose)`
  raises `SourceNotPermitted` when the licence forbids the use, and every read
  path calls it first.
- Three purposes: `RESEARCH` (study only), `DECISION` (may inform a paper or live
  order), `REDISTRIBUTION`. A `RESEARCH`-only dataset cannot back a decision, and
  a model trained on one inherits that restriction.
- Today only `hf_yllvar_fx`, `hf_twelvedata_fwm` and `hf_crypto_3ltrashpanda` are
  decision-grade. Syncster, DDZI43, Sepaul, the unlicensed GitHub repos and the
  Deriv synthetics are not; `docs/data/DATA_LICENSING_PROVENANCE.md` says why.
- `app/data/parquet_source.py` streams row groups and refuses a naive timestamp,
  a bar that breaks its own range, a missing column and an all-zero volume column
  labelled as traded. Volume carries a `VolumeKind`: FX files are `tick_count`,
  never traded volume.
- Gap classification needs a calendar: a weekend or a declared holiday explains a
  gap, a hole inside a session does not. Pass `holidays=fixed_holidays(...)` or
  `session_gap_seconds` deliberately; the loose "shorter than three days is fine"
  rule was wrong and was removed.
- `scripts/validate_real_dataset.py` runs the existing protocol over a real file
  and prints the quality report plus each strategy's verdict. It needs
  `DATABASE_URL`, `JWT_SECRET` and `TOKEN_ENCRYPTION_KEY` in the environment
  because importing the engine loads settings.
- `evaluate()` takes `bars_per_year`. Intraday work must pass it (H4 FX = 1512)
  or every Sharpe and Sortino is annualised as if the bars were daily.
- pyarrow is a pinned requirement; it is imported inside the reader so the rest of
  the app does not pay for it at import time.

## Authentication, second factor and administration

- `app/security/totp.py` is the RFC 6238 implementation (stdlib only) and is
  tested against the published vectors. Do not add a TOTP dependency.
- A confirmed factor makes `POST /api/auth/login` return a `challenge` token
  (`typ=mfa`) instead of an access token. `decode_access_token` refuses that
  token, so it opens only `POST /api/auth/mfa/challenge`. Never accept a
  challenge token on a normal route.
- A code is single-use: `mfa_credentials.last_used_step` records the matched step
  and a second use of the same step is refused. Five failures lock the factor for
  fifteen minutes. Tests that need a fresh code must use the next time step.
- Recovery codes are argon2 hashes, shown once, consumed once. Regenerating them
  requires a current TOTP code (not a recovery code) and commits before the route
  writes its audit event, because the audit writer uses its own session and an
  open write transaction would block it.
- Disabling a factor needs the password and a code. An administrator with
  `admin.users` can reset a lost factor; that path is audited as `admin.mfa.reset`
  and drops the account back to password-only sign-in.
- Step-up: `app/security/step_up.py` refuses an action when a confirmed factor
  has not been proven within `STEP_UP_WINDOW_SECONDS` (300). It is called from
  `POST /api/execution/orders` for `mode: "live"` and from
  `PUT /api/admin/users/{id}/roles`. The refusal is `403 step_up_required`,
  audited as `auth.step_up.denied`; `POST /api/auth/mfa/step-up` refreshes the
  window without ending the session. An account with no confirmed factor is not
  blocked — there is nothing to prove with — so never treat step-up as a
  substitute for `LIVE_TRADING_ENABLED`. Add the same call to any new route that
  can move money, credentials or permissions.
- `mfa_credentials.last_verified_at` is written by `confirm`, `verify` and
  therefore by both the challenge route and the step-up route. A test that wants
  a stale proof sets the column directly; do not sleep.
- `app/api/admin.py` is gated by `require_permission("admin.users")`. The
  interface hides the workspace when `/api/auth/access` does not list the
  permission; the server is the enforcement point either way.
- Registration grants the default `trader` role. A test that wants a pure viewer
  must delete the existing `user_roles` rows first, because `assign_role` adds.
