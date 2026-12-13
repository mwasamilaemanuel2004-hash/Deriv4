"""Market Behaviour & Personality Intelligence (MBPI).

Each instrument gets a profile measured from its own series. Two Deriv indices
are never assumed to behave alike: volatility, trend persistence, movement
size, session shape, motif frequency, strategy compatibility and risk bucket are
all derived from the recorded bars, and the sample size is always attached.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from math import log
from statistics import fmean, pstdev

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import MarketBehaviourProfile
from app.research.series import PriceSeries

MOTIFS = ("uuu", "uud", "udu", "udd", "duu", "dud", "ddu", "ddd")


@dataclass(frozen=True)
class BehaviourProfile:
    division: str
    symbol: str
    source: str
    sample_size: int
    regime: str
    volatility: float
    trend_strength: float
    features: dict[str, float]
    session_behaviour: dict[str, float]
    pattern_frequency: dict[str, float]
    strategy_compatibility: dict[str, float]
    risk_profile: str
    confidence: str

    def as_dict(self) -> dict[str, object]:
        return {
            "division": self.division,
            "symbol": self.symbol,
            "source": self.source,
            "sample_size": self.sample_size,
            "regime": self.regime,
            "volatility": round(self.volatility, 8),
            "trend_strength": round(self.trend_strength, 6),
            "features": {key: round(value, 8) for key, value in self.features.items()},
            "session_behaviour": {
                key: round(value, 8) for key, value in sorted(self.session_behaviour.items())
            },
            "pattern_frequency": {
                key: round(value, 6) for key, value in sorted(self.pattern_frequency.items())
            },
            "strategy_compatibility": {
                key: round(value, 4) for key, value in sorted(self.strategy_compatibility.items())
            },
            "risk_profile": self.risk_profile,
            "confidence": self.confidence,
            "note": (
                "Volatility and movement are per bar, not annualised. Compatibility "
                "scores are descriptive heuristics, not a performance claim."
            ),
        }


def _linear_fit_strength(prices: tuple[float, ...]) -> tuple[float, float]:
    """Return (slope per bar, signed R^2) of log price against bar index."""
    values = [log(price) for price in prices]
    count = len(values)
    mean_x = (count - 1) / 2.0
    mean_y = fmean(values)
    covariance = sum((index - mean_x) * (value - mean_y) for index, value in enumerate(values))
    variance_x = sum((index - mean_x) ** 2 for index in range(count))
    variance_y = sum((value - mean_y) ** 2 for value in values)
    if variance_x == 0 or variance_y == 0:
        return 0.0, 0.0
    slope = covariance / variance_x
    r_squared = (covariance**2) / (variance_x * variance_y)
    return slope, r_squared if slope >= 0 else -r_squared


def _autocorrelation(values: tuple[float, ...]) -> float:
    # A series with no return variation has no meaningful serial dependence;
    # floating-point residue must not be reported as a signal.
    if len(values) < 3 or pstdev(values) < 1e-12:
        return 0.0
    mean = fmean(values)
    numerator = sum((values[i] - mean) * (values[i - 1] - mean) for i in range(1, len(values)))
    denominator = sum((value - mean) ** 2 for value in values)
    return numerator / denominator if denominator else 0.0


def _clip(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def build_profile(series: PriceSeries) -> BehaviourProfile:
    prices = series.prices
    returns = series.returns
    volatility = pstdev(returns) if len(returns) > 1 else 0.0
    slope, trend_strength = _linear_fit_strength(prices)
    autocorrelation = _autocorrelation(returns)
    absolute = sorted(abs(value) for value in returns)
    p95 = absolute[int(round(0.95 * (len(absolute) - 1)))]
    mean_abs = fmean(absolute)
    up_moves = [value for value in returns if value > 0]
    down_moves = [value for value in returns if value < 0]

    regime = "range"
    if abs(trend_strength) >= 0.5:
        regime = "trend_up" if slope > 0 else "trend_down"

    motifs: dict[str, int] = dict.fromkeys(MOTIFS, 0)
    for index in range(2, len(returns)):
        word = "".join("u" if returns[position] > 0 else "d" for position in range(index - 2, index + 1))
        motifs[word] += 1
    total_motifs = sum(motifs.values())
    pattern_frequency = {
        motif: count / total_motifs if total_motifs else 0.0 for motif, count in motifs.items()
    }

    session_behaviour: dict[str, float] = {}
    if series.timestamps:
        buckets: dict[int, list[float]] = {}
        for timestamp, value in zip(series.timestamps[1:], returns, strict=False):
            hour = datetime.fromtimestamp(timestamp, tz=UTC).hour
            buckets.setdefault(hour, []).append(abs(value))
        session_behaviour = {f"{hour:02d}": fmean(values) for hour, values in buckets.items()}

    compatibility = {
        "trend": _clip(abs(trend_strength) / 0.7),
        "momentum": _clip(0.5 + autocorrelation / 0.4),
        "mean_reversion": _clip(0.5 - autocorrelation / 0.4),
        "breakout": _clip((p95 / mean_abs) / 3.0) if mean_abs else 0.0,
    }

    if volatility >= 0.02:
        risk_profile = "elevated"
    elif volatility >= 0.005:
        risk_profile = "normal"
    else:
        risk_profile = "contained"

    confidence = "low" if len(prices) < 200 else "medium" if len(prices) < 1000 else "high"

    return BehaviourProfile(
        division=series.division,
        symbol=series.symbol,
        source=series.source,
        sample_size=len(prices),
        regime=regime,
        volatility=volatility,
        trend_strength=trend_strength,
        features={
            "mean_abs_return": mean_abs,
            "p95_abs_return": p95,
            "mean_up_move": fmean(up_moves) if up_moves else 0.0,
            "mean_down_move": fmean(down_moves) if down_moves else 0.0,
            "autocorrelation_lag1": autocorrelation,
            "trend_slope_per_bar": slope,
        },
        session_behaviour=session_behaviour,
        pattern_frequency=pattern_frequency,
        strategy_compatibility=compatibility,
        risk_profile=risk_profile,
        confidence=confidence,
    )


def persist_profile(session: Session, profile: BehaviourProfile) -> MarketBehaviourProfile:
    now = datetime.now(UTC)
    open_rows = session.scalars(
        select(MarketBehaviourProfile).where(
            MarketBehaviourProfile.division == profile.division,
            MarketBehaviourProfile.symbol == profile.symbol,
            MarketBehaviourProfile.valid_to.is_(None),
        )
    ).all()
    version = 1
    for row in open_rows:
        row.valid_to = now
        version = max(version, row.version + 1)
    record = MarketBehaviourProfile(
        division=profile.division,
        symbol=profile.symbol,
        regime=profile.regime,
        volatility=profile.volatility,
        trend_strength=profile.trend_strength,
        features={
            "source": profile.source,
            "confidence": profile.confidence,
            "risk_profile": profile.risk_profile,
            "strategy_compatibility": profile.strategy_compatibility,
            "session_behaviour": profile.session_behaviour,
            "pattern_frequency": profile.pattern_frequency,
            "features": profile.features,
        },
        version=version,
        sample_size=profile.sample_size,
        valid_from=now,
    )
    session.add(record)
    session.commit()
    session.refresh(record)
    return record


def latest_profile(session: Session, division: str, symbol: str) -> MarketBehaviourProfile | None:
    return session.scalar(
        select(MarketBehaviourProfile)
        .where(
            MarketBehaviourProfile.division == division,
            MarketBehaviourProfile.symbol == symbol,
        )
        .order_by(MarketBehaviourProfile.version.desc(), MarketBehaviourProfile.id.desc())
    )
