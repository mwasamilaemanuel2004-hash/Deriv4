"""BT's rules: no claim without evidence, no brief on data that cannot be trusted.

The candle series here is generated deterministically. It is a test fixture, and the
engine's synthetic guard is proven by point at it: a series whose source says
``synthetic`` is refused, so the fixture cannot leak into a production brief.
"""

from __future__ import annotations

import math
import random
import unittest
from datetime import UTC, datetime, timedelta

import support  # noqa: F401  (must be imported before app modules)

from app.intelligence.bt import engine
from app.intelligence.bt.contracts import (
    BTRefusal,
    BTReport,
    Conflict,
    Evidence,
    EvidenceKind,
    Finding,
    RefusalCode,
)
from app.research.series import Candle, CandleSeries

START = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


def series(bars: int = 80, *, source: str = "deriv-ticks", timeframe: str = "1h") -> CandleSeries:
    """A deterministic walk. Same seed, same candles, every run."""
    rng = random.Random(11)
    price = 100.0
    candles: list[Candle] = []
    for index in range(bars):
        drift = math.sin(index / 9.0) * 0.3
        open_price = price
        close = max(1.0, open_price + drift + rng.uniform(-0.4, 0.4))
        high = max(open_price, close) + abs(rng.uniform(0.0, 0.3))
        low = min(open_price, close) - abs(rng.uniform(0.0, 0.3))
        candles.append(
            Candle(
                start=(START - timedelta(hours=bars - index)).timestamp(),
                open=round(open_price, 4),
                high=round(high, 4),
                low=round(low, 4),
                close=round(close, 4),
                volume=0.0,
            )
        )
        price = close
    return CandleSeries(
        symbol="R_100",
        division="deriv",
        source=source,
        timeframe=timeframe,
        interval_seconds=3600.0,
        candles=tuple(candles),
    )


def snapshot(bars: int = 80, **overrides: object) -> engine.Snapshot:
    base: dict[str, object] = {
        "series": series(bars),
        "retrieved_at": START,
        "provider": "deriv",
    }
    base.update(overrides)
    return engine.Snapshot(**base)  # type: ignore[arg-type]


class EvidenceContractTests(unittest.TestCase):
    def test_evidence_without_a_source_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            Evidence(kind=EvidenceKind.OHLC_SERIES, source="  ", retrieved_at=START, bars=80, timeframe="1h")

    def test_evidence_without_a_timezone_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            Evidence(
                kind=EvidenceKind.OHLC_SERIES,
                source="deriv",
                retrieved_at=datetime(2026, 12, 22, 12, 0),
                bars=80,
                timeframe="1h",
            )

    def test_a_finding_cannot_exist_without_evidence_or_an_invalidation(self) -> None:
        evidence = Evidence(
            kind=EvidenceKind.OHLC_SERIES, source="deriv", retrieved_at=START, bars=80, timeframe="1h"
        )
        with self.assertRaises(TypeError):
            Finding(  # type: ignore[call-arg]
                key="x", label="X", value=1, unit="price", confidence=0.5, invalidated_by="a new bar"
            )
        with self.assertRaises(ValueError):
            Finding(
                key="x",
                label="X",
                value=1,
                unit="price",
                evidence=evidence,
                confidence=0.5,
                invalidated_by=" ",
            )

    def test_a_report_without_limitations_is_refused(self) -> None:
        evidence = Evidence(
            kind=EvidenceKind.OHLC_SERIES, source="deriv", retrieved_at=START, bars=80, timeframe="1h"
        )
        finding = Finding(
            key="x",
            label="X",
            value=1,
            unit="price",
            evidence=evidence,
            confidence=0.5,
            invalidated_by="a new bar",
        )
        with self.assertRaises(ValueError):
            BTReport(
                subject="t",
                instrument="R_100",
                division="deriv",
                timeframe="1h",
                generated_at=START,
                data_as_of=START,
                findings=(finding,),
                conflicts=(),
                confidence=0.5,
                limitations=(),
            )


