# Taught skills: how a claim becomes a validated rule

A "skill" in this platform is not a personality. It is a rule with a stated origin, a
stated market, and a verdict from the same backtest ladder every other strategy has to
survive. This document describes the intake, and records the current verdicts.

Code: `app/research/claims.py`. Tests: `tests/test_claims.py` (11 tests).

## 1. Why intake exists

The platform is asked to learn from material its owner trusts — a course, a mentor, a
video, a book. That material arrives as a **claim**: "a 9/21 moving-average cross works
on gold". A claim is a hypothesis, and hypotheses are cheap. The pipeline exists so a
claim cannot become a strategy by being repeated.

## 2. The pipeline

```
Claim (taught_by, market, family, params)
  → spec()          compile to the engine's StrategySpec; unknown or impossible
                    parameters are refused here, not mid-backtest
  → validate_claim  run the same walk-forward evaluation as every other strategy
  → Verdict         VALIDATED | REJECTED, with the out-of-sample numbers and reasons
  → activate()      returns a usable spec only for VALIDATED; otherwise raises with
                    the verdict attached
```

Rules the code enforces:

- **A claim must name where it was taught.** `taught_by` cannot be blank. A rule with no
  provenance cannot be audited later.
- **A claim enters as `UNVALIDATED`.** The state is not a formality: `activate()` refuses
  anything else.
- **A rejection is not silent.** The verdict carries the reasons the evaluator gave
  (non-positive out-of-sample net, walk-forward windows failing, and so on), and
  `activate()` re-raises them.

## 3. The catalogue and its current verdicts

`COMMON_CLAIMS` holds five rules that are commonly taught. They are registered as
claims, not as strategies: none of them is activated, and the generalist reports every
one of them as `UNVALIDATED` until a study says otherwise.

| Claim | Family | Verdict on the EURUSD H1 study | Verdict on the BTC-USD 1h study |
|---|---|---|---|
| `taught.ma-cross-9-21` | trend | rejected (see study) | rejected (see study) |
| `taught.ma-cross-50-200` | trend | rejected | rejected |
| `taught.momentum-12` | momentum | rejected | rejected |
| `taught.breakout-20` | breakout | rejected | rejected |
| `taught.mean-reversion-20` | mean reversion | rejected | rejected |

The exact numbers are in `docs/research/REAL_DATA_STUDY.md`. The important result is not
that they lose; it is that **five widely taught rules did not survive contact with two
markets**, which is the answer the platform is supposed to be able to give.

## 4. Two ways of training, and what each can prove

The directive was to train in two ways. They are different in what they can establish:

| Track | What it is | What a good result proves | What it cannot prove |
|---|---|---|---|
| **Skills track** (this document) | rules taught by a person, compiled and backtested | that this rule, with these parameters, on this data, after costs, has or has not held up | nothing about rules nobody has stated |
| **Data track** (`app/learning/`, `study.py`) | a model fit on features, evaluated on a chronological holdout | that the features carry information about the next bar | that the information survives costs, or that it is a strategy |

Both tracks run inside one `run_study` call, so a report never shows one without the
other. A model that beats its base rate but has a log loss worse than the base rate
(the crypto study's model: accuracy 0.5066 against a 0.4699 base, log loss 0.6936
against ln 2 = 0.6931) is reported as **not informative**, because the stricter test
says so. That margin check was added during this work precisely because accuracy alone
flatters a model.

## 5. Intake policy

- **No scraping of social platforms.** A video or a post is not an API. Claims enter by
  transcription: someone states the rule, the origin is recorded, and the rule is
  tested. This is not a limitation to be worked around; it is the only lawful path.
- **No claim is activated by popularity.** Only `VALIDATED` activates.
- **A validated claim is still not a live strategy.** It has survived a historical
  walk-forward, which is the cheapest of the four gates. Capacity, venue rules and the
  Risk Guardian's limits still apply at execution time.

## 6. Adding a claim

```python
from app.research.claims import Claim, validate_claim, activate

claim = Claim(
    claim_id="taught.my-rule",
    name="What the rule says",
    taught_by="Where it came from",
    market="any",
    family="trend",
    params={"fast": 9, "slow": 21},
)
verdict = validate_claim(claim, series, costs=costs)
if verdict.activatable:
    spec = activate(verdict)
```

`tests/test_claims.py` asserts both branches with a deterministic fixture: a trend rule
validates on a trending shape, a reversion rule is rejected on the same shape, and a
rejected claim cannot be activated.
