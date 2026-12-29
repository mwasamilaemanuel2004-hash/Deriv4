"""Performance statistics for settled trades — the numbers a strategy is judged by.

Two rules shape this module:

1. Money is `Decimal`. Ratios are floats only where the unit is dimensionless.
2. A metric that the sample cannot support is `None` with a stated reason, never a confident-looking number
   from three trades. A high win rate on its own never earns a high quality score: payoff asymmetry, sample
   size, drawdown and cost all pull on the same score.

Nothing here decides a trade. It answers "how has this actually performed", so the desk (and Mother Brain)
can demote a strategy on evidence instead of on a feeling.
"""

from dataclasses import dataclass
from decimal import Decimal
from math import sqrt
from statistics import mean, pstdev
from typing import Iterable, Sequence

DEFAULT_MIN_SAMPLE = 30
MIN_SAMPLE_FOR_RATIOS = 30


@dataclass(frozen=True)
class Outcome:
    """One settled trade. `profit` is net of costs when the caller has them."""

    profit: Decimal
    stake: Decimal
    at: float = 0.0

    @property
    def won(self) -> bool:
        return self.profit > 0

    @property
    def return_on_stake(self) -> float:
        if self.stake <= 0:
            return 0.0
        return float(self.profit / self.stake)


def _max_drawdown(equity: Sequence[Decimal]) -> Decimal:
    peak = Decimal(0)
    worst = Decimal(0)
    running = Decimal(0)
    for point in equity:
        running += point
        peak = max(peak, running)
        worst = max(worst, peak - running)
    return worst


def _consecutive_losses(outcomes: Iterable[Outcome]) -> int:
    worst = current = 0
    for outcome in outcomes:
        current = 0 if outcome.won else current + 1
        worst = max(worst, current)
    return worst


def metrics(
    outcomes: Sequence[Outcome],
    *,
    min_sample: int = DEFAULT_MIN_SAMPLE,
    periods_per_year: int | None = None,
) -> dict:
    """Every figure that can be defended from this sample, and the reason for each one that cannot."""
    ordered = sorted(outcomes, key=lambda item: item.at)
    count = len(ordered)
    if count == 0:
        return {
            "trades": 0,
            "insufficient_data": True,
            "reason": "No settled trades yet.",
            "win_rate": None,
            "profit_factor": None,
            "expectancy": None,
            "quality_score": None,
        }

    profits = [item.profit for item in ordered]
    wins = [item for item in ordered if item.won]
    losses = [item for item in ordered if not item.won]
    gross_profit = sum((item.profit for item in wins), Decimal(0))
    gross_loss = -sum((item.profit for item in losses), Decimal(0))
    net = gross_profit - gross_loss
    stakes = [item.stake for item in ordered]
    max_drawdown = _max_drawdown(profits)

    returns = [item.return_on_stake for item in ordered]
    average_return = mean(returns) if returns else 0.0
    deviation = pstdev(returns) if len(returns) > 1 else 0.0
    downside = [value for value in returns if value < 0]
    downside_deviation = pstdev(downside) if len(downside) > 1 else 0.0

    sufficient = count >= min_sample
    ratios_ok = count >= MIN_SAMPLE_FOR_RATIOS and deviation > 0

    sharpe = None
    if ratios_ok:
        sharpe = average_return / deviation * (sqrt(periods_per_year) if periods_per_year else 1.0)
    sortino = None
    if ratios_ok and downside_deviation > 0:
        sortino = average_return / downside_deviation * (
            sqrt(periods_per_year) if periods_per_year else 1.0
        )

    win_rate = len(wins) / count
    profit_factor = float(gross_profit / gross_loss) if gross_loss > 0 else None
    avg_win = gross_profit / len(wins) if wins else Decimal(0)
    avg_loss = gross_loss / len(losses) if losses else Decimal(0)
    payoff = float(avg_win / avg_loss) if avg_loss > 0 else None
    expectancy = net / count
    calmar = float(net / max_drawdown) if max_drawdown > 0 else None
    recovery = float(net / max_drawdown) if max_drawdown > 0 else None

    result = {
        "trades": count,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(win_rate, 4),
        "gross_profit": str(gross_profit),
        "gross_loss": str(gross_loss),
        "net": str(net),
        "profit_factor": round(profit_factor, 4) if profit_factor is not None else None,
        "no_losses": gross_loss == 0,
        "payoff_ratio": round(payoff, 4) if payoff is not None else None,
        "expectancy": str(expectancy.quantize(Decimal("0.0001"))),
        "avg_win": str(avg_win.quantize(Decimal("0.0001"))),
        "avg_loss": str(avg_loss.quantize(Decimal("0.0001"))),
        "max_drawdown": str(max_drawdown),
        "calmar": round(calmar, 4) if calmar is not None else None,
        "recovery_factor": round(recovery, 4) if recovery is not None else None,
        "sharpe": round(sharpe, 4) if sharpe is not None else None,
        "sortino": round(sortino, 4) if sortino is not None else None,
        "max_consecutive_losses": _consecutive_losses(ordered),
        "total_staked": str(sum(stakes, Decimal(0))),
        "return_on_stake": round(float(net / sum(stakes, Decimal(0))), 4) if sum(stakes, Decimal(0)) > 0 else None,
        "insufficient_data": not sufficient,
        "min_sample": min_sample,
        "quality_score": None,
        "quality_notes": [],
    }
    result["quality_score"], result["quality_notes"] = quality_score(result, sufficient)
    return result


