# Implementation Roadmap

The delivery plan for the upgrade programme. It states what will be built, in
what order, and what must be true before each phase is called done. Gap IDs refer
to `MASTER_GAP_REGISTER.md`.

Guiding constraint: **no phase is complete because code exists. A phase is
complete when its gate is demonstrated with evidence.**

## Phase 0 — Baseline (delivered)

| Deliverable | State |
| --- | --- |
| `VERIFIED_BASELINE.md` | delivered |
| `MASTER_GAP_REGISTER.md` | delivered, 43 gaps |
| `PHASE_DEPENDENCY_MAP.md` | delivered |
| `IMPLEMENTATION_ROADMAP.md` | this file |
| Sixteen reported issues re-verified against code | delivered |

Nothing is implemented in Phase 0 beyond inspection and recording.

## Phase 1 — Reliability and truth (next)

Smallest safe changes that remove false statements and make health honest.

| Work | Gaps | Change | Tests | Status |
| --- | --- | --- | --- | --- |
| Architecture limitations derived from registries | MW-001 | Replace the constant list with computed facts | consistency test | **delivered** |
| Risk scenarios re-implemented against the gateway | MW-002 | RS-12…RS-15 assert real behaviour | scenario tests | **delivered** |
| Debt file corrected | MW-003 | Rewrite items 10/20/21/22 | doc review | **delivered** |
| Required vs optional health components | MW-004 | `unknown` required ⇒ degraded | aggregation tests | **delivered** |
| Secret scan in CI | MW-005 | Remove the false coverage claim, then add a real job | CI config | **delivered** (gitleaks job, `.gitleaks.toml`) |
| SEC-10 wording | MW-006 | describe the existing gate | — | **delivered** |
| Alert delivery interface | MW-007 | one interface, local sink, delivery records | adapter + policy tests | open |
| Shared rate limiter | MW-008 | Redis-backed when configured, memory with `degraded` note | contract tests | open |
| Health history | MW-009 | worker snapshot job + history endpoint | job + endpoint | open |

Gate: every self-description in the API matches a registry; no security check
claims a control that does not exist; health distinguishes required from
optional; a stale event produces a recorded delivery attempt.

Progress: five of six truth fixes are delivered and tested
(`PHASE_1_INCREMENT_1.md`, `PHASE_1_INCREMENT_2.md`). The gate stays open until
alert delivery, the shared limiter and health history exist.

Increment 2 also delivered two Phase 2 items early because they were cheap and
self-contained:

| Work | Gap | State |
| --- | --- | --- |
| Quote timestamp integrity (eight statuses, ordering ledger, evidence on every order) | MW-012 | **delivered**; producer side (a provider-stamped feed) open |
| News and event intelligence (classify, materiality, scenarios, monitor, Mother Brain hold/dampen) | MW-044 | **delivered**; persistence (MW-045), adapters (MW-046) and alerting (MW-047) open |

## Phase 2 — Market data and provider intelligence

| Work | Gaps |
| --- | --- |
| Provider registry split per capability (data, stream, history, account, submit, status, fills, positions, reconcile) | MW-010 |
| Scheduled connectivity probes with stored results | MW-010 |
| Quote source interface with provider timestamps, wired into the gateway (gate side delivered in increment 2; producer side open) | MW-012 |
| Event persistence, authenticated news adapters and material-event alerting | MW-045, MW-046, MW-047 |
| One new division adapter **only if** access is real; otherwise stay `UNAVAILABLE` | MW-011 |
| Market calendar sourced per instrument | MW-014 |
| Contract specifications with source URLs | MW-016 |
| Time-series sink decision (TimescaleDB or Parquet) and retention | MW-013 |

Gate: at least one division beyond Deriv has stored, fresh, provenance-bearing
data with provider timestamps, or the programme records a decision to stay at two
divisions and moves on. No invented timestamps.

## Phase 3 — Research and strategy proof

| Work | Gaps |
| --- | --- |
| Cost model: spread, commission, slippage where measurable | — |
| Out-of-sample and walk-forward wired into the strategy state machine | — |
| Strategy states enforced end to end (`RESEARCH_ONLY` … `APPROVED`) | — |
| Per-strategy drift thresholds | MW-019 |
| Model fitting pipeline and registry | MW-018 |
| Behaviour profiles produced by the scheduler on verified data | MW-017 |

Gate: a strategy reaches `WALK_FORWARD_TESTED` reproducibly, with costs, OOS
evidence and a recorded dataset hash. A backtest alone never advances a state.

## Phase 4 — B4 execution gateway completion

| Work | Gaps |
| --- | --- |
| Provider-timestamped quotes in the order path | MW-012 |
| Cash ledger and balance reconciliation | MW-021 |
| Risk inputs derived from rows; caller may only tighten | MW-022 |
| Amend/replace and bracket legs | MW-023 |
| Simulator state persisted | MW-024 |
| Execution failure-rate metric | MW-025 |
| One venue sandbox adapter, when credentials exist | MW-020 |

