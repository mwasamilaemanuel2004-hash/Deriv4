# Phase 4 pre-merge hardening

Scope: the four findings from the independent PR #5 audit, the phase-numbering
correction, and the provider-intelligence foundation. Branch:
`phase4-master-reconciliation`. No merge, close, retarget or approval was
performed.

## 1. Findings and resolutions

| ID | Type | Origin | Severity | Resolution |
| --- | --- | --- | --- | --- |
| F1 | documentation | consolidation of PR #3 and PR #4 | P2 | restored the bullet, corrected both matrix claims |
| F2 | documentation (closure criteria) | blocker register rewrite | P2 | B3 gained a required-work line, B10a a closure test |
| F3 | code + test | PR #2 introduced `SystemPanel` | P2 | capability resolution from detailed keys, realistic fixtures |
| F4 | test gap | Phase 4B | P3 | `LookaheadMetaTests` committed |

### F1 — the lost `base_url` bullet

- **Symptom.** `docs/testing/TEST_STRATEGY.md` jumped from the retry bullet
  straight to the candle-window bullet. PR #4 had a line between them: "A
  non-http(s) `base_url` is refused before any request is made."
- **Root cause.** The two copies of the file were merged by hand; the bullet sat
  on a line that the merge treated as PR #3's and was dropped. The reconciliation
  matrix then described the merge as it was intended, not as it happened, in two
  places (§4 resolution row and §5 item 4).
- **Impact.** Documentation only. The guard is in
  `CoinbasePublicClient.__init__` (raises `ValueError` for a scheme other than
  http/https) and `test_non_http_base_url_is_refused` covers `file://` and
  `ftp://`. Nothing could have executed an order or fetched data over an unsafe
  scheme because of this.
- **Fix.** Bullet restored in place; matrix §4 now says it was dropped and
  restored; §5 item 4 says the same and states that the behaviour never left the
  code.
- **Regression risk.** None: prose only. The matrix is the record future audits
  will read, which is why the claim mattered.

### F2 — closure criteria

- **Symptom.** The register states that every open blocker names four things:
  responsible component, required work, objective closing evidence and a
  verification procedure. B3 had no required-work line; B10a had no closure
  test.
- **Root cause.** B3 and B10a were written last, by different passes, against a
  template that was applied loosely.
- **Fix.** B3 now says what must happen (close B1 or B2 for one dataset, then run
  one replay and one champion evaluation through the existing proof gate, no new
  code needed for the replay). B10a now names the closure test (a `ModelVersion`
  or backtest row whose `dataset_hash` equals the verified Coinbase version,
  produced by the pipeline rather than hand-edited).
- **Status.** No blocker changed state. B1, B3, B4, B5, B9, B10 remain open;
  B2 remains PARTIAL; B10a remains partially lifted.

### F3 — the integration table showed nothing for real adapters

- **Symptom.** The System panel's integration table rendered a blank Adapter cell
  and a blank Market-data cell for `deriv` and `coinbase`, while unavailable
  providers rendered "Unavailable". Deriv's disconnection was therefore not
  visible anywhere in the UI.
- **Root cause.** The component read `capabilities.connection` and
  `capabilities.market_data`. Those summary keys exist only on the eight
  placeholder descriptors built by `UnavailableAdapter`. Real adapters publish
  detailed keys (`websocket_connection`, `public_market_data`, `tick_history`,
  `contract_execution`, …). The component test mocked the summary shape, so it
  passed against a payload the API never returns.
- **Fix.** The table resolves the detailed keys
  (`connection` → `websocket_connection`; `market_data` → `public_market_data` →
  `tick_history`) and prints "Not declared" when a provider has no connection-style
  capability, so a cell is never silently empty. `CoinbaseAdapter` now declares
  `connection=tested`, which is what its live public-API run established.
  The column is titled "Adapter" and a line under the table says that live
  connectivity is only known from a probe.
- **Tests.** The fixture now uses the real deriv, coinbase and ultron descriptor
  shapes and asserts Implemented, Tested and Not declared.
- **Scope correction.** The task assumed F3 existed on `main`. It does not: `main`
  has no `SystemPanel.tsx` and no `/api/system/integrations`. The defect entered
  with PR #2. A branch from `main` would have been an empty change, so the fix
  lands on this branch as one self-contained commit that can be backported if the
  owner prefers a separate PR.

### F4 — the meta-test was never committed