class BriefTests(unittest.TestCase):
    def test_a_fresh_series_produces_a_brief_where_every_finding_carries_evidence(self) -> None:
        report = engine.brief(snapshot(), now=START + timedelta(minutes=10))
        self.assertEqual(report.instrument, "R_100")
        self.assertGreaterEqual(len(report.findings), 5)
        for finding in report.findings:
            self.assertTrue(finding.evidence.source)
            self.assertGreaterEqual(finding.evidence.bars, 1)
            self.assertTrue(finding.invalidated_by)
        self.assertEqual(report.data_as_of, START)
        self.assertEqual(report.sources, ("deriv:deriv-ticks",))
        self.assertTrue(any("volume" in line for line in report.limitations))

    def test_the_environment_claim_is_backed_by_the_chart_read(self) -> None:
        report = engine.brief(snapshot(), now=START + timedelta(minutes=5))
        environment = report.finding("environment")
        assert environment is not None
        self.assertIn(
            environment.value,
            {
                "trending_up",
                "trending_down",
                "ranging_quiet",
                "ranging_volatile",
                "breakout_expansion",
                "exhaustion",
                "indeterminate",
            },
        )
        self.assertIn("chart_read", {environment.evidence.kind.value})

    def test_stale_data_is_refused_by_its_own_code(self) -> None:
        with self.assertRaises(BTRefusal) as caught:
            engine.brief(snapshot(), now=START + timedelta(days=2))
        self.assertEqual(caught.exception.code, RefusalCode.STALE_DATA)

    def test_data_from_the_future_is_refused(self) -> None:
        with self.assertRaises(BTRefusal) as caught:
            engine.brief(snapshot(), now=START - timedelta(hours=1))
        self.assertEqual(caught.exception.code, RefusalCode.FUTURE_DATA)

    def test_a_synthetic_source_is_refused(self) -> None:
        with self.assertRaises(BTRefusal) as caught:
            engine.brief(snapshot(series=series(source="synthetic-fixture")), now=START)
        self.assertEqual(caught.exception.code, RefusalCode.SYNTHETIC_SERIES)

    def test_a_series_shorter_than_a_brief_needs_is_refused(self) -> None:
        with self.assertRaises(BTRefusal) as caught:
            engine.brief(snapshot(bars=35), now=START)
        self.assertEqual(caught.exception.code, RefusalCode.INSUFFICIENT_HISTORY)

    def test_the_freshness_limit_follows_the_timeframe(self) -> None:
        minute = series(bars=80, timeframe="1m")
        with self.assertRaises(BTRefusal):
            engine.brief(
                engine.Snapshot(series=minute, retrieved_at=START, provider="deriv"),
                now=START + timedelta(minutes=30),
            )
        daily = series(bars=80, timeframe="1d")
        report = engine.brief(
            engine.Snapshot(series=daily, retrieved_at=START, provider="deriv"),
            now=START + timedelta(hours=12),
        )
        self.assertTrue(report.findings)

    def test_confidence_cannot_exceed_the_underlying_read(self) -> None:
        from app.markets.chart_reading import read_chart

        report = engine.brief(snapshot(), now=START)
        read = read_chart(series())
        self.assertLessEqual(report.confidence, read.confidence)

    def test_conflicts_are_reported_rather_than_averaged(self) -> None:
        report = engine.brief(snapshot(), now=START)
        for conflict in report.conflicts:
            self.assertIsInstance(conflict, Conflict)
            self.assertNotEqual(conflict.left, conflict.right)

    def test_policy_states_the_rule_the_engine_enforces(self) -> None:
        stated = engine.policy()
        self.assertEqual(stated["min_bars"], engine.MIN_BARS)
        self.assertIn("stale_data", stated["refusals"])
        self.assertIn("1m", stated["max_age_seconds"])


if __name__ == "__main__":
    unittest.main()
