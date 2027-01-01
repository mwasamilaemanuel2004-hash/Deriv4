# Addendum — Buddy multi-domain skills and Mother Brain separation

Added 2026-12-30 to the consolidated master plan, on the owner's instruction. Documentation only: no branch, no PR,
no code, no schema, no configuration change.

## 0. What already exists (inspected, not assumed)

The addendum's biggest risk is building a second skill registry next to one that already exists. It does exist, on
the Phase 4 line:

| Component | File | What it really is |
| --- | --- | --- |
| Capability catalogue | `backend/app/super_agent/catalog.py` | `Capability` enum (12 trading-intelligence capabilities), `AgentMode` bundles, per-capability implementation status **and a probe** that imports the providing module so a deleted service cannot keep claiming to work. `FINANCIAL_PERMISSIONS` (`trade.write`, `trade.live`) are fenced off from every mode. |
| Buddy | `backend/app/super_agent/buddy.py` | Deterministic rule-based intent classifier: 8 intents, `Route(intent, mode, capability, requires_approval, explanation, limitations)`. Its docstring states it is not a model and is built to be testable and explainable. |
| Objective / planning / entitlement / bots | `backend/app/super_agent/{objectives,planning,entitlements,bots,feasibility,quantum_claims}.py` | Bounded task lifecycle, plans, entitlement checks, capability refusal when the module is absent. |
| Mother Brain | `backend/app/orchestration/{mother_brain,risk_guardian,supervisor,delegation,agent_policy,agent_runtime,risk_metrics}.py` | The L0 orchestration and the risk veto. |
| Connectors | `backend/app/markets/connectors.py` + `scripts/report_connector_coverage.py` | Connector framework with a coverage report. |
| UI | `frontend/src/{SuperAgentPanel,AgentsPanel}.tsx` | Modes, entitlements, objectives, read/cancel; bounded task submission with approval state. |
| Tests | `tests/test_api_super_agent.py`, `tests/test_super_agent_bots.py`, `tests/test_market_connectors.py` | Part of the 2682 that pass. |

So the honest position is: **Buddy and a capability catalogue already exist; they are single-domain (trading
intelligence) and rule-based.** The addendum asks to widen the domain space, not to invent the substrate.

## 1. The separation, written as a rule

```
Mother Brain  ── trading only ──> DATA → INTELLIGENCE → STRATEGY → HARD RISK → EXECUTION
Buddy         ── multi-domain ──> Skill registry → Skill → (domain tools/connectors)
```

- Mother Brain keeps every responsibility it has today and gains none of Buddy's domains.
- Buddy may read trading summaries (read-only reports) but has no path into the execution gateway.
- An Aviator request may never reach the trading strategy engine; the trading engine may never size a bet.
- A skill failure is contained: it returns a typed error to Buddy, and neither Mother Brain nor other skills see it.

## 2. Classification of every addendum requirement

Actions: REUSE, FIX, EXTEND, INTEGRATE, OPTIMISE, CREATE, BLOCKED.

