# Addendum implementation map

This map records what the advanced UI, agentic intelligence, market structure, institutional
quantitative trading, adaptive risk and cyber resilience addendum asks for, what the
repository already contains, what is missing, and the smallest change that closes each gap.

Nothing in this document is a claim that a capability is finished. Each item states its own
status using the project vocabulary: IMPLEMENTED, TESTED, VERIFIED, EXPERIMENTAL,
UNVERIFIED, UNAVAILABLE.

## Summary

| # | Area | Status after this increment |
| --- | --- | --- |
| 1 | Design styles and token system | IMPLEMENTED and TESTED |
| 2 | User appearance persistence | IMPLEMENTED, TESTED, VERIFIED in the running stack |
| 3 | Layout and responsive foundation | IMPLEMENTED for existing panels; full re-layout not started |
| 4 | Agentic intelligence governance | Contract-level design only; existing advisory pipeline documented |
| 5 | Market structure and regime memory | Existing behaviour profiles and regime detection; pattern memory partial |
| 6 | Institutional quantitative trading | Existing indicators, microstructure, portfolio and backtest modules; execution stays gated |
| 7 | Adaptive risk | Existing Risk Guardian with veto; adaptive thresholds not started |
| 8 | Cyber resilience | Existing security package; dependency and secret scanning in CI |
| 9 | Observability of appearance and UI health | Not started |
| 10 | Accessibility | Partial: contrast is measured; keyboard and screen-reader audit pending |
| 11 | Performance of the UI layer | Not measured for the new panel; backend latency baseline exists |
| 12 | Documentation and tests | This document, `docs/ui/APPEARANCE_SYSTEM.md`, and new tests |

---

## 1. Design styles and token system

- **Exists:** `backend/app/appearance/tokens.py` defines semantic tokens, seven styles in two
  modes, and a measured contrast report. `frontend/src/styles.css` now reads semantic
  variables instead of hardcoded hex values.
- **Missing before:** no token layer, no style catalogue, no contrast measurement.
- **Proposed and built:** `SemanticToken`, `DesignStyle`, `ColorMode`, `Theme`,
  `ContrastReport`, `style_catalog()`; CSS variables emitted by `applyTheme()`.
- **Files:** `backend/app/appearance/tokens.py`, `backend/app/api/appearance.py`,
  `frontend/src/theme.ts`, `frontend/src/styles.css`.
- **Data dependencies:** none. Tokens are static.
- **Security:** no credentials, no user data. Overrides are validated before storage.
- **Performance:** token application is a fixed set of CSS variable writes on the root
  element; no layout thrash beyond one style recalculation per change.
- **Tests:** `backend/tests/test_appearance.py` (contrast for every style and mode, token
  completeness, override validation), `frontend/src/AppearancePanel.test.tsx`.
- **Acceptance:** no style or mode reports a failing contrast pair; the panel offers every
  style even when a style is defined for one mode only.
- **Rollback:** delete the module and the panel; the interface returns to its defaults.

## 2. User appearance persistence

- **Exists:** `appearance_preferences` table, `app/appearance/preferences.py`,
  `GET`/`PUT /api/appearance/preference`.
- **Proposed and built:** per-user row keyed by `user_id`, UTC timestamps, JSON overrides,
  default preference returned when nothing is stored.
- **Data dependencies:** one row per user; no market data.
- **Security:** the row is scoped to the authenticated user; no cross-account read path.
- **Tests:** store round-trip, rejection of unknown style names, rejection of malformed
  colours, and rejection of overrides that break contrast.
- **Acceptance:** a saved preference survives a page reload and a backend restart.
  Verified manually on the Docker stack: saved Spatial + Light, reloaded, still applied.
- **Rollback:** drop the table; the panel falls back to defaults.

## 3. Layout and responsive foundation

- **Exists:** single-page dashboard with sidebar navigation and stacked panels; mobile
  breakpoints already present in `styles.css`.
- **Missing:** the future workspace navigation (Mother Brain, Market Intelligence, Strategies,
  Risk Center, Execution, Research Lab, Intelligence Journal, System Operations, Security) is
  not built. No mobile-first re-layout of the dense tables.
- **Proposed:** treat workspaces as routes, not sections, once more than three of them have
  real content. Do not add empty shells: a workspace appears when its data does.
- **Files:** `frontend/src/Dashboard.tsx`, `frontend/src/styles.css`.
- **Tests:** none yet for layout; the acceptance check is manual at 375 px, 768 px and
  1440 px with real content.
- **Rollback:** navigation changes are additive.

## 4. Agentic intelligence governance

- **Exists:** `app/orchestration/mother_brain.py` (advisory decisions, never routed to a
  broker), `app/intelligence/{director,champion,drift}.py`, `app/super_agent.py`,
  `app/agent_team.py`, `app/validation/`.
- **Missing:** an explicit policy object that records which agent may read which dataset and
  which actions require human approval; per-agent audit trail beyond the existing audit log.
- **Proposed:** a `AgentPolicy` contract with allowed tools, allowed datasets, spend limits and
  a mandatory approval gate for anything that would place an order. Reuse `app/security/audit.py`
  instead of a second audit trail.
- **Data dependencies:** audit events, agent runs, model versions.
- **Security:** agent output must never bypass Risk Guardian; the veto path is already the only
  route to execution.
