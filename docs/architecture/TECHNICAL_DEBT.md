# Technical Debt

Ordered by risk. Every item states what exists today so it can be verified.

## High

### 1. Only one market division has adapters

`app/markets/registry.py` registers a bundle for `deriv` only. The other six
divisions are declared `UNAVAILABLE` and reported that way. Consequence: no
forex, crypto, stocks, commodities, indices or metals data exists.

Needed: per-division market data adapters with documented, credentialed APIs.

### 2. Mother Brain is advisory only

> **Reconciliation (2026-12-16).** The sentence "no gateway consumes it yet" is
> out of date: `app/execution/gateway.py` is the single execution path and
> `POST /api/execution/orders` consumes an `OrderIntent`. What is still true is
> narrower and deliberate: the gateway does **not** consume a `BrainDecision`, so
> Mother Brain cannot place an order even if it wanted to. That is the intended
> separation, not a gap. The only adapter is the simulator.


`MotherBrain.decide()` is deterministic and tested, and
`/api/system/mother-brain/evaluate` exposes it. It does not call any execution
path. `ExecutionPolicy.gateway_enabled` defaults to the value the API builds,
which is `False` for live and `True` for demo, but no gateway consumes it yet.

Needed: a single execution gateway that consumes `BrainDecision` and is the only
code allowed to submit orders.

### 3. Market data has no cache or rate control

`/api/markets`, `/api/account` and `/api/trades/analyze` open a new Deriv
WebSocket connection per request. `DerivConnection` reconnects per call.

Needed: a shared connection pool per provider, a short-lived cache for active
symbols, and explicit backoff accounting.

### 4. No background worker

`automation_jobs` and `system_health_snapshots` exist, and Phase 4 added lab job
rows with cadence arithmetic (`app/research/scheduler.py`) and a
`POST /api/research/labs/{name}/run` trigger. Nothing schedules them: a lab stays
`pending` until a caller runs it, and health is still computed on request.

Needed: one worker process that consumes due jobs, with retries and
dead-letter handling. The job contract and idempotent job row already exist.

### 5. Quantum results run on a simulator or a classical fallback only

`app/quantum/providers.py` connects only `deriv4.statevector`. Every hardware
adapter (`ibm.quantum`, `aws.braket`, `dwave.annealer`) reports `unavailable`
because no credentials are configured, and `hardware` is `unknown` everywhere.
Consequence: no result in this build involves quantum hardware, and none should
be read as evidence about hardware behaviour.

Phase 4 added `app/quantum/hybrid.py`, which routes problems above the 10-qubit
research budget to verified hardware when available and otherwise to an opt-in
classical fallback recorded as classical. That does not change the status of the
adapters: they are still `unavailable`.

Needed: a credentialed provider, a submission path with job polling, calibration
capture, and a hardware-verified status that is only set after a real job
returns. Until then the honest status is `unknown`.

## Medium

### 6. Pattern discovery has no volume data

`app/quantum/patterns.py` derives drift, volatility, drawdown, skew, range and
level from prices only. Liquidity and order-flow questions cannot be answered
from the Deriv tick stream, and the documentation says so.

Needed: a venue with volume or order-book data, plus a feature set that includes
it, before any liquidity claim is made.

### 7. Research scope is declared, partly wired

`pattern_lab_catalogue()` lists seven labs; only Deriv has a symbol family list.
Phase 4 added `default_jobs()` for five Deriv instruments, a cycle runner that
fetches a series, records a behaviour profile and runs pattern discovery, and a
manual trigger endpoint. What is missing is the worker that calls the runner on
its cadence, and adapters for the other six divisions.

Needed: the worker from item 4, plus per-division data adapters.

### 8. Rate limiting is per process

`RateLimitMiddleware` uses an in-memory fixed window. Behind multiple replicas
each replica enforces its own limit. nginx covers the single-replica deployment.

Needed: Redis-backed counters if replicas are added.

