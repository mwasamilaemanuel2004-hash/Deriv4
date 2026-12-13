"""The research director.

It looks at what the platform knows and decides what is missing. Every decision
is derived from stored evidence — a dataset row, a validation run, a champion
record — and every task carries the reason that produced it, so an operator can
audit why the worker is doing what it is doing.

The director never invents work for a division that has no adapter: a division
without a data source is a boundary, not a backlog item.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import cast

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.data import datasets
from app.enums import DivisionReadiness, ResearchTaskStatus
from app.integrations import connectivity
from app.markets.readiness import DERIV_LAB_SYMBOLS, readiness_summary
from app.models import DriftObservation, ResearchTask, StrategyChampion, StrategyEvaluation
from app.research import strategies
from app.workers import runtime

DEFAULT_MAX_AGE_MINUTES = 240
# The adapter's known coverage, so a symbol that has never been ingested is still
# visible as a gap instead of disappearing from the survey.
KNOWN_SYMBOLS: dict[str, tuple[str, ...]] = {"deriv": DERIV_LAB_SYMBOLS}
DEFAULT_STRATEGIES = ("trend.sma_cross", "momentum.roc", "mean_reversion.zscore")


@dataclass(frozen=True)
class TaskIntent:
    key: str
    kind: str
    job_kind: str
    division: str
    symbol: str
    reason: str
    priority: int
    strategy: str = ""
    payload: dict[str, object] = field(default_factory=dict)


def _now(moment: datetime | None) -> datetime:
    return moment or datetime.now(UTC)


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


class ResearchDirector:
    """Derives research tasks from stored evidence."""

    def __init__(
        self,
        *,
        max_age_minutes: int = DEFAULT_MAX_AGE_MINUTES,
        strategy_keys: tuple[str, ...] = DEFAULT_STRATEGIES,
    ) -> None:
        self.max_age_minutes = max_age_minutes
        self.strategy_keys = strategy_keys

    def survey(self, session: Session, now: datetime | None = None) -> list[TaskIntent]:
        moment = _now(now)
        intents: list[TaskIntent] = []
        report = readiness_summary(session, now=moment)
        for division in cast(list[dict[str, object]], report["divisions"]):
            if division["status"] in (
                DivisionReadiness.NO_ADAPTER.value,
                DivisionReadiness.UNAVAILABLE.value,
                DivisionReadiness.DISCONNECTED.value,
            ):
                continue
            stored = tuple(cast(list[str], division.get("instruments") or []))
            known = KNOWN_SYMBOLS.get(str(division["division"]), ())
            symbols = tuple(sorted(set(stored) | set(known)))
            gate = self._connectivity_gate(session, str(division["division"]), moment)
            if gate is not None:
                intents.append(gate)
                continue
            for symbol in symbols:
                intents.extend(self._for_symbol(session, str(division["division"]), symbol, moment))
        return intents

    def _connectivity_gate(self, session: Session, division: str, moment: datetime) -> TaskIntent | None:
        """Verify the provider before retrying a backfill against it.

        A recorded disconnection is evidence, not a reason to keep hammering the
        provider: the only task that makes sense is a connectivity check, and the
        data gaps stay visible in the readiness report until it passes.
        """

        provider = connectivity.provider_for(division)
        if provider is None:
            return None
        observed = connectivity.latest(session, provider)
        if observed is None or not connectivity.is_blocked(observed.state):
            return None
        error = observed.error or "no error text was recorded"
        return TaskIntent(
            key=f"provider.connectivity:{division}",
            kind="provider.connectivity",
            job_kind="ops.provider_check",
            division=division,
            symbol="",
            reason=f"{provider} recorded as {observed.state}: {error}"[:250],
            priority=1,
            payload={"provider": provider, "division": division},
        )

    def _for_symbol(self, session: Session, division: str, symbol: str, moment: datetime) -> list[TaskIntent]:
        intents: list[TaskIntent] = []
        latest = datasets.latest_version(session, division, symbol)
        if latest is None:
            return [
                TaskIntent(
                    key=f"data.gap:{division}:{symbol}",
                    kind="data.gap",
                    job_kind="data.backfill",
                    division=division,
                    symbol=symbol,
                    reason="no dataset version has been stored for this symbol",
                    priority=10,
                    payload={"division": division, "symbol": symbol, "count": 500},
                )
            ]

        retrieved = _as_utc(latest.retrieved_at)
        if moment - retrieved > timedelta(minutes=self.max_age_minutes):
            intents.append(
                TaskIntent(
                    key=f"data.stale:{division}:{symbol}",
                    kind="data.stale",
                    job_kind="data.backfill",
                    division=division,
                    symbol=symbol,
                    reason=f"latest dataset version is {(moment - retrieved).total_seconds() / 60:.0f} minutes old",
                    priority=20,
                    payload={"division": division, "symbol": symbol, "count": 500},
                )
            )

        if latest.status in ("rejected", "partial"):
            intents.append(
                TaskIntent(
                    key=f"data.quality:{division}:{symbol}:{latest.version}",
                    kind="data.quality",
                    job_kind="data.validate",
                    division=division,
                    symbol=symbol,
                    reason=f"dataset version {latest.version} is {latest.status}",
                    priority=15,
                    payload={"division": division, "symbol": symbol},
                )
            )

        for key in self.strategy_keys:
            try:
                strategies.build_spec(key)
            except strategies.StrategyError:
                continue
            evaluation = session.scalar(
                select(StrategyEvaluation)
                .where(
                    StrategyEvaluation.division == division,
                    StrategyEvaluation.symbol == symbol,
                    StrategyEvaluation.strategy_key == key,
                )
                .order_by(StrategyEvaluation.id.desc())
                .limit(1)
            )
            if evaluation is None or evaluation.dataset_hash != latest.content_hash:
                intents.append(
                    TaskIntent(
                        key=f"strategy.evaluate:{division}:{symbol}:{key}",
                        kind="strategy.evaluate",
                        job_kind="intelligence.champion",
                        division=division,
                        symbol=symbol,
                        strategy=key,
                        reason=(
                            "no evaluation recorded for this strategy"
                            if evaluation is None
                            else "a newer dataset version has not been evaluated"
                        ),
                        priority=40,
                        payload={"division": division, "symbol": symbol, "strategy": key},
                    )
                )

        champion = session.scalar(
            select(StrategyChampion).where(
                StrategyChampion.division == division,
                StrategyChampion.symbol == symbol,
                StrategyChampion.superseded_at.is_(None),
            )
        )
        if champion is not None:
            drift = session.scalar(
                select(DriftObservation)
                .where(
                    DriftObservation.division == division,
                    DriftObservation.symbol == symbol,
                    DriftObservation.strategy_key == champion.strategy_key,
                )
                .order_by(DriftObservation.id.desc())
                .limit(1)
            )
            if drift is None or drift.verdict == "degrading":
                intents.append(
                    TaskIntent(
                        key=f"strategy.drift:{division}:{symbol}:{champion.strategy_key}",
                        kind="strategy.drift",
                        job_kind="intelligence.drift",
                        division=division,
                        symbol=symbol,
                        strategy=champion.strategy_key,
                        reason=(
                            "champion has no drift observation"
                            if drift is None
                            else "last drift observation reported degradation"
                        ),
                        priority=30,
                        payload={"division": division, "symbol": symbol, "strategy": champion.strategy_key},
                    )
                )
        return intents

    def dispatch(self, session: Session, now: datetime | None = None) -> list[ResearchTask]:
        """Persist the survey and enqueue one job per open task."""

        moment = _now(now)
        dispatched: list[ResearchTask] = []
        for intent in self.survey(session, moment):
            task = session.scalar(select(ResearchTask).where(ResearchTask.key == intent.key))
            if task is None:
                task = ResearchTask(
                    key=intent.key,
                    kind=intent.kind,
                    division=intent.division,
                    symbol=intent.symbol,
                    strategy=intent.strategy,
                    status=ResearchTaskStatus.PROPOSED.value,
                    priority=intent.priority,
                    reason=intent.reason[:256],
                    payload=dict(intent.payload),
                    created_at=moment,
                    updated_at=moment,
                )
                session.add(task)
            else:
                task.reason = intent.reason[:256]
                task.priority = intent.priority
                task.payload = dict(intent.payload)
                task.updated_at = moment
            session.commit()

            if task.status == ResearchTaskStatus.RUNNING.value:
                continue
            runtime.enqueue(
                session,
                name=task.key,
                kind=intent.job_kind,
                payload=dict(intent.payload),
                cadence_minutes=1440,
                priority=intent.priority,
                now=moment,
            )
            task.status = ResearchTaskStatus.QUEUED.value
            task.job_name = task.key
            task.updated_at = moment
            session.commit()
            dispatched.append(task)
        return dispatched
