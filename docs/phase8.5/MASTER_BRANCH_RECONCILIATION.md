# Master branch reconciliation (corrected)

Corrected 2026-12-30 after the owner's audit. The first version of this file claimed the branches share no history.
That claim was **wrong**, and the cause was a bad command on my side: I ran `git merge-base --short`, which is not a
valid option, and discarded stderr with `2>/dev/null`, so a usage error looked like "no common ancestor".

## Verified ancestry (commands in MASTER_INTEGRATION_EVIDENCE.md)

| Branch | merge-base with `main` | Ahead of main | Behind main | Correct reading |
| --- | --- | --- | --- | --- |
| `phase-7-universal-connectivity` | `82039074e60d` | 0 | 23 | descends from main (main is its ancestor) |
| `phase-8-trading-intelligence` | `82039074e60d` | 0 | 27 | descends from main, and contains phase 7 |
| `phase4-pr11-integration` | `648fbfef998c` | 6 | 122 | diverged from a shared ancestor; both sides moved |

So: **Line A is main plus Phase 7/8. Line B diverged from the same history at `648fbfe`, 6 commits back on
main's side and 122 commits forward on its own.** A merge is technically possible. The obstacle is architectural,
not genealogical: two different app layouts, two intelligence systems, two connection models, two reconciliation
paths, two schema mechanisms.

`--allow-unrelated-histories` must not be used: the histories are related.

## Branch sizes (read from git)

| Branch | HEAD | Date | backend/app *.py | backend tests *.py | frontend/src files |
| --- | --- | --- | --- | --- | --- |
| `main` | `8203907` | 2026-12-26 | 26 | 13 | 10 |
| `phase-7-universal-connectivity` | `7b82420` | 2026-12-29 | 37 | 21 | 24 |
| `phase-8-trading-intelligence` | `6d9a59e` | 2026-12-29 | 43 | 24 | 24 |
| `phase3-quantum-integration` | `ecb4d82` | 2026-12-13 | 44 | 17 | 11 |
| `phase4-research-validation` | `dcd1f34` | 2026-12-13 | 78 | 34 | 17 |
| `phase4b-quant-research` | `12cc8d4` | 2026-12-15 | 91 | 44 | 17 |
| `phase4-coinbase-marketdata` | `28c2b3a` | 2026-12-15 | 80 | 35 | 17 |
| `phase4-master-reconciliation` | `755b759` | 2026-12-26 | 290 | 140 | 39 |
| `phase4-pr11-integration` | `616efe1` | 2026-12-29 | 301 | 147 | 39 |

## Consequences (unchanged by the correction)

- The two lines duplicate concepts; integrating them is a port plan, not a merge commit.
- Phase 4 carries the larger modular architecture and is the recommended base (see MASTER_MIGRATION_PLAN.md).
- Line A carries the provider catalogue, connections/credentials and Phase 7/8 intelligence that Phase 4 lacks.
