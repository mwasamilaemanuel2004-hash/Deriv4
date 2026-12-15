# PR reconciliation matrix (Phase 4)

Three pull requests describe Phase 4. This document records what each one
actually contains, where they overlap, and what the consolidated branch
`phase4-master-reconciliation` does with every part. It is written from the code
and from `git`, not from the PR descriptions.

Status of this document: **recorded evidence for the consolidation commit**. If a
row here disagrees with the branch, the branch is right and this file is stale.

## 1. Provenance

| | Branch | Base | Commits | Files vs `main` |
| --- | --- | --- | --- | --- |
| PR #2 | `phase4-research-validation` | `main` | 10 (`60904a4` … `dcd1f34`) | 183 |
| PR #3 | `phase4b-quant-research` | PR #2 | +2 (`36d17b5`, `12cc8d4`) | 211 |
| PR #4 | `phase4-coinbase-marketdata` | PR #2 | +2 (`1a97ecd`, `28c2b3a`) | 189 |
| This branch | `phase4-master-reconciliation` | PR #2 | +3 (`36d17b5`, `2a99e8d`, `78e74ea`) | 212 |

`2a99e8d` is `12cc8d4` cherry-picked onto `36d17b5`; it applied with no conflicts
because `12cc8d4`'s parent *is* `36d17b5`. `78e74ea` is `28c2b3a` cherry-picked on
top; it applied with no conflicts, and one hunk (the B2 rewrite) was re-applied by
hand because in PR #4 that hunk lives in the earlier commit `1a97ecd`.

## 2. The overlap, measured rather than assumed

Both PR #3 and PR #4 add "the Coinbase commit". The two commits are not
byte-identical — PR #4's copy also adapts four documents to a base that has no
Phase 4B — but their **code is identical**:

```
git diff --stat 12cc8d4 1a97ecd -- backend/app/integrations backend/app/markets \
  backend/app/research backend/app/data backend/app/workers backend/app/api/system.py \
  backend/scripts/coinbase_evidence.py docs/integrations
# -> empty
```

The only differences are the Phase 4B files that PR #4 does not contain, and the
document adaptations listed in §5.

`backend/tests/test_coinbase_adapter.py` (829 lines, 49 tests) and
`backend/scripts/coinbase_evidence.py` are identical in both.

## 3. Component matrix

Decision vocabulary: `PRESERVED_UNCHANGED`, `PRESERVED_IMPROVED`, `CONSOLIDATED`,
`REPLACED_WITH_VERIFIED_EQUIVALENT`, `EXCLUDED_WITH_JUSTIFICATION`,
`MISSING_REQUIRES_ACTION`.

`PRESERVED_IMPROVED` is also used for work that has no source PR and extends the
capability it replaces (a generated document replacing a hand-written one, a sweep
filling the gap that made a registry entry `partial`). The row says so.

