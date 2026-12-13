"""Performance metrics computed from recorded trades and the equity curve.

A metric that cannot be computed honestly (no losing trades, no variation) is
``None``. Nothing is filled in with a convenient number, and every annualised
figure states the bars-per-year assumption it used.
"""

from dataclasses import dataclass
from math import sqrt
from random import Random
from statistics import fmean, pstdev


@dataclass(frozen=True)
class Trade:
    entry_index: int
    exit_index: int
    entry_price: float
    exit_price: float
    direction: int
    pnl: float

    def __post_init__(self) -> None:
        if self.direction not in (-1, 1):
            raise ValueError("direction must be 1 (long) or -1 (short)")
        if self.exit_index <= self.entry_index:
            raise ValueError("exit must follow entry")


@dataclass(frozen=True)
class PerformanceMetrics:
    total_trades: int
    net_profit: float
    gross_profit: float
    gross_loss: float
    profit_factor: float | None
    sharpe: float | None
    sortino: float | None
    max_drawdown_abs: float
    max_drawdown_pct: float
    win_rate: float | None
    expectancy: float | None
    recovery_factor: float | None
    avg_win: float | None
    avg_loss: float | None
    risk_of_ruin: float | None
    trade_frequency: float
    consistency: float | None
    exposure: float
    bars_per_year: float

    def as_dict(self) -> dict[str, float | int | None]:
        return {
            "total_trades": self.total_trades,
            "net_profit": round(self.net_profit, 6),
            "gross_profit": round(self.gross_profit, 6),
            "gross_loss": round(self.gross_loss, 6),
            "profit_factor": _round(self.profit_factor),
            "sharpe": _round(self.sharpe),
            "sortino": _round(self.sortino),
            "max_drawdown_abs": round(self.max_drawdown_abs, 6),
            "max_drawdown_pct": round(self.max_drawdown_pct, 6),
            "win_rate": _round(self.win_rate),
            "expectancy": _round(self.expectancy),
            "recovery_factor": _round(self.recovery_factor),
            "avg_win": _round(self.avg_win),
            "avg_loss": _round(self.avg_loss),
            "risk_of_ruin": _round(self.risk_of_ruin),
            "trade_frequency": round(self.trade_frequency, 6),
            "consistency": _round(self.consistency),
            "exposure": round(self.exposure, 6),
            "bars_per_year": self.bars_per_year,
        }


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 6)


def equity_returns(equity: tuple[float, ...]) -> tuple[float, ...]:
    returns = []
    for previous, current in zip(equity, equity[1:], strict=False):
        if previous <= 0:
            returns.append(0.0)
        else:
            returns.append(current / previous - 1.0)
    return tuple(returns)


def max_drawdown(equity: tuple[float, ...]) -> tuple[float, float]:
    peak = equity[0]
    worst_abs = 0.0
    worst_pct = 0.0
    for value in equity:
        peak = max(peak, value)
        drop = peak - value
        if drop > worst_abs:
            worst_abs = drop
            worst_pct = drop / peak * 100.0 if peak > 0 else 0.0
    return worst_abs, worst_pct


def sharpe_ratio(returns: tuple[float, ...], bars_per_year: float) -> float | None:
    if len(returns) < 2:
        return None
    deviation = pstdev(returns)
    if deviation == 0:
        return None
    return fmean(returns) / deviation * sqrt(bars_per_year)


def sortino_ratio(returns: tuple[float, ...], bars_per_year: float) -> float | None:
    if len(returns) < 2:
        return None
    downside = [min(value, 0.0) for value in returns]
    deviation = sqrt(sum(value * value for value in downside) / len(downside))
    if deviation == 0:
        return None
    return fmean(returns) / deviation * sqrt(bars_per_year)


def consistency(equity: tuple[float, ...], chunk: int = 21) -> float | None:
    """Fraction of non-overlapping chunks that end above where they started."""
    if len(equity) < chunk * 2:
        return None
    results = []
    for start in range(0, len(equity) - chunk, chunk):
        results.append(equity[start + chunk] > equity[start])
    return sum(results) / len(results) if results else None


def risk_of_ruin(
    trade_pnls: tuple[float, ...],
    *,
    starting_equity: float,
    ruin_threshold_pct: float,
    runs: int,
    seed: int,
) -> float | None:
    """Bootstrap probability of losing ``ruin_threshold_pct`` of equity.

    Resampling trades assumes the observed trade distribution repeats. That is
    an assumption, not a prediction, and the report says so.
    """
    if not trade_pnls or starting_equity <= 0 or runs <= 0:
        return None
    floor = starting_equity * (1.0 - ruin_threshold_pct / 100.0)
    rng = Random(seed)
    ruined = 0
    for _ in range(runs):
        equity = starting_equity
        for _ in range(len(trade_pnls)):
            equity += trade_pnls[rng.randrange(len(trade_pnls))]
            if equity <= floor:
                ruined += 1
                break
    return ruined / runs


def compute_metrics(
    trades: tuple[Trade, ...],
    equity: tuple[float, ...],
    positions: tuple[int, ...],
    *,
    starting_equity: float,
    bars_per_year: float = 252.0,
    ruin_threshold_pct: float = 50.0,
    ruin_runs: int = 200,
    seed: int = 0,
) -> PerformanceMetrics:
    if len(equity) != len(positions):
        raise ValueError("equity and positions must describe the same bars")
    pnls = tuple(trade.pnl for trade in trades)
    wins = tuple(value for value in pnls if value > 0)
    losses = tuple(value for value in pnls if value <= 0)
    gross_profit = sum(wins)
    gross_loss = -sum(losses)
    net_profit = equity[-1] - starting_equity if equity else 0.0
    drawdown_abs, drawdown_pct = max_drawdown(equity) if equity else (0.0, 0.0)
    returns = equity_returns(equity)
    bars = len(positions)
    return PerformanceMetrics(
        total_trades=len(trades),
        net_profit=net_profit,
        gross_profit=gross_profit,
        gross_loss=gross_loss,
        profit_factor=gross_profit / gross_loss if gross_loss > 0 else None,
        sharpe=sharpe_ratio(returns, bars_per_year),
        sortino=sortino_ratio(returns, bars_per_year),
        max_drawdown_abs=drawdown_abs,
        max_drawdown_pct=drawdown_pct,
        win_rate=len(wins) / len(trades) if trades else None,
        expectancy=net_profit / len(trades) if trades else None,
        recovery_factor=net_profit / drawdown_abs if drawdown_abs > 0 else None,
        avg_win=fmean(wins) if wins else None,
        avg_loss=fmean(losses) if losses else None,
        risk_of_ruin=risk_of_ruin(
            pnls,
            starting_equity=starting_equity,
            ruin_threshold_pct=ruin_threshold_pct,
            runs=ruin_runs,
            seed=seed,
        ),
        trade_frequency=len(trades) / bars if bars else 0.0,
        consistency=consistency(equity),
        exposure=sum(1 for position in positions if position != 0) / bars if bars else 0.0,
        bars_per_year=bars_per_year,
    )
