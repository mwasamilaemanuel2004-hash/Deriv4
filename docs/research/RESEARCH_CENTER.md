# MWASA Research Centre

The research centre is the part of the platform that asks questions and records
answers. It is deliberately conservative: a result is `experimental` until an
independent re-run validates it, and a discovery is never a trading signal.

## Labs

| Division | Lab | Declared scope | Data available |
| --- | --- | --- | --- |
| Deriv | Deriv Pattern Lab | Volatility indices, Boom/Crash, Jump indices, Step indices, Range Break | No - needs a series |
| Forex | Forex Research Lab | Declared, no adapter | No |
| Crypto | Crypto Research Lab | Declared, no adapter | No |
| Stocks | Stock Research Lab | Declared, no adapter | No |
| Commodities | Commodities Lab | Declared, no adapter | No |
| Metals | Metals Research Lab | Declared, no adapter | No |
| Indices | Indices Research Lab | Declared, no adapter | No |

`GET /api/quantum/research-center` returns this catalogue with
`data_available: false`. Declaring a lab is not a claim that data flows into it.
A run needs a price series from the Deriv adapter or from the caller, and the
source label is stored with every discovery.

### Deriv Pattern Lab coverage

| Family | Symbols (research scope) |
| --- | --- |
| Volatility indices | `R_10`, `R_25`, `R_50`, `R_75`, `R_100` |
| Boom / Crash | `BOOM500`, `BOOM1000`, `CRASH500`, `CRASH1000` |
| Jump indices | `JD10`, `JD25`, `JD50`, `JD75`, `JD100` |
| Step indices | `STPRNG`, `STPRNG2`, `STPRNG3` |
| Range Break | `RB100`, `RB200` |

The symbol list is scope metadata. The authoritative instrument list still comes
from the live Deriv API through the existing adapter.

## What pattern discovery actually computes

A series is cut into rolling windows. Each window becomes a feature vector:
drift, volatility, drawdown, skew, range and level (scaled to `[0, 1]`). Windows
are then compared with a fidelity quantum kernel and, in parallel, with a
classical RBF kernel.

| Detector | Method | Output |
| --- | --- | --- |
| Unusual window | `1 - mean similarity to nearest neighbours` | Top-k novel windows |
| Regime transition | `1 - similarity between consecutive windows` | Candidate change points |
| Cross-series relationship | Mean fidelity between two series' window features | Alignment score next to Pearson correlation |
| Repeating structure | Kernel self-similarity matrix | Available through the kernel experiment kind |

Every detector returns the quantum score **and** the classical score, plus the
rank agreement between the two. If the two disagree, that is visible in the
response instead of being hidden.

## What is not computed

- **Liquidity patterns.** No volume or order-book data is available from the
  Deriv tick stream, so no liquidity claim is made.
- **Predictive power.** A novelty score is not a forecast. No discovery is
  described as predictive.
- **Cross-timeframe relationships from one series.** Two aligned series are
  required; the engine does not resample one series and present it as two.

## Hypothesis lifecycle

```
proposed ──validate──> validated
   │                      │
   └──validate──> rejected ┘
```

Validation rules per experiment kind:

| Kind | Metric | Threshold |
| --- | --- | --- |
| VQC / QNN / QSVM | `test_accuracy` | >= 0.75 on both seeds |
| QAOA / annealing | `matched_optimum` | optimum matched on both seeds |
| Strategy selection | `quantum_matched_optimum` | optimum matched on both seeds |
| Pattern discovery | `rank_agreement` | >= 0.5 on both seeds |
| Kernel | `mean_similarity` | positive on both seeds |

When the dataset has fewer than 8 rows, a held-out split is not possible. The
report then says `held_out: false` and describes the validation as
reproducibility, not generalisation. It never silently upgrades the claim.

## Learning loop

1. Register an experiment spec (kind, division, symbol, seed, payload).
2. Run it; the run records provider, simulator/hardware status, metrics and
   duration.
3. Attach a hypothesis statement to the experiment.
4. Validate; the hypothesis becomes `validated` or `rejected` with the evidence
   stored in `research_hypotheses.validation`.
5. Re-run when market behaviour changes: the spec fingerprint is stable, so a
   new seed produces a new run against the same definition and the history stays
   comparable.

## What reaches Mother Brain

A validated hypothesis can be offered to Mother Brain as `ResearchEvidence`:

- validated and agreeing - adds at most 0.10 to the strategy confidence;
- validated and contradicting - forces `WAIT`;
- experimental - recorded in the pipeline stages and ignored for the decision.

The risk gate is untouched by evidence. This is enforced in
`app/orchestration/mother_brain.py` and covered by
`tests/test_mother_brain_research.py`.

## Frontend

The `ResearchPanel` component shows provider honesty, the runtime verification
status, the lab catalogue and recorded benchmarks. It renders explicit loading,
empty, restricted and error states and never invents a number.
