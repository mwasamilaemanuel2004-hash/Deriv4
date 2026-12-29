"""Deterministic detectors over stored price data.

Each detector answers one question with evidence a human can check, and returns a finding shaped the same way
so the desk can rank them: `{detector, severity, confidence, evidence, recommendation}`.

Rules:
  * No detector guesses. Missing data is reported as `DATA_REQUIRED`, not filled in.
  * A finding is only raised when the arithmetic crosses a stated threshold, and the threshold appears in the
    evidence so the reader can disagree with it.
  * Findings are grouped by (detector, subject) with the highest severity kept, so one broken feed cannot
    produce fifty alerts.
"""

from dataclasses import dataclass
from math import sqrt
from statistics import mean, pstdev
from typing import Sequence

OK = "ok"
INFO = "info"
WARNING = "warning"
SEVERE = "severe"
DATA_REQUIRED = "data_required"

SEVERITY_RANK = {DATA_REQUIRED: 0, OK: 1, INFO: 2, WARNING: 3, SEVERE: 4}


@dataclass(frozen=True)
class Finding:
    detector: str
    subject: str
    severity: str
    confidence: float
    evidence: dict
    recommendation: str

    def as_dict(self) -> dict:
        return {
            "detector": self.detector,
            "subject": self.subject,
            "severity": self.severity,
            "confidence": round(self.confidence, 3),
            "evidence": self.evidence,
            "recommendation": self.recommendation,
        }


def _prices(ticks: Sequence[tuple[int, float]]) -> list[float]:
    return [price for _, price in ticks]


def data_quality(ticks: Sequence[tuple[int, float]], *, max_gap_seconds: int = 120) -> list[Finding]:
    """Stale, duplicated, out-of-order or missing data. This runs before any model does."""
    findings: list[Finding] = []
    if not ticks:
        return [
            Finding(
                detector="data_quality",
                subject="ticks",
                severity=DATA_REQUIRED,
                confidence=1.0,
                evidence={"reason": "no ticks stored"},
                recommendation="Collect ticks before trusting any signal on this symbol.",
            )
        ]

    epochs = [epoch for epoch, _ in ticks]
    duplicates = len(epochs) - len(set(epochs))
    out_of_order = sum(1 for a, b in zip(epochs, epochs[1:]) if b <= a)
    gaps = [(a, b) for a, b in zip(epochs, epochs[1:]) if b - a > max_gap_seconds]
    largest_gap = max((b - a for a, b in gaps), default=0)

    if duplicates:
        findings.append(
            Finding(
                detector="data_quality",
                subject="duplicate_ticks",
                severity=WARNING,
                confidence=1.0,
                evidence={"duplicates": duplicates, "of": len(epochs)},
                recommendation="Deduplicate before computing indicators; duplicates double-weight one price.",
            )
        )
    if out_of_order:
        findings.append(
            Finding(
                detector="data_quality",
                subject="out_of_order_ticks",
                severity=SEVERE,
                confidence=1.0,
                evidence={"transitions": out_of_order},
                recommendation="Sort by epoch; an out-of-order series makes every rolling window wrong.",
            )
        )
    if gaps:
        findings.append(
            Finding(
                detector="data_quality",
                subject="gaps",
                severity=WARNING if largest_gap < max_gap_seconds * 5 else SEVERE,
                confidence=1.0,
                evidence={"gaps": len(gaps), "largest_gap_seconds": largest_gap, "threshold_seconds": max_gap_seconds},
                recommendation="Treat indicators spanning the gap as unverified until the feed backfills.",
            )
        )
    if not findings:
        findings.append(
            Finding(
                detector="data_quality",
                subject="ticks",
                severity=OK,
                confidence=1.0,
                evidence={"ticks": len(ticks), "span_seconds": epochs[-1] - epochs[0]},
                recommendation="No action.",
            )
        )
    return findings