### 9. MFA is enforced, but nothing forces enrolment

Closed in this increment: a factor can be enrolled, confirmed, verified at
sign-in, rotated, disabled and reset by an administrator, and login stops at a
challenge token when one exists. See `docs/security/SECURITY_ARCHITECTURE.md`.

What remains: enrolment is voluntary, there is no SMS or push channel, and an
administrator can remove a factor without the user's code. A deployment is
MFA-protected only for the accounts that confirmed a factor, and the per-account
status endpoint says which.

### 10. Tick history is persisted only as bounded dataset versions

Ticks ingested through `datasets.ingest` are stored: a `dataset_versions` row
holds the closes, the timestamps, the quality report and the lineage, bounded at
`MAX_STORED_BARS = 5000`. What does not exist is a live capture from a streaming
subscription, retention across versions, and a time-series or object store. See
item 20; the two items are the same gap and item 20 is the accurate statement.

### 11. Audit events are not immutable

`audit_events` rows are written through the application session factory. An
operator with database access can alter them.

Needed: append-only role, WORM storage or hash chaining.

### 12. Live trading switch is process-wide

`LIVE_TRADING_ENABLED` is global. There is no per-account or per-bot live
enablement, and no second approver.

### 13. No strategy or bot runtime

`strategy_definitions`, `strategy_versions` and `bots` exist with no engine that
loads or runs them. `StrategyEngine` in `app/markets/contracts.py` is the
intended seam. Phase 4 added four reference strategies and a backtest engine that
can evaluate them, but no live strategy loop.

### 13a. Backtest engine is deliberately simple

One position at a time, full notional, long-or-flat, no funding, no borrow, no
partial fills. It exists to reject bad strategies early, not to model a venue.
Needed before any capital decision: venue-accurate fills, position sizing from
the Risk Guardian, and per-instrument contract mechanics.

### 13b. Research lab scheduler has no persistence of intermediate state

A lab cycle is atomic per run. A crash mid-cycle leaves the job row untouched and
the next run starts from scratch. Acceptable while runs take milliseconds;
revisit when a cycle spans multiple instruments or network calls.

## Low

### 14. SQLite is the test database

Tests run on SQLite; production is PostgreSQL. Dialect-specific SQL would only be
caught in the CI stack job. Keep migrations portable.

### 15. `main.py` is large

726 lines with auth, account, trades, agents and the Deriv error mapping. It
should be split into routers when the execution gateway lands.

### 16. Frontend has no routing

`Dashboard.tsx` renders everything on one page and uses anchor links. Institutional
navigation (Home, Markets, Portfolio, Bots, Settings) needs a router.

### 17. `request.state` is unused

`get_current_user` sets `request.state.user`; only audit uses it indirectly. A
structured request-context object would simplify logging.

### 18. Bundle size

The production JS bundle is ~177 kB (55 kB gzip). Acceptable; revisit after the
router and charting land.

## Phase 4C / 4D additions

### 19. Replay is quadratic

`app/validation/replay.py` re-evaluates the strategy over the window ending at
each bar, which is the honest reference implementation and the reason the
no-look-ahead proof is trustworthy. Cost is ~160 ms for 500 bars and ~2.5 s for
2000, so `MAX_REPLAY_BARS = 2000` refuses anything larger with a stated reason.

Needed: a streaming strategy protocol (`update(bar) -> position`) so replay is
linear, then the reference path is kept as a test oracle for the fast one.

### 20. No time-series store for tick history

Dataset versions hold metadata, quality and a bounded sample (`MAX_STORED_BARS =
5000`) inside the relational database. Tick-level research over weeks of data
would bloat PostgreSQL, and no live subscription writes ticks at all.

Needed: a time-series store (TimescaleDB, or Parquet on object storage) with the
relational row kept as the provenance pointer. Do not raise `MAX_STORED_BARS`
instead; that trades a real cost for a fake capability.

### 21. Risk scenarios run against the simulator, not a venue — FIXED

