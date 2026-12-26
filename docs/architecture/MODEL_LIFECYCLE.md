# Model lifecycle (Stage 7)

`app/learning/` supplies the governance the gap register said was missing, and one
small trainer that can be measured. It does not claim that a useful model exists.

## The four pieces

### Splits — `app/learning/splits.py`

`chronological_split` cannot produce a shuffled split, because that is the most
common way to make a time-series model look better than it is. Training rows precede
validation rows, validation precede test, and an embargo is dropped at each boundary.
`Split.__post_init__` refuses overlapping or out-of-order segments;
`assert_no_leakage` refuses an embargo shorter than the feature window, because a
feature that looks back 20 bars would otherwise reach across the boundary.

### Features — `app/learning/features.py`

`return_1`, `vol_10`, `momentum_20`, computed from prices at or before the row. The
label looks forward one bar; that is the thing being predicted. A test mutates every
price after a cut point and asserts the earlier feature rows are byte-identical,
which is what makes a walk-forward result mean anything.

### Training — `app/learning/trainer.py`

Logistic regression by full-batch gradient descent, standardisation fitted on
training rows only, no randomness. Two runs on the same data produce identical
weights and an identical artifact hash. `train` refuses rows that appear in both
train and validation, refuses training rows that do not precede validation rows, and
refuses a single-class training set.

It is deliberately small. A larger model would change the numbers, not the
governance, and governance is the part that was missing.

### Lifecycle — `app/learning/lifecycle.py`

```
configured → selected → trained → evaluated → validated → deployed → rolled_back
                    ↘ rejected (any pre-deployment stage, with a reason)
```

| Transition | Required evidence | Refused when |
|---|---|---|
| select | dataset version | blank dataset |
| train | artifact hash, metrics with accuracy | no hash, no accuracy |
| evaluate | out-of-sample rows with `split == "test"` | validation rows offered as out-of-sample, zero rows |
| validate | `Review` with verdict `pass`, reviewer ≠ author, regression gate passed | self-review, failed review, failed gate |
| deploy | `Approval` with scope `deploy`, approver ≠ author, rollback target | no rollback target, wrong scope, self-approval |
| roll back | reason and actor | blank reason, model not deployed |
| reject | reason | model already deployed or rejected |

A stage cannot be skipped: `record_training` on a `configured` model raises with the
stage it expected. A deployed model is withdrawn by rolling back, not by rejecting
it, so the history keeps both facts.

`ModelRecord` is pure data and holds no session; the caller records it. That keeps
the gate testable without a database, which is why every rule above has a test.

## Current state, stated exactly

| Claim | State |
|---|---|
| Splits, features, trainer, lifecycle implemented | yes, 31 tests |
| Trained on market data | no — no dataset is ingested |
| Model validated | no |
| Model deployed | no |
| Fine-tuned | no, and nothing claims otherwise |

The only training runs in the repository are on labelled synthetic series in
`tests/test_learning_and_capability.py`. The `evaluated` and `validated` states are
exercised in tests with synthetic metrics; no `ModelVersion` row records a real
model, because none exists.

## What would make this real

1. An ingested dataset version (the funding and forex ingestion work).
2. A training run recorded against that version.
3. A capability score for the model on the test split, at `ground_truth=real_dataset`,
   which is the only path to a `verified` verdict.
4. An independent review and an owner approval, which the gate will demand and which
   this repository cannot supply on its own.
