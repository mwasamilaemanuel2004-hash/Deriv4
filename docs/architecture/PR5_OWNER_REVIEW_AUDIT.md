# PR #5 owner-review audit — merge safety and Phase 4 integrity

Read-only audit performed 2026-12-15 UTC on `phase4-master-reconciliation`.
Nothing was merged, closed, approved, retargeted, force-pushed or deleted; no
provider probe was run; no commit was made for this report (it is a working-tree
file so the audited history stays exactly as reviewed).

## 1. What was audited

| Ref | SHA | State at audit time |
| --- | --- | --- |
| `main` | `648fbfef` | base of PR #2 |
| PR #2 `phase4-research-validation` | `dcd1f347` | OPEN, draft |
| PR #3 `phase4b-quant-research` | `12cc8d47` | OPEN, draft |
| PR #4 `phase4-coinbase-marketdata` | `28c2b3a8` | OPEN, draft |
| PR #5 `phase4-master-reconciliation` | `36f41a73` | OPEN, draft, MERGEABLE |

CI on the audited head: run `49624886052` — Backend, Frontend, Docker stack all
`success`. Working tree clean at `36f41a7`.

## 2. Verification of the five reported fixes

### A. Roadmap documentation — PASS

- `docs/roadmap/PHASE_2_TO_5.md` contains `2026-12-15` (PR #4's verification
  date) and the phrase "institutionally validated" exactly once, inside the
  Phase 4 caveat.
- `docs/architecture/BLOCKER_REGISTER.md` heading: `## B3. Phase 4 cannot be
  called institutionally validated — OPEN`.
- Status diff `dcd1f34 → 36f41a7` shows no silent closure: B1, B3, B4, B5, B9
  stay `OPEN`; B6/B7/B8 were already `CLOSED (2026-12-13)` before this branch;
  B2 moved `OPEN → PARTIAL` with dated evidence; B10/B10a were added.

### B. Look-ahead protection — PASS, with one gap (F4)

- `tests/test_quant_indicators.py::LookaheadTests._every_indicator` holds **22**
  entries — one per public function in `app/quant/indicators.py`, including
  `crossover` and `trend_strength`.
- The test shocks only the final bar (close ×1.25, high ×1.40, low ×0.80,
  volume ×50) and asserts `left[:-1] == right[:-1]` for every output line of
  every indicator.
- Meta-check run in this audit, by monkey-patching `indicators.sma`:

  | Replacement | Caught? |
  | --- | --- |
  | Centred window (5 bars of future data) | **yes** |
  | Forward-shifted window (1 bar of future data) | **yes** |
  | Constant output (no computation) | no |

  The blind spot is expected and acceptable: the test proves *causality*, not
  correctness; correctness is covered by the hand-computation tests.
- Alignment, warm-up, NaN and indexing are covered separately:
  `test_sma_is_the_same_length_as_the_input`,
  `test_window_larger_than_series_returns_all_nan`,
  `test_sma_matches_hand_computation_and_pads_warmup`,
  `test_vwma_with_zero_volume_is_nan_not_infinity`,
  `test_zero_range_is_nan_not_fifty`,
  `test_spans_are_displaced_and_cannot_see_the_future`,
  `test_a_changed_bar_moves_only_the_displaced_value`.
- **Gap (F4):** the centred-SMA meta-check is *not committed*. Three documents
  describe it as if it were part of the suite (`PR5_MERGE_READINESS_AUDIT.md`
  lines 88 and 141, `TEST_STRATEGY.md` line 367). The claim is true — it was
  reproduced here — but nothing in CI would notice if `LookaheadTests` were
  later weakened.

### C. ADX convention — PASS

`app/quant/indicators.py`:

- `_true_range` writes `high[0]-low[0]` at bar 0 and, from bar 1 on, the maximum
  of range and the two gaps to the **previous close**.
- `adx()` then drops bar 0 (`_true_range(...)[1:]`) and smooths with `_wilder`,
  whose first value is the plain sum of the first `window` entries.
- Consequently `+DI`/`-DI` are first finite at bar `window` (14) and `ADX` at
  `2*window - 1` (27), because `adx_out[first:] = _wilder(dx[first:], span)/span`
  seeds ADX with the mean of the first `window` DX values.

Independent loop implementation (this audit, `n=160`, seed 7):

| Series | First finite bar | Max abs difference | NaN mask identical |
| --- | --- | --- | --- |
| `plus_di` | 14 | 0.0 | yes |
| `minus_di` | 14 | 0.0 | yes |
| `adx` | 27 | 2.13e-14 | yes |

