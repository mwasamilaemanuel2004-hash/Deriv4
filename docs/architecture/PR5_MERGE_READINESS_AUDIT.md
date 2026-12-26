# PR #5 merge-readiness audit

Independent audit of `phase4-master-reconciliation` (PR #5) before the owner
decides whether to merge it. It records what was measured, at which commit, and
what remains open. It is evidence, not an approval: no merge, close, retarget or
approval was performed by the audit.

- Audited commit: `b90d7e3` (on top of `7d0caff`, `1856c69`, `78e74ea`,
  `2a99e8d`, `36d17b5` over the PR #2 head `dcd1f34`). Later commits on the
  branch are documentation only, and this command proves it:
  `git diff b90d7e3 HEAD -- ':!docs' ':!AGENTS.md'` must be empty.
- Date: 2026-12-15.
- Verdict: **READY FOR OWNER REVIEW** on the ten gates below, with the open
  blockers listed in §7 unchanged. "Ready for review" is not "Phase 4 complete".

## 1. Method

- `git` only for history and equivalence: branch heads, merge bases, per-file blob
  comparison, commit overlap. PR descriptions were treated as claims to check.
- Code reads for every component the request names, plus an independent
  re-implementation of all twenty indicators in a throwaway script, compared
  against the library.
- The full backend suite, the frontend suite, the linters, the capability
  registry check, a Docker build, a Docker Compose bring-up with endpoint probes,
  and an Alembic `upgrade → downgrade base → upgrade` cycle against the Compose
  PostgreSQL.
- No live provider probe was run. The Deriv and Coinbase records quoted here are
  the ones already stored in the repository, with their dates.

## 2. Branch relationships

| | Branch | Base (SHA) | Head (SHA) | Commits | Files | Diff |
| --- | --- | --- | --- | --- | --- | --- |
| PR #2 | `phase4-research-validation` | `main` `648fbfef` | `dcd1f347` | 10 | 183 | +32 926 / −216 |
| PR #3 | `phase4b-quant-research` | PR #2 `dcd1f347` | `12cc8d47` | 2 | 49 | +6 680 / −49 |
| PR #4 | `phase4-coinbase-marketdata` | PR #2 `dcd1f347` | `28c2b3a8` | 2 | 26 | +2 704 / −59 |
| PR #5 | `phase4-master-reconciliation` | PR #2 `dcd1f347` | `1856c69` | 5 | 57 | +8 630 / −59 |

All four are open drafts and report `mergeable: true` against their own bases.
PR #5's base is the PR #2 branch, which matches the stated merge order: PR #2
lands on `main` first, then PR #5 lands on `phase4-research-validation`. No
retargeting is required for that order.

File-level equivalence between the source PRs and PR #5 is measured in
`PR_RECONCILIATION_MATRIX.md` §3.1: 51 files are touched by PR #3 or PR #4, 8
differ from PR #3's head and 4 from PR #4's head, and every difference is a
deliberate change recorded there. No file from either source PR is missing.

The Coinbase commit exists twice in history (`12cc8d4` in PR #3, `1a97ecd` in
PR #4). Their code is identical; only four document adaptations differ, because
PR #4 branches from a base without Phase 4B. `git diff --stat 12cc8d4 1a97ecd --
<code paths>` is empty. PR #5 contains one copy.

## 3. Gates

| # | Gate | Verdict | Evidence |
| --- | --- | --- | --- |
| 1 | Feature reconciliation complete | PASS | matrix §3 (23 rows, one decision each) and §3.1 (file-level measurement) |
| 2 | No valuable unique functionality missing | PASS | 51/51 source files present; 12 differing files all explained; one lost document passage found and restored (§6) |
| 3 | Coinbase duplication resolved | PASS | one `CoinbasePublicClient`, one `CoinbaseAdapter`, one `CoinbaseMarketDataAdapter`; `git diff` between the two commits' code is empty |
| 4 | Deriv evidence preserved | PASS | `scripts/deriv_probe_evidence.py` unchanged from PR #4; the 2026-12-15 record is in `DERIV_CONNECTIVITY.md` and B1; no synthetic data anywhere in the path |
| 5 | Blocker statuses accurate | PASS | §7; B1 OPEN, B2 PARTIAL, B3/B4/B5/B9/B10 OPEN, B10a PARTIALLY LIFTED, B6/B7/B8 CLOSED |
| 6 | Quant formulas and research controls tested | PASS | 675 tests; independent loop cross-check of 20 indicators; `LookaheadTests`; ADX convention pinned; 12 sweep tests |
| 7 | Backward compatibility | PASS | PR #2's 183 files unchanged; API paths unchanged (68 paths, 79 operations, no duplicates); schema at `0007` with a working downgrade |
| 8 | Full CI passes | PASS | GitHub Actions on the PR head: backend, frontend, Docker stack — all pass (§5) |
| 9 | Documentation matches implementation | PASS | capability registry `--check` clean; stale test count removed; roadmap caveat restored; blocker closure criteria added |
| 10 | No execution or security invariant broken | PASS | §8 |

## 4. Quantitative library audit

Twenty indicators were re-implemented independently as explicit loops and
compared against `app/quant/indicators.py` on a 160-bar seeded series. Nineteen
agreed to `1e-12` or better. ADX, `+DI` and `-DI` disagreed by up to 2 index
points, which traced to the seed convention, not to the library: Wilder starts
true range at the first bar that has a previous close, so the first `+DI` is at
bar `window` and the first ADX at bar `2*window - 1`. With that convention the
reference agreed to `7e-15`. The library follows the standard; the audit's first
reference did not. `test_adx_starts_at_the_conventional_bar` now pins it.

Properties checked rather than assumed:

| Property | Evidence |
| --- | --- |
| Full-length, NaN-padded output and alignment | shape assertions in the indicator tests |
| Warm-up periods | NaN before the window; DEMA/TEMA/KAMA warm-ups asserted |
| Zero-range handling | stochastic and %B return NaN, not an invented 50 or 0 |
| Multi-line contracts | `NamedTuple` results; a signal line cannot be read as a histogram |
| No future-data leakage | `LookaheadTests` over all twenty-two indicators; it fails against a deliberately centred SMA |
| Ichimoku displacement | spans shifted forward; the lagging span is deliberately not returned |
| Input validation | every invalid input raises `IndicatorError` |

`app/research/sweep.py`: every candidate is evaluated by the existing proof gate
(`evaluate`), so in-sample and out-of-sample separation is the gate's, not the
sweep's. The winner is the highest out-of-sample net profit among candidates the
gate could measure, and a candidate it could not measure cannot win (regression
test). The report carries the distribution, the in-sample rank of the winner and
fixed multiple-testing caveats. It never labels a candidate profitable.
`strategy.dynamic_ma_crossover` stays `partial` because MA-type variation and
regime conditioning are still missing.

## 5. Test and CI evidence

All commands below were run on `b90d7e3`.

| Command | Result |
| --- | --- |
| `cd backend && PYTHONPATH=tests ../.venv/bin/python -m pytest -q` | **675 passed, 63 subtests passed, 1 warning** (175 s). The warning is Starlette's `TestClient`/`httpx` deprecation. |
| `ruff check .` | All checks passed |
| `ruff format --check .` | 145 files already formatted |
| `mypy app` | Success, no issues in 93 source files |
| `bandit -r app -ll -q` | no findings |
| `PYTHONPATH=. python scripts/generate_capability_registry.py --check` | `docs/quant/CAPABILITY_REGISTRY.md` is up to date |
| `cd frontend && npm run lint` | clean |
| `npm run typecheck` | clean |
| `npm test` | 38 passed in 6 files |
| `npm run build` | built, 207.88 kB JS (60.97 kB gzip), 14.52 kB CSS |
| `docker compose build` | api, worker, web images built |
| `docker compose up -d` | db healthy, api healthy, worker and web running |
| `GET /api/healthz` | `{"status":"ok"}` |
| `GET /api/system/health` | status ok, `schema_revision: 0007`, coinbase "Probe to verify live connectivity" |
| `docker compose exec api alembic downgrade base` then `upgrade head` | 0007 → base → 0007, transactional DDL, no error |
| `GET /api/healthz` after the migration cycle | `{"status":"ok"}`, schema `0007` |

The Compose database and the throwaway account created to authenticate the
capability endpoint were removed with `docker compose down -v` afterwards.

Environment limits: no live Deriv or Coinbase probe was attempted, so no new
provider evidence exists. The Docker and migration runs above were made on the
tree of `7d0caff`, which differs from `b90d7e3` only in
`backend/tests/test_quant_indicators.py` (two more cases in an existing test) —
neither touches the application code, the migrations or the frontend. CI re-runs
all three workflows on the pushed head, and that run is the authoritative one.

## 6. Findings fixed in this audit

1. **A document passage lost in consolidation.** PR #4 carried the 2026-12-15
   verification date and the sentence "Phase 4 is still not institutionally
   validated … B3 stays open" in the Phase 4B-2 roadmap section. PR #3's copy of
   that section, which PR #5 inherited, dropped both. Restored.
2. **No test for future-data leakage.** Added `LookaheadTests` over all
   twenty-two indicators, with a meta-check that it fails against a centred SMA.
3. **A stale number in the test strategy.** "561 passed" was true at PR #3 and
   false at PR #5. Replaced by a pointer to this record.
4. **A UI label that overstated execution.** The divisions table rendered
   `execution_available: true` as "Available" while Deriv is disconnected and
   live trading is disabled. It now reads "adapter present", matching
   OperationsPanel, and the empty-provider fallback reads "None declared". Both
   are asserted in `SystemPanel.test.tsx`.
5. **Blockers without closure tests.** B3, B4, B5, B9, B10 and B10a now name the
   responsible component and the evidence that would close them. No status was
   changed.

## 7. Blocker register, as measured

| Blocker | Status | Evidence in the repository | What would close it |
| --- | --- | --- | --- |
| B1 Deriv connectivity | OPEN | HTTP 520 on 2026-12-15 with DNS/TCP/TLS healthy and the raw upgrade timing out (`docs/integrations/DERIV_CONNECTIVITY.md`) | a probe returning `connected` plus a stored dataset |
| B2 second live division | PARTIAL | crypto closed 2026-12-15 with a verified dataset; forex, stocks, commodities, indices, metals have descriptors only | one adapter per division with a recorded probe and dataset |
| B3 institutional validation | OPEN | validation runs are `blocked` or `skipped` without data | a replay and champion evaluation `passed` on a real dataset |
| B4 execution verification | OPEN | no route submits an order; live mode refused; no gateway exists | one reconciled execution with the provider's confirmation |
| B5 alert delivery | OPEN | incidents are rows and API responses only | a notification adapter with a recorded delivery |
| B9 behaviour profiles | OPEN | `market_behaviour_profiles` is empty | a profiler run recorded with its dataset hash |
| B10 Phase 4B market input | OPEN | 6 capabilities `data_required`, 3 `unavailable` | a recorded fit whose dataset hash resolves to a stored version |
| B10a crypto market data | PARTIALLY LIFTED | 900 verified `BTC-USD` bars, hash `842a6422…`, reference strategy rejected by the proof gate | recorded fits per remaining capability |
| B6, B7, B8 | CLOSED 2026-12-13 | retention, champion demotion, Deriv probe implementation | — |

## 8. Execution and security verification

| Invariant | How it was checked | Result |
| --- | --- | --- |
| Live trading disabled by default | `app/config.py:25` `live_trading_enabled: bool = False`; `tests/test_execution_modes.py::test_set_mode_to_live_is_refused_by_default` | holds |
| Modes isolated | `tests/test_execution_modes.py` (research/backtest never route; paper needs approval and authorization; live refused without the flag, approval, authorization, or during an emergency stop) | holds |
| Hard risk is an independent veto | `app/orchestration/risk_guardian.py`; `tests/test_risk_guardian.py`, `tests/test_governance.py` | holds |
| No order path in the Coinbase integration | descriptor reports `private_account` and `order_execution` as `UNAVAILABLE`; no order or withdraw call exists in `app/integrations/coinbase.py` | holds |
| No withdrawal or transfer capability | no such route in the 68 OpenAPI paths | holds |
| Credentials never in the frontend | no secret-shaped literal in `frontend/src`; the frontend reads no `import.meta.env` at all | holds |
| Credentials never in logs | `tests/test_security_redaction.py` | holds |
| Sensitive operations require authorization | RBAC matrix tests plus `tests/test_governance.py`; `/api/quant/*` requires `trade.read` | holds |
| No fabricated connection state | `GET /api/system/health` and `/api/system/integrations` report per-capability states; Deriv is `implemented`, not `connected`; the divisions table no longer says "Available" for execution | holds after §6 item 4 |

## 9. Single-instance architecture

| Check | Result |
| --- | --- |
| Duplicate table names | none: 48 `__tablename__` declarations, all unique |
| Duplicate routes | none: 68 OpenAPI paths, 79 operations, no repeated method+path |
| One Mother Brain | `app/orchestration/mother_brain.py` only |
| One Risk Guardian | `app/orchestration/risk_guardian.py` only |
| One integration registry | `app/integrations/registry.py` only |
| One Coinbase client | `CoinbasePublicClient` in `app/integrations/coinbase.py`; the division adapter wraps it |
| One capability registry | `app/quant/registry.py` |
| One dataset store | `app/data/datasets.py` |

## 10. Recorded but not fixed

- B1, B2, B3, B4, B5, B9, B10 remain open. This audit changed no status.
- No live provider probe was run, so the newest provider evidence is still
  2026-12-15.
- `execution_available` is a bare boolean on the divisions API. The UI label is
  now accurate, but the field name still suggests verified execution; renaming it
  is an API change and was not made.
- The divisions table shows one `state` badge, while the API also exposes
  `adapter_state`, `data_state`, `data_quality` and `last_update`. The panel does
  not surface all of them yet.
- The capability registry's prose above the generated tables is still
  hand-written; only the summary and entry tables are generated.
- No coverage threshold, no browser end-to-end test, no load test (unchanged from
  `TEST_STRATEGY.md`).

## 11. Merge order and owner actions

1. Merge PR #2 into `main` after review.
2. Merge PR #5 into `phase4-research-validation`, then decide whether to move
   that branch to `main` or retarget PR #5 at `main` once PR #2 has landed.
3. Only after PR #5 is merged and verified, close PR #3 and PR #4 as superseded.
   Merging them as well would apply the Coinbase commit twice.

Owner actions before merging: review the diff of `b90d7e3`; decide on the
retarget question in step 2; confirm the Draft flag is cleared deliberately; and
treat B1/B3/B4 as the gates on any claim of institutional readiness.
