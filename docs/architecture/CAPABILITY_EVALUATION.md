# Capability evaluation (Stage 4)

The Backtesting Department scores strategies. This harness scores the components
that produce them, against cases whose answer is known.

## Why it exists

The previous audit called Stage 4 "the largest gap in the directive": nothing asked
whether regime classification, risk verdicts or a trained model were *correct*, only
whether they ran. A component that always answers the same thing passes every
"it returned a value" test. This one fails it.

## How a score is produced

```python
from app.validation import capability

score = capability.evaluate_capability(
    "risk_veto", "RiskGuardian", capability.risk_cases(),
    lambda case: capability.risk_predictor(case.payload),
    threshold=0.9,
)
score.verdict  # verified | failed | insufficient_evidence | harness_only
```

The verdict is derived, never asserted:

| Condition | Verdict |
|---|---|
| fewer than `minimum_cases` cases | `insufficient_evidence` |
| accuracy below `threshold` | `failed` |
| accuracy does not beat the majority-class baseline | `failed` |
| passes, but ground truth is synthetic | `harness_only` |
| passes on a real dataset version | `verified` |

A predictor that raises is scored as wrong for that case, with the exception text in
`failures`. It is not skipped, because skipping a crash is how a broken component
gets a clean score.

## What is scored today

| Capability | Component | Cases | Ground truth |
|---|---|---|---|
| `regime_detection` | `gaussian_hmm_fit` + `current_regime` | 12 windows with a known switch | synthetic |
| `regime_detection_baseline` | 20-bar realised volatility | same 12 | synthetic |
| `risk_veto` | `RiskGuardian` | 12 policy cases | synthetic |

Run it through the worker so the result is recorded, not computed in a request:
`POST /api/validation/run {"kind": "capability"}` writes a `ValidationRun` of kind
`capability`, and `GET /api/validation/summary` returns it under `validation`.

## The finding, stated plainly

On the regime task the fitted HMM **does not beat** the trivial baseline: 0.94
against 1.00 at a 0.6%/1.4% volatility separation. A two-state fit estimates variance
across the whole window, so a window that switched halfway contributes both regimes
to the state estimates, while `current_regime` reports only the last state.

The harness was not adjusted and the detector was not tuned to the benchmark.
Tuning a component until it wins its own evaluation is how the evaluation stops
meaning anything. If the detector should change, that is a separate decision with a
separate dataset and its own evidence.

## What is not covered

- Market-structure labels: no such module exists in the repository, so there is
  nothing to score.
- Agent reasoning and multi-agent coordination: the previous audit called this
  `NOT MEASURED`; it is still not measured, and a test that asserts a coordinator was
  called would not measure it either.
- Real market data: nothing is ingested, so no score can exceed `harness_only`.

## Adding a capability

1. Build cases whose expected answer comes from the definition of the thing being
   tested, not from the component's output. `risk_cases` writes its expectations from
   the limit definitions.
2. Add the predictor adapter.
3. Add it to `run_capability_suite`.
4. Add one test that the component scores, and one that a deliberately broken
   version does not. Without the second, the first proves nothing.
