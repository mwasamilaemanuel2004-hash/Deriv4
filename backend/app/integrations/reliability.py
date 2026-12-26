"""Retrying, breaking and measuring what a venue call actually costs.

Three small pieces that every outbound call shares:

* ``RetryPolicy`` - how long to wait before trying again, growing per attempt and
  jittered so a fleet of callers does not retry in lockstep.
* ``CircuitBreaker`` - stop calling a host that keeps failing, and probe it once after a
  cooldown. A breaker that stays open is better than a hundred timeouts in a row.
* ``LatencyRecorder`` - a bounded sample of round-trip times with nearest-rank
  percentiles, so p50/p95/p99 are measured rather than guessed.

There is no sleeping here: ``call_with_retry`` takes the sleep function, so tests drive
the clock instead of waiting. Nothing in this module knows what a venue is.
"""

from __future__ import annotations

import random
import time
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum


@dataclass(frozen=True)
class RetryPolicy:
    """Exponential backoff with jitter, capped at ``max_delay``.

    ``max_attempts`` counts the first try, so 3 means one call plus two retries.
    """

    max_attempts: int = 3
    base_delay: float = 0.05
    max_delay: float = 1.0
    jitter_ratio: float = 0.5

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts counts the first try, so it is at least 1")
        if self.base_delay < 0 or self.max_delay < 0:
            raise ValueError("delays cannot be negative")
        if self.max_delay < self.base_delay:
            raise ValueError("max_delay cannot be below base_delay")
        if not 0 <= self.jitter_ratio <= 1:
            raise ValueError("jitter_ratio is a fraction between 0 and 1")

    def delay_for(self, attempt: int, rng: random.Random | None = None) -> float:
        """Delay before attempt number ``attempt`` (1 means the first retry)."""
        if attempt < 1:
            raise ValueError("the first retry is attempt 1")
        raw = min(self.max_delay, self.base_delay * (2 ** (attempt - 1)))
        if self.jitter_ratio == 0:
            return raw
        source = rng or random
        spread = raw * self.jitter_ratio
        return max(0.0, raw + source.uniform(-spread, spread))


class CircuitState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass
class CircuitBreaker:
    """Per-host failure gate. Trips after ``failure_threshold`` consecutive failures."""

    failure_threshold: int = 5
    cooldown_seconds: float = 30.0
    _failures: int = field(default=0, init=False, repr=False)
    _opened_at: float | None = field(default=None, init=False, repr=False)
    _probe_in_flight: bool = field(default=False, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.failure_threshold < 1:
            raise ValueError("a breaker needs a positive failure threshold")
        if self.cooldown_seconds < 0:
            raise ValueError("cooldown cannot be negative")

    def state(self, now: float | None = None) -> CircuitState:
        if self._opened_at is None:
            return CircuitState.CLOSED
        moment = time.monotonic() if now is None else now
        return (
            CircuitState.HALF_OPEN if moment - self._opened_at >= self.cooldown_seconds else CircuitState.OPEN
        )

    def allow(self, now: float | None = None) -> bool:
        """Whether a call may go out. Half-open lets exactly one probe through."""
        state = self.state(now)
        if state is CircuitState.CLOSED:
            return True
        if state is CircuitState.OPEN:
            return False
        if self._probe_in_flight:
            return False
        self._probe_in_flight = True
        return True

    def record_success(self) -> None:
        self._failures = 0
        self._opened_at = None
        self._probe_in_flight = False

    def record_failure(self, now: float | None = None) -> None:
        self._failures += 1
        self._probe_in_flight = False
        if self._failures >= self.failure_threshold:
            self._opened_at = time.monotonic() if now is None else now

    @property
    def failures(self) -> int:
        return self._failures


class BreakerRegistry:
    """One breaker per key (a host, in practice), created on first use."""

    def __init__(self, factory: Callable[[], CircuitBreaker] = CircuitBreaker) -> None:
        self._factory = factory
        self._breakers: dict[str, CircuitBreaker] = {}

    def for_key(self, key: str) -> CircuitBreaker:
        breaker = self._breakers.get(key)
        if breaker is None:
            breaker = self._factory()
            self._breakers[key] = breaker
        return breaker

    def states(self) -> dict[str, str]:
        return {key: breaker.state().value for key, breaker in self._breakers.items()}


class CircuitOpen(RuntimeError):
    """Raised instead of calling a host the breaker has closed."""

    def __init__(self, key: str) -> None:
        super().__init__(f"circuit for {key} is open")
        self.key = key


@dataclass
class LatencyRecorder:
    """A bounded ring of samples with nearest-rank percentiles.

    Nearest-rank keeps the answer exact for the sample rather than interpolating one that
    was never measured.
    """

    capacity: int = 512
    _samples: deque[float] = field(default_factory=deque, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.capacity < 1:
            raise ValueError("capacity must be positive")
        self._samples = deque(maxlen=self.capacity)

    def observe(self, milliseconds: float) -> None:
        if milliseconds < 0:
            raise ValueError("a latency cannot be negative")
        self._samples.append(float(milliseconds))

    def __len__(self) -> int:
        return len(self._samples)

    def percentile(self, percentile: float) -> float | None:
        if not 0 < percentile <= 100:
            raise ValueError("percentile is between 0 and 100")
        if not self._samples:
            return None
        ordered = sorted(self._samples)
        rank = max(1, min(len(ordered), int(-(-percentile * len(ordered) // 100))))
        return ordered[rank - 1]

    def snapshot(self) -> dict[str, float | int | None]:
        return {
            "count": len(self._samples),
            "p50": self.percentile(50),
            "p95": self.percentile(95),
            "p99": self.percentile(99),
            "max": max(self._samples) if self._samples else None,
        }


def call_with_retry[T](
    call: Callable[[], T],
    *,
    policy: RetryPolicy | None = None,
    breaker: CircuitBreaker | None = None,
    recorder: LatencyRecorder | None = None,
    retry_on: Sequence[type[BaseException]] | type[BaseException] = (Exception,),
    key: str = "call",
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    rng: random.Random | None = None,
) -> tuple[T, int]:
    """Run ``call`` under the policy. Returns the value and how many tries it took.

    Only errors in ``retry_on`` are retried; an authentication failure is not a transient
    fault and retrying it just burns the venue's rate limit. The last error is re-raised
    unchanged so the caller keeps its own classification.
    """
    rules = policy or RetryPolicy()
    if breaker is not None and not breaker.allow():
        raise CircuitOpen(key)

    last_error: BaseException | None = None
    for attempt in range(1, rules.max_attempts + 1):
        started = clock()
        try:
            value = call()
        except tuple(_as_types(retry_on)) as exc:  # type: ignore[misc]
            last_error = exc
            if recorder is not None:
                recorder.observe((clock() - started) * 1000)
            if breaker is not None:
                breaker.record_failure()
            if attempt >= rules.max_attempts or breaker is not None and breaker.state() is CircuitState.OPEN:
                raise
            sleep(rules.delay_for(attempt, rng))
        except Exception:
            if breaker is not None:
                breaker.record_success()
            raise
        else:
            if recorder is not None:
                recorder.observe((clock() - started) * 1000)
            if breaker is not None:
                breaker.record_success()
            return value, attempt
    if last_error is not None:  # pragma: no cover - the loop always returns or raises
        raise last_error
    raise RuntimeError("retry loop ended without a result")  # pragma: no cover


def _as_types(retry_on: Sequence[type[BaseException]] | type[BaseException]) -> Iterable[type[BaseException]]:
    if isinstance(retry_on, type):
        return (retry_on,)
    return retry_on
