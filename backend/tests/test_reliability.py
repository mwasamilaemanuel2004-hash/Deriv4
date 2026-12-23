"""Retry, breaker and latency behaviour, driven by a fake clock.

No test sleeps: the sleep function and the clock are injected, so a backoff schedule is
proven by reading the delays it would have waited, not by waiting them.
"""

from __future__ import annotations

import random
import time
import unittest

import support  # noqa: F401  (must be imported before app modules)

from app.integrations.reliability import (
    BreakerRegistry,
    CircuitBreaker,
    CircuitOpen,
    CircuitState,
    LatencyRecorder,
    RetryPolicy,
    call_with_retry,
)


class RetryPolicyTests(unittest.TestCase):
    def test_delay_doubles_per_attempt_without_jitter(self) -> None:
        policy = RetryPolicy(max_attempts=5, base_delay=0.1, max_delay=10, jitter_ratio=0)
        self.assertEqual([policy.delay_for(attempt) for attempt in (1, 2, 3)], [0.1, 0.2, 0.4])

    def test_delay_is_capped(self) -> None:
        policy = RetryPolicy(max_attempts=10, base_delay=1.0, max_delay=2.0, jitter_ratio=0)
        self.assertEqual(policy.delay_for(8), 2.0)

    def test_jitter_stays_inside_the_band(self) -> None:
        policy = RetryPolicy(base_delay=1.0, max_delay=10, jitter_ratio=0.5)
        rng = random.Random(7)
        samples = [policy.delay_for(1, rng) for _ in range(200)]
        self.assertTrue(all(0.5 <= sample <= 1.5 for sample in samples), samples)
        self.assertLess(min(samples), max(samples))

    def test_zero_jitter_is_deterministic(self) -> None:
        policy = RetryPolicy(base_delay=0.25, max_delay=1, jitter_ratio=0)
        self.assertEqual({policy.delay_for(2) for _ in range(20)}, {0.5})

    def test_a_nonsense_policy_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            RetryPolicy(max_attempts=0)
        with self.assertRaises(ValueError):
            RetryPolicy(base_delay=2, max_delay=1)
        with self.assertRaises(ValueError):
            RetryPolicy(jitter_ratio=1.5)


class CircuitBreakerTests(unittest.TestCase):
    def test_a_fresh_breaker_allows_calls(self) -> None:
        breaker = CircuitBreaker(failure_threshold=3, cooldown_seconds=10)
        self.assertEqual(breaker.state(now=0), CircuitState.CLOSED)
        self.assertTrue(breaker.allow(now=0))

    def test_it_opens_after_the_threshold(self) -> None:
        breaker = CircuitBreaker(failure_threshold=3, cooldown_seconds=10)
        for _ in range(3):
            breaker.record_failure(now=0)
        self.assertEqual(breaker.state(now=0), CircuitState.OPEN)
        self.assertFalse(breaker.allow(now=0))

    def test_it_half_opens_after_the_cooldown_and_admits_one_probe(self) -> None:
        breaker = CircuitBreaker(failure_threshold=2, cooldown_seconds=10)
        breaker.record_failure(now=0)
        breaker.record_failure(now=0)
        self.assertEqual(breaker.state(now=10), CircuitState.HALF_OPEN)
        self.assertTrue(breaker.allow(now=10))
        self.assertFalse(breaker.allow(now=10), "a half-open breaker admits exactly one probe")

    def test_a_successful_probe_closes_it(self) -> None:
        breaker = CircuitBreaker(failure_threshold=1, cooldown_seconds=5)
        breaker.record_failure(now=0)
        breaker.allow(now=5)
        breaker.record_success()
        self.assertEqual(breaker.state(now=5), CircuitState.CLOSED)
        self.assertTrue(breaker.allow(now=5))

    def test_a_failed_probe_reopens_it(self) -> None:
        breaker = CircuitBreaker(failure_threshold=1, cooldown_seconds=5)
        breaker.record_failure(now=0)
        breaker.allow(now=5)
        breaker.record_failure(now=5)
        self.assertEqual(breaker.state(now=5), CircuitState.OPEN)

    def test_registry_makes_one_breaker_per_key(self) -> None:
        registry = BreakerRegistry(lambda: CircuitBreaker(failure_threshold=1))
        first = registry.for_key("api.binance.com")
        self.assertIs(first, registry.for_key("api.binance.com"))
        self.assertIsNot(first, registry.for_key("api.okx.com"))
        self.assertEqual(set(registry.states()), {"api.binance.com", "api.okx.com"})