RS-12 (order rejection), RS-13 (duplicate order), RS-14 (delayed confirmation)
and RS-15 (partial execution) were reported `blocked` with reasons that named a
missing execution gateway. The B4 gateway exists, so they now drive it end to
end against the deterministic simulator, on a throwaway in-memory database, and
the suite reports `passed` with 24 exercised scenarios. The remaining limitation
is stated inside each scenario's evidence: the venue capability is
`simulation_only`, so this proves gateway behaviour, not broker behaviour.

### 22. One security check has no gate — PARTLY FIXED

SEC-10 (dependency audit) reports `unverified` in-process but CI runs
`pip-audit -r requirements.txt` as a blocking gate, and the check now says so.
SEC-11 (secret scan) reports `unverified` and **no gate exists**: CI has no
history scan, and the previous `coverage` value claimed a job that was never
written. That false claim is removed. Needed: a real secret-scan job before
SEC-11 can be called covered.

### 23. One worker, no parallel execution

Claims are serialized by a conditional update and each claim takes a lease, so a
second worker is safe, but the loop processes one job at a time: a long replay
still delays a security check behind it. Priority ordering now exists (Phase 4D),
so a health check or a data gap is claimed first, but it cannot pre-empt a run in
flight. Needed: per-kind concurrency limits and a worker pool once the job mix
justifies it.

### 24. Retention deletes history, not with an audit trail — PARTLY FIXED

`prune_history` now keeps `failed`/`dead_letter` runs and any run with an error,
and writes an `audit_events` row with the deleted count. Still missing:
`job_runs.started_at` is not partitioned, so the table will need that before
volume matters.

### 25. Dataset quality does not gate on jumps

`validate_series` blocks duplicates, ordering, gaps and non-positive prices. Price
jumps are measured (`detect_price_jumps`) and used by the risk scenarios but are
not part of the ingest pass/fail rule, because a legitimate 25% move exists in
some markets. Needed: a per-division jump threshold policy recorded with the
dataset so the decision is auditable.

### 26. Validation runs are system-wide, not per account

`validation_runs`, `datasets` and `job_runs` are operational records with no
`user_id`. That is deliberate: they describe the platform, not a trader's
account. Anything that later carries account-specific evidence (per-account risk
replays, per-bot performance) must add an owner column and a query filter, and
must not reuse these tables without one.

### 27. Learning is model selection, not model fitting

`app/intelligence/champion.py` promotes among registered strategy keys using
out-of-sample evidence. It does not fit parameters, search hyperparameters or
synthesise strategies, and `drift_observations` does not retrain anything.
Anything stronger needs a training pipeline and a model registry
(`model_versions` is still empty by design). Needed: a parameter search with
its own leakage controls, and a registry that ties a promoted champion to the
exact fitted artefact.

### 28. No alert delivery

Incidents, the emergency stop and health snapshots are rows and API responses.
Nobody is paged. Needed: an outbound notification adapter (email/Slack/webhook)
with its own retry policy, plus a rule for who is woken for which severity.

### 29. Drift thresholds are global

`evaluate_drift` uses one threshold (`0.5` by default) and one window for every
division and strategy. A slow trend strategy and a fast reversion strategy should
not share a drift budget. Needed: per-strategy thresholds recorded with the
strategy definition and justified by its own evidence.

### 30. No agent-to-agent coordination

Phase 5 has no message bus and no multi-agent protocol. The research director is a
deterministic planner; there is no LLM in the control loop. That is a deliberate
choice (an LLM in the loop is neither reproducible nor cheap to audit), but it
means "multi-agent coordination" is genuinely absent rather than merely
incomplete.

## Accepted trade-offs

- The Fernet envelope keeps the existing key format. AES-256-GCM is not adopted
  because the stored ciphertext format is already authenticated encryption and a
  migration would risk existing credentials for no measurable gain.