`test_adx_starts_at_the_conventional_bar` pins bars 14/14/27. The tolerance test
the brief refers to is the cross-implementation agreement above (2.1e-14 ≪ 1e-12);
there is no *committed* numerical ADX reference — the committed ADX tests are the
monotone-uptrend case (`ADX = 100` exactly), the mirrored downtrend, the
0–100 bounds and the short-series case.

### D. UI truthfulness — PARTIAL (finding F3)

Passing parts:

- Divisions table renders `division.execution_available ? "adapter present" :
  "no adapter"` (`SystemPanel.tsx:147`), asserted by
  `SystemPanel.test.tsx:123-124`.
- `OperationsPanel.tsx:242` uses `"adapter present"` / `"unavailable"`.
- The live-trading banner is data-driven, not hard-coded:
  `health.execution.live_trading_enabled ? "enabled" : "disabled"`
  (`SystemPanel.tsx:107-108`); the running stack reported
  `live_trading_enabled: false` and `mother_brain_routes_orders: false`.
- No fabricated balance, P&L, position or connectivity: with no account the
  dashboard shows `—` and "Connect an account to see balance".

Failing part — **the integration table's Connection and Market-data columns are
blank for every provider that actually exists**:

- The panel reads `integration.capabilities.connection` and
  `integration.capabilities.market_data` (`SystemPanel.tsx:170-176`).
- The descriptors for `deriv`, `coinbase` and `ultron_mcp` do **not** publish
  those keys; they publish `websocket_connection`, `public_market_data`, etc.
  Only the eight placeholder providers in `app/integrations/unavailable.py`
  publish `connection`/`market_data`.
- Measured in the running container:

  ```
  deriv                connection=False market_data=False
  coinbase             connection=False market_data=False
  ultron_mcp           connection=False market_data=False
  binance … dse        connection=True  market_data=True
  ```

- Effect: for Deriv the panel shows an empty Connection cell and an empty
  Market-data cell, while for Binance (which cannot be used at all) it shows
  "Unavailable". Deriv's disconnection is therefore **not represented in the
  UI at all** — it is only visible through `POST /api/system/integrations/
  deriv/probe` (requires `system.operate`) and in the blocker register.
- The component test mocks `capabilities: { connection, market_data }`, a shape
  the backend never produces, so the suite cannot catch this.
- This predates PR #5 (it is present at `dcd1f34` and on `main`); PR #5 neither
  causes nor fixes it. It does mean the brief's question "is Deriv disconnected
  represented honestly?" answers **no**: nothing false is claimed, but the
  truthful state is not shown.

### E. Blocker closure criteria — PARTIAL (finding F2)

Four elements were required per blocker: responsible component, required work,
objective closing evidence, test/verification procedure.

| Blocker | Component | Required work | Closing evidence | Test/procedure |
| --- | --- | --- | --- | --- |
| B3 | yes | **implicit only** | yes (run id + dataset hash) | yes (`GET /api/validation/runs/{id}`) |
| B4 | yes | yes ("the gateway … does not exist yet") | yes | yes (reconciled `executions` row) |
| B5 | yes ("none exists yet; producer is `app/governance/`") | yes (adapter + retry policy) | yes | yes (delivery record, retry, dead-letter) |
| B9 | yes | **implicit only** ("the worker that would call it") | yes | yes (profile row + dataset hash) |
| B10 | yes | yes | yes | yes (registry moves `data_required → implemented`) |
| B10a | yes | yes | yes (full hash) | **absent — no `Closure test:` line** |

No blocker was silently closed (see A). B3 and B10a do not yet carry all four
elements in explicit form.

## 3. Remaining defects

| ID | Severity | In PR #5 scope? | Description |
| --- | --- | --- | --- |
| F1 | P2 | yes | `docs/testing/TEST_STRATEGY.md` lost PR #4's bullet "A non-http(s) `base_url` is refused before any request is made", while `PR_RECONCILIATION_MATRIX.md` §3 records that bullet as taken from PR #4. The behaviour is still implemented (`app/integrations/coinbase.py:286-288`) and tested (`test_non_http_base_url_is_refused`); only the sentence and the matrix claim are wrong. |
| F2 | P2 | yes | B3 has no explicit "required work" line; B10a has no `Closure test:` line (see §2E). |
| F3 | P2 | no (predates the branch) | Integration table Connection/Market-data columns are blank for `deriv`, `coinbase`, `ultron_mcp`; the component test mocks a payload the API never returns (see §2D). |
| F4 | P3 | yes | The look-ahead meta-check is documented as a test but is not committed, so nothing protects the test itself. |

