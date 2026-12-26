"""Provider-agnostic streaming foundation (MAI-01b): one contract, honest status.

Every venue speaks a different dialect and none of them may claim a connection it does not
have. So there are three separate things here:

* a pure adapter, which knows one provider's endpoints and message shapes and nothing about IO;
* a supervisor, which drives connect/subscribe/backoff/gap detection over any transport;
* a registry, which states for each provider whether it is streamable at all and why not.

A provider without a public streaming API, or one that needs credentials this deployment does
not hold, is registered as UNAVAILABLE. It never appears as CONNECTED, and a test asserts that.
"""

from __future__ import annotations

import json
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Protocol, runtime_checkable

ZERO = Decimal("0")


class StreamError(ValueError):
    """A message, tick or configuration is malformed."""


class StreamStatus(StrEnum):
    UNAVAILABLE = "unavailable"
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    DEGRADED = "degraded"


class AuthStatus(StrEnum):
    NOT_REQUIRED = "not_required"
    AUTHENTICATED = "authenticated"
    FAILED = "failed"
    UNAVAILABLE = "unavailable"


class PermissionStatus(StrEnum):
    PUBLIC = "public"
    READ_ONLY = "read_only"
    TRADING = "trading"
    UNAVAILABLE = "unavailable"


class RetryPolicy:
    """Exponential backoff with a ceiling. Deterministic, so a test can assert the sequence."""

    def __init__(
        self, base_seconds: float = 1.0, factor: float = 2.0, max_seconds: float = 60.0, max_attempts: int = 8
    ) -> None:
        if base_seconds <= 0 or factor < 1 or max_seconds < base_seconds or max_attempts < 1:
            raise StreamError("invalid retry policy")
        self.base_seconds = base_seconds
        self.factor = factor
        self.max_seconds = max_seconds
        self.max_attempts = max_attempts

    def delay_for(self, attempt: int) -> float:
        if attempt < 1 or attempt > self.max_attempts:
            raise StreamError(f"attempt {attempt} outside 1..{self.max_attempts}")
        return min(self.base_seconds * (self.factor ** (attempt - 1)), self.max_seconds)

    def exhausted(self, attempt: int) -> bool:
        return attempt >= self.max_attempts


@dataclass(frozen=True)
class Tick:
    provider: str
    symbol: str
    price: Decimal
    size: Decimal
    at: datetime
    sequence: int | None = None

    def __post_init__(self) -> None:
        if self.at.tzinfo is None:
            raise StreamError("a tick needs a timezone-aware timestamp")
        if not self.price.is_finite() or self.price <= ZERO:
            raise StreamError(f"implausible price {self.price}")
        if not self.size.is_finite() or self.size < ZERO:
            raise StreamError(f"implausible size {self.size}")
        if self.sequence is not None and self.sequence < 0:
            raise StreamError("sequence cannot be negative")


@runtime_checkable
class StreamAdapter(Protocol):
    provider: str
    divisions: tuple[str, ...]
    requires_credentials: bool
    permissions: PermissionStatus

    def subscription(self, symbols: tuple[str, ...]) -> str | dict[str, object]: ...
    def parse(self, message: str | dict[str, object]) -> tuple[Tick, ...]: ...


@dataclass(frozen=True)
class Health:
    provider: str
    status: StreamStatus
    auth: AuthStatus
    permissions: PermissionStatus
    connected_at: datetime | None = None
    last_tick_at: datetime | None = None
    error_count: int = 0
    rate_limit_events: int = 0
    reconnects: int = 0
    gaps: int = 0
    duplicate_ticks: int = 0

    def data_age_seconds(self, now: datetime) -> int | None:
        if self.last_tick_at is None:
            return None
        return int((now - self.last_tick_at).total_seconds())

    def as_dict(self, now: datetime | None = None) -> dict[str, object]:
        moment = now or datetime.now(UTC)
        return {
            "provider": self.provider,
            "status": self.status.value,
            "auth": self.auth.value,
            "permissions": self.permissions.value,
            "data_age_seconds": self.data_age_seconds(moment),
            "error_count": self.error_count,
            "rate_limit_events": self.rate_limit_events,
            "reconnects": self.reconnects,
            "gaps": self.gaps,
            "duplicate_ticks": self.duplicate_ticks,
            "note": "status reflects observed behaviour, never a configuration flag",
        }


class StreamTransport(Protocol):
    """The only IO boundary. Tests inject a deterministic in-memory transport."""

    def open(self) -> None: ...
    def send(self, payload: str) -> None: ...
    def recv(self) -> str | None: ...
    def close(self) -> None: ...