- Two JSON columns (`agent_runs.agents`, `audit_events.detail`) are used where a
  normalised table would be heavier. Both are append-mostly and queried by id.

### 31. The connectivity gate only knows the divisions it is told about

`app/integrations/connectivity.py` maps a division to a provider through a
hard-coded `DIVISION_PROVIDERS` dict, which today holds only `deriv`. When a
second adapter is implemented, that mapping has to be derived from the registry
rather than maintained by hand, or a new division will keep retrying a dead
provider. Needed: `provider_for()` reading `AdapterDescriptor.divisions`.

### 32. Provider checks are not scheduled

`ops.provider_check` runs only when the research director proposes it, which
happens on a director cycle. There is no independent probe cadence and no
per-provider backoff, so a provider that recovers between cycles is noticed late,
and one that fails repeatedly is probed at the director's pace rather than its
own. Needed: a per-provider `next_probe_at` with exponential backoff.

### 33. Champion decisions are shown, not yet acted on — PARTLY FIXED

`IntelligencePanel` now renders the data-integrity strip (row counts and the
newest recorded provider state, with the provider error) and loads
`GET /api/intelligence/champions/{division}/{symbol}/history` on request. Still
missing: a demote action in the UI, so a demotion is currently an API call.

### 34. A demotion does not trigger a re-evaluation

After a demotion the next director cycle proposes an evaluation, because
`current_champion()` returns `None`. Nothing enqueues one immediately, so the
scope can sit without a champion until the next cycle. Needed: enqueue the
evaluation as part of the demotion transaction, or accept the delay explicitly.

## Provider intelligence and market arithmetic (2026-12-15)

| Debt | Impact | Trigger to pay it |
| --- | --- | --- |
| Fee schedules for Binance, OKX, Bybit, Coinbase, Exness, IC Markets, Pepperstone and Alpaca are `UNVERIFIED` | a cost model cannot be built from a single venue | first strategy that needs a second venue |
| No spread, slippage or latency measurement exists for any provider | arbitrage and market-making cannot be assessed | first sandbox execution path (B4) |
| `app/markets/sizing.py` was not wired to any execution path | closed: the gateway sizes through `app/execution/sizing.py`, which delegates every formula to `app/markets/sizing.py` | — |
| Provider facts are a static catalogue, refreshed by hand | a stale fact looks like a current one | a scheduled refresh job with a staleness alert |
| `binance` and `bybit` access was only probed from a US origin | the owner's jurisdiction is untested | a probe from the deployment's real network path |
| Deriv contract specifications (durations, barriers, payouts) are not captured | Deriv sizing uses a stake model only | B1 closure |

## Execution gateway (B4, 2026-12-15)

### 35. No real execution adapter

The gateway is complete but its only adapter is the in-process simulator. Deriv,
Coinbase and every other provider claim no submission capability, so `sandbox` and
`live` orders fail with `no_eligible_venue`. Closing this needs a sandbox order
accepted by the provider and the evidence recorded, not more code.

### 36. Working orders only move when something asks

There is no scheduler for `refresh` or `reconcile`. A working order stays in its
stored state until an operator or a future worker polls it. A venue-side fill can
therefore be invisible for as long as nothing polls.

### 37. No balance ledger, so no balance reconciliation

Fills update positions, but there is no internal cash ledger. Reconciliation
compares fills and positions only. A balance comparison would need a ledger whose
source of truth is the venue, and inventing one now would create a second number
that disagrees with the broker.

### 38. Risk inputs can be caller-supplied

When an account has no `portfolio_snapshots` row, the API accepts `equity`,
`drawdown_pct` and exposure from the request and labels them `caller_supplied`.
That keeps paper testing usable but means the risk verdict is only as good as the
caller's numbers. Populating snapshots from a verified account balance removes the
gap.

### 39. No amend or replace, and bracket legs are not tracked separately

`cancel` exists; changing a price means cancelling and resubmitting. A bracket
order is stored as one parent with two prices, and its legs are not separate
orders, so a venue that reports leg-level fills would need mapping work.

