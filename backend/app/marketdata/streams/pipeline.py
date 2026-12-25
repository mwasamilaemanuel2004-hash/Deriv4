"""MAI-01b: the streaming pipeline from message to stored, quality-checked tick.

The pipeline is deliberately thin, because the honest work is in what it refuses:

* a tick from a provider that is not connected is not stored;
* a tick older than the freshness budget is rejected and counted;
* a duplicate sequence is dropped and counted;
* a gap is recorded as a quality event rather than smoothed over;
* the sink is a Protocol, so the relational database stays the sink and this module never
  invents a second store.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Protocol

from app.marketdata.streams.base import (
    Health,
    StreamStatus,
    StreamSupervisor,
    Tick,
)

ZERO = Decimal("0")


class PipelineError(ValueError):
    """The pipeline is misconfigured."""


class QualityCode(StrEnum):
    STALE = "stale_tick"
    DUPLICATE = "duplicate_sequence"
    GAP = "sequence_gap"
    OUTLIER = "price_outlier"
    FUTURE = "future_timestamp"
    NOT_CONNECTED = "not_connected"


@dataclass(frozen=True)
class QualityEvent:
    code: QualityCode
    provider: str
    symbol: str
    detail: str

    def as_dict(self) -> dict[str, object]:
        return {
            "code": self.code.value,
            "provider": self.provider,
            "symbol": self.symbol,
            "detail": self.detail,
        }


class TickSink(Protocol):
    def write(self, tick: Tick) -> None: ...


@dataclass
class PipelineReport:
    stored: int = 0
    rejected: int = 0
    events: list[QualityEvent] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "stored": self.stored,
            "rejected": self.rejected,
            "events": [event.as_dict() for event in self.events],
        }


class FeedPipeline:
    """One stream, one sink, explicit quality accounting."""

    def __init__(
        self,
        supervisor: StreamSupervisor,
        sink: TickSink,
        *,
        fresh_within_seconds: int = 60,
        max_move_pct: Decimal = Decimal("25"),
    ) -> None:
        if fresh_within_seconds <= 0:
            raise PipelineError("fresh_within_seconds must be positive")
        if not ZERO < max_move_pct < Decimal("100"):
            raise PipelineError("max_move_pct must be between 0 and 100")
        self.supervisor = supervisor
        self.sink = sink
        self.fresh_within_seconds = fresh_within_seconds
        self.max_move_pct = max_move_pct
        self.report = PipelineReport()
        self._last_price: dict[str, Decimal] = {}

    def consume(self, message: str | dict[str, object], *, now: datetime) -> tuple[Tick, ...]:
        health = self.supervisor.health()
        if health.status not in (StreamStatus.CONNECTED, StreamStatus.DEGRADED):
            self.report.rejected += 1
            self.report.events.append(
                QualityEvent(
                    QualityCode.NOT_CONNECTED,
                    health.provider,
                    "-",
                    f"stream is {health.status.value}; a tick from it is not market data",
                )
            )
            return ()
        accepted = self.supervisor.ingest(message, now=now)
        stored: list[Tick] = []
        for tick in accepted:
            if tick.at > now:
                self.report.events.append(
                    QualityEvent(
                        QualityCode.FUTURE,
                        tick.provider,
                        tick.symbol,
                        f"timestamp {tick.at.isoformat()} is ahead of {now.isoformat()}",
                    )
                )
                self.report.rejected += 1
                continue
            age = (now - tick.at).total_seconds()
            if age > self.fresh_within_seconds:
                self.report.events.append(
                    QualityEvent(
                        QualityCode.STALE,
                        tick.provider,
                        tick.symbol,
                        f"{int(age)}s old against a {self.fresh_within_seconds}s budget",
                    )
                )
                self.report.rejected += 1
                continue
            previous = self._last_price.get(tick.symbol)
            if previous is not None:
                move = abs(tick.price - previous) / previous * Decimal("100")
                if move > self.max_move_pct:
                    self.report.events.append(
                        QualityEvent(
                            QualityCode.OUTLIER,
                            tick.provider,
                            tick.symbol,
                            f"moved {move:.2f}% in one message from {previous} to {tick.price}",
                        )
                    )
                    self.report.rejected += 1
                    continue
            self._last_price[tick.symbol] = tick.price
            self.sink.write(tick)
            stored.append(tick)
            self.report.stored += 1
        gaps = self.supervisor.health().gaps
        known = sum(1 for event in self.report.events if event.code is QualityCode.GAP)
        if gaps > known:
            self.report.events.extend(
                QualityEvent(
                    QualityCode.GAP,
                    self.supervisor.adapter.provider,
                    "-",
                    "sequence gap observed; history has a hole, not a smooth line",
                )
                for _ in range(gaps - known)
            )
        return tuple(stored)

    def health(self) -> Health:
        return self.supervisor.health()

    def status_payload(self, *, now: datetime) -> dict[str, object]:
        return {"health": self.health().as_dict(now), "pipeline": self.report.as_dict()}