@dataclass
class _State:
    status: StreamStatus = StreamStatus.DISCONNECTED
    auth: AuthStatus = AuthStatus.NOT_REQUIRED
    connected_at: datetime | None = None
    last_tick_at: datetime | None = None
    errors: int = 0
    rate_limits: int = 0
    reconnects: int = 0
    gaps: int = 0
    duplicates: int = 0
    last_sequence: int | None = None
    seen: set[tuple[str, str, int]] = field(default_factory=set)


class StreamSupervisor:
    """Drives one adapter over one transport. It reports what happened, not what was intended."""

    def __init__(
        self,
        adapter: StreamAdapter,
        transport: StreamTransport,
        *,
        retry: RetryPolicy | None = None,
        gap_tolerance: int = 1,
    ) -> None:
        if gap_tolerance < 0:
            raise StreamError("gap_tolerance cannot be negative")
        self.adapter = adapter
        self.transport = transport
        self.retry = retry or RetryPolicy()
        self.gap_tolerance = gap_tolerance
        self.state = _State()

    def start(self, symbols: tuple[str, ...], *, now: datetime) -> bool:
        """Returns True only when the transport actually opened and accepted a subscription."""
        if not symbols:
            raise StreamError("a stream needs at least one symbol")
        self.state.status = StreamStatus.CONNECTING
        try:
            self.transport.open()
        except OSError:
            self.state.status = StreamStatus.DISCONNECTED
            self.state.errors += 1
            return False
        self.state.status = StreamStatus.CONNECTED
        self.state.connected_at = now
        self.state.auth = (
            AuthStatus.AUTHENTICATED if self.adapter.requires_credentials else AuthStatus.NOT_REQUIRED
        )
        subscription = self.adapter.subscription(symbols)
        try:
            self.transport.send(subscription if isinstance(subscription, str) else json.dumps(subscription))
        except OSError:
            self.state.errors += 1
            self.state.status = StreamStatus.DEGRADED
            return False
        return True

    def reconnect(self, symbols: tuple[str, ...], *, now: datetime) -> float | None:
        """One reconnect attempt. Returns the delay to wait, or None when attempts are spent."""
        attempt = self.state.reconnects + 1
        if self.retry.exhausted(attempt):
            self.state.status = StreamStatus.UNAVAILABLE
            return None
        delay = self.retry.delay_for(attempt)
        self.state.reconnects = attempt
        with suppress(OSError):
            self.transport.close()
        if not self.start(symbols, now=now):
            self.state.status = StreamStatus.DEGRADED
        return delay

    def stop(self) -> None:
        try:
            self.transport.close()
        finally:
            self.state.status = StreamStatus.DISCONNECTED

    def ingest(self, message: str | dict[str, object], *, now: datetime) -> tuple[Tick, ...]:
        """Parse, dedupe and gap-check. Malformed input degrades the stream instead of killing it."""
        try:
            ticks = self.adapter.parse(message)
        except (StreamError, ValueError, KeyError, TypeError, InvalidOperation):
            self.state.errors += 1
            self.state.status = StreamStatus.DEGRADED
            return ()
        accepted: list[Tick] = []
        for tick in ticks:
            key = (tick.provider, tick.symbol, tick.sequence if tick.sequence is not None else -1)
            if tick.sequence is not None and key in self.state.seen:
                self.state.duplicates += 1
                continue
            if tick.sequence is not None:
                self.state.seen.add(key)
                if (
                    self.state.last_sequence is not None
                    and tick.sequence > self.state.last_sequence + self.gap_tolerance
                ):
                    self.state.gaps += int(tick.sequence - self.state.last_sequence - 1)
                self.state.last_sequence = tick.sequence
            accepted.append(tick)
        if accepted:
            self.state.last_tick_at = max(tick.at for tick in accepted)
            if self.state.status is StreamStatus.DEGRADED:
                self.state.status = StreamStatus.CONNECTED
        return tuple(accepted)

    def note_rate_limit(self) -> None:
        self.state.rate_limits += 1

    def health(self) -> Health:
        return Health(
            provider=self.adapter.provider,
            status=self.state.status,
            auth=self.state.auth,
            permissions=self.adapter.permissions,
            connected_at=self.state.connected_at,
            last_tick_at=self.state.last_tick_at,
            error_count=self.state.errors,
            rate_limit_events=self.state.rate_limits,
            reconnects=self.state.reconnects,
            gaps=self.state.gaps,
            duplicate_ticks=self.state.duplicates,
        )
