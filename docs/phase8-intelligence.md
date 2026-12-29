# Phase 8 — trading intelligence: what was built, what was refused

Baseline `226c10a39c522caabc528f68a87de1dce2491767` · branch `phase-8-trading-intelligence` (stacked on
`phase-7-universal-connectivity`) · draft PR #14.

This phase adds the analysis layer the desk was missing: it can now say how a strategy actually performed, what
the stored data is doing, and why an order failed — each with evidence, and each refusing to answer when the
evidence is not there.

## What exists now

| Capability | Module | Status | Evidence |
| --- | --- | --- | --- |
| Settled-trade statistics (win rate, profit factor, payoff, expectancy, drawdown, Calmar, recovery, Sharpe, Sortino, consecutive losses, return on stake) | `app/performance.py` | TESTED | `tests/test_phase8_intelligence.py` (performance section) |
| Quality score that cannot be earned by a high win rate alone | `app/performance.py::quality_score` | TESTED | `test_high_win_rate_with_bad_payoff_scores_below_a_balanced_edge` |
| Minimum-sample gate: no ratios or score below 30 trades, reason stated | `app/performance.py` | TESTED | `test_small_samples_refuse_to_issue_ratios_or_a_score` |
| Data-quality detection (duplicates, out-of-order, gaps) | `app/detection.py::data_quality` | TESTED | `test_duplicate_out_of_order_and_gaps_are_all_named` |
| Realised-volatility expansion / contraction against its own baseline | `app/detection.py::volatility_regime` | TESTED | `test_volatility_expansion_is_detected_against_its_own_baseline` |
| Swing structure, BOS, CHoCH, trend classification | `app/detection.py::structure` | TESTED | `test_break_of_structure_is_reported_with_the_level_that_broke` |
| Rolling correlation shift | `app/detection.py::correlation_shift` | IMPLEMENTED | not yet exercised by a test (needs two aligned series) |
| Z-score anomaly | `app/detection.py::anomaly` | TESTED | `test_anomaly_needs_dispersion_before_it_speaks` |
| Alert grouping so one bad feed cannot flood the desk | `app/detection.py::group` | TESTED | `test_grouping_keeps_the_worst_finding_per_subject` |
| Incident classification (auth, connection, broker rejection, duplicate, partial fill, unknown status, unclassified) | `app/diagnosis.py` | TESTED | diagnosis section of the same file |
| Recurring-cause counting and exposure impact | `app/diagnosis.py::diagnose` | TESTED | `test_identical_causes_are_counted_as_recurring_with_a_combined_impact` |
| Read-only endpoints: performance, detectors, incidents | `app/intelligence_api.py` | TESTED | endpoint section; cross-user access answers 404 |
| Per-provider capability matrix (16 capabilities × 35 providers) with the evidence behind each claim | `app/capabilities.py` | TESTED | `tests/test_phase8_live_readiness.py`; `validate()` refuses an unbacked VERIFIED/ACTIVE |
| Per-account live readiness: 22 gates, exact blockers, unmeasured items kept visible | `app/live_readiness.py` | TESTED | `GET /api/connections/{id}/live-readiness`, 13 tests |
| Binance instrument filters (tick size, step size, min qty, min notional) and pre-trade order checks | `app/binance_spot.py` | TESTED | `tests/test_binance_filters.py` (7 tests, fake exchangeInfo) |

## Deliberate refusals

| Item | Status | Reason |
| --- | --- | --- |
| Binance Spot Testnet / Bybit demo verification | DATA_REQUIRED | Needs owner sandbox credentials. No probe was run, so no provider is `VERIFIED`. |
| Live order execution anywhere | BLOCKED | No live credentials, and the owner has not authorised real orders. The gateway flags stay off. |
| Instrument filters for bybit, okx, kraken, oanda | NOT_IMPLEMENTED | Binance now parses them; the others still do not, and readiness says so per provider. |
| Fee parsing for every adapter | NOT_IMPLEMENTED | Live P&L without fees is overstated; the matrix marks fees as missing rather than zero. |
| Strategy lifecycle states (PROPOSED → … → RETIRED) with promotion gates | NOT_IMPLEMENTED | A lifecycle needs a strategy registry with versions and backtest evidence per version. There is one rule-based desk, not a registry; inventing states for it would be theatre. |
| Walk-forward adaptation / champion-challenger | DEGRADED | `app/backtest.py` already walks forward honestly for the Deriv desk. Adaptive parameter selection on top of it needs out-of-sample history this repository does not have. |
| GARCH / ARIMA / HMM / Kalman / copulas / EVT | NOT_IMPLEMENTED | Each needs a validated implementation and enough history to test. `numpy`/`scipy` are not dependencies, and a hand-rolled GARCH without a reference test would be a claim, not a capability. |
| Multi-timeframe regime engine | PARTIAL | `volatility_regime` and `structure` work on one series at one resolution. Aggregating to 1m…1M needs candle aggregation the store does not do yet. |
| MCP tool layer | NOT_IMPLEMENTED | No MCP client, registry or trust model exists (Phase 7 report says the same). |
| LLM router / RAG | NOT_IMPLEMENTED | No retrieval index, no model router, no embedding store in this repository. |
| Economic calendar / news ingestion | DATA_REQUIRED | No licensed source. Fabricating a calendar is worse than having none. |
| Frontend surfacing of the intelligence endpoints | NOT_IMPLEMENTED | The endpoints are API-only in this phase; wiring them into the dashboard is the next step, not a claim of this one. |
| Latency / HFT measurements | NOT_IMPLEMENTED | No streaming feed, no measured pipeline. Nothing here is described as low-latency. |

## Rules this layer keeps

- Money is `Decimal`; ratios are floats only where dimensionless.
- A number the sample cannot support is `None` with a reason, never a rounded guess.
- A short series answers `DATA_REQUIRED`.
- An unexplained failure stays `unclassified` with the missing evidence named.
- No retry advice for an unknown order: reconcile first.
- Nothing here places, retries, cancels or authorises an order.

## Verification

| Command | Result |
| --- | --- |
| `cd backend && python -m pytest -q tests` | 209 passed, 2 skipped |
| `cd backend && python -m pytest -q tests/test_phase8_intelligence.py` | 24 passed |
| `cd frontend && npm test` | 52 passed (unchanged; no frontend change in this phase) |

## Report fields

| Field | Value |
| --- | --- |
| Baseline | `226c10a39c522caabc528f68a87de1dce2491767` |
| Branch | `phase-8-trading-intelligence` |
| Commit | `08e9d01` |
| New files | `backend/app/{performance,detection,diagnosis,intelligence_api}.py`, `backend/tests/test_phase8_intelligence.py` |
| Modified files | `backend/app/main.py` (router registration) |
| Reused components | `models.OrderAudit`, `models.ReconciliationEvent`, `models.Trade`, `models.TickSample`, existing auth dependencies |
| Duplicated components | none |
| Existing behaviour changed | none; all endpoints are new and read-only |
| Demo verification | performance/detector/incident endpoints exercised against seeded records |
| Live verification | none; no live credentials were used |
| Blockers | out-of-sample history for adaptive work, a licensed news/calendar source, a strategy registry, frontend wiring |