| Component | Source | Destination in PR #5 | Decision | Behaviour preserved | Changes | Evidence | Remaining limitation |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Mother Brain, Risk Guardian, governance, worker, job queue, datasets, migrations (the PR #2 foundation) | PR #2 | same paths, untouched | `PRESERVED_UNCHANGED` | 183 files as on `dcd1f34` | none | `tests/test_mother_brain.py`, `tests/test_risk_guardian.py`, `tests/test_governance_api.py`, `tests/test_migrations.py`, full suite | the Phase 4C/4D items that need the execution gateway stay open (B4) |
| Frontend (`frontend/src`, 38 tests) | PR #2 | untouched | `PRESERVED_UNCHANGED` | lint, typecheck, 38 tests | none | `npm run lint`, `npm run typecheck`, `npm test` | no Mother Brain or risk workspace UI yet |
| `app/quant/{microstructure,optimize,options,portfolio,regimes,stochastic,volatility}.py` | PR #3 | byte-identical | `PRESERVED_UNCHANGED` | 1 730 lines of numerical code | none | the 138-test quant subset | no model fitted to a real instrument (B10) |
| `app/quant/indicators.py` | PR #3 | same path | `PRESERVED_IMPROVED` | the 8 original functions keep their behaviour | 14 indicators added; shared helpers extracted | `tests/test_quant_indicators.py` (68 tests), an independent loop cross-check, `LookaheadTests` | no Klinger, force index or volume-weighted MACD |
| `app/quant/registry.py` | PR #3 | same path | `PRESERVED_IMPROVED` | all 70 entries kept | 6 entries added, 2 notes updated | `tests/test_quant_registry.py` | 16 `not_implemented`, 6 `data_required`, 3 `unavailable` remain |
| `docs/quant/CAPABILITY_REGISTRY.md` | PR #3 | same path | `PRESERVED_IMPROVED` | every entry kept | summary and tables regenerated from code | generator `--check` mode, doc-sync test | only the summary and the entry tables are generated |
| `app/quant/registry_doc.py`, `scripts/generate_capability_registry.py` | none (new) | new files | `PRESERVED_IMPROVED` (replaces a hand-written document) | n/a | new | `--check` mode; `test_the_documented_registry_matches_the_code` | the prose above the tables is still hand-written |
| `app/research/sweep.py` | none (new) | new file | `PRESERVED_IMPROVED` (fills what made `strategy.dynamic_ma_crossover` `partial`) | n/a | new | `tests/test_research_sweep.py` (12 tests) | searches SMA windows only; no re-optimisation inside the out-of-sample window |
| Coinbase client, adapter, division, datafeed, dataset ingestion, worker handler, system health, adapter tests, evidence script | PR #3 and PR #4, code-identical | one copy of each | `CONSOLIDATED` | byte-identical to both copies | one commit instead of two | `git diff --stat 12cc8d4 1a97ecd -- <paths>` is empty (§2); 50 adapter tests | public data only; no private account, no order path |
| `scripts/deriv_probe_evidence.py` | PR #4 | same path | `PRESERVED_UNCHANGED` | 248 lines as authored | none | `tests/test_evidence_integrity.py`; the 2026-12-15 artifact | B1 stays open while the provider answers 520 |
| `docs/integrations/DERIV_CONNECTIVITY.md` | PR #3 + PR #4 | one file | `CONSOLIDATED` | both dated records kept | none | the file carries 2026-12-13 and 2026-12-15 sections | — |
| `docs/architecture/BLOCKER_REGISTER.md` B1 | PR #3 + PR #4 | one entry | `CONSOLIDATED` | `OPEN` in both | PR #4's re-verification bullet kept | §B1 of the register | provider-side; nothing in the repository can close it |
| `docs/architecture/BLOCKER_REGISTER.md` B2 | PR #3 + PR #4 | one entry | `CONSOLIDATED` | `PARTIAL` in both | rewritten once instead of twice | §B2 of the register | five divisions still have descriptors only |
| `docs/architecture/BLOCKER_REGISTER.md` B10, B10a | PR #3 | kept | `PRESERVED_UNCHANGED` | statuses unchanged | responsible component and closure criteria added in the merge-readiness audit | §B10, §B10a of the register | — |
| `docs/testing/TEST_STRATEGY.md` | PR #3 + PR #4 | one file | `CONSOLIDATED` | both sets of rows | the stale "561 passed" line replaced by a pointer; look-ahead and ADX-convention rows added | the file itself | — |
| `docs/roadmap/PHASE_2_TO_5.md` | PR #3 + PR #4 | one file | `CONSOLIDATED` | both Phase 4B sections | PR #4's verification date and its B3 caveat restored; PR #3's copy had dropped them | the file itself | — |
| `AGENTS.md` | PR #2, #3, #4 | one file | `CONSOLIDATED` | Coinbase and Deriv rules | quant-library rules added | the file itself | — |
| PR #4's doc adaptations ("Phase 4B does not exist on this branch") | PR #4 | not carried | `EXCLUDED_WITH_JUSTIFICATION` | n/a | — | §7 | true of PR #4's base, false of this branch |
| B3 institutional validation | none | none | `MISSING_REQUIRES_ACTION` | n/a | — | blocker B3 | needs data (B1/B2) and recorded validation runs |
| B4 execution verification, B5 alert delivery, B9 behaviour profiles | none | none | `MISSING_REQUIRES_ACTION` | n/a | — | blockers B4, B5, B9 | need the execution gateway and a notification channel |
| A second live market division | none | none | `MISSING_REQUIRES_ACTION` | n/a | — | blocker B2 | forex, stocks, commodities, indices and metals are descriptors only |

### 3.1 File-level equivalence, measured

Every file that PR #3 or PR #4 changes was compared by blob between the source
head and this branch's head:

```
# 51 files are touched by PR #3 or PR #4
(git diff --name-only dcd1f34 12cc8d47; git diff --name-only dcd1f34 28c2b3a) \
  | sort -u | wc -l          # -> 51

# files whose content differs between PR #3 head and this branch
for f in $(git diff --name-only dcd1f34 12cc8d47); do
  git diff --quiet 12cc8d47:"$f" 1856c69:"$f" || echo "$f"
done
```

Result: 8 files differ from PR #3 and 4 from PR #4. Every one is accounted for:

| File | Differs from | Why |
| --- | --- | --- |
| `backend/app/quant/indicators.py`, `backend/app/quant/registry.py`, `backend/tests/test_quant_indicators.py`, `backend/tests/test_quant_registry.py` | PR #3 | the indicators, entries and tests added here |
| `docs/quant/CAPABILITY_REGISTRY.md` | PR #3 | regenerated from the registry |
| `docs/architecture/BLOCKER_REGISTER.md` | PR #3, PR #4 | B2 reconciled once; B10/B10a closure criteria added |
| `docs/testing/TEST_STRATEGY.md` | PR #3, PR #4 | stale count removed; new rows added |
| `AGENTS.md` | PR #3, PR #4 | quant rules added |
| `docs/roadmap/PHASE_2_TO_5.md` | PR #4 | PR #4's copy lacks the Phase 4B section; its date and B3 caveat were restored here |

