# Verified Baseline

> Recorded before Phase 1 increment 1. It describes the tree at `7a13578`;
> what changed afterwards is in `PHASE_1_INCREMENT_1.md`.

What the repository actually does at the start of the upgrade programme. Every
statement here was produced by running or reading the code on the commit named
below, not carried over from an earlier report. Where a previous report disagreed
with the code, the code wins and the difference is recorded in
`MASTER_GAP_REGISTER.md`.

## Repository state

| Item | Value |
| --- | --- |
| Repository | `mwasamilaemanuel2004-hash/Deriv4` |
| Branch | `phase4-master-reconciliation` |
| Base commit | `9a26117` (B5 execution panel) |
| Current commit | `7a13578` (Super Agent modes, crypto inventory) |
| Working tree | clean, local and remote identical |
| Open PR | #5, **draft**, head `7a13578`, not merged |
| CI on head | run `49729923815`: backend, frontend and docker jobs all pass |
| Migration head | `0010_super_agent` |
| Schema | 53 tables, 87 OpenAPI paths, 100 operations |
| Live trading | `LIVE_TRADING_ENABLED=false`, gateway `simulated_only` |

## Test baseline (measured, not estimated)

| Suite | Command | Result |
| --- | --- | --- |
| Backend | `PYTHONPATH=tests ../.venv/bin/python -m pytest -q` | **960 passed**, 110 subtests, 2 warnings, 4 m 54 s |
| Frontend | `npx vitest run` | **51 passed** in 8 files |
| Lint | `ruff check app tests migrations` | clean, 176 files |
| Format | `ruff format --check` | 176 files already formatted |
| Types | `mypy app` | clean, 117 source files |
| Frontend lint/build | `npm run lint`, `npm run build` | clean, built in 1.6 s |
| Security scan | `bandit -r app -ll -q` (CI) | no findings |
| Dependency audit | `pip-audit -r requirements.txt` (CI) | gate passes in CI |

## Live stack evidence

`docker compose up -d --build` on a fresh volume; `db` healthy, `api` healthy,
`worker` and `web` running. Captured at `7a13578`:

```
GET /api/system/health -> 200, status "ok", schema_revision "0010"
  database                     ok           Database connection is responsive.
  research:scheduler           unknown      No lab cycle has run yet. Labs are declared but unscheduled.
  integration:deriv            ok           Deriv adapter implemented (market_discovery, proposal, settlement_reconciliation, ...)
  integration:coinbase         ok           Coinbase Exchange adapter implemented (market_discovery, public_market_data, ...)
  integration:binance/bybit/okx/exness_mt5/fxcm/oanda/interactive_brokers/dse/ultron_mcp
                               unavailable  No adapter, credentials or verification exist
```

```
GET /api/system/divisions -> 200
  deriv        partially_implemented  adapter=implemented   data=unknown        exec=True
  crypto       partially_implemented  adapter=implemented   data=unknown        exec=False
  forex        no_adapter             adapter=unavailable   data=no_data_source exec=False
  stocks       no_adapter             adapter=unavailable   data=no_data_source exec=False
  commodities  no_adapter             adapter=unavailable   data=no_data_source exec=False
  indices      no_adapter             adapter=unavailable   data=no_data_source exec=False
  metals       no_adapter             adapter=unavailable   data=no_data_source exec=False
```

Two facts follow directly: **seven divisions are declared, two have an adapter,
none has verified data in a fresh deployment**, and the health endpoint reports
that honestly at component level.

## Subsystem states