Gate: a deterministic simulated lifecycle end to end, plus one sandbox round trip
with venue-reported fills if credentials exist. Live stays disabled. B4 is not
declared complete without owner approval.

## Phase 5 — Mother Brain and agent hierarchy

| Work | Gaps |
| --- | --- |
| Agent registry: identity, supervisor, contract, permissions, budget, timeout, health, audit | MW-026 |
| Delegation authorization edges | MW-026, MW-034 |
| Mother Brain stays L0; no second orchestrator | — |
| Super Agent modes bound to the registry instead of the catalogue alone | — |

Gate: every agent has an identity and a supervisor; an unauthorized delegation is
refused; the existing orchestration tests still pass.

## Phase 6 — Super Agent Trader and ×100 market agents

| Work | Gaps |
| --- | --- |
| Division agents with a four-bot roster, only where data is verified | MW-027 |
| Entry/exit intelligence producing analysis, never orders | — |
| Portfolio-level aggregate risk across concurrent intents | MW-022 |
| Financial objectives with feasibility, milestones and failure conditions | — |

Gate: an agent exists only for a division with a verified dataset; analysis never
becomes an order without the full risk path; unsupported divisions stay visibly
unavailable.

## Phase 7 — Quantum finance

| Work | Gaps |
| --- | --- |
| Classical baseline registry with reproducible seeds | — |
| Quantum-inspired and simulator engines with benchmark harness | — |
| Evidence storage and claim gate (already implemented) extended to finance problems | MW-029 |
| Hardware adapter only with real access | MW-029 |

Gate: a quantum result is reproducible against a named classical baseline; no
advantage claim without repetitions on one specification; simulator results never
presented as hardware.

## Phase 8 — Buddy and permissioned objectives

| Work | Gaps |
| --- | --- |
| Durable task executor with leases, retries, cancellation, escalation | MW-028 |
| Permission tiers: read-only, research, prepare, execute-after-confirmation, pre-authorized recurring | MW-030 |
| Conversation state and memory | MW-030 |
| Explicit refusal for payments, transfers, purchases and live actions without authorization | MW-030 |

Gate: an objective executes durably and is auditable; a financial action without
an authorization record is refused; no silent permission escalation.

## Phase 9 — Universal LLM Router and resource management

| Work | Gaps |
| --- | --- |
| Router with roles, capability scoring, cost and latency budgets, fallback | MW-031 |
| Provider health and disagreement review | MW-031 |
| Usage ledger per user/agent/task/model | MW-032 |
| Limits, expiry, revocation, reconciliation | MW-032 |
| Agent concurrency and token budgets | MW-034 |
| Multi-account capital allocation as a separate, gated capability | MW-033 |

Gate: every routed call is accounted; an unconfigured provider is `unavailable`;
a limit blocks with a stable code; subscription tokens are never presented as
trading capital.

## Phase 10 — Advanced security and PQC

| Work | Gaps |
| --- | --- |
| AES-256-GCM in a `v2:` credential envelope | MW-040 |
| Hash-chained audit rows, signed digests | MW-037 |
| MFA enrolment and verification | MW-035 |
| API key issuance with scopes and rotation | MW-036 |
| Storage encryption, backups, restore drill | MW-038 |
| SBOM, image scan, artifact signing | MW-039 |
| Hybrid token signing when a reviewed PQC library is approved | MW-040 |

Gate: every security claim has a test; the crypto inventory reports
`quantum_safe: true` only when every entry is verified.

## Phase 11 — Workspaces and business surfaces

| Work | Gaps |
| --- | --- |
| Router with Home / Markets / Portfolio / Bots / Settings | MW-041 |
| Workspace per division, rendering only supported capabilities | MW-041 |
| Manual holdings with provenance and verification | MW-042 |
| Business workspace and betting skill as separate permissioned surfaces | MW-042 |

Gate: every workspace action calls a real endpoint; unsupported capabilities are
labelled; 375 px layout keeps 44 px targets and 16 px input text.

## Phase 12 — Integrated release verification

| Work | Gaps |
| --- | --- |
| Full regression: backend, frontend, migrations, docker | — |
| Failure injection: disconnect, stale data, worker crash, queue overload, provider failure, token exhaustion, duplicate task, timeout, reconciliation mismatch | — |
| Restore drill from backup | MW-038 |
| Release report with per-phase evidence and remaining limitations | — |

Gate: all critical workflows pass; the release report names every limitation; the
owner approves.

## Sequence of the next three increments

1. **Phase 1 truth fixes** (MW-001, MW-002, MW-003, MW-004, MW-005, MW-006):
   small, testable, and they remove false statements from the product surface.
2. **Phase 1 reliability** (MW-007, MW-008, MW-009): alerting, shared limits,
   health history.
3. **Phase 2 quote provenance** (MW-012): the single highest-value unblock, since
   it gates every strict execution mode.

## What this roadmap refuses to do

- Start Phase 6 before Phase 2 has verified data.
- Call the gateway complete because the simulator passes.
- Mark Phase 10 done because the roadmap exists.
- Merge anything into `main` without the owner.
