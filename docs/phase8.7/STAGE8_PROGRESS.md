# Stage 8 — Learning and evaluation integration

**State:** `EXISTING ENGINE / INTEGRATION INCOMPLETE`  
**Inspection date:** 2027-01-01

## Existing implementation inspected

- `app/learning/splits.py`: chronological train/validation/test split, disjointness and embargo checks.
- `app/learning/features.py` and `trainer.py`: feature generation and deterministic training with the scaler fitted on training rows only.
- `app/learning/lifecycle.py`: configured → selected → trained → evaluated → validated → deployed, independent review, explicit deployment approval and rollback target, plus rollback.
- `app/validation/replay.py`: deterministic bounded bar replay, decision digest, checkpoint/resume and no-lookahead verification.
- `app/intelligence/champion.py`: candidate proof gates, out-of-sample and walk-forward checks, overfit gap, minimum trade count, champion promotion history and human-governed demotion.
- `app/intelligence/drift.py`: drift observations and incidents; demotion remains a human governance decision.
- `app/api/intelligence.py`: evaluation job enqueue, evaluation/champion/drift reads and explicit demotion.
- `app/api/validation.py`: validation job orchestration and data freshness/status summary.

## Integration gaps

1. The learning model lifecycle and the strategy champion lifecycle are separate abstractions. Their relationship, artifact lineage and promotion hand-off need an explicit contract.
2. A synthetic dataset or harness result must never be promoted as real-market proof. Dataset hash/version and source freshness must follow every evaluation.
3. Evaluation jobs, replay results, candidate records, promotion events and drift incidents need one traceable correlation chain.
4. Drift observations do not automatically demote champions, correctly; the remaining integration must surface incidents and request human review without bypassing governance.
5. Existing tests are present, but the current branch head has no verified CI result. No tests are claimed passed in this report.

## Next implementation order

- Define and test the link between validated learning artifacts and existing strategy evaluation records; do not create a second model registry.
- Enforce dataset lineage, source status and point-in-time split metadata at the boundary where a worker evaluates a candidate.
- Make promotion consume the persisted evaluation and its dataset hash/version only; preserve the existing proof gates.
- Add fault tests for stale data, synthetic-only evidence, missing lineage, failed review, rollback and drift incidents.
- Add one end-to-end test from dataset selection through evaluation, review, promotion decision and drift review using the existing worker/API architecture.

**Acceptance:** Stage 8 remains PARTIAL until the integration and exact-head CI are evidenced. No automatic live authority follows from model accuracy or champion status.
