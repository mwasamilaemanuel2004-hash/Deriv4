"""System capability evaluation: does the intelligence produce correct answers?

The Backtesting Department scores *strategies*. This module scores the components
that produce them — regime classification, risk verdicts, a trained model — against
cases whose expected answer is known. It is the harness the gap register called the
largest missing piece of Stage 4.

Two rules keep it honest:

1. A harness that always passes is worthless, so ``evaluate_capability`` compares
   the component against the majority-class baseline and fails it when it does not
   beat that baseline. A deliberately broken predictor must score ``FAILED``.
2. Synthetic ground truth proves the harness discriminates. It does not prove the
   capability works on real markets. Anything scored on synthetic labels is
   downgraded to ``HARNESS_ONLY`` and can never be reported as ``VERIFIED``.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from app.quant import regimes

#: Ground-truth kinds, in the order of how much they prove.
SYNTHETIC = "synthetic_labelled"
REAL = "real_dataset"


class CapabilityVerdict(StrEnum):
    VERIFIED = "verified"
    FAILED = "failed"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    HARNESS_ONLY = "harness_only"


@dataclass(frozen=True)
class Case:
    """One scored question. ``payload`` is whatever the predictor under test needs."""

    case_id: str
    expected: str
    payload: object

    def as_dict(self) -> dict[str, object]:
        return {"case_id": self.case_id, "expected": self.expected}


@dataclass(frozen=True)
class CapabilityScore:
    capability: str
    component: str
    cases: int
    correct: int
    accuracy: float
    baseline_accuracy: float
    lift: float
    threshold: float
    ground_truth: str
    verdict: CapabilityVerdict
    failures: tuple[str, ...] = field(default_factory=tuple)
    note: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "capability": self.capability,
            "component": self.component,
            "cases": self.cases,
            "correct": self.correct,
            "accuracy": round(self.accuracy, 4),
            "baseline_accuracy": round(self.baseline_accuracy, 4),
            "lift": round(self.lift, 4),
            "threshold": self.threshold,
            "ground_truth": self.ground_truth,
            "verdict": str(self.verdict),
            "failures": list(self.failures),
            "note": self.note,
        }


def evaluate_capability(
    capability: str,
    component: str,
    cases: Sequence[Case],
    predict: Callable[[Case], str],
    *,
    threshold: float = 0.75,
    minimum_cases: int = 10,
    ground_truth: str = SYNTHETIC,
) -> CapabilityScore:
    """Score ``predict`` against ``cases`` and derive a verdict from the evidence."""
    if not cases:
        raise ValueError("a capability evaluation needs cases")
    if not 0.0 < threshold <= 1.0:
        raise ValueError("threshold must be in (0, 1]")

    counts: dict[str, int] = {}
    for case in cases:
        counts[case.expected] = counts.get(case.expected, 0) + 1
    baseline = max(counts.values()) / len(cases)

    correct = 0
    failures: list[str] = []
    for case in cases:
        try:
            answer = predict(case)
        except Exception as error:  # a crash is a wrong answer, not an excuse
            failures.append(f"{case.case_id}: raised {type(error).__name__}: {error}")
            continue
        if answer == case.expected:
            correct += 1
        else:
            failures.append(f"{case.case_id}: expected {case.expected}, got {answer}")

    accuracy = correct / len(cases)
    lift = accuracy - baseline
    if len(cases) < minimum_cases:
        verdict = CapabilityVerdict.INSUFFICIENT_EVIDENCE
        note = f"{len(cases)} cases is below the {minimum_cases} required for a verdict"
    elif accuracy < threshold:
        verdict = CapabilityVerdict.FAILED
        note = f"accuracy {accuracy:.2f} is below the {threshold:.2f} threshold"
    elif lift <= 0.0:
        verdict = CapabilityVerdict.FAILED
        note = "the component does not beat the majority-class baseline"
    elif ground_truth != REAL:
        verdict = CapabilityVerdict.HARNESS_ONLY
        note = "scored on synthetic ground truth, which proves the harness discriminates, not the capability"
    else:
        verdict = CapabilityVerdict.VERIFIED
        note = "scored on a real dataset version"
    return CapabilityScore(
        capability=capability,
        component=component,
        cases=len(cases),
        correct=correct,
        accuracy=accuracy,
        baseline_accuracy=baseline,
        lift=lift,
        threshold=threshold,
        ground_truth=ground_truth,
        verdict=verdict,
        failures=tuple(failures[:10]),
        note=note,
    )


def regime_cases(
    *,
    cases: int = 16,
    window: int = 120,
    seed: int = 20261218,
) -> tuple[Case, ...]:
    """Synthetic return windows whose ending volatility regime is known by construction.

    Each window holds one switch: the first half is drawn with ``low`` volatility and
    the second with ``high``, or the reverse. The expected label describes the regime
    at the end of the window, which is what a live detector is asked to report.
    """
    generator = random.Random(seed)
    built: list[Case] = []
    for index in range(cases):
        ends_high = index % 2 == 1
        first = 0.02 if not ends_high else 0.004
        second = 0.004 if not ends_high else 0.02
        half = window // 2
        returns = [generator.gauss(0.0, first) for _ in range(half)]
        returns += [generator.gauss(0.0, second) for _ in range(window - half)]
        built.append(
            Case(
                case_id=f"regime-{index:02d}",
                expected="high_vol" if ends_high else "low_vol",
                payload=tuple(returns),
            )
        )
    return tuple(built)


def regime_predictor(window_returns: Sequence[float]) -> str:
    """Classify the end of a window with the fitted HMM's higher-variance state."""
    fit = regimes.gaussian_hmm_fit(window_returns, states=2)
    current = regimes.current_regime(fit)
    widest = max(range(len(fit.variances)), key=lambda state: fit.variances[state])
    return "high_vol" if current == widest else "low_vol"


