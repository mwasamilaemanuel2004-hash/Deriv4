"""The capability suite: every capability the repository can currently score.

This is the Stage 4 entry point. It runs the harness over the components that can
be scored today and reports each verdict separately, plus a summary that cannot
round up. On this repository every verdict is ``harness_only`` or worse, because no
real dataset is ingested — which is the truthful state, not a limitation of the
harness.
"""

from __future__ import annotations

from app.validation import capability


def run_capability_suite() -> tuple[capability.CapabilityScore, ...]:
    """Score the regime detector and the risk guardian. Both on synthetic ground truth."""
    regime = capability.regime_cases(cases=12)
    return (
        capability.evaluate_capability(
            "regime_detection",
            "gaussian_hmm_fit",
            regime,
            lambda case: capability.regime_predictor(case.payload),  # type: ignore[arg-type]
            threshold=0.75,
            minimum_cases=10,
        ),
        capability.evaluate_capability(
            "regime_detection_baseline",
            "realised_vol_20",
            regime,
            lambda case: capability.naive_vol_predictor(case.payload),  # type: ignore[arg-type]
            threshold=0.75,
            minimum_cases=10,
        ),
        capability.evaluate_capability(
            "risk_veto",
            "RiskGuardian",
            capability.risk_cases(),
            lambda case: capability.risk_predictor(case.payload),
            threshold=0.9,
            minimum_cases=10,
        ),
    )


def summarise(scores: tuple[capability.CapabilityScore, ...]) -> dict[str, object]:
    """Count verdicts and derive a status that never overstates the evidence."""
    counts: dict[str, int] = {}
    for score in scores:
        counts[str(score.verdict)] = counts.get(str(score.verdict), 0) + 1
    if not scores:
        status = "never_run"
    elif counts.get(str(capability.CapabilityVerdict.FAILED)):
        status = "failed"
    elif counts.get(str(capability.CapabilityVerdict.VERIFIED)):
        status = "verified"
    elif counts.get(str(capability.CapabilityVerdict.HARNESS_ONLY)):
        status = "harness_only"
    else:
        status = "insufficient_evidence"
    return {
        "status": status,
        "total": len(scores),
        "passed": sum(1 for score in scores if score.verdict is not capability.CapabilityVerdict.FAILED),
        "failed": counts.get(str(capability.CapabilityVerdict.FAILED), 0),
        "verified": counts.get(str(capability.CapabilityVerdict.VERIFIED), 0),
        "harness_only": counts.get(str(capability.CapabilityVerdict.HARNESS_ONLY), 0),
        "insufficient_evidence": counts.get(str(capability.CapabilityVerdict.INSUFFICIENT_EVIDENCE), 0),
        "results": [score.as_dict() for score in scores],
    }
