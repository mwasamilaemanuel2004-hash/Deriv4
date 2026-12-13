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
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.enums import DriftVerdict, PromotionStatus
from app.models import DriftObservation, StrategyChampion, StrategyChampionEvent, StrategyEvaluation
from app.research import backtest
from app.research.series import PriceSeries
from app.research.strategies import StrategySpec
from app.validation.replay import verify_no_lookahead

DEFAULT_MIN_TRADES = 8
DEFAULT_MIN_WALK_FORWARD = 0.6
DEFAULT_MAX_OVERFIT_GAP = 0.5
DEFAULT_PROMOTION_MARGIN = 0.01
# A demotion is a governance decision, so it needs more than one bad window.
MIN_DEMOTION_OBSERVATIONS = 2
DEFAULT_DEMOTION_LOOKBACK_DAYS = 14
MIN_DEMOTION_REASON = 12


class DemotionRefused(ValueError):
    """Raised when the recorded evidence does not support a demotion."""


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


def scope_row(session: Session, division: str, symbol: str) -> StrategyChampion | None:
    """The single row a division/symbol pair is allowed by the unique constraint.

    A demoted champion keeps its row so the history survives; a later promotion
    reuses it instead of inserting a second row for the same scope.
    """

    return session.scalar(
        select(StrategyChampion).where(
            StrategyChampion.division == division,
            StrategyChampion.symbol == symbol,
        )
    )


def _record_event(
    session: Session,
    champion: StrategyChampion,
    *,
    action: str,
    actor: str,
    reason: str,
    evidence: dict[str, object],
    now: datetime,
) -> StrategyChampionEvent:
    event = StrategyChampionEvent(
        champion_id=champion.id,
        division=champion.division,
        symbol=champion.symbol,
        strategy_key=champion.strategy_key,
        action=action,
        actor=actor,
        reason=reason,
        evidence=evidence,
        created_at=now,
    )
    session.add(event)
    session.commit()
    session.refresh(event)
    return event


def champion_history(
    session: Session, division: str, symbol: str, *, limit: int = 50
) -> list[StrategyChampionEvent]:
    return list(
        session.scalars(
            select(StrategyChampionEvent)
            .where(
                StrategyChampionEvent.division == division,
                StrategyChampionEvent.symbol == symbol,
            )
            .order_by(StrategyChampionEvent.id.desc())
            .limit(limit)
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

    row = existing or scope_row(session, evaluation_row.division, evaluation_row.symbol)
    action = "promoted"
    if row is None:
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
    else:
        # The title moves on one row per scope; every move is kept in
        # strategy_champion_events so the decision history survives.
        action = "replaced" if existing is not None else "reinstated"
        row.strategy_key = evaluation_row.strategy_key
        row.fingerprint = evaluation_row.fingerprint
        row.evaluation_id = evaluation_row.id
        row.out_of_sample_return = evaluation_row.out_of_sample_return
        row.status = PromotionStatus.CHAMPION.value
        row.promoted_at = moment
        row.promoted_by = actor
        row.superseded_at = None
    session.commit()
    session.refresh(row)
    _record_event(
        session,
        row,
        action=action,
        actor=actor,
        reason="challenger passed every gate and beat the incumbent",
        evidence={
            "evaluation_id": evaluation_row.id,
            "dataset_version": evaluation_row.dataset_version,
            "dataset_hash": evaluation_row.dataset_hash,
            "out_of_sample_return": evaluation_row.out_of_sample_return,
            "in_sample_return": evaluation_row.in_sample_return,
            "walk_forward_positive": evaluation_row.walk_forward_positive,
            "trades": evaluation_row.trades,
            "gates": evaluation_row.gates,
        },
        now=moment,
    )
    return {
        "promoted": True,
        "status": row.status,
        "action": action,
        "champion_id": row.id,
        "strategy_key": row.strategy_key,
        "reason": "challenger passed every gate and beat the incumbent",
        "live_eligible": False,
        "note": "a champion is a research designation; live execution still needs risk approval and an authorization",
    }


def demote_champion(
    session: Session,
    division: str,
    symbol: str,
    *,
    actor: str,
    reason: str,
    force: bool = False,
    lookback_days: int = DEFAULT_DEMOTION_LOOKBACK_DAYS,
    min_observations: int = MIN_DEMOTION_OBSERVATIONS,
    now: datetime | None = None,
) -> dict[str, object]:
    """Remove the title after a human decision, using recorded drift evidence.

    Nothing calls this automatically. Drift opens an incident; a person decides.
    The decision needs a stated reason and at least ``min_observations`` degrading
    observations inside the lookback window, unless an administrator forces it —
    and the forced flag is stored in the evidence so the exception is visible.
    """

    moment = now or datetime.now(UTC)
    champion = current_champion(session, division, symbol)
    if champion is None:
        raise DemotionRefused(f"no champion to demote for {division}/{symbol}")
    if len(reason.strip()) < MIN_DEMOTION_REASON:
        raise DemotionRefused(
            f"a demotion needs a reason of at least {MIN_DEMOTION_REASON} characters; got {len(reason.strip())}"
        )

    since = moment - timedelta(days=lookback_days)
    observations = list(
        session.scalars(
            select(DriftObservation)
            .where(
                DriftObservation.division == division,
                DriftObservation.symbol == symbol,
                DriftObservation.strategy_key == champion.strategy_key,
                DriftObservation.created_at >= since,
            )
            .order_by(DriftObservation.id.desc())
        )
    )
    degrading = [row for row in observations if row.verdict == DriftVerdict.DEGRADING.value]
    if len(degrading) < min_observations and not force:
        raise DemotionRefused(
            f"{len(degrading)} degrading observation(s) in the last {lookback_days} days; "
            f"{min_observations} are required before a demotion (an administrator may force it)"
        )

    champion.status = "demoted"
    champion.superseded_at = moment
    session.commit()
    session.refresh(champion)
    event = _record_event(
        session,
        champion,
        action="demoted",
        actor=actor,
        reason=reason.strip(),
        evidence={
            "forced": force,
            "lookback_days": lookback_days,
            "required_observations": min_observations,
            "degrading_observations": len(degrading),
            "observations": [
                {
                    "id": row.id,
                    "verdict": row.verdict,
                    "baseline": row.baseline,
                    "observed": row.observed,
                    "delta": row.delta,
                    "threshold": row.threshold,
                    "created_at": row.created_at.isoformat(),
                }
                for row in observations[:10]
            ],
            "evaluation_id": champion.evaluation_id,
        },
        now=moment,
    )
    return {
        "demoted": True,
        "champion_id": champion.id,
        "event_id": event.id,
        "strategy_key": champion.strategy_key,
        "status": champion.status,
        "degrading_observations": len(degrading),
        "forced": force,
        "live_eligible": False,
        "note": "the evaluation history is preserved; the strategy must pass every gate again to be promoted",
    }