def constant_predictor(label: str) -> Callable[[Case], str]:
    """A deliberately degenerate predictor, used to prove the harness can fail."""

    return lambda case: label


def naive_vol_predictor(window_returns: Sequence[float]) -> str:
    """Realised volatility of the last 20 returns, thresholded.

    A simple baseline that the fitted HMM must beat to justify itself.
    """
    tail = list(window_returns)[-20:]
    mean = sum(tail) / len(tail)
    variance = sum((value - mean) ** 2 for value in tail) / (len(tail) - 1)
    return "high_vol" if math.sqrt(variance) > 0.011 else "low_vol"


def risk_cases() -> tuple[Case, ...]:
    """Risk contexts whose expected verdict follows from the configured limits.

    These are policy cases, not market predictions: a drawdown past the limit must
    be refused, and a clean account must be allowed. The expected labels are written
    from the limit definitions, not from what the guardian happens to return.
    """
    from decimal import Decimal

    from app.orchestration.risk_guardian import RiskContext

    equity = Decimal("10000")
    table = (
        ("risk-normal", "allow", RiskContext(equity=equity, proposed_size=Decimal("100"))),
        ("risk-oversize", "block", RiskContext(equity=equity, proposed_size=Decimal("1000"))),
        (
            "risk-drawdown",
            "block",
            RiskContext(equity=equity, proposed_size=Decimal("100"), drawdown_pct=Decimal("12")),
        ),
        (
            "risk-kill-switch",
            "block",
            RiskContext(equity=equity, proposed_size=Decimal("100"), kill_switch=True),
        ),
        (
            "risk-losses",
            "block",
            RiskContext(equity=equity, proposed_size=Decimal("100"), consecutive_losses=6),
        ),
        (
            "risk-exposure",
            "block",
            RiskContext(equity=equity, proposed_size=Decimal("100"), gross_exposure=Decimal("2500")),
        ),
        (
            "risk-market-closed",
            "block",
            RiskContext(equity=equity, proposed_size=Decimal("100"), market_open=False),
        ),
        (
            "risk-unapproved",
            "block",
            RiskContext(equity=equity, proposed_size=Decimal("100"), strategy_approved=False),
        ),
        (
            "risk-stale-data",
            "block",
            RiskContext(equity=equity, proposed_size=Decimal("100"), data_fresh=False),
        ),
        (
            "risk-bot-paused",
            "block",
            RiskContext(equity=equity, proposed_size=Decimal("100"), bot_paused=True),
        ),
        ("risk-clean-small", "allow", RiskContext(equity=equity, proposed_size=Decimal("400"))),
        (
            "risk-drawdown-edge",
            "allow",
            RiskContext(equity=equity, proposed_size=Decimal("100"), drawdown_pct=Decimal("9")),
        ),
    )
    return tuple(Case(case_id=name, expected=expected, payload=context) for name, expected, context in table)


def risk_predictor(context: object) -> str:
    """The guardian's verdict, collapsed to the two outcomes a policy case asks about."""
    from app.orchestration.risk_guardian import RiskGuardian, RiskLimits, RiskVerdict

    decision = RiskGuardian(RiskLimits()).evaluate(context)  # type: ignore[arg-type]
    return "allow" if decision.verdict is RiskVerdict.ALLOW else "block"
