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

Decision vocabulary: `KEEP_PR3`, `KEEP_PR4`, `COMBINE_BOTH`, `IMPROVE_BOTH`,
`REIMPLEMENT_SAFELY`, `REJECT_WITH_EVIDENCE`, `NOT_APPLICABLE`.

| Component | PR #3 | PR #4 | Unique improvement | What was missing | Decision |
| --- | --- | --- | --- | --- | --- |
| `app/quant/indicators.py` | 8 functions (SMA, EMA, WMA, HMA, VWMA, crossover, ATR, trend strength) | absent | DEMA, TEMA, KAMA, RSI, Stochastic, MACD, ADX/DI, Aroon, Bollinger, Keltner, Donchian, Ichimoku, VWAP, OBV added here | none of the classic oscillator/band set | **IMPROVE_BOTH** |
| `app/quant/registry.py` | 70 capabilities, 29 implemented | absent | 6 new entries (5 indicator groups, parameter sweep), sweep note on the MA crossover | registry had no entry for the indicator families it did not have | **IMPROVE_BOTH** |
| `app/quant/{microstructure,optimize,options,portfolio,regimes,stochastic,volatility}.py` | present, 1 730 lines | absent | — | — | **KEEP_PR3** |
| `app/quant/registry_doc.py`, `scripts/generate_capability_registry.py` | absent (doc hand-written) | absent | generated summary + entries, `--check` mode, doc-sync test | doc could drift from code silently | **REIMPLEMENT_SAFELY** (new) |
| `app/research/sweep.py` | absent | absent | walk-forward fast/slow sweep with multiple-testing caveats and in-sample rank of the winner | `strategy.dynamic_ma_crossover` was `partial` for exactly this reason | **REIMPLEMENT_SAFELY** (new) |
| `app/integrations/coinbase.py` (707 lines) | present | identical | — | — | **COMBINE_BOTH** (single copy) |
| `app/markets/crypto_division.py` | present | identical | — | — | **COMBINE_BOTH** (single copy) |
| `app/research/datafeed.py`, `app/research/series.py` | present | identical | — | — | **COMBINE_BOTH** |
| `app/data/datasets.py` (OHLCV + six-field hash) | present | identical | — | — | **COMBINE_BOTH** |
| `app/workers/handlers.py` (backfill stores candles, provider_check) | present | identical | — | — | **COMBINE_BOTH** |
| `app/api/system.py` (health: "probe to verify") | present | identical | — | — | **COMBINE_BOTH** |
| `tests/test_coinbase_adapter.py` (49 tests) | present | identical | — | — | **COMBINE_BOTH** |
| `scripts/coinbase_evidence.py` | present | identical | — | — | **COMBINE_BOTH** |
| `scripts/deriv_probe_evidence.py` | absent | present (248 lines) | reproducible DNS/TCP/TLS/HTTP probe with a JSON artifact | probe evidence was hand-written prose | **KEEP_PR4** |
| `docs/integrations/DERIV_CONNECTIVITY.md` | 2026-12-13 record | adds the 2026-12-15 re-verification | timestamped second event, not a replacement | — | **KEEP_PR4** |
| `docs/architecture/BLOCKER_REGISTER.md` B1 | OPEN | OPEN + re-verification bullet | current truth without closing the blocker | — | **COMBINE_BOTH** |
| `docs/architecture/BLOCKER_REGISTER.md` B2 | OPEN | PARTIAL (crypto closed) | B2 status now matches the evidence | — | **COMBINE_BOTH** |
| `docs/architecture/BLOCKER_REGISTER.md` B10, B10a | present | absent (PR #4 has no Phase 4B) | — | — | **KEEP_PR3** |
| `docs/quant/{CAPABILITY_REGISTRY,INTEGRATION_PLAN,NUMERICAL_VALIDATION}.md` | present | absent | regenerated by script | — | **KEEP_PR3** + regenerated |
| `docs/testing/TEST_STRATEGY.md` | quant rows + Coinbase section | Coinbase section + "non-http(s) base_url is refused" bullet | the extra bullet was missing from PR #3's copy | — | **COMBINE_BOTH** |
| `docs/roadmap/PHASE_2_TO_5.md` | Phase 4B section | Phase 4B-2 section | both sections describe real work | — | **COMBINE_BOTH** |
| `docs/integrations/{COINBASE,INTEGRATION_REGISTRY}.md` | present | identical | — | — | **COMBINE_BOTH** |
| `docs/operations/{EVIDENCE_INTEGRITY,PERFORMANCE_BASELINE}.md` | present | identical | — | — | **COMBINE_BOTH** |
| `AGENTS.md` | Coinbase rules | + Deriv re-check rule | both rules belong in the memory file | — | **COMBINE_BOTH** |
| PR #4's adapted doc wording ("no Phase 4B on this branch") | n/a | present | not needed on a branch that has Phase 4B | describes a missing module | **REJECT_WITH_EVIDENCE** (kept only the substantive bullet) |
| `docs/quant/INTEGRATION_PLAN.md` 4B-3 note | present | absent | — | — | **KEEP_PR3** |

## 4. Conflict resolution, file by file

| File | Conflict | Resolution |
| --- | --- | --- |
| `docs/architecture/BLOCKER_REGISTER.md` | both sides add sections | PR #3's B10/B10a kept, PR #4's B1 re-verification kept, B2 rewritten once (see §6) |
| `docs/roadmap/PHASE_2_TO_5.md` | both add a Phase 4B block | both blocks kept, Phase 4B before Phase 4B-2 |
| `docs/testing/TEST_STRATEGY.md` | both add rows and sections | quant rows, Coinbase row and Coinbase section kept; the `base_url` bullet taken from PR #4 |
| `docs/quant/INTEGRATION_PLAN.md` | exists only on PR #3 | kept (PR #4's deletion was an artefact of branching from PR #2) |

## 5. What PR #4 contributed that PR #3 did not have

1. `backend/scripts/deriv_probe_evidence.py` and its 2026-12-15 probe record.
2. The B1 re-verification bullet with the raw-upgrade timeout finding.
3. The B2 status change from OPEN to PARTIAL.
4. One missing test-strategy bullet (`base_url` scheme refusal).

Everything else in PR #4 is a subset of PR #3's tree.

## 6. What was improved during consolidation

| Change | Why | Evidence |
| --- | --- | --- |
| 14 indicators + 5 capability entries | §4A of the Phase 4 request; the registry had no entry for the families | `tests/test_quant_indicators.py` (66 tests) |
| `app/research/sweep.py` | §4C/4D: parameter search with walk-forward and multiple-testing awareness | `tests/test_research_sweep.py` (12 tests) |
| `app/quant/registry_doc.py` + generator | the capability document was hand-maintained and could drift | `tests/test_quant_registry.py::test_the_documented_registry_matches_the_code` |
| B2 rewritten once, not twice | PR #3 and PR #4 each had half the story | this file, §3 |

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