class LatencyRecorderTests(unittest.TestCase):
    def test_an_empty_recorder_reports_nothing_rather_than_zero(self) -> None:
        snapshot = LatencyRecorder().snapshot()
        self.assertEqual(snapshot["count"], 0)
        self.assertIsNone(snapshot["p50"])

    def test_nearest_rank_percentiles_on_a_known_series(self) -> None:
        recorder = LatencyRecorder(capacity=100)
        for value in range(1, 101):
            recorder.observe(value)
        snapshot = recorder.snapshot()
        self.assertEqual(snapshot["p50"], 50)
        self.assertEqual(snapshot["p95"], 95)
        self.assertEqual(snapshot["p99"], 99)
        self.assertEqual(snapshot["max"], 100)

    def test_it_keeps_only_the_last_samples(self) -> None:
        recorder = LatencyRecorder(capacity=3)
        for value in (10, 20, 30, 40):
            recorder.observe(value)
        self.assertEqual(len(recorder), 3)
        self.assertEqual(recorder.snapshot()["max"], 40)

    def test_a_negative_sample_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            LatencyRecorder().observe(-1)


class CallWithRetryTests(unittest.TestCase):
    def test_it_retries_the_configured_number_of_times_then_succeeds(self) -> None:
        delays: list[float] = []
        attempts = {"count": 0}

        def flaky() -> str:
            attempts["count"] += 1
            if attempts["count"] < 3:
                raise ConnectionResetError("reset")
            return "ok"

        value, tries = call_with_retry(
            flaky,
            policy=RetryPolicy(max_attempts=3, base_delay=0.1, max_delay=1, jitter_ratio=0),
            retry_on=ConnectionResetError,
            sleep=delays.append,
            clock=lambda: 0.0,
        )
        self.assertEqual((value, tries), ("ok", 3))
        self.assertEqual(delays, [0.1, 0.2])

    def test_it_gives_up_and_reraises_the_last_error(self) -> None:
        calls = {"count": 0}

        def always_fails() -> None:
            calls["count"] += 1
            raise ConnectionResetError("still down")

        with self.assertRaises(ConnectionResetError):
            call_with_retry(
                always_fails,
                policy=RetryPolicy(max_attempts=2, base_delay=0.01, jitter_ratio=0),
                retry_on=ConnectionResetError,
                sleep=lambda _delay: None,
                clock=lambda: 0.0,
            )
        self.assertEqual(calls["count"], 2)

    def test_an_error_outside_the_retry_set_is_not_retried(self) -> None:
        calls = {"count": 0}

        def rejected() -> None:
            calls["count"] += 1
            raise PermissionError("bad key")

        with self.assertRaises(PermissionError):
            call_with_retry(
                rejected,
                policy=RetryPolicy(max_attempts=5, base_delay=0.01, jitter_ratio=0),
                retry_on=ConnectionResetError,
                sleep=lambda _delay: None,
                clock=lambda: 0.0,
            )
        self.assertEqual(calls["count"], 1, "a rejected credential must not be retried")

    def test_an_open_breaker_stops_the_call_before_it_goes_out(self) -> None:
        breaker = CircuitBreaker(failure_threshold=1, cooldown_seconds=60)
        breaker.record_failure(now=time.monotonic())
        calls = {"count": 0}

        def call() -> None:
            calls["count"] += 1

        with self.assertRaises(CircuitOpen):
            call_with_retry(call, breaker=breaker, sleep=lambda _d: None, clock=lambda: 0.0)
        self.assertEqual(calls["count"], 0)

    def test_each_attempt_is_recorded_as_a_latency_sample(self) -> None:
        recorder = LatencyRecorder()
        ticks = iter([0.0, 0.010, 0.020, 0.050])
        value, tries = call_with_retry(
            lambda: "done",
            recorder=recorder,
            clock=lambda: next(ticks),
            sleep=lambda _delay: None,
        )
        self.assertEqual((value, tries), ("done", 1))
        self.assertEqual(len(recorder), 1)
        self.assertAlmostEqual(recorder.snapshot()["p50"] or 0, 10.0)


if __name__ == "__main__":
    unittest.main()
