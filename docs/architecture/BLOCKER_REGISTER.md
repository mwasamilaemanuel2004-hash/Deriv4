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
  Evidence: `docs/integrations/COINBASE.md`. Execution for the division stays
  UNAVAILABLE: no order path is registered.
- Still open for `forex`, `stocks`, `commodities`, `indices`, `metals`: the
  registry holds `binance`, `okx`, `bybit`, `exness_mt5`, `oanda`, `fxcm`,
  `interactive_brokers` and `dse` as descriptors only. Their health is
  `unavailable` and their probes are refused with 409
  (`tests/test_integrations.py`).
- Effect: six of the seven divisions still cannot collect data at all.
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

## B4. Execution is unverifiable — OPEN

- Evidence: no route submits an order; `live_trading_enabled` is false; live mode
  returns 409. The Deriv execution path cannot be exercised while B1 is open.
- Effect: `contract_execution` and `settlement_reconciliation` remain
  `UNVERIFIED` against the provider even though their code and tests exist.
- Closing evidence required: B1 closed, a paper-mode authorization granted, and
  one reconciled execution recorded with the provider's confirmation.

## B5. No alert delivery — OPEN

- Evidence: incidents and the emergency stop are rows and API responses. No
  notification adapter is registered.
- Effect: a critical incident is visible to whoever is looking at the dashboard
  and to nobody else.
- Closing evidence required: a notification adapter with a retry policy and a
  recorded delivery for a test incident.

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

## How to update this register

1. Cite a test name, an API response or a recorded run id. "Done" without
   evidence is not a status.
2. Move the item to `CLOSED` with the date and the evidence, and keep the old
   text so the history of the claim survives.
3. If a closed item regresses, reopen it with the new evidence rather than
   deleting the entry.