### 40. The simulator keeps state in memory

Restarting the process forgets every simulated order. Reconciliation against the
simulator after a restart reports `unknown_order` for old orders. That is honest
for a simulator but means the simulator cannot be used as a long-lived demo venue
without persistence.

## Sizing and evidence (B5, 2026-12-15)

### 41. No adapter supplies a quote timestamp

`OrderIntent.quote_at` exists and strict modes enforce a 60-second age. Since
increment 2 the age is only one of eight checks (`app/markets/quotes.py`): the
symbol, the source, the provider clock and the ordering of the feed are examined
too, and every order records the verdict. What is still missing is the producer
side: no adapter supplies the stamp, so it remains caller-asserted and is
labelled `client` unless an adapter says `provider`. Until a feed supplies
`(price, provider_time, received_at, sequence)`, a `sandbox` or `live` order
with a `provider` stamp is only as trustworthy as the caller.

### 42. No market calendar

`RiskContext.market_open` defaults to `true` and nothing sets it. A weekend forex
order would pass a market-hours check that does not exist. Needs a per-instrument
session schedule with a timezone, sourced from the provider rather than guessed.

### 43. No bot pause source

The risk engine understands `bot_paused`, but no `bots` row is tied to an
`agent_id` that submits intents, so the gateway cannot read a pause state. The
flag stays `false` rather than being inferred from a strategy name.

### 44. Execution failure rate is not computed

`RiskLimits.max_execution_failure_rate` and `RiskContext.execution_failure_rate`
exist, and nothing calculates the rate from stored orders. It needs a rolling
window over `orders`/`order_events` before it can veto anything.

### 45. Only one instrument declares a contract specification

The simulator declares a `spot` spec for `BTC-USD`. Every other instrument falls
back to the notional cap, which caps exposure but cannot state what the trade
risks. Each provider's contract specification has to be captured before sizing can
claim `venue_spec` for it.

### 46. Sizing trusts the stop the strategy supplies

The stop distance drives the quantity. A strategy that supplies an unrealistically
tight stop receives a larger quantity for the same budget. A future check could
compare the stop against realised volatility (ATR) and refuse a stop that is
implausibly close, instead of silently sizing up.

## Quote integrity and event intelligence (increment 2)

### 47. The quote ledger is per process and in memory

`QuoteLedger` remembers the last `(provider_time, sequence)` per
`(symbol, source)` for the running process. Two workers do not share it, and a
restart forgets it, so a replay that crosses a process boundary is not caught.
The durable version belongs with the tick store (item 20 in the register), not
with a bigger dictionary.

### 48. A caller-supplied quote stamp is not provenance

`quote_provenance` defaults to `unknown` and may be set to `provider` by the
caller. Nothing yet verifies that claim, because no adapter produces the stamp.
Until MW-012's producer side exists, a `provider` label is an assertion. The
evidence records it as given rather than upgrading it.

### 49. Events are not persisted

`EventPipeline` keeps events in a dictionary inside the API process. A restart
loses them, two workers disagree, and there is no retention policy. The
fingerprint is already stable and unique per story, so the table is a small
step; the design is in MW-045.

### 50. The classifier is keyword-based

`app/news/classify.py` matches phrases at word boundaries against 19 categories.
It cannot read context: "the Fed is not expected to cut" classifies as monetary
policy, which is correct, while "no tariff decision today" classifies as a trade
restriction, which overstates the event. The materiality weights and the
two-scenario minimum limit the damage, and an unmatched story is `other` rather
than guessed. A learned classifier can replace the rules behind the same
contract when there is labelled data to evaluate it.

### 51. No news adapter is authenticated

Every source in `app/news/sources.py` reports `credentials_missing` or
`unavailable`, and no adapter performs a request. Events reach the engine only
when an operator or another service supplies them. That is stated in the API
rather than papered over.
