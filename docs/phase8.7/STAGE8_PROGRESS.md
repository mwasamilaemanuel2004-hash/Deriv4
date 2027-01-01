# Stage 8 — Learning and evaluation integration

**State:** `IMPLEMENTED / TARGETED_TESTS_PASSED / FULL_BACKEND_CI_PENDING`  
**Inspection date:** 2027-01-01

## Existing implementation retained

- Chronological train/validation/test splits, leakage checks and embargo rules.
- Deterministic training with training-only scaler fit and out-of-sample metrics.
- Model lifecycle with independent review, explicit deployment approval and rollback.
- Deterministic replay, champion/challenger proof gates, drift observations and governance incidents.
- Existing worker handlers, `StrategyEvaluation`, `DatasetVersion`, champion records and API routes remain the canonical execution and persistence path.

## Implemented in this increment

- Added a shared worker-side dataset evidence gate before champion evaluation and drift observation.
- The gate requires a `verified` dataset version, a valid 64-character hexadecimal content hash, non-empty source lineage matching the reconstructed series, matching division/symbol identity and at least two observations.
- A failed champion evidence gate records a blocked research task and returns a skipped worker result with the dataset version/hash and reason. Drift is likewise skipped rather than creating an observation from invalid evidence.
- Evaluation evidence now persists dataset status, retrieval time, lineage, quality report and first/last timestamps alongside source, bar count, dataset version and hash; the evaluation API returns that evidence.
- Added focused regression tests for valid lineage, partial dataset status, failed quality, malformed and mismatched hashes, source mismatch and cross-symbol/division data, plus API evidence visibility.
- Historical research data is not rejected merely because its retrieval timestamp is old: historical backtests are expected to use older observations. Freshness must be evaluated against the data cadence for live decisions; this worker gate protects provenance and quality, not live execution authority.

## Remaining acceptance gates

1. The exact-head focused CI passed 7 dataset provenance tests, 1 evaluation evidence API test and 4 Buddy domain tests; run the full worker/champion/drift suite in the full backend job.
2. Link the training artifact hash/version to the persisted strategy evaluation and promotion trace where a supported artifact is actually produced; do not fabricate a trained-model artifact for strategy-only evaluations.
3. Confirm lineage and freshness metadata remain visible through evaluation, promotion, rollback and drift API reads.
4. Add end-to-end worker evidence and pass exact-head backend CI.
5. Keep human governance and the Risk Guardian boundary: champion promotion is research designation only, never live permission.

**Acceptance:** Stage 8 is still PARTIAL until exact-head tests, full lineage trace and CI are evidenced.