def quality_score(report: dict, sufficient: bool) -> tuple[float | None, list[str]]:
    """One number, built so a high win rate cannot carry a bad strategy.

    The score is expectancy per unit staked, scaled by how much of the required sample exists, then reduced by
    drawdown and by a missing-loss record. A strategy that never lost in 12 trades scores low because the
    sample cannot support the claim, not because it looks bad.
    """
    notes: list[str] = []
    if not sufficient:
        notes.append(
            f"Only {report['trades']} settled trades; {report['min_sample']} are required before a score is issued."
        )
        return None, notes

    edge = float(Decimal(report["expectancy"]) / max(Decimal(1), Decimal(report["total_staked"]) / report["trades"]))
    sample_factor = min(1.0, report["trades"] / (report["min_sample"] * 2))
    if report["no_losses"]:
        sample_factor *= 0.5
        notes.append("No losing trades in the sample: the drawdown side is unproven, so the score is halved.")
    drawdown = Decimal(report["max_drawdown"])
    net = Decimal(report["net"])
    penalty = 1.0
    if drawdown > 0 and net > 0:
        penalty = max(0.2, 1.0 - float(drawdown / net) / 2)
        if penalty < 0.8:
            notes.append("Max drawdown is large relative to net profit.")
    if report["profit_factor"] is not None and report["profit_factor"] < 1:
        notes.append("Profit factor below 1: the strategy lost money after costs.")
    if report["payoff_ratio"] is not None and report["payoff_ratio"] < 1 and report["win_rate"] < 0.6:
        notes.append("Small payoff with a modest win rate: the edge depends on accuracy that is not proven.")

    score = max(-1.0, min(1.0, edge * 10 * sample_factor * penalty))
    return round(score, 4), notes


def from_trades(rows: Iterable[object]) -> list[Outcome]:
    """Adapt ORM rows (profit, stake, created_at) without importing the models here."""
    outcomes: list[Outcome] = []
    for row in rows:
        profit = getattr(row, "profit", None)
        if profit is None:
            continue
        at = getattr(row, "created_at", None)
        outcomes.append(
            Outcome(
                profit=Decimal(profit),
                stake=Decimal(getattr(row, "stake", 0) or 0),
                at=at.timestamp() if at is not None else 0.0,
            )
        )
    return outcomes