- **Tests:** policy denial tests, approval-gate tests, audit completeness tests.
- **Rollback:** policy is a new module; removing it leaves the advisory pipeline unchanged.

## 5. Market structure and regime memory

- **Exists:** `app/markets/behaviour.py` (behaviour profile built from a price series and
  persisted as `MarketBehaviourProfile`), `app/quant/regimes.py`, `app/quant/microstructure.py`,
  `app/markets/quotes.py`, `app/markets/registry.py`.
- **Missing:** a pattern memory that stores recurring structures with their outcome, and a
  retrieval path that feeds strategy selection. Regime labels exist but are not yet linked to
  strategy performance history.
- **Proposed:** a `PatternRecord` model (instrument, pattern family, parameters, window,
  observed outcome, provenance) plus a read API; retrieval by similarity stays offline until
  the sample size justifies it.
- **Data dependencies:** OHLC or tick aggregates. Do not store raw tick history in PostgreSQL;
  keep aggregates in the primary database and push tick archives to object storage.
- **Security:** provenance is mandatory; an unlabelled pattern must not be presented as
  evidence.
- **Tests:** profile determinism on a fixed series, pattern persistence, provenance rejection
  when the source is missing.
- **Rollback:** additive tables.

## 6. Institutional quantitative trading

- **Exists:** `app/quant/{indicators,microstructure,optimize,options,portfolio,regimes,stochastic,volatility,registry}.py`,
  `app/research/{backtest,strategies,sweep,metrics,datafeed,series}.py`,
  `app/execution/{gateway,router,orders,sizing,lifecycle,evidence,modes}.py` with adapters,
  `app/execution/contracts.py`.
- **Missing:** a strategy registry with versioning and promotion criteria, walk-forward
  validation wired to the research scheduler, and per-division strategy isolation.
- **Proposed:** `StrategyVersion` model (parameters, code revision, dataset version, metrics,
  promotion state), promotion only on out-of-sample evidence recorded by the backtest runner.
  Live execution stays disabled by default (`app/execution/modes.py`).
- **Data dependencies:** backtest runs, dataset versions, execution evidence.
- **Security:** no strategy may be promoted without a recorded validation run; no execution
  adapter may be enabled by configuration alone.
- **Performance:** backtests run in the worker, not in the request path.
- **Tests:** registry versioning, promotion refusal without evidence, backtest reproducibility
  on a fixed dataset.
- **Rollback:** new tables and a read-only API.

## 7. Adaptive risk

- **Exists:** `app/orchestration/risk_guardian.py` and `risk_metrics.py` with veto authority,
  drawdown and exposure limits, `app/execution/sizing.py`, `app/validation/risk_scenarios.py`.
- **Missing:** thresholds that adapt to observed volatility while staying bounded, and a record
  of why a threshold moved.
- **Proposed:** keep hard limits absolute; allow only the *usage* thresholds inside them to
  adapt, with every change written to the audit log together with the evidence window.
- **Security:** adaptation must never raise a hard limit. A test must fail if it does.
- **Tests:** property test that an adaptive threshold never exceeds its hard bound; replay test
  that a drawdown event still blocks execution.
- **Rollback:** adaptive layer is optional and disabled by default.

## 8. Cyber resilience

- **Exists:** `app/security/{passwords,tokens,mfa,rbac,rate_limit,headers,audit,redaction,crypto,crypto_inventory}.py`,
  `app/validation/security_checks.py`, CI secret scanning, dependency checks.
- **Missing:** a documented key-rotation runbook for broker credentials, and an inventory check
  that fails the build when a secret-shaped string appears in the frontend bundle.
- **Proposed:** rotation runbook in `docs/security/`, plus a CI step that greps the built assets
  for token-shaped strings.
- **Tests:** redaction tests, rate-limit tests, header tests already exist; add a bundle scan.
- **Rollback:** CI step only.

## 9. Observability of the UI layer

- **Exists:** `app/observability/latency.py` and `docs/operations/LATENCY_BASELINE.md` for the
  API.
- **Missing:** client-side measurement of panel render time and failed requests.
- **Proposed:** record request duration and failure counts per panel, expose them on the system
  status panel, and never display a fabricated "healthy" state when no measurement exists.
- **Tests:** none until the endpoint exists; then contract tests.
- **Rollback:** additive endpoint.

## 10. Accessibility

- **Exists:** measured contrast per style; `focus` token with a visible focus ring; 16 px input
  text and 44 px touch targets already used in the existing stylesheet.
- **Missing:** keyboard traversal audit, screen-reader labels on icon buttons, and reduced-motion
  verification in a real browser.
- **Proposed:** audit with keyboard only, then add `aria-label` where an icon carries meaning.
- **Tests:** the reduced-motion path is covered by unit tests; browser verification is manual.
- **Rollback:** additive attributes.

## 11. Performance of the UI layer

- **Exists:** backend latency baseline measured on the Docker stack.
- **Missing:** before/after measurement for the appearance work.
- **Proposed:** measure time-to-interactive and panel render time before and after tokenising
  the stylesheet. No claim of improvement is made here, because no measurement was taken for
  this change.
- **Rollback:** not applicable.

## 12. Documentation and tests

- **Added:** `docs/ui/APPEARANCE_SYSTEM.md`, this map, backend appearance tests, frontend panel
  tests.
- **Verification:** see the pull request body for the exact test counts and CI run identifiers.
  A number is only reported after it has been observed.