No file in either source PR is absent from this branch, and no source change was
silently dropped.

## 4. Conflict resolution, file by file

| File | Conflict | Resolution |
| --- | --- | --- |
| `docs/architecture/BLOCKER_REGISTER.md` | both sides add sections | PR #3's B10/B10a kept, PR #4's B1 re-verification kept, B2 rewritten once (see §6) |
| `docs/roadmap/PHASE_2_TO_5.md` | both add a Phase 4B block | both blocks kept, Phase 4B before Phase 4B-2 |
| `docs/testing/TEST_STRATEGY.md` | both add rows and sections | quant rows, Coinbase row and Coinbase section kept; the `base_url` bullet was dropped by the first consolidation pass and restored in the hardening pass (F1) |
| `docs/quant/INTEGRATION_PLAN.md` | exists only on PR #3 | kept (PR #4's deletion was an artefact of branching from PR #2) |

## 5. What PR #4 contributed that PR #3 did not have

1. `backend/scripts/deriv_probe_evidence.py` and its 2026-12-15 probe record.
2. The B1 re-verification bullet with the raw-upgrade timeout finding.
3. The B2 status change from OPEN to PARTIAL.
4. The `base_url` scheme-refusal bullet. It was dropped when the two copies of
   `TEST_STRATEGY.md` were merged and restored in the hardening pass (F1); the
   behaviour itself was never missing from the code or the tests.
5. The verification date (2026-12-15) and the closing caveat "Phase 4 is still
   **not** institutionally validated … B3 stays open" in the Phase 4B-2 roadmap
   section. PR #3's copy of that section had dropped both; the merge-readiness
   audit found the omission by diffing PR #4's file against this branch's and
   restored them.

Everything else in PR #4 is a subset of PR #3's tree.

## 6. What was improved during consolidation

| Change | Why | Evidence |
| --- | --- | --- |
| 14 indicators + 5 capability entries | §4A of the Phase 4 request; the registry had no entry for the families |  `tests/test_quant_indicators.py` (68 tests) |
| `app/research/sweep.py` | §4C/4D: parameter search with walk-forward and multiple-testing awareness | `tests/test_research_sweep.py` (12 tests) |
| `app/quant/registry_doc.py` + generator | the capability document was hand-maintained and could drift | `tests/test_quant_registry.py::test_the_documented_registry_matches_the_code` |
| B2 rewritten once, not twice | PR #3 and PR #4 each had half the story | this file, §3 |
| `LookaheadTests` over all 22 indicators | §4 of the Phase 4 request asks for no future-data leakage; nothing asserted it | `tests/test_quant_indicators.py`; the test fails against a deliberately centred SMA |
| ADX convention pinned (+DI at bar 14, ADX at bar 27) | an independent loop implementation disagreed with the library until the seed convention was aligned; the library's convention is the standard one | `test_adx_starts_at_the_conventional_bar` |
| Roadmap date and B3 caveat restored | PR #3's copy of the Phase 4B-2 section dropped them | §5 item 5 |
| Stale "561 passed" line removed from the test strategy | a count in prose is wrong as soon as a test is added | `docs/testing/TEST_STRATEGY.md` |
| Closure criteria and responsible components added to B3, B4, B5, B9, B10, B10a | a blocker without a closure test invites premature closure | `docs/architecture/BLOCKER_REGISTER.md` |

The five indicator capability entries are `implemented` because the module and
the test named in each entry exist and the test asserts numbers, which is the
rule the registry sets for itself.

## 7. Rejected with evidence

- **Duplicating the Coinbase adapter under a second class name.** The two copies
  are identical; a second implementation would be a second source of truth.
- **Closing B1 because Coinbase works.** Different provider, different division,
  different failure mode. B1's closing evidence is unchanged.
- **Keeping PR #4's "Phase 4B does not exist on this branch" wording.** It is
  true of PR #4's base and false of this branch.
- **Importing the sweep into the strategy engine as an MA-type selector.** The
  engine's `trend` family computes SMA pairs; changing the signal would change
  every recorded backtest. The sweep searches windows only, and the registry says
  so.

## 8. Merge order

1. PR #2 (`phase4-research-validation` → `main`): the foundation. Merge first.
2. This branch (`phase4-master-reconciliation` → `phase4-research-validation`):
   supersedes PR #3 and PR #4. Merge second.
3. PR #3 and PR #4: close **after** step 2, with the owner's approval, since their
   content is contained here. Do not merge them as well; the Coinbase commit
   would apply twice.

This branch is a draft. Nothing in this document authorises a merge, and the
merge-readiness audit (`PR5_MERGE_READINESS_AUDIT.md`) records the gates and the
evidence; the decision stays with the owner.
