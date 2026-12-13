"""Champion versus challenger.

A strategy earns the champion title with evidence, not with a good backtest.
``evaluate_candidate`` runs the six-part proof, then adds the three checks the
proof does not cover on its own: look-ahead leakage, an overfitting gap between
in-sample and out-of-sample behaviour, and a minimum trade count so a lucky
two-trade run cannot win.

Promotion never grants live authority. The result is a research designation that
still has to pass the Risk Guardian and the execution gate.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.enums import PromotionStatus
from app.models import StrategyChampion, StrategyEvaluation
from app.research import backtest
from app.research.series import PriceSeries
from app.research.strategies import StrategySpec
from app.validation.replay import verify_no_lookahead

DEFAULT_MIN_TRADES = 8
DEFAULT_MIN_WALK_FORWARD = 0.6
DEFAULT_MAX_OVERFIT_GAP = 0.5
DEFAULT_PROMOTION_MARGIN = 0.01


@dataclass(frozen=True)
class Gate:
    name: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class CandidateEvaluation:
    strategy_key: str
    fingerprint: str
    status: str
    sample_size: int
    in_sample_return: float | None
    out_of_sample_return: float | None
    walk_forward_positive: float | None
    trades: int
    gates: tuple[Gate, ...]
    reasons: dict[str, object]

    @property
    def passed(self) -> bool:
        return all(gate.passed for gate in self.gates)

    def failed_gates(self) -> list[str]:
        return [gate.name for gate in self.gates if not gate.passed]

    def as_dict(self) -> dict[str, object]:
        return {
            "strategy_key": self.strategy_key,
            "fingerprint": self.fingerprint,
            "status": self.status,
            "sample_size": self.sample_size,
            "in_sample_return": self.in_sample_return,
            "out_of_sample_return": self.out_of_sample_return,
            "walk_forward_positive": self.walk_forward_positive,
            "trades": self.trades,
            "passed": self.passed,
            "failed_gates": self.failed_gates(),
            "gates": [
                {"name": gate.name, "passed": gate.passed, "detail": gate.detail} for gate in self.gates
            ],
            "reasons": self.reasons,
        }


def _return_pct(metrics: dict[str, float | int | None], starting_equity: float) -> float | None:
    net = metrics.get("net_profit")
    if net is None or starting_equity <= 0:
        return None
    return round(float(net) / starting_equity, 6)


def evaluate_candidate(
    series: PriceSeries,
    spec: StrategySpec,
    *,
    dataset_hash: str = "",
    dataset_version: int = 0,
    starting_equity: float = 10_000.0,
    min_trades: int = DEFAULT_MIN_TRADES,
    min_walk_forward: float = DEFAULT_MIN_WALK_FORWARD,
    max_overfit_gap: float = DEFAULT_MAX_OVERFIT_GAP,
) -> CandidateEvaluation:
    report = backtest.evaluate(series, spec, starting_equity=starting_equity)
    in_sample = _return_pct(report.in_sample, starting_equity)
    out_sample = _return_pct(report.out_of_sample, starting_equity)
    trades = int(report.out_of_sample.get("total_trades") or 0)
    positive = sum(1 for window in report.walk_forward if window.net_profit > 0)
    fraction = round(positive / len(report.walk_forward), 4) if report.walk_forward else 0.0

    leakage_free = verify_no_lookahead(series, spec, index=len(series) // 2)
    gap_ok = True
    gap_detail = "in-sample and out-of-sample returns are not both recorded"
    if in_sample is not None and out_sample is not None:
        # A strategy whose edge evaporates out of sample was fitted to noise.
        allowed = max_overfit_gap * max(abs(in_sample), 0.01)
        gap_ok = (in_sample - out_sample) <= allowed
        gap_detail = f"in_sample={in_sample:.4f}, out_of_sample={out_sample:.4f}, allowed_gap={allowed:.4f}"

    gates = (
        Gate("proof", report.status == "validated", f"proof status {report.status}"),
        Gate("no_lookahead", leakage_free, "future bars do not change past decisions"),
        Gate(
            "out_of_sample_positive",
            out_sample is not None and out_sample > 0,
            f"out-of-sample return {out_sample}",
        ),
        Gate(
            "walk_forward",
            fraction >= min_walk_forward,
            f"{fraction:.0%} of windows positive, required {min_walk_forward:.0%}",
        ),
        Gate("trades", trades >= min_trades, f"{trades} out-of-sample trades, required {min_trades}"),
        Gate("overfit_gap", gap_ok, gap_detail),
    )
    status = "validated" if all(gate.passed for gate in gates) else "rejected"
    reasons: dict[str, object] = {
        "proof_reasons": list(report.reasons),
        "failed_gates": [gate.name for gate in gates if not gate.passed],
        "dataset_hash": dataset_hash,
        "dataset_version": dataset_version,
        "walk_forward_windows": len(report.walk_forward),
        "monte_carlo": report.monte_carlo,
    }
    return CandidateEvaluation(
        strategy_key=spec.key,
        fingerprint=spec.fingerprint(),
        status=status,
        sample_size=len(series),
        in_sample_return=in_sample,
        out_of_sample_return=out_sample,
        walk_forward_positive=fraction,
        trades=trades,
        gates=gates,
        reasons=reasons,
    )


def record_evaluation(
    session: Session,
    evaluation: CandidateEvaluation,
    *,
    division: str,
    symbol: str,
    dataset_version: int,
    dataset_hash: str,
    evidence: dict[str, object] | None = None,
    now: datetime | None = None,
) -> StrategyEvaluation:
    row = StrategyEvaluation(
        strategy_key=evaluation.strategy_key,
        fingerprint=evaluation.fingerprint,
        division=division,
        symbol=symbol,
        dataset_version=dataset_version,
        dataset_hash=dataset_hash,
        sample_size=evaluation.sample_size,
        status=evaluation.status,
        in_sample_return=evaluation.in_sample_return,
        out_of_sample_return=evaluation.out_of_sample_return,
        walk_forward_positive=evaluation.walk_forward_positive,
        trades=evaluation.trades,
        gates={gate.name: {"passed": gate.passed, "detail": gate.detail} for gate in evaluation.gates},
        reasons=dict(evaluation.reasons),
        evidence=dict(evidence or {}),
        created_at=now or datetime.now(UTC),
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def current_champion(session: Session, division: str, symbol: str) -> StrategyChampion | None:
    return session.scalar(
        select(StrategyChampion).where(
            StrategyChampion.division == division,
            StrategyChampion.symbol == symbol,
            StrategyChampion.superseded_at.is_(None),
        )
    )


def promote_if_eligible(
    session: Session,
    evaluation_row: StrategyEvaluation,
    *,
    margin: float = DEFAULT_PROMOTION_MARGIN,
    actor: str = "intelligence.champion",
    now: datetime | None = None,
) -> dict[str, object]:
    """Promote only when the challenger passes every gate and beats the champion."""

    moment = now or datetime.now(UTC)
    if evaluation_row.status != "validated":
        return {
            "promoted": False,
            "status": PromotionStatus.REJECTED.value,
            "reason": "evaluation did not pass every gate",
            "failed_gates": evaluation_row.reasons.get("failed_gates", []),
            "live_eligible": False,
        }

    existing = current_champion(session, evaluation_row.division, evaluation_row.symbol)
    challenger_return = evaluation_row.out_of_sample_return or 0.0
    if existing is not None:
        champion_return = existing.out_of_sample_return or 0.0
        if challenger_return <= champion_return + margin:
            return {
                "promoted": False,
                "status": existing.status,
                "reason": (
                    f"challenger out-of-sample return {challenger_return:.4f} does not beat the champion "
                    f"{champion_return:.4f} by the {margin:.4f} margin"
                ),
                "live_eligible": False,
            }
        # One champion per division/symbol: the title moves, the history stays in
        # strategy_evaluations.
        existing.strategy_key = evaluation_row.strategy_key
        existing.fingerprint = evaluation_row.fingerprint
        existing.evaluation_id = evaluation_row.id
        existing.out_of_sample_return = evaluation_row.out_of_sample_return
        existing.promoted_at = moment
        existing.promoted_by = actor
        session.commit()
        session.refresh(existing)
        row = existing
    else:
        row = StrategyChampion(
            division=evaluation_row.division,
            symbol=evaluation_row.symbol,
            strategy_key=evaluation_row.strategy_key,
            fingerprint=evaluation_row.fingerprint,
            evaluation_id=evaluation_row.id,
            status=PromotionStatus.CHAMPION.value,
            out_of_sample_return=evaluation_row.out_of_sample_return,
            promoted_at=moment,
            promoted_by=actor,
        )
        session.add(row)
        session.commit()
        session.refresh(row)
    return {
        "promoted": True,
        "status": row.status,
        "champion_id": row.id,
        "strategy_key": row.strategy_key,
        "reason": "challenger passed every gate and beat the incumbent",
        "live_eligible": False,
        "note": "a champion is a research designation; live execution still needs risk approval and an authorization",
    }