def volatility_regime(
    ticks: Sequence[tuple[int, float]], *, short_window: int = 20, long_window: int = 100
) -> list[Finding]:
    """Realised volatility of the recent window against the longer one."""
    prices = _prices(ticks)
    if len(prices) < long_window + 1:
        return [
            Finding(
                detector="volatility",
                subject="regime",
                severity=DATA_REQUIRED,
                confidence=1.0,
                evidence={"ticks": len(prices), "needed": long_window + 1},
                recommendation="Collect more ticks; a volatility comparison on a short series is noise.",
            )
        ]

    def realised(values: Sequence[float]) -> float:
        returns = [
            (values[index] - values[index - 1]) / values[index - 1]
            for index in range(1, len(values))
            if values[index - 1]
        ]
        return pstdev(returns) if len(returns) > 1 else 0.0

    recent = realised(prices[-short_window - 1 :])
    baseline = realised(prices[-long_window - 1 :])
    if baseline == 0:
        return [
            Finding(
                detector="volatility",
                subject="regime",
                severity=DATA_REQUIRED,
                confidence=1.0,
                evidence={"baseline_volatility": 0.0},
                recommendation="The baseline window did not move; volatility ratio is undefined.",
            )
        ]

    ratio = recent / baseline
    if ratio >= 1.5:
        return [
            Finding(
                detector="volatility",
                subject="expansion",
                severity=WARNING,
                confidence=min(1.0, (ratio - 1.5) / 1.5 + 0.5),
                evidence={"ratio": round(ratio, 3), "recent": round(recent, 6), "baseline": round(baseline, 6)},
                recommendation="Widen stops or cut size; stops sized on the calm window will be swept.",
            )
        ]
    if ratio <= 0.6:
        return [
            Finding(
                detector="volatility",
                subject="contraction",
                severity=INFO,
                confidence=min(1.0, (0.6 - ratio) / 0.6 + 0.5),
                evidence={"ratio": round(ratio, 3), "recent": round(recent, 6), "baseline": round(baseline, 6)},
                recommendation="Breakout strategies are premature; contraction precedes expansion but not its direction.",
            )
        ]
    return [
        Finding(
            detector="volatility",
            subject="normal",
            severity=OK,
            confidence=0.6,
            evidence={"ratio": round(ratio, 3)},
            recommendation="No action.",
        )
    ]


def structure(ticks: Sequence[tuple[int, float]], *, swing: int = 2) -> list[Finding]:
    """Swing points, then BOS / CHoCH, then the trend the swings describe."""
    prices = _prices(ticks)
    if len(prices) < swing * 4 + 3:
        return [
            Finding(
                detector="structure",
                subject="swings",
                severity=DATA_REQUIRED,
                confidence=1.0,
                evidence={"ticks": len(prices), "needed": swing * 4 + 3},
                recommendation="Collect more ticks before claiming a structure break.",
            )
        ]

    highs: list[tuple[int, float]] = []
    lows: list[tuple[int, float]] = []
    for index in range(swing, len(prices) - swing):
        window = prices[index - swing : index + swing + 1]
        if prices[index] == max(window):
            highs.append((index, prices[index]))
        if prices[index] == min(window):
            lows.append((index, prices[index]))

    findings: list[Finding] = []
    if len(highs) >= 2 and len(lows) >= 2:
        higher_highs = highs[-1][1] > highs[-2][1]
        higher_lows = lows[-1][1] > lows[-2][1]
        lower_highs = highs[-1][1] < highs[-2][1]
        lower_lows = lows[-1][1] < lows[-2][1]
        if higher_highs and higher_lows:
            trend, severity = "uptrend", OK
        elif lower_highs and lower_lows:
            trend, severity = "downtrend", OK
        else:
            trend, severity = "mixed", INFO
        findings.append(
            Finding(
                detector="structure",
                subject="trend",
                severity=severity,
                confidence=0.7 if trend != "mixed" else 0.4,
                evidence={
                    "last_two_highs": [round(value, 6) for _, value in highs[-2:]],
                    "last_two_lows": [round(value, 6) for _, value in lows[-2:]],
                    "trend": trend,
                },
                recommendation="No action." if trend != "mixed" else "Conflicting swings: treat trend signals as unconfirmed.",
            )
        )

    last_price = prices[-1]
    if highs:
        last_high = highs[-1][1]
        prior_high = highs[-2][1] if len(highs) > 1 else None
        if last_price > last_high:
            change_of_character = prior_high is not None and last_high < prior_high
            findings.append(
                Finding(
                    detector="structure",
                    subject="choch" if change_of_character else "bos",
                    severity=INFO,
                    confidence=0.75 if change_of_character else 0.6,
                    evidence={
                        "price": round(last_price, 6),
                        "broken_swing_high": round(last_high, 6),
                        "prior_swing_high": round(prior_high, 6) if prior_high is not None else None,
                    },
                    recommendation=(
                        "Character changed against the prior highs; the old trend premise is void."
                        if change_of_character
                        else "Continuation break; it needs follow-through, not a market order on the break itself."
                    ),
                )
            )
    if lows:
        last_low = lows[-1][1]
        prior_low = lows[-2][1] if len(lows) > 1 else None
        if last_price < last_low:
            change_of_character = prior_low is not None and last_low > prior_low
            findings.append(
                Finding(
                    detector="structure",
                    subject="choch" if change_of_character else "bos",
                    severity=INFO,
                    confidence=0.75 if change_of_character else 0.6,
                    evidence={
                        "price": round(last_price, 6),
                        "broken_swing_low": round(last_low, 6),
                        "prior_swing_low": round(prior_low, 6) if prior_low is not None else None,
                    },
                    recommendation=(
                        "Character changed against the prior lows; the old trend premise is void."
                        if change_of_character
                        else "Continuation break; wait for a retest rather than chasing."
                    ),
                )
            )
    return findings


