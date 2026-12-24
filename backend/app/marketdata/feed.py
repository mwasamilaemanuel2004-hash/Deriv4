"""Feed health: a state machine that can say "I do not know" and mean it.

A live connector that reports ``CONNECTED`` because a socket object exists is the most
common way a trading dashboard lies. Here the state is derived from evidence:

* ``CONNECTING`` before the first message, never ``CONNECTED``;
* ``STALE`` when no message has arrived within a multiple of the bar interval, and
  ``usable`` becomes false;
* ``DISCONNECTED`` after a disconnect, with the reconnect counted;
* ``FAILED`` after an error, which requires an explicit reconnect to clear.

Latency is measured from the provider's bar close time to the moment the bar was received,
so it is the number a caller can act on rather than a theoretical one. Percentiles are kept
over a bounded window so a long session does not grow without bound.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from app.marketdata.contracts import TIMEFRAME_SECONDS, Bar, FeedState


@dataclass
class FeedMonitor:
    """Per-venue, per-timeframe health with measured latency and staleness."""

    venue: str
    timeframe: str
    stale_after_bars: float = 2.0
    latency_window: int = 500
    state: FeedState = FeedState.CONNECTING
    messages: int = 0
    gaps: int = 0
    reconnects: int = 0
    errors: int = 0
    last_message_at: datetime | None = None
    last_bar_close: datetime | None = None
    _latencies: list[float] = field(default_factory=list)
    _last_error: str = ""

    def __post_init__(self) -> None:
        if self.timeframe not in TIMEFRAME_SECONDS:
            raise ValueError(f"unknown timeframe {self.timeframe!r}")
        if self.stale_after_bars <= 0:
            raise ValueError("stale_after_bars must be positive")

    @property
    def stale_after_seconds(self) -> float:
        return TIMEFRAME_SECONDS[self.timeframe] * self.stale_after_bars

    def connected(self, *, now: datetime) -> None:
        """The socket opened. This is not yet evidence that data flows."""
        self.state = FeedState.CONNECTING
        _ = now

    def received(self, bar: Bar, *, received_at: datetime) -> None:
        if bar.timeframe != self.timeframe:
            raise ValueError(f"feed is {self.timeframe}, got {bar.timeframe}")
        if self.last_bar_close is not None and bar.open_time > self.last_bar_close:
            self.gaps += 1
        if self.last_message_at is not None and received_at < self.last_message_at:
            # Out-of-order delivery is a real feed defect; count it rather than hide it.
            self.errors += 1
        self.messages += 1
        self.last_message_at = received_at
        self.last_bar_close = bar.close_time
        latency = (received_at - bar.close_time).total_seconds()
        self._latencies.append(max(latency, 0.0))
        if len(self._latencies) > self.latency_window:
            self._latencies.pop(0)
        self.state = FeedState.CONNECTED

    def disconnected(self, *, now: datetime) -> None:
        self.state = FeedState.DISCONNECTED
        self.reconnects += 1
        _ = now

    def failed(self, *, now: datetime, reason: str) -> None:
        self.state = FeedState.FAILED
        self.errors += 1
        self._last_error = reason
        _ = now

    def degrade(self) -> None:
        if self.state is FeedState.CONNECTED:
            self.state = FeedState.DEGRADED

    def staleness_seconds(self, *, now: datetime) -> float | None:
        if self.last_message_at is None:
            return None
        return (now - self.last_message_at).total_seconds()

    def evaluated(self, *, now: datetime) -> FeedState:
        """The state after applying the clock, without mutating the stored state."""
        if self.state in (FeedState.FAILED, FeedState.DISCONNECTED):
            return self.state
        staleness = self.staleness_seconds(now=now)
        if staleness is not None and staleness > self.stale_after_seconds:
            return FeedState.STALE
        return self.state

    def usable(self, *, now: datetime) -> bool:
        return self.evaluated(now=now) in (FeedState.CONNECTED, FeedState.DEGRADED)

    @staticmethod
    def _percentile(values: list[float], fraction: float) -> float | None:
        if not values:
            return None
        ordered = sorted(values)
        index = min(int(round(fraction * (len(ordered) - 1))), len(ordered) - 1)
        return ordered[index]

    def summary(self, *, now: datetime) -> dict[str, object]:
        return {
            "venue": self.venue,
            "timeframe": self.timeframe,
            "state": self.evaluated(now=now).value,
            "usable": self.usable(now=now),
            "messages": self.messages,
            "gaps": self.gaps,
            "reconnects": self.reconnects,
            "errors": self.errors,
            "staleness_seconds": (
                None
                if self.staleness_seconds(now=now) is None
                else round(self.staleness_seconds(now=now) or 0.0, 3)
            ),
            "stale_after_seconds": self.stale_after_seconds,
            "latency_p50_seconds": self._percentile(self._latencies, 0.50),
            "latency_p95_seconds": self._percentile(self._latencies, 0.95),
            "last_error": self._last_error,
            "note": "latency is measured from bar close to receipt, not advertised",
        }
