"""Measure the stages that exist, and print what was measured.

Every number comes from this machine in this run. Nothing is compared to an
industry claim, because there is no shared definition of "low latency" between a
retail REST broker and a colocated feed handler.
"""

from __future__ import annotations

import argparse
import statistics
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.markets.quotes import QuoteStamp, assess
from app.observability.latency import LatencyRecorder, Stage, percentile
from app.orchestration.risk_guardian import RiskContext, RiskGuardian
from app.provenance.contracts import DataCategory, Observation, SourceType
from app.provenance.quality import validate


def timeit(label: str, iterations: int, call) -> dict[str, object]:
    samples: list[float] = []
    for _ in range(iterations):
        started = time.perf_counter()
        call()
        samples.append((time.perf_counter() - started) * 1000.0)
    samples.sort()
    return {
        "stage": label,
        "samples": iterations,
        "p50_ms": round(percentile(samples, 0.50), 4),
        "p95_ms": round(percentile(samples, 0.95), 4),
        "p99_ms": round(percentile(samples, 0.99), 4),
        "max_ms": round(samples[-1], 4),
        "mean_ms": round(statistics.fmean(samples), 4),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--iterations", type=int, default=5000)
    args = parser.parse_args()

    now = datetime.now(UTC)
    stamp = QuoteStamp(
        symbol="R_100",
        source="deriv",
        provider_time=now,
        received_at=now,
        sequence=1,
        provenance=__import__("app.markets.quotes", fromlist=["QuoteProvenance"]).QuoteProvenance.PROVIDER,
    )
    observation = Observation(
        source_id="bench",
        provider="deriv",
        source_type=SourceType.BROKER,
        data_category=DataCategory.MACRO,
        value=Decimal("3.4"),
        unit="percent",
        event_time=now - timedelta(minutes=5),
        retrieved_at=now,
        instrument="US_CPI_YOY",
    )
    guardian = RiskGuardian()
    context = RiskContext(
        equity=Decimal("1000"),
        proposed_size=Decimal("20"),
        daily_pnl=Decimal("0"),
        drawdown_pct=Decimal("0"),
        gross_exposure=Decimal("100"),
        correlated_exposure=Decimal("50"),
        consecutive_losses=0,
        open_positions=2,
    )

    rows = [
        timeit(
            "quote_assessment",
            args.iterations,
            lambda: assess(stamp, symbol="R_100", expected_source="deriv", now=now),
        ),
        timeit(
            "provenance_validation",
            args.iterations,
            lambda: validate(observation, now=now),
        ),
        timeit("risk_guardian_evaluate", args.iterations, lambda: guardian.evaluate(context)),
    ]

    print(f"{'stage':<24}{'p50':>10}{'p95':>10}{'p99':>10}{'max':>10}{'mean':>10}")
    for row in rows:
        print(
            f"{row['stage']:<24}{row['p50_ms']:>10}{row['p95_ms']:>10}{row['p99_ms']:>10}"
            f"{row['max_ms']:>10}{row['mean_ms']:>10}"
        )
    print()
    print("Recorded into the in-process recorder as well; run the API to see the live view.")
    recorder = LatencyRecorder()
    with recorder.measure(Stage.RISK):
        guardian.evaluate(context)
    print(recorder.stats(Stage.RISK).as_dict())


if __name__ == "__main__":
    main()
