# Blocker register

Every item below prevents a claim from being made. A blocker is closed only by
evidence recorded in this repository, not by an intention. This file is the
counterweight to any roadmap: it says what is *not* true yet.

Status values: `OPEN`, `PARTIAL`, `CLOSED (date)`.

## B1. Deriv market data is disconnected — OPEN

- Evidence: HTTP 520 from the Cloudflare edge on
  `wss://ws.derivws.com/websockets/v3` and `wss://ws.binaryws.com/websockets/v3`,
  measured 2026-12-13 with the platform's own probe
  (`docs/integrations/DERIV_CONNECTIVITY.md`). Latest recorded probe:
  correlation id `9f9c20fb87564371a1f8702da6c4ca34`, 5135.55 ms,
  `cf-ray a698b068fce2d825-ORD`.
- Classified by layer: DNS resolves, TLS 1.3 completes with a valid
  `CN=derivws.com` certificate, and every path on both WebSocket hosts —
  including a plain `GET /` with no upgrade — returns 520. `deriv.com` (200) and
  `api.deriv.com` (301) are healthy, so the failure is the WebSocket origin
  behind the edge, not the edge, the network, the app id or the credentials.
- Effect: no tick history, no datasets, no behaviour profiles, no strategy
  evaluation. The `deriv` division reports `DISCONNECTED`.
- Owner: the provider. Nothing in this repository can fix an origin 520.
- Re-verified 2026-12-15T10:02Z, still `disconnected`: HTTP **520**, `cf-ray
  a6a49c82d9baf155-ORD`, 5167.75 ms. DNS 4.53 ms → 104.18.12.218/104.18.13.218,
  TCP 13.12 ms, TLS 1.3 `TLS_AES_256_GCM_SHA384` with a `CN=derivws.com`
  certificate issued by Google Trust Services valid to 2027-02-10. A raw HTTP/1.1
  upgrade on both hosts got **no response within 15 s**, which is what a 520 looks
  like from the client: the edge holds the connection and the origin never
  answers. Reproduce with
  `cd backend && PYTHONPATH=. ../.venv/bin/python scripts/deriv_probe_evidence.py --also wss://ws.binaryws.com/websockets/v3`
  (`docs/integrations/DERIV_CONNECTIVITY.md`).
- Closing evidence required: a probe returning `state: "connected"`, followed by
  one successful backfill recorded as `succeeded` with a content hash.
- What the platform does meanwhile: records the error, opens one critical
  incident, blocks the dependent research task and stops re-queueing backfills.

## B2. No second market division has a live adapter — PARTIAL (crypto closed 2026-12-15)

- Closed for **crypto**: `coinbase` is implemented for public market data and
  probed `connected` on 2026-12-15 (847 products, 498 online), with a recorded
  dataset version (`BTC-USD` 1m, 900 bars, `status=verified`, hash `842a6422…`).
  Evidence: `docs/integrations/COINBASE.md` and B10a. Execution for the division
  stays UNAVAILABLE: no order path is registered.
- Still open for `forex`, `stocks`, `commodities`, `indices`, `metals`: the
  registry holds `binance`, `okx`, `bybit`, `exness_mt5`, `oanda`, `fxcm`,
  `interactive_brokers` and `dse` as descriptors only. Their health is
  `unavailable` and their probes are refused with 409
  (`tests/test_integrations.py`).
- Effect: six of the seven divisions still cannot collect data at all.
- Research outcome, 2026-12-15 (no blocker closed by it): public instrument
  endpoints for `okx` and `kraken` answered from a US egress IP and their tick,
  step and minimum sizes are now recorded in `app/integrations/provider_facts.py`
  and `docs/markets/PROVIDER_INTELLIGENCE.md`. `binance` and `bybit` refused the
  same origin (restricted location / country block), which is an observation
  about the probe origin, not about the owner's jurisdiction. None of this adds
  an adapter: a specification is not a connection, and the four venues still
  report `unavailable` from the registry.
- Closing evidence required: one adapter per division with a probe that returns
  `connected` against the real provider and a recorded dataset version.
- Measured candidates (2026-12-13, read-only, no credentials): Coinbase and OKX
  return real candles from this deployment; Binance answers 451 and Bybit 403;
  OANDA is reachable but needs a token. Next adapter after Coinbase: OKX, behind
  the same contracts (`docs/integrations/INTEGRATION_REGISTRY.md`).

## B3. Phase 4 cannot be called institutionally validated — OPEN