- **Symptom.** Three documents describe a look-ahead meta-check ("the test fails
  against a deliberately centred SMA"), but no such test existed.
- **Root cause.** The check was run once, by hand, during the Phase 4B review and
  recorded as if it were part of the suite.
- **Fix.** `LookaheadMetaTests` patches `indicators.sma` with a centred window and
  with a one-bar-ahead shift and asserts that
  `LookaheadTests.test_no_indicator_revises_an_earlier_bar` fails; a third test
  asserts the real SMA passes. The claim in the documents is now enforced by CI
  rather than remembered.

## 2. Phase numbering correction

The roadmap called the worker, queue, governance, incidents, authorizations and
execution modes "Phase 5 delivered". Under the owner-agreed numbering those are
Phase 4 operational components.

Changed:

- `docs/roadmap/PHASE_2_TO_5.md`: six-phase table, 5A/5B/5C sub-stages, Phase 6
  as a separate security phase, and a note that the earlier numbering was wrong.
  The former "Phase 5 — Live deployment and scale" is now "Phase 4D —
  Operational hardening". Historical dates and the institutional-validation
  caveat are preserved.
- `docs/architecture/AUTONOMOUS_OPERATIONS.md`, `TECHNICAL_DEBT.md`,
  `INSTITUTIONAL_VALIDATION.md`, `TEST_STRATEGY.md`: the four remaining "Phase 5"
  labels that referred to delivered work now say Phase 4D. References to
  agent-to-agent coordination stay as Phase 5, because that is Phase 5C and it is
  not implemented.
- `app/api/system.py`: `/api/system/health` and `/api/system/architecture` report
  `phase-4-quantitative-trading` instead of `phase-5-autonomous-operations`.
  Nothing about Phase 5 exists to report.
- `tests/test_migrations.py`: two test names said `phase5`; they now say
  `operational`, because migration 0006 added the operational tables, not
  autonomous intelligence.

## 3. Provider intelligence foundation

New, and deliberately separate from the adapter registry:

- `app/integrations/provider_facts.py` — published contract specifications and
  fees, each with a source URL, a checked date and a status. Validation rejects a
  verified fact without a value, a fee written as a percentage, a duplicate
  provider/division pair and a verified access state without a source.
- `GET /api/system/provider-facts` — read-only, requires `system.read`, returns
  the facts plus a summary. An empty instrument list means "not verified", never
  "unavailable".
- `app/markets/sizing.py` — forex, CFD, crypto (linear and inverse), futures and
  Deriv stake sizing from a risk budget, with step rounding and explicit
  rejection when the minimum order exceeds the budget.
- `tests/test_provider_facts.py` (18), `tests/test_position_sizing.py` (34).

What was **not** created: a second provider registry, a second adapter layer, a
second execution path, or a new orchestration component.

## 4. Verification

| Gate | Command | Result |
| --- | --- | --- |
| Backend | `PYTHONPATH=tests ../.venv/bin/python -m pytest -q` | 730 passed, 63 subtests, 0 skipped |
| Lint / format | `ruff check .`, `ruff format --check .` | clean, 147 files formatted |
| Types | `mypy app` | no issues in 95 files |
| Security | `bandit -r app -ll -q` | no findings |
| Registry | `scripts/generate_capability_registry.py --check` | up to date |
| Frontend | `npm run lint`, `typecheck`, `test`, `build` | clean, 38 tests, built |
| Docker | `docker compose build`, `up -d`, health, migrations | see the final report |

## 5. Merge sequence (not executed)

1. This branch is reviewed and merged into `phase4-research-validation` as a
   fast-forward (its head is an ancestor of this branch).
2. PR #2 merges to `main` with a **merge commit**, never a squash: a squash
   commit is not an ancestor of PR #5 and degrades the next merge to 24 add/add
   conflicts.
3. PR #3 and PR #4 are closed as superseded after PR #5 lands: their content is
   in this branch, and merging them would re-apply the Coinbase commit and force
   documentation conflicts.
4. Nothing is merged, closed or retargeted without explicit owner approval.

## 6. Rollback

- Documentation and test commits: `git revert <sha>`.
- F3: `git revert <sha>` restores the previous rendering; no schema or data
  change is involved.
- Provider facts and sizing are additive modules with no database effect; a
  revert removes the endpoint and the tests together.
- No migration was added in this pass, so no database rollback is needed.