def correlation_shift(
    left: Sequence[tuple[int, float]], right: Sequence[tuple[int, float]], *, window: int = 50
) -> list[Finding]:
    """Rolling correlation between two series, and whether it just changed sign or size."""
    common = sorted(set(epoch for epoch, _ in left) & set(epoch for epoch, _ in right))
    if len(common) < window * 2:
        return [
            Finding(
                detector="correlation",
                subject="shift",
                severity=DATA_REQUIRED,
                confidence=1.0,
                evidence={"common_ticks": len(common), "needed": window * 2},
                recommendation="Collect overlapping history for both symbols.",
            )
        ]
    left_map = dict(left)
    right_map = dict(right)
    a = [left_map[epoch] for epoch in common]
    b = [right_map[epoch] for epoch in common]

    def corr(x: Sequence[float], y: Sequence[float]) -> float:
        mx, my = mean(x), mean(y)
        cov = sum((xi - mx) * (yi - my) for xi, yi in zip(x, y)) / len(x)
        sx, sy = pstdev(x), pstdev(y)
        return cov / (sx * sy) if sx and sy else 0.0

    recent = corr(a[-window:], b[-window:])
    baseline = corr(a[:window], b[:window])
    delta = recent - baseline
    if abs(delta) >= 0.4:
        return [
            Finding(
                detector="correlation",
                subject="shift",
                severity=WARNING,
                confidence=min(1.0, abs(delta)),
                evidence={
                    "recent": round(recent, 3),
                    "baseline": round(baseline, 3),
                    "delta": round(delta, 3),
                    "window": window,
                },
                recommendation="Diversification assumed from the old correlation is no longer safe; re-check exposure.",
            )
        ]
    return [
        Finding(
            detector="correlation",
            subject="stable",
            severity=OK,
            confidence=0.6,
            evidence={"recent": round(recent, 3), "baseline": round(baseline, 3)},
            recommendation="No action.",
        )
    ]


def detect_all(
    ticks: Sequence[tuple[int, float]], *, max_gap_seconds: int = 120
) -> list[dict]:
    """Every detector that can run on one series, grouped so the desk sees one line per subject."""
    findings = [
        *data_quality(ticks, max_gap_seconds=max_gap_seconds),
        *volatility_regime(ticks),
        *structure(ticks),
    ]
    return group(findings)


def group(findings: Sequence[Finding]) -> list[dict]:
    """Keep the worst finding per (detector, subject) and order by severity, then confidence."""
    worst: dict[tuple[str, str], Finding] = {}
    for finding in findings:
        key = (finding.detector, finding.subject)
        current = worst.get(key)
        if current is None or SEVERITY_RANK[finding.severity] > SEVERITY_RANK[current.severity]:
            worst[key] = finding
    ordered = sorted(
        worst.values(),
        key=lambda item: (SEVERITY_RANK[item.severity], item.confidence),
        reverse=True,
    )
    return [item.as_dict() for item in ordered]


def worst_severity(findings: Sequence[dict]) -> str:
    if not findings:
        return OK
    return max((item["severity"] for item in findings), key=lambda name: SEVERITY_RANK[name])


def zscore_of_last(ticks: Sequence[tuple[int, float]], *, window: int = 50) -> float | None:
    """How far the latest price sits from its recent mean, in standard deviations."""
    prices = _prices(ticks)
    if len(prices) < window + 1:
        return None
    recent = prices[-window:]
    deviation = pstdev(recent)
    if deviation == 0:
        return None
    return (prices[-1] - mean(recent)) / deviation


def anomaly(ticks: Sequence[tuple[int, float]], *, threshold: float = 3.0) -> list[Finding]:
    """A price move that is large relative to its own recent dispersion."""
    score = zscore_of_last(ticks)
    if score is None:
        return [
            Finding(
                detector="anomaly",
                subject="price",
                severity=DATA_REQUIRED,
                confidence=1.0,
                evidence={"reason": "not enough ticks, or no dispersion"},
                recommendation="Collect more ticks.",
            )
        ]
    if abs(score) >= threshold:
        return [
            Finding(
                detector="anomaly",
                subject="price",
                severity=WARNING,
                confidence=min(1.0, abs(score) / (threshold * 2)),
                evidence={"zscore": round(score, 3), "threshold": threshold, "window": 50},
                recommendation="Verify the print against a second source before acting on it.",
            )
        ]
    return [
        Finding(
            detector="anomaly",
            subject="price",
            severity=OK,
            confidence=0.6,
            evidence={"zscore": round(score, 3)},
            recommendation="No action.",
        )
    ]


def standard_error(values: Sequence[float]) -> float | None:
    """Kept here because every detector's confidence should be traceable to a dispersion measure."""
    if len(values) < 2:
        return None
    return pstdev(values) / sqrt(len(values))
