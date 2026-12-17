"""Comparing a candidate against the champion it wants to replace.

An improvement is a claim: "this version is better". The claim is only worth
recording if it survives three questions.

1. Does the candidate reach at least the same rung of the acceptance ladder?
2. Does it keep the holdout profit the champion earned, within tolerance?
3. Does it avoid a materially deeper drawdown?

A candidate that wins on one measure and loses on another is a trade-off, not an
improvement, and the decision says so instead of silently picking the winner.

The champion is never modified. The comparison produces a decision that a human
or a later approval step reads; nothing here writes a strategy version.
"""

from dataclasses import dataclass
from typing import Any

from app.backtesting.contracts import LADDER, GateEvidence
from app.backtesting.gates import GatePolicy, decide


@dataclass(frozen=True)
class ImprovementPolicy:
    max_profit_shortfall: float = 0.10
    max_drawdown_increase: float = 0.20

    def __post_init__(self) -> None:
        if not 0.0 <= self.max_profit_shortfall < 1.0:
            raise ValueError("profit shortfall tolerance must be in [0, 1)")
        if self.max_drawdown_increase < 0.0:
            raise ValueError("drawdown tolerance cannot be negative")


@dataclass(frozen=True)
class Comparison:
    accepted: bool
    verdict: str
    champion_status: str
    candidate_status: str
    deltas: dict[str, float | None]
    reasons: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "accepted": self.accepted,
            "verdict": self.verdict,
            "champion_status": self.champion_status,
            "candidate_status": self.candidate_status,
            "deltas": {
                key: (round(value, 6) if value is not None else None) for key, value in self.deltas.items()
            },
            "reasons": list(self.reasons),
        }


def _rung(status: str) -> int:
    return LADDER.index(status) if status in LADDER else -1


def _net(report: dict[str, Any]) -> float | None:
    block = report.get("out_of_sample")
    value = block.get("net_profit") if isinstance(block, dict) else None
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _drawdown(report: dict[str, Any]) -> float | None:
    block = report.get("out_of_sample")
    value = block.get("max_drawdown_pct") if isinstance(block, dict) else None
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def compare(
    champion: dict[str, Any],
    candidate: dict[str, Any],
    *,
    policy: ImprovementPolicy | None = None,
    gates: GatePolicy | None = None,
) -> Comparison:
    rules = policy or ImprovementPolicy()
    champion_gate = decide(GateEvidence(report=champion, oos_independent=True), gates)
    candidate_gate = decide(GateEvidence(report=candidate, oos_independent=True), gates)

    champion_net = _net(champion)
    candidate_net = _net(candidate)
    champion_drawdown = _drawdown(champion) or 0.0
    candidate_drawdown = _drawdown(candidate) or 0.0

    reasons: list[str] = []
    if _rung(candidate_gate.status) < _rung(champion_gate.status):
        reasons.append(
            f"the candidate reaches {candidate_gate.status}, below the champion's {champion_gate.status}"
        )
    if champion_net is not None and candidate_net is not None:
        floor = champion_net * (1.0 - rules.max_profit_shortfall)
        if candidate_net < floor:
            reasons.append(
                f"holdout profit falls from {champion_net:.4f} to {candidate_net:.4f}, "
                f"beyond the {rules.max_profit_shortfall:.0%} tolerance"
            )
    if champion_drawdown > 0.0 and candidate_drawdown > champion_drawdown * (
        1.0 + rules.max_drawdown_increase
    ):
        reasons.append(
            f"drawdown rises from {champion_drawdown:.4f}% to {candidate_drawdown:.4f}%, "
            f"beyond the {rules.max_drawdown_increase:.0%} tolerance"
        )

    deltas = {
        "out_of_sample_net_profit": (
            candidate_net - champion_net if candidate_net is not None and champion_net is not None else None
        ),
        "max_drawdown_pct": (
            candidate_drawdown - champion_drawdown if champion_drawdown or candidate_drawdown else None
        ),
    }

    if reasons:
        return Comparison(
            accepted=False,
            verdict="REGRESSION",
            champion_status=champion_gate.status,
            candidate_status=candidate_gate.status,
            deltas=deltas,
            reasons=tuple(reasons),
        )

    improved = (candidate_net is not None and champion_net is not None and candidate_net > champion_net) or (
        candidate_drawdown < champion_drawdown
    )
    if not improved:
        return Comparison(
            accepted=False,
            verdict="NO_MATERIAL_IMPROVEMENT",
            champion_status=champion_gate.status,
            candidate_status=candidate_gate.status,
            deltas=deltas,
            reasons=(
                "the candidate is no worse but also no better; keep the champion rather than churn versions",
            ),
        )

    return Comparison(
        accepted=True,
        verdict="IMPROVEMENT",
        champion_status=champion_gate.status,
        candidate_status=candidate_gate.status,
        deltas=deltas,
        reasons=(
            "the candidate holds the champion's rung, keeps the holdout profit and drawdown "
            "inside tolerance, and improves at least one of them",
        ),
    )