- Evidence: validation runs require data. With B1 open, every dataset-dependent
  scenario (`replay`, `risk`, strategy evaluation) is `blocked` or `skipped`.
  Security and quantum scaling scenarios run, but they do not validate trading
  behaviour.
- Effect: Phase 4C/4D machinery is `TESTED` (unit and integration tests pass) but
  the *institutional* claim — a strategy proven on real market data — is
  `UNVERIFIED`.
- Closing evidence required: B1 closed, then a replay and a champion evaluation
  recorded as `passed` on a real dataset, with the run id cited.
- Responsible component: `app/validation/` and the proof gate in
  `app/research/`; the data blocker is B1/B2.
- Required work: close B1 or B2 for at least one real dataset, then run one
  replay and one champion evaluation on that dataset through the existing proof
  gate. No new code is required for the replay; the gateway work in B4 is only
  needed for the execution-dependent scenarios.
- Closure test: `GET /api/validation/runs/{id}` shows a `replay` run with
  `status=passed` whose dataset hash resolves to a stored `DatasetVersion`.

## B4. Execution is unverifiable — OPEN (scope corrected 2026-12-16)

> **Reconciliation (2026-12-16).** The two sentences below — "the gateway that
> would submit an order does not exist yet" and "no route submits an order" —
> were already false at `e8e04a9`. `app/execution/gateway.py` (1019 lines) walks
> mode check, idempotency, evidence, Hard Risk, routing, sizing, authorization,
> construction, submission and reconciliation, and `POST /api/execution/orders`
> exposes it. `tests/test_execution_gateway.py` covers duplicates, ambiguous
> timeouts (`unknown`, not `failed`), partial fills, cancels and reconciliation.
> What remains open is only the **provider leg**: every test runs against
> `app/execution/adapters/simulated.py`, no venue has confirmed a fill, and
> settlement reconciliation against a contract reference is unverified. The
> closing evidence below is unchanged and still unmet. See
> `docs/architecture/RECONCILIATION_2026-12-16.md`.

- Evidence: no route submits an order; `live_trading_enabled` is false; live mode
  returns 409. The Deriv execution path cannot be exercised while B1 is open.
- Effect: `contract_execution` and `settlement_reconciliation` remain
  `UNVERIFIED` against the provider even though their code and tests exist.
- Closing evidence required: B1 closed, a paper-mode authorization granted, and
  one reconciled execution recorded with the provider's confirmation.
- Responsible component: `app/execution/modes.py` (mode isolation) and
  `app/integrations/deriv_adapter.py` (execution and settlement
  capabilities); the gateway that would submit an order does not exist yet.
  The veto lives in `app/orchestration/risk_guardian.py`.
- Closure test: an `executions` row reconciled against the provider's
  contract reference, produced without editing the database by hand.

## B5. No alert delivery — OPEN (scope corrected 2026-12-16)

> **Reconciliation (2026-12-16).** "No notification adapter is registered" is no
> longer true. `app/alerts/` ships `LocalSink` and `WebhookChannel` with a
> delivery record per `(dedupe_key, channel)`, cooldown deduplication, retry with
> delay, a finite attempt budget and an `unavailable` state for an unconfigured
> channel (`tests/test_alerts_service.py`, 8 tests). What remains open is
> **external confirmation**: every test injects a transport, so no record holds a
> real provider message id. Supply one webhook URL and send one test incident to
> close it. See `docs/architecture/RECONCILIATION_2026-12-16.md`.

- Evidence: incidents and the emergency stop are rows and API responses. No
  notification adapter is registered.
- Effect: a critical incident is visible to whoever is looking at the dashboard
  and to nobody else.
- Closing evidence required: a notification adapter with a retry policy and a
  recorded delivery for a test incident.
- Responsible component: none exists yet; the incident producer is
  `app/governance/`.
- Closure test: a test incident produces one delivery record with a provider
  message id, and a failed delivery is retried and then dead-lettered.

## B6. Retention no longer destroys failure evidence — CLOSED (2026-12-13)

- Evidence: `prune_history` keeps `failed` and `dead_letter` runs and any run
  with a recorded error, and writes an audit event with the deleted count
  (`tests/test_evidence_integrity.py::RetentionTests`).
- Before: any run older than the window was deleted, including the only record of
  a recurring failure.

## B7. Champion demotion had no path — CLOSED (2026-12-13)

- Evidence: `POST /api/intelligence/champions/{division}/{symbol}/demote`
  requires `governance.operate`, a written reason and at least two degrading
  observations inside the lookback window (an administrator may force it, and the
  forced flag is stored). Every decision writes `strategy_champion_events`.
