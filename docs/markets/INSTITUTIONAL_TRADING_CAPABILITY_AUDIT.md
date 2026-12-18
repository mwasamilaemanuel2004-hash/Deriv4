# Institutional trading capability audit

Date: 2026-12-15. Branch: `phase4-master-reconciliation` @ `b3d09f1`.
Question: *what can this platform actually do today, and what is still missing
before it can be called institutionally capable?*

Every row cites the artefact that supports it. A capability is only marked
IMPLEMENTED when the code exists and a test exercises it; TESTED when it has run
against a real provider; VERIFIED only when a recorded run produced reproducible
evidence.

## 1. The five-stage pipeline

```
DATA → INTELLIGENCE → STRATEGY → HARD RISK → EXECUTION
```

| Stage | State | Evidence | Gap |
| --- | --- | --- | --- |
| DATA | PARTIAL | Coinbase public candles ingested, 900 `BTC-USD` 1m bars, dataset hash `842a6422…`, status `verified` | one venue only; Deriv unreachable (B1); five divisions have no adapter (B2) |
| INTELLIGENCE | IMPLEMENTED | indicators, regime/pattern contracts, market-memory contracts; look-ahead tests over 22 functions | no intelligence has been fitted and validated on a second dataset |
| STRATEGY | PARTIAL | strategy registry, parameter sweep through the proof gate, one recorded replay | the only recorded replay was **rejected** by the gate; no strategy is profitable in evidence |
| HARD RISK | IMPLEMENTED | `app/orchestration/risk_guardian.py`, independent veto, limits validated, tested | limits are defaults, not calibrated to a real account |
| EXECUTION | NOT IMPLEMENTED | `app/execution/modes.py` decides whether an intent may proceed; `live_trading_enabled` is false; live mode returns 409 | no order builder, no order router, no venue submission, no fill capture |

The last arrow is deliberately absent. Execution modes gate a decision; they do
not place an order. That is why `LIVE` requires four independent agreements
(configuration flag, unexpired authorization, a Risk Guardian approval for the
specific intent, and no active emergency stop) and still finds nothing to send.

## 2. Capability matrix

| Dimension | State | Evidence | Missing for institutional use |
| --- | --- | --- | --- |
| Market data ingestion | PARTIAL | Coinbase client, retry policy, non-http(s) scheme refusal, recorded dataset | a second venue, scheduled ingestion, gap detection alerting |
| Data quality | IMPLEMENTED | `DataQuality` contract, completeness/duplicate checks, staleness fields | measured uptime per venue over time |
| Indicator library | TESTED | 22 functions, independent re-implementation agreement to `1e-12`, look-ahead tests | — |
| Backtesting | IMPLEMENTED | replay harness through the proof gate; fee, spread and slippage are explicit cost-model inputs (`app/research/backtest.py`) | those inputs are assumptions, not measurements; no out-of-sample result on a second dataset |
| Position sizing | TESTED | `app/markets/sizing.py`, 34 reference cases, five market shapes | real broker contract specifications for forex/CFD/futures |
| Risk limits | IMPLEMENTED | drawdown, daily loss, consecutive losses, exposure, concentration, correlation, VaR, execution-failure rate | account-level limits calibrated from a funded account |
| Order lifecycle | NOT IMPLEMENTED | no order model, no state machine, no partial-fill handling | everything |
| Execution gateway | NOT IMPLEMENTED | no router, no idempotency keys, no venue adapters for orders | everything (B4) |
| Reconciliation | IMPLEMENTED (code) / UNVERIFIED (provider) | Deriv settlement reconciliation logic and tests | a real settlement to reconcile against (B1) |
| Portfolio accounting | IMPLEMENTED | portfolio snapshots, exposure, P&L models, migrations tested | broker-statement reconciliation |
| Multi-account isolation | IMPLEMENTED | per-user scoping, RBAC, tests | sub-account support per broker |
| Audit trail | IMPLEMENTED | `AuditEvent`, security event logging, execution-mode events | immutable external log sink |
| Secrets and credentials | IMPLEMENTED | Fernet at rest, no secrets in logs or responses, tests | key rotation runbook exercised |
| Automation and scheduling | PARTIAL | worker, automation jobs, governance flags | 51Ultron MCP is a contract only; not connected |
| Observability | PARTIAL | `/healthz`, `/api/system/health`, component status | metrics, tracing, alert routing |
| Disaster recovery | DOCUMENTED | `docs/operations/DISASTER_RECOVERY.md`, reversible migrations (0007 → base → 0007 verified) | a rehearsed restore with an RTO measurement |

## 3. What "institutional" requires, and where this platform stands

| Requirement | State | Note |
| --- | --- | --- |
| Every order attributable to a human-approved authorization | IMPLEMENTED (design) | authorization model exists; no order exists to attach it to |
| A veto authority no strategy can bypass | IMPLEMENTED | Risk Guardian is separate from Mother Brain and is called before execution modes |
| No live trading by default | IMPLEMENTED | `live_trading_enabled: false`, asserted by a test |
| Evidence-gated promotion of a strategy | IMPLEMENTED | proof gate stages; nothing passes by assertion |
| Reconciliation against the venue | UNVERIFIED | code exists, provider unreachable |
| Position, exposure and P&L accuracy | IMPLEMENTED (internal) | not yet reconciled to a broker statement |
| Cost model per venue | NOT IMPLEMENTED | fees captured for two venues only; no slippage data |
| Execution quality measurement (TCA) | NOT IMPLEMENTED | no fills, therefore no TCA |
| Capacity and latency characterisation | NOT IMPLEMENTED | only a baseline: `/healthz` 0.6 ms, `/api/system/health` 6.5 ms median, 5 samples |
| Regulatory and jurisdictional review | NOT IMPLEMENTED | out of scope for an engineering phase, and required before live capital |
| Independent risk review of limits | NOT IMPLEMENTED | defaults are engineering defaults |

## 4. Honest verdict

The platform is a **credible research and risk foundation**, not a trading system.

- It can ingest one venue's public data, compute indicators, run a backtest
  through a proof gate, size a position for five market shapes, and refuse an
  intent that breaks a risk limit.
- It cannot place an order anywhere, cannot reconcile a fill, cannot measure
  slippage, and has no profitable strategy in evidence.
- Six of seven divisions cannot collect data at all.
- Any statement that this platform "trades" or "manages capital" would be false
  today. Any statement that it "could trade Deriv" is also false until B1 closes.

## 5. Ordered path to capability

1. **Close B1** (Deriv connectivity) or **B2 for a second venue**, so two
   independent datasets exist.
2. **Capture fee schedules** at the account tier for the venues in scope
   (currently `UNVERIFIED`, see `docs/markets/PROVIDER_INTELLIGENCE.md`).
3. **Build the execution gateway** (B4): order model, state machine, idempotency,
   per-venue adapter, sandbox submission, fill capture, reconciliation.
4. **Measure slippage** per venue, instrument and session, with the procedure in
   `docs/markets/ARBITRAGE_RESEARCH_AND_PROOF_GATE.md` §5.
5. **Reconcile a real statement** to internal P&L, to the cent.
6. **Rehearse a restore** and record the measured recovery time.
7. **Then** a strategy that has passed every proof-gate stage may be considered
   for paper validation, and only afterwards for live capital with explicit,
   time-boxed owner approval.

Steps 1–2 are research and infrastructure. Step 3 is the single largest piece of
work remaining. Steps 4–7 are validation, and none can start before step 3.