Observations, not defects:

- `SystemPanel` says "no adapter" where `OperationsPanel` says "unavailable" for
  the same field — wording drift, both truthful.
- `integration:deriv` reports component status `ok` while the provider returns
  520; the detail text ("Probe to verify live connectivity") mitigates, but the
  status word is about the adapter's implementation, not the provider.
- The first `alembic downgrade base` → `upgrade head` attempt in this session
  emitted a SQLAlchemy error and left inconsistent intermediate output; two
  immediately repeated roundtrips completed with exit 0 and ended at `0007`.
  Not reproducible, no migration code changed. Likely cause: DDL blocked by the
  running API/worker connections. Run migrations with the app stopped.
- `Dashboard` shows `SETTLED P/L` as `$0.00` when there are no settled
  contracts; an empty state would read better. Pre-existing, cosmetic.

## 4. PR ancestry and commit-by-commit reconciliation

```
648fbfef main
└── dcd1f347 PR #2 (10 commits)
    ├── 36d17b5  Phase 4B quant library            ← shared commit, in PR #3 and PR #5
    │   └── 12cc8d4  Coinbase public market data   (PR #3)
    ├── 1a97ecd  Coinbase public market data       (PR #4, adapted copy)
    │   └── 28c2b3a  Deriv recovery probe          (PR #4)
    └── 36d17b5 → 2a99e8d → 78e74ea → 37ca6b4 → 1856c69 → 7d0caff → b90d7e3
        → 3cf01bd → ce5ccd8 → 36f41a7             (PR #5, 10 commits)
```

Ancestry facts (measured):

- `dcd1f34` **is** an ancestor of `36f41a7` → merging PR #5 into
  `phase4-research-validation` is a fast-forward.
- `648fbfef` **is** an ancestor of `36f41a7` → merging PR #5 into `main` today
  is also a fast-forward.
- `12cc8d47` and `28c2b3a8` are **not** ancestors of `36f41a7`.
- Merge base of PR #5 and PR #3 is `36d17b5`; of PR #5 and PR #4 is `dcd1f34`.

Content equivalence:

| Source commit | Copy in PR #5 | Patch-id | Verdict |
| --- | --- | --- | --- |
| `12cc8d4` (PR #3) | `2a99e8d` | both `69b7ff93…` | byte-equivalent change |
| `28c2b3a` (PR #4) | `78e74ea` | both `afeaec99…` | byte-equivalent change |
| `1a97ecd` (PR #4) | — | `5f48f814…` ≠ `69b7ff93…` | adapted copy: code identical, three docs differ, `docs/quant/INTEGRATION_PLAN.md` absent |

Files touched by the unique commits:

- PR #3 (`36d17b5..12cc8d4`): 25 files — 21 byte-identical in PR #5, 4 docs
  superseded (`AGENTS.md`, `BLOCKER_REGISTER.md`, `PHASE_2_TO_5.md`,
  `TEST_STRATEGY.md`).
- PR #4 (`dcd1f34..28c2b3a`): 26 files — 22 byte-identical, the same 4 docs
  superseded.
- Union: 27 files, **0 missing** from PR #5.

## 5. Merge safety (measured with `git merge-tree --write-tree`, no refs changed)

| Scenario | Result |
| --- | --- |
| `main` + PR #2 | clean, 0 conflicts |
| PR #2 branch + PR #5 | clean, 0 conflicts (fast-forward) |
| `main` + PR #5 (retarget) | clean, 0 conflicts (fast-forward) |
| PR #5 + PR #3 | 3 conflicts, all documentation (`AGENTS.md`, `PHASE_2_TO_5.md`, `TEST_STRATEGY.md`) |
| PR #5 + PR #4 | 4 conflicts, all documentation (`AGENTS.md`, `BLOCKER_REGISTER.md`, `PHASE_2_TO_5.md`, `TEST_STRATEGY.md`) |
| `main` + **squash of PR #2** + PR #5 | **24 add/add conflicts** |

Consequences:

1. Merging PR #3 or #4 *after* PR #5 re-applies content that is already present.
   The code merges silently (identical), the documentation conflicts, and the
   only safe resolution is "keep PR #5's side" — which is why the recommendation
   is to close #3 and #4 rather than merge them.
2. **PR #2 must be merged with a merge commit (or rebased), never squashed.** A
   squash commit is not an ancestor of PR #5, so the follow-up merge degrades to
   a 24-file add/add conflict.
3. Retargeting PR #5 to `main` is conflict-free today, but it would show the
   entire 200+ file Phase 4 diff and make PR #2's separate review moot.

## 6. Coinbase and Deriv evidence

- **One implementation**: `CoinbasePublicClient`, `CoinbaseTickerStream`,
  `CoinbaseAdapter` (descriptor) and `CoinbaseMarketDataAdapter` (division)
  exist once each; `CoinbaseSeriesSource` is the only research-side reader.
- **Public vs private is separated**: `private_account` and `order_execution`
  are `unavailable` in the descriptor; `execution.live_orders` stays
  `unavailable`; the crypto division registers no execution adapter.
- **Evidence is a record, not an artifact**: `scripts/coinbase_evidence.py`
  reproduces the run (probe → store → replay → proof gate) and exits non-zero on
  failure without filling anything in, but its default database is a throwaway
  SQLite file under `/tmp`. The durable evidence is
  `docs/integrations/COINBASE.md` (847 products, 900 `BTC-USD` 1m bars, hash
  `842a6422…b2cdb`) plus the matching line in the blocker register. The hash is
  consistent between the two documents.
- **Deriv**: `scripts/deriv_probe_evidence.py` records layer-by-layer failure and
  exits 0 for a recorded `disconnected` result, 2 only under
  `--require-connected`. B1 remains `OPEN`; the newest record is
  `2026-12-15T10:02Z`, HTTP 520, `cf-ray a6a49c82d9baf155-ORD`.
- **No probe was run during this audit.** Every provider statement in this report
  is quoted from the repository's records.

## 7. Blocker reconciliation against the code

| Blocker | Status | Evidence found in code at `36f41a7` |
| --- | --- | --- |
| B1 | OPEN | `DerivAdapter.probe()` exists; no connectivity row shows `connected`; docs record 520 |
| B2 | PARTIAL | `coinbase` implemented; eight other providers are `unavailable` descriptors; probes for them are refused with 409 (`tests/test_integrations.py`) |
| B3 | OPEN | validation runs exist; dataset-dependent scenarios remain `blocked`/`skipped` |
| B4 | OPEN | `app/execution/modes.py::authorize` is not called by any route; no order gateway |
| B5 | OPEN | no notification adapter registered |
| B9 | OPEN | the profiler exists (`app/markets/behaviour.py`) but no code path feeds it tick history, and the register records the table as unpopulated |
| B10 | OPEN | registry: 6 `data_required`, 3 `unavailable` |
| B10a | PARTIALLY LIFTED | crypto division `state=implemented`, market data only, `exec_adapter=False` |

Quant registry at runtime: total **76**, implemented **35**, `data_required` 6,
`unavailable` 3 — matching B10 and the PR body.

## 8. Safety and execution controls

| Invariant | Evidence |
| --- | --- |
| Live trading disabled by default | `app/config.py:25 live_trading_enabled: bool = False`; `/api/system/health` reported `False` |
| No order submission path | no route calls `execution.modes.authorize`; `mother_brain_routes_orders: false` |
| Live mode refused four ways | `authorize()` requires risk approval, clear emergency stop, active authorization and the live flag |
| Hard Risk is an independent veto | `MotherBrain` calls `self.guardian.evaluate(...)`; tests cover kill switch, daily loss, market closed, oversized → `REDUCE`, operator cannot request a trade or override the stop |
| Mode separation | `NON_EXECUTING_MODES` never route to a broker; live requires an explicit per-trade authorization row |
| No fabricated credentials or balances | provider descriptors list credential *requirements* only; dashboard renders `—` without an account |

## 9. Test and CI evidence (this audit, head `36f41a7`)

| Gate | Command | Result |
| --- | --- | --- |
| Backend suite | `PYTHONPATH=tests ../.venv/bin/python -m pytest -q -rs` | **675 passed**, 63 subtests, **0 skipped**, 1 warning, 187.53 s |
| Lint | `ruff check .` | All checks passed |
| Format | `ruff format --check .` | 145 files already formatted |
| Types | `mypy app` | no issues in 93 files |
| Security | `bandit -r app -ll -q` | no findings |
| Registry | `scripts/generate_capability_registry.py --check` | up to date |
| Frontend | `npm run lint`, `typecheck`, `test`, `build` | clean, clean, **38 passed** (6 files), built in 1.50 s |
| Docker build | `docker compose build` | api, worker, web images built |
| Stack | `docker compose up -d` | db healthy, api healthy, web and worker running |
| Health | `GET /api/healthz` via web proxy | `{"status":"ok"}` |
| Schema | `/api/system/health` | `0007`, `live_trading_enabled: false` |
| Migrations | `alembic downgrade base` → `upgrade head` (twice) | both roundtrips exit 0, ends at `0007`; 50 relations in `public` including `alembic_version` |
| CI | run `49624886052` on `36f41a7` | Backend, Frontend, Docker stack — all `success` |

Not run, and why:

- Live provider probes (Deriv, Coinbase): would be external calls and would
  create new evidence claims; the brief forbids claiming a probe that did not
  happen, and none was needed.
- `pip-audit`: not installed in this environment; CI covers dependency audit.
- Performance benchmarks (`scripts/benchmark.py`, `scripts/quantum_benchmark.py`):
  manual by design; not re-run.
- Browser/E2E tests: the repository has none.

## 10. Recommended merge sequence

1. **Fix F1, F2 (and ideally F4) on `phase4-master-reconciliation`.** All three
   are documentation/test edits; no production behaviour changes.
2. **Fix F3 in its own branch** (it exists on `main`, so it should not ride on a
   Phase 4 PR). Suggested shape: have the descriptor publish summary keys
   (`connection`, `market_data`) derived from its detailed capabilities, or make
   the panel fall back to `websocket_connection`/`public_market_data`; change
   `SystemPanel.test.tsx` to use a payload captured from the real endpoint.
3. **Merge PR #2 → `main` with a merge commit** (not squash). Confirm the PR #2
   head is still `dcd1f34` first; if `main` moved, rebase PR #2 instead.
4. **Merge PR #5 → `phase4-research-validation`** (fast-forward, no conflicts).
5. **Decide the final step**: either merge `phase4-research-validation` → `main`
   (fast-forward at that point), or retarget PR #5 to `main` before step 4.
   Retargeting is conflict-free today but shows the whole Phase 4 diff.
6. **Close PR #3 and PR #4 as superseded** after step 4, with a note that their
   content is in `36f41a7` and that merging them would re-apply the Coinbase
   commit and force documentation conflicts.
7. Do not merge, close or retarget anything until the owner authorises each step.

## 11. Rollback procedure

All steps are additive; nothing is force-pushed and no history is rewritten.

- **Before merging PR #2**: `main` is at `648fbfef`. If the merge is wrong,
  `git revert -m 1 <merge-sha>` on `main` restores the tree; the branch stays
  intact.
- **Before merging PR #5**: `phase4-research-validation` is at `dcd1f34`. A
  fast-forward merge is undone with
  `git reset --hard dcd1f34` on the branch (or `git revert` the range
  `dcd1f34..36f41a7` if the branch is shared).
- **Database**: migrations are additive and each revision has a working
  `downgrade` (verified twice in this audit). `alembic downgrade 0006` reverses
  the champion-history revision; `downgrade base` returns to the pre-Phase-1
  schema and loses all rows — take a `pg_dump` first.
- **Runtime**: `docker compose down` stops the stack; images are rebuilt from the
  branch, so redeploying the previous image restores the previous behaviour.
- **PRs**: because no state changed, "rollback" of this audit is simply deleting
  the uncommitted report file.

## 12. Owner decisions required

1. Accept or reject F1/F2/F4 as pre-merge fixes (recommended: accept; small and
   documentation-only).
2. F3: fix before Phase 4 merges, or accept as a separately tracked defect on
   `main`? It is the only finding that affects what a user sees.
3. Merge method for PR #2: merge commit (recommended) or rebase — **not squash**.
4. Whether PR #5 is retargeted to `main` or kept stacked on
   `phase4-research-validation`.
5. Approval to close PR #3 and PR #4 after PR #5 lands.

## 13. Verdict

**NOT READY — ACTION REQUIRED.**

The consolidation itself is sound: ancestry is a fast-forward, no source file is
missing, the two cherry-picks are patch-identical, and every automated gate is
green on `36f41a7`. The blockers are not closed by documentation, live execution
is disabled, and no fabricated data was found.

It is not ready because three of the audited claims do not hold as written:

- the reconciliation matrix says a documentation passage was carried over from
  PR #4 and it was not (F1);
- two blockers lack the closure elements the register claims for all six (F2);
- the System panel cannot display Deriv's disconnection, so the UI is silent
  rather than honest about it (F3), and its test mocks a payload the API never
  produces.

F1 and F2 are small documentation edits in this PR; F3 needs a small code change
and a realistic test. None of them touches the merge mechanics, which are
verified safe.