- Before: a degrading champion could never be removed, and promotion history was
  only implicit in `strategy_evaluations`.

## B8. Deriv probe was advertised but not implemented — CLOSED (2026-12-13)

- Evidence: the descriptor declared `probe_supported = True` while the adapter
  had no `probe` method, so `POST /api/system/integrations/deriv/probe` returned
  409 `ProbeNotSupported`. The adapter now implements `probe()`, and
  `tests/test_api_system.py::ProbeTruthTests` exercises the endpoint.

## B9. Market behaviour profiles cannot be populated — OPEN (blocked by B1)

- Evidence: `market_behaviour_profiles` is empty. The profiler needs tick history.
- Effect: no regime, personality or pattern intelligence exists for any symbol.
- Closing evidence required: B1 closed and a profiler run recorded with the
  dataset hash it consumed.
- Responsible component: `app/markets/behaviour.py` (the profiler) and the
  worker that would call it; the data blocker is B1.
- Closure test: a profile row for a real instrument whose dataset hash resolves
  to a stored `DatasetVersion`, with no hand-entered values.

## B10. Phase 4B research capabilities have no market input — OPEN (blocked by B1)

- Evidence: `app/quant/registry.py` reports 6 capabilities as `data_required`
  (footprint/order flow, option flow, VIX, volatility surface, factor models,
  cross-asset correlation) and 3 as `unavailable` (dark pool, macro indicators,
  live orders). `docs/quant/CAPABILITY_REGISTRY.md` lists them with the exact
  data each one needs.
- Effect: no model in `app/quant` has been fitted to a real instrument. The
  numerical validation in `docs/quant/NUMERICAL_VALIDATION.md` is against
  published values and simulated series only, and it says so.
- Not a code defect: the mathematics is implemented and tested. Closing requires
  B1 (or a second provider, B2) and a recorded fit with its dataset hash.
- Responsible component: `app/quant/` for the models, `app/data/datasets.py`
  for provenance, `app/quant/registry.py` for the status.
- Closure test: a `ModelVersion` or backtest row whose dataset hash resolves to
  a stored `DatasetVersion`, after which the registry entry moves from
  `data_required` to `implemented` in the same change.

## B10a. Coinbase public market data removes the external blocker for crypto — PARTIALLY LIFTED

- Date: 2026-12-15.
- Evidence: `scripts/coinbase_evidence.py --count 900` recorded a live probe
  (`connected`, 847 products), 900 real `BTC-USD` 1m bars with zero gaps, a stored
  `DatasetVersion` (`status=verified`, hash `842a6422b157809525531eca37b35bfddfd0fcb5ce60422d6836511bc51b2cdb`)
  and a replay of `trend.sma_cross` on the stored series that the proof gate
  rejected. Full record: `docs/integrations/COINBASE.md`.
- What this closes: the claim "no model in `app/quant` has been fitted to a real
  instrument" no longer holds for one instrument. The crypto division now has
  market data and is reported as `implemented` (market data only).
- What stays open: the registry statuses are unchanged. `microstructure.footprint`
  and `macro.cross_asset` now have a data source (public trades with aggressor
  side, multiple crypto products) but no recorded run, so they remain
  `data_required` until a fit is recorded with its dataset hash. Option flow,
  VIX, the volatility surface and factor models still have no lawful source.
- Execution is untouched: the crypto division registers no execution adapter and
  `execution.live_orders` remains `unavailable`.
- What would close B10 further: a recorded fit (a `ModelVersion` or backtest
  row) whose dataset hash is the verified Coinbase version, which would move
  the remaining `data_required` entries to `implemented` one at a time. No
  entry moves without that record.
- Responsible component: `app/quant/` for the models, `app/data/datasets.py`
  for the provenance, `app/quant/registry.py` for the status.
- Closure test: a `ModelVersion` or backtest row whose `dataset_hash` equals
  `842a6422…b2cdb`, produced by `scripts/coinbase_evidence.py` or the research
  pipeline, with no hand-edited database row; the registry entry then moves from
  `data_required` to `implemented` in the same change.

## How to update this register

1. Cite a test name, an API response or a recorded run id. "Done" without
   evidence is not a status.
2. Move the item to `CLOSED` with the date and the evidence, and keep the old
   text so the history of the claim survives.
3. If a closed item regresses, reopen it with the new evidence rather than
   deleting the entry.