| # | Requirement | Existing thing to build on | Action | Stage | Evidence required |
| --- | --- | --- | --- | --- | --- |
| S1 | Skill registry with identity, domain, version, lifecycle, dependencies, tools, permission + data boundaries, execution mode, error handling, health, audit | `super_agent/catalog.py` (status + probe pattern), `Capability` enum | **EXTEND** — add `Skill` records beside `Capability` in the same catalogue; one registry, not two | 10.1 | probe refuses a skill whose module is missing; lifecycle transitions tested |
| S2 | Independent install/enable/disable/update per skill | `entitlements.py`, `feasibility.py` | **EXTEND** | 10.1 | disabling one skill leaves others and Mother Brain green |
| S3 | Buddy orchestration: understand → domain → select skill → reuse → request permission → execute in bounds → verify → report | `buddy.py` (`classify_request`, `Route`, limitations) | **EXTEND** — add a domain dimension and skill selection; keep it deterministic and explainable | 10.2 | routing table test: Aviator ≠ execution engine, dropshipping ≠ strategy engine |
| S4 | Isolation: one skill's failure cannot crash Mother Brain | `orchestration/delegation.py`, `supervisor.py` patterns | **CREATE** (a guard wrapper) — small, tested against an injected failing skill | 10.2 | fault-injection test |
| S5 | **A. Betting skill** (Aviator/crash, sports where legal): odds, EV, bankroll, result tracking, honest "random ≠ predictable" | nothing | **CREATE** — new domain package, separate bankroll table, legality gate, responsible-use controls | 10.3 | simulator tests, legality refusal, no guaranteed-profit claim anywhere in output |
| S6 | **B. Dropshipping / e-commerce** skill | `markets/connectors.py` framework | **EXTEND** (framework) + **CREATE** (provider adapters) | 10.4 | fake-server tests; every purchase/publish action behind explicit approval |
| S7 | **C. AI video / media** skill | none | **CREATE** — orchestration only; the generation itself is an external tool, never simulated | 10.5 | honest `UNAVAILABLE` when no provider configured |
| S8 | **D. Gaming / game development** skill | none | **CREATE** | 10.6 | code/test loop on a sandbox project |
| S9 | **E. General external operations** (research, coding, documents, automation, data, education) | Buddy `SIMPLE_QUESTION`, existing tools | **EXTEND** | 10.7 | per-skill tests |
| S10 | Connectors: inspect before adding, reuse framework, no fabricated success | `markets/connectors.py`, coverage script | **REUSE** + **EXTEND** | 10.4 | coverage report lists real vs catalogued |
| S11 | Consequential external actions need user authorization | `catalog.FINANCIAL_PERMISSIONS` pattern, execution authorization | **EXTEND** — a general "consequential action" scope, separate from `trade.*` | 10.1 | test: purchase/publish blocked without approval |
| S12 | UI "Buddy Skills" area: installed/available, status, enable/disable, config, permissions, connectors, history, errors, install/update | `SuperAgentPanel.tsx` | **CREATE** panel, **REUSE** API client patterns (Phase 8's validation-first client) | 10.8 | e2e: no fake green, disabled skill shows honest state |
| S13 | Trading and betting stay separate domains in UI **and** data | `ConnectionsPanel`, capital views | **EXTEND** | 10.3 | separate bankroll/performance views, no merged totals |
| S14 | Legal restrictions, age, jurisdiction for betting | nothing | **CREATE** (gate) — **BLOCKED** until the owner states target jurisdictions | 10.3 | refusal path tested; no activation without it |
| S15 | Mother Brain regression after all of the above | `orchestration/` + its tests | **REUSE** (proof, not code) | 10.9 | full suite green; decision trace unchanged |

## 3. Stage gates added to the plan

| Stage | Scope | Gate |
| --- | --- | --- |
| 10.1 | Registry extension + isolation guard + consequential-action scope | catalogue probe refuses missing modules; fault injection contained |
| 10.2 | Buddy domain routing + skill selection | routing table reviewed; deterministic trace stored |
| 10.3 | Betting domain (separate bankroll, legality gate) | **blocked on S14 jurisdictions**; simulator tests otherwise |
| 10.4 | E-commerce domain + connectors | fake-server tests, approval gate proven |
| 10.5 | Media domain | honest UNAVAILABLE without provider |
| 10.6 | Gaming domain | sandbox project loop |
| 10.7 | General operations skills | per-skill tests |
| 10.8 | Buddy Skills UI | e2e with honest states |
| 10.9 | Mother Brain + full regression | both suites green together |

Stage 10 runs **after** stages 1–9. It cannot start before the base decision, because every one of these skills lands
in the Phase 4 catalogue that the base decision keeps or discards.

## 4. Things this addendum must never become

- A second skill registry, a second Buddy, or a "Buddy Brain".
- Aviator/crash "prediction" presented as a trading signal, or trading capital used as betting bankroll.
- A betting or e-commerce action executed without explicit user approval for that specific action.
- Any claim of a working external integration without a provider response as evidence.
- A Mother Brain change made "to accommodate" a Buddy skill.
