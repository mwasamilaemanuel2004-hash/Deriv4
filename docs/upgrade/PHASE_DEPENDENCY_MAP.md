# Phase Dependency Map

The upgrade programme has twelve implementation phases. They are not a
renumbering of the official project roadmap; the mapping is in the last section.

## Why the order is fixed

```
P0  baseline + gap register
 │
 ├─► P1  reliability and truth ──────────────┐
 │      (health, scheduler, alerts, claims)  │
 │                                           │
 └─► P2  market data + provider registry ────┤
        (provenance, timestamps, adapters)   │
             │                               │
             ▼                               │
        P3  research + strategy proof ───────┤
        (costs, OOS, walk-forward, states)   │
             │                               │
             ▼                               │
        P4  B4 execution gateway ────────────┤  P1 may ship
        (quote freshness, ledger, venues)    │  security fixes
             │                               │  earlier
             ▼                               │
        P5  Mother Brain + agent hierarchy ──┤
             │                               │
             ▼                               │
        P6  Super Agent Trader + ×100 ───────┤
             │                               │
             ▼                               │
        P7  quantum finance ─────────────────┤
             │                               │
             ▼                               │
        P8  Buddy + objective execution ─────┤
             │                               │
             ▼                               │
        P9  LLM router + usage accounting ───┤
             │                               │
             ▼                               │
        P10 advanced security + PQC ─────────┘
             │
             ▼
        P11 workspaces + business surfaces
             │
             ▼
        P12 integrated release verification
```

## Hard dependencies (a phase cannot start before its inputs exist)

| Phase | Requires | Why |
| --- | --- | --- |
| P1 | P0 register | Fixes are chosen from verified gaps, not from memory |
| P2 | P1 health truth | A data adapter that cannot be monitored is a new blind spot |
| P3 | P2 verified data | A backtest on unverified data proves nothing |
| P4 | P3 strategy states + P2 quote timestamps | Execution needs an approved strategy and a fresh quote |
| P5 | P4 risk path | An orchestrator that can reach a venue without Hard Risk is a hazard |
| P6 | P5 hierarchy + P2 divisions | A ×100 agent needs a supervisor and a data source |
| P7 | P3 reproducible research | Quantum benchmarks are only meaningful against a verified classical baseline |
| P8 | P5 hierarchy + P4 gateway + P6 agents | An objective executor acts through agents and the gateway |
| P9 | P8 task volume | A router without accounted callers cannot be costed |
| P10 | P1 claims discipline | Security controls must be testable before they are claimed |
| P11 | every backend capability it displays | A workspace must not invent what the API cannot serve |
| P12 | all of the above | Integration proves the seams, not the parts |

## Gates

Each gate is a stop condition. Passing a gate requires evidence, not effort.

| Gate | Exit criteria | Currently |
| --- | --- | --- |
| P0 | Gap register complete; baseline recorded; no claim without evidence | **PASSED** (this document set) |
| P1 | Health reflects reality; every self-description matches a registry; alert delivery recorded or explicitly absent; no false security-coverage claim | OPEN |
| P2 | At least one new division with verified provenance and timestamps, or an explicit decision to stay at two | OPEN |
| P3 | A strategy can reach `WALK_FORWARD_TESTED` with costs and OOS evidence, reproducibly | OPEN |
| P4 | Deterministic simulated lifecycle demonstrated end to end; quote freshness from a provider; live still disabled | OPEN (simulator done, provider timestamp missing) |
| P5 | Every agent has identity, supervisor, permissions and audit; Mother Brain still L0 | OPEN |
| P6 | A division agent coordinates its roster on verified data; no unproven strategy deployed | OPEN |
| P7 | A quantum result reproducible against a classical baseline; no advantage claim without evidence | OPEN |
| P8 | An objective executes durably with permissions, retries, cancellation and audit | OPEN |
| P9 | Router selects, falls back and accounts for every call; unconfigured providers `unavailable` | OPEN |
| P10 | Every security claim has a test; PQC status truthful | OPEN |
| P11 | Every workspace action hits a real endpoint; unsupported surfaces say so | OPEN |
| P12 | Full regression, failure injection, restore drill, release report | OPEN |

## Early work that does not violate the order

These items are independent and may be done inside P1 even though they belong to
a later phase, because they close a false claim or a live weakness:

- MW-005, MW-006 (security-check truthfulness).
- MW-008 (rate limiting) — the current control weakens as workers scale.
- MW-037 (audit chaining) — a tamper-evident audit is a precondition for trusting
  every later phase's evidence.

## Mapping to the official project roadmap

The repository's own roadmap (`docs/roadmap/PHASE_2_TO_5.md`) numbers phases 1–6
by product milestone. The programme phases above are implementation phases and
must not be confused with them.

| Programme phase | Official roadmap equivalent |
| --- | --- |
| P0–P1 | Phase 1 hardening, continued |
| P2 | Phase 2 (market intelligence and data) |
| P3 | Phase 3 (research and validation), continued |
| P4 | Phase 4B/4C/4D (quant, operationalization, B4/B5) |
| P5–P6 | Phase 5A/5B (agents, autonomous research) |
| P7 | Phase 3 quantum research, continued |
| P8–P9 | Phase 5C (adaptive multi-agent operations) |
| P10 | Phase 6 (advanced security) |
| P11 | Phase 1 frontend foundation, continued |
| P12 | Release gate for every phase |

No historical phase is renumbered. A programme phase that delivers part of an
official phase does not mark that official phase complete.

## Blocker register

| Blocker | Blocks | Owner action needed |
| --- | --- | --- |
| Deriv connectivity (HTTP 520, B1) | P2 deriv verification, P3 data | Re-run the probe from the deployment network |
| No provider sandbox credentials | P4 real venue, MW-020 | Provide sandbox access |
| No verified access for forex, stocks, commodities, indices, metals | P2, P6 | Provide credentials or confirm the divisions stay unavailable |
| No reviewed PQC library | P10 PQC steps 4–5 | Approve a dependency |
| No quantum hardware provider | P7 hardware claims | Provide access or accept simulator-only |
| No secret manager | P10 secret handling | Choose a deployment secret store |
| Owner approval | PR #5 merge, live trading, P12 release | Explicit approval |
