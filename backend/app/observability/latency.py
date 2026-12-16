"""Measured latency, not advertised latency.

Every sample is a real observation from this process. The recorder is a bounded
ring buffer, so memory cannot grow with uptime, and the percentiles are
nearest-rank over the samples actually held. The snapshot says how many samples
it is based on, because a p99 over twelve samples is a rumour, not a measurement.

Scope: per process. A four-worker deployment has four buffers; the API reports
the one that answered. Aggregation across workers is not implemented.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum


class Stage(StrEnum):
    INGEST = "ingest"
    NORMALIZE = "normalize"
    INTELLIGENCE = "intelligence"
    STRATEGY = "strategy"
    RISK = "risk"
    ORDER_BUILD = "order_build"
    ROUTING = "routing"
    SUBMIT = "submit"
    PROVIDER_ACK = "provider_ack"
    PERSIST = "persist"
    HTTP = "http"
    END_TO_END = "end_to_end"


@dataclass(frozen=True)
class StageStats:
    stage: Stage
    samples: int
    errors: int
    p50_ms: float
    p95_ms: float
    p99_ms: float
    max_ms: float
    mean_ms: float

    @property
    def error_rate(self) -> float:
        return 0.0 if self.samples == 0 else round(self.errors / self.samples, 6)

    def as_dict(self) -> dict[str, object]:
        return {
            "stage": self.stage.value,
            "samples": self.samples,
            "errors": self.errors,
            "error_rate": self.error_rate,
            "p50_ms": self.p50_ms,
            "p95_ms": self.p95_ms,
            "p99_ms": self.p99_ms,
            "max_ms": self.max_ms,
            "mean_ms": self.mean_ms,
        }


def percentile(sorted_values: list[float], fraction: float) -> float:
    """Nearest-rank percentile. No interpolation, so no invented precision."""

    if not sorted_values:
        return 0.0
    index = max(0, min(len(sorted_values) - 1, math.ceil(fraction * len(sorted_values)) - 1))
    return sorted_values[index]


class LatencyRecorder:
    def __init__(self, *, capacity: int = 2000) -> None:
        self._capacity = capacity
        self._lock = threading.Lock()
        self._samples: dict[Stage, deque[tuple[float, bool]]] = {
            stage: deque(maxlen=capacity) for stage in Stage
        }
        self._started = time.monotonic()

    def observe(self, stage: Stage, seconds: float, *, error: bool = False) -> None:
        with self._lock:
            self._samples[stage].append((seconds * 1000.0, error))

    @contextmanager
    def measure(self, stage: Stage, *, error_on_exception: bool = True) -> Iterator[None]:
        started = time.perf_counter()
        failed = False
        try:
            yield
        except Exception:
            failed = True
            raise
        finally:
            self.observe(stage, time.perf_counter() - started, error=failed and error_on_exception)

    def stats(self, stage: Stage) -> StageStats:
        with self._lock:
            values = list(self._samples[stage])
        durations = sorted(sample for sample, _ in values)
        errors = sum(1 for _, failed in values if failed)
        if not durations:
            return StageStats(stage, 0, 0, 0.0, 0.0, 0.0, 0.0, 0.0)
        return StageStats(
            stage=stage,
            samples=len(durations),
            errors=errors,
            p50_ms=round(percentile(durations, 0.50), 3),
            p95_ms=round(percentile(durations, 0.95), 3),
            p99_ms=round(percentile(durations, 0.99), 3),
            max_ms=round(durations[-1], 3),
            mean_ms=round(sum(durations) / len(durations), 3),
        )

    def snapshot(self) -> dict[str, object]:
        stages = [self.stats(stage) for stage in Stage]
        elapsed = max(time.monotonic() - self._started, 1e-9)
        return {
            "scope": "this process only; workers are not aggregated",
            "capacity_per_stage": self._capacity,
            "uptime_seconds": round(elapsed, 3),
            "stages": [row.as_dict() for row in stages],
            "throughput_per_second": {
                row.stage.value: round(row.samples / elapsed, 3) for row in stages if row.samples
            },
            "note": "Empty stages mean nothing was measured there, not that the stage is fast.",
        }

    def reset(self) -> None:
        with self._lock:
            for stage in Stage:
                self._samples[stage].clear()
            self._started = time.monotonic()


RECORDER = LatencyRecorder()
