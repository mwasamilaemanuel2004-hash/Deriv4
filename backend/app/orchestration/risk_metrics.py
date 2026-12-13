"""Risk measurements that feed Risk Guardian.

Pure functions over recorded returns, exposures and executions. They measure
what happened; they never forecast. A measurement that needs more data than is
available returns ``None`` so a missing number is never read as a safe one.
"""

from dataclasses import dataclass, field
from math import sqrt
from statistics import NormalDist, fmean, pstdev


@dataclass(frozen=True)
class RiskMeasurement:
    var_95: float | None
    cvar_95: float | None
    parametric_var_95: float | None
    max_drawdown_pct: float | None
    concentration_hhi: float | None
    max_pairwise_correlation: float | None
    slippage_bps: float | None
    execution_failure_rate: float | None
    sample_size: int
    notes: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, object]:
        return {
            "var_95": _round(self.var_95),
            "cvar_95": _round(self.cvar_95),
            "parametric_var_95": _round(self.parametric_var_95),
            "max_drawdown_pct": _round(self.max_drawdown_pct),
            "concentration_hhi": _round(self.concentration_hhi),
            "max_pairwise_correlation": _round(self.max_pairwise_correlation),
            "slippage_bps": _round(self.slippage_bps),
            "execution_failure_rate": _round(self.execution_failure_rate),
            "sample_size": self.sample_size,
            "notes": list(self.notes),
        }


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 8)


def historical_var(returns: tuple[float, ...], level: float = 0.95) -> float | None:
    """Loss threshold not exceeded in ``level`` of observed bars, as a positive number."""
    if len(returns) < 20:
        return None
    if not 0.5 < level < 1.0:
        raise ValueError("level must be between 0.5 and 1.0")
    ordered = sorted(returns)
    index = max(0, min(len(ordered) - 1, int(round((1.0 - level) * (len(ordered) - 1)))))
    return -ordered[index]


def historical_cvar(returns: tuple[float, ...], level: float = 0.95) -> float | None:
    """Mean loss in the tail beyond the historical VaR threshold."""
    if len(returns) < 20:
        return None
    threshold = historical_var(returns, level)
    if threshold is None:
        return None
    tail = [value for value in returns if value <= -threshold]
    return -fmean(tail) if tail else threshold


def parametric_var(returns: tuple[float, ...], level: float = 0.95) -> float | None:
    """Normal approximation. Stated as parametric because it assumes normality."""
    if len(returns) < 20:
        return None
    if not 0.5 < level < 1.0:
        raise ValueError("level must be between 0.5 and 1.0")
    deviation = pstdev(returns)
    if deviation == 0:
        return None
    quantile = NormalDist().inv_cdf(1.0 - level)
    return -(fmean(returns) + quantile * deviation)


def max_drawdown_pct(equity: tuple[float, ...]) -> float | None:
    if len(equity) < 2:
        return None
    peak = equity[0]
    worst = 0.0
    for value in equity:
        peak = max(peak, value)
        if peak > 0:
            worst = max(worst, (peak - value) / peak * 100.0)
    return worst


def concentration_hhi(weights: tuple[float, ...]) -> float | None:
    """Herfindahl-Hirschman index of absolute exposure weights, in [0, 1]."""
    if not weights:
        return None
    total = sum(abs(weight) for weight in weights)
    if total == 0:
        return None
    return sum((abs(weight) / total) ** 2 for weight in weights)


def correlation(left: tuple[float, ...], right: tuple[float, ...]) -> float | None:
    if len(left) != len(right) or len(left) < 3:
        return None
    mean_left = fmean(left)
    mean_right = fmean(right)
    covariance = sum((a - mean_left) * (b - mean_right) for a, b in zip(left, right, strict=True))
    variance_left = sum((a - mean_left) ** 2 for a in left)
    variance_right = sum((b - mean_right) ** 2 for b in right)
    if variance_left == 0 or variance_right == 0:
        return None
    return covariance / sqrt(variance_left * variance_right)


def max_pairwise_correlation(series: dict[str, tuple[float, ...]]) -> float | None:
    names = sorted(series)
    best: float | None = None
    for index, left in enumerate(names):
        for right in names[index + 1 :]:
            value = correlation(series[left], series[right])
            if value is None:
                continue
            best = abs(value) if best is None else max(best, abs(value))
    return best


def slippage_bps(executions: tuple[tuple[float, float], ...]) -> float | None:
    """Mean signed slippage in basis points: (actual - expected) / expected."""
    if not executions:
        return None
    values = []
    for expected, actual in executions:
        if expected <= 0:
            continue
        values.append((actual - expected) / expected * 10_000.0)
    return fmean(values) if values else None


def execution_failure_rate(statuses: tuple[str, ...]) -> float | None:
    if not statuses:
        return None
    failed = sum(1 for status in statuses if status in {"rejected", "failed", "cancelled"})
    return failed / len(statuses)


def measure(
    *,
    returns: tuple[float, ...] = (),
    equity: tuple[float, ...] = (),
    exposure_weights: tuple[float, ...] = (),
    series: dict[str, tuple[float, ...]] | None = None,
    executions: tuple[tuple[float, float], ...] = (),
    execution_statuses: tuple[str, ...] = (),
    level: float = 0.95,
) -> RiskMeasurement:
    notes: list[str] = []
    if len(returns) < 20:
        notes.append("VaR needs at least 20 observations; it is reported as unavailable.")
    if series and len(series) < 2:
        notes.append("Correlation needs at least two series.")
    return RiskMeasurement(
        var_95=historical_var(returns, level),
        cvar_95=historical_cvar(returns, level),
        parametric_var_95=parametric_var(returns, level),
        max_drawdown_pct=max_drawdown_pct(equity),
        concentration_hhi=concentration_hhi(exposure_weights),
        max_pairwise_correlation=max_pairwise_correlation(series or {}),
        slippage_bps=slippage_bps(executions),
        execution_failure_rate=execution_failure_rate(execution_statuses),
        sample_size=len(returns),
        notes=tuple(notes),
    )