| Subsystem | State | Evidence |
| --- | --- | --- |
| Authentication | TESTED | Argon2id hashing, JWT HS256, `/api/auth/me` |
| RBAC | TESTED | permission-per-route dependencies, `app/security/rbac.py` |
| Audit | TESTED, not immutable | `audit_events` rows; no hash chain (debt 11) |
| Credential encryption | TESTED | Fernet `v1:` envelope, versioned, legacy readable |
| Deriv market data | IMPLEMENTED, connectivity UNVERIFIED | adapter present; external probe returned HTTP 520 on 2026-12-15 (B1 open) |
| Coinbase market data | IMPLEMENTED, public data only | no account or order path |
| Forex / stocks / commodities / indices / metals | UNAVAILABLE | no adapter registered |
| Dataset store | TESTED | immutable versions, content hash, quality report, provenance, 5000-bar bound |
| Tick persistence | PARTIAL | ticks persist inside dataset versions; no time-series store, no live tick capture |
| Research scheduler | IMPLEMENTED, honest | `automation_jobs` rows, `skipped_no_data`, stale detection |
| Behaviour profiles | IMPLEMENTED, DATA_REQUIRED | empty until a lab cycle succeeds |
| Backtest / walk-forward / champion | TESTED | `app/research/`, `app/intelligence/champion.py` |
| Learning | MODEL SELECTION ONLY | no fitting, no training pipeline, `model_versions` empty |
| Mother Brain | ADVISORY, TESTED | routes no orders |
| Risk Guardian | TESTED, veto authority | independent of the caller |
| Execution gateway (B4) | SIMULATED_ONLY | one adapter registered, `app/execution/factory.py:17` |
| Order lifecycle | TESTED | submit, refresh, cancel, reconcile; append-only `order_events` |
| Quote timestamp | NOT SUPPLIED BY ANY ADAPTER | `OrderIntent.quote_at` is caller-supplied; strict modes refuse with `stale_data` |
| Quantum research | SIMULATOR ONLY | statevector simulator, no hardware provider |
| Super Agent | TESTED, non-financial | modes, entitlements, objectives, bot review, claim gate |
| Autonomous objective executor | NOT_IMPLEMENTED | `evidence.executor == "none"` |
| Token usage / billing | NOT_IMPLEMENTED | no ledger table, no subscription model |
| Multi-account capital allocation | NOT_IMPLEMENTED | no code path |
| Alert delivery | NOT_IMPLEMENTED | no notification adapter |
| Agent-to-agent coordination | NOT_IMPLEMENTED | no bus, no protocol |
| Universal LLM Router | NOT_IMPLEMENTED | no provider client, no routing table |
| Buddy | ROUTING CLASSIFIER ONLY | `/api/super-agent/buddy/route` |
| ×100 market agents | NOT_IMPLEMENTED | a mode label and a catalogue entry, no agent |
| Market workspaces | NOT_IMPLEMENTED | one dashboard, seven panels, no routing |
| Post-quantum cryptography | NOT_IMPLEMENTED | 2 `pqc_ready`, 6 `not_supported`, `quantum_safe: false` |

## Verification of the sixteen reported issues

| # | Reported issue | Current state | Evidence |
| --- | --- | --- | --- |
| 1 | `/api/system/health` reported DEGRADED | **CHANGED** — component-level truth; overall `ok` on a fresh stack | live capture above; `app/api/system.py:339` |
| 2 | `research:scheduler` went stale from a skipped lab cycle | **AS DESIGNED** — `skipped_no_data` maps to `stale` with the reason | `app/api/system.py:252` |
| 3 | Strict modes rejected orders for a missing `quote_at` | **STILL TRUE** — fail-closed | `app/execution/evidence.py:120` |
| 4 | Debt item 41: no adapter supplies a quote timestamp | **STILL TRUE**, with a nuance: candles carry provider timestamps, but they are not wired into the order quote | `app/data/datasets.py:205`, debt 41 |
| 5 | Behaviour profiles empty | **CODE IMPLEMENTED, DATA_REQUIRED** | `app/markets/behaviour.py:171`, `/api/research/profiles` |
| 6 | Some divisions lack adapters | **CONFIRMED** — five divisions have none, crypto is data-only | live divisions capture |
| 7 | Autonomous objective executor not implemented | **CONFIRMED** | `app/super_agent/objectives.py`, `evidence.executor` |
| 8 | Token billing not implemented | **CONFIRMED** | no ledger model in `app/models.py` |
| 9 | Multi-account capital allocation not implemented | **CONFIRMED** | no code |
| 10 | Self-learning limited to model selection | **CONFIRMED** | `app/intelligence/champion.py` |
| 11 | Alert delivery and agent coordination incomplete | **CONFIRMED ABSENT** | no notification module, no bus |
| 12 | Tick history and reconciliation incomplete | **PARTLY CHANGED** — bounded tick versions exist; no TSDB; order reconciliation exists for the simulator | `app/data/datasets.py:225` |
| 13 | Some security checks unverified | **CONFIRMED** — SEC-10 and SEC-11 report `unverified`; SEC-11's claimed CI coverage does not exist | `app/validation/security_checks.py:201` |
| 14 | Post-quantum algorithms not deployed | **CONFIRMED** | `/api/security/crypto-inventory` |
| 15 | Gateway remained `simulated_only` | **CONFIRMED** | `app/execution/factory.py:17` |
| 16 | PR #5 is a draft | **CONFIRMED** | GitHub API, head `7a13578` |

## What the baseline does not prove

- No authenticated provider call was made during this inspection. The Deriv
  connectivity record from 2026-12-15 (HTTP 520, B1 open) still stands; nothing
  here re-tests it.
- The stack ran on a fresh volume. Every "data" state above is therefore
  `unknown` or `no_data_source` by construction, not a claim that data never
  arrives.
- No live order, sandbox order or venue submission was attempted.
