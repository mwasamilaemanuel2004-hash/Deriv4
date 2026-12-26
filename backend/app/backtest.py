"""Walk-forward backtest harness for the rule-based desk.

The point is honesty: every decision in an out-of-sample fold uses only ticks that came before it, and
the probability threshold is chosen on the in-sample part of that same fold. Nothing is fitted on the
data it is scored on.
"""

from bisect import bisect_left
from decimal import Decimal
from typing import Literal

from app.agent_team import estimate_win_probability

CANDIDATE_THRESHOLDS = (Decimal("0.52"), Decimal("0.55"), Decimal("0.58"), Decimal("0.61"))
MIN_THRESHOLD = Decimal("0.50")
CONTEXT_WINDOW = 400
_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def _horizon_end(times: list[int], start: int, duration: int, duration_unit: str) -> int | None:
    if duration_unit == "t":
        end = start + duration
    else:
        end = bisect_left(times, times[start] + duration * _UNIT_SECONDS[duration_unit], start + 1)
    return end if end < len(times) else None


def _is_win(
    prices: list[float],
    start: int,
    end: int,
    contract_type: Literal["CALL", "PUT"],
) -> bool:
    change = prices[end] - prices[start]
    return change > 0 if contract_type == "CALL" else change < 0


def _in_sample_win_rate(
    ticks: list[tuple[int, float]],
    contract_type: Literal["CALL", "PUT"],
    duration: int,
    duration_unit: str,
) -> Decimal:
    probability, observations, _, _ = estimate_win_probability(
        ticks, contract_type, duration, duration_unit
    )
    return probability if observations else Decimal("0.5")


def run_walk_forward(
    ticks: list[tuple[int, float]],
    contract_type: Literal["CALL", "PUT"],
    duration: int,
    duration_unit: Literal["t", "s", "m", "h", "d"],
    folds: int = 4,
    payout_ratio: Decimal = Decimal("1.25"),
) -> dict[str, object]:
    if len(ticks) < folds * 50:
        raise ValueError("Not enough ticks for the requested number of folds.")

    times = [tick[0] for tick in ticks]
    prices = [tick[1] for tick in ticks]
    fold_size = len(ticks) // folds
    win_pnl = payout_ratio - 1
    lose_pnl = Decimal("-1")

    fold_reports: list[dict[str, object]] = []
    total_trades = 0
    total_wins = 0
    equity = Decimal("0")
    peak = Decimal("0")
    max_drawdown = Decimal("0")

    # Fold 0 is training only; folds 1..n-1 are scored out of sample.
    for fold in range(1, folds):
        train_end = fold * fold_size
        test_end = len(ticks) if fold == folds - 1 else (fold + 1) * fold_size
        context = list(ticks[:train_end])
        test = ticks[train_end:test_end]

        in_sample_rate = _in_sample_win_rate(context, contract_type, duration, duration_unit)
        threshold = min(
            max(round(in_sample_rate, 2), CANDIDATE_THRESHOLDS[0]), CANDIDATE_THRESHOLDS[-1]
        )
        threshold = max(threshold, MIN_THRESHOLD)

        cursor = 0
        trades = 0
        wins = 0
        fold_pnl = Decimal("0")
        while cursor < len(test):
            absolute_start = train_end + cursor
            window = context[-CONTEXT_WINDOW:]
            probability, _, _, _ = estimate_win_probability(
                window, contract_type, duration, duration_unit
            )
            end = _horizon_end(times, absolute_start, duration, duration_unit)
            if end is None:
                break
            if probability >= threshold:
                won = _is_win(prices, absolute_start, end, contract_type)
                pnl = win_pnl if won else lose_pnl
                fold_pnl += pnl
                equity += pnl
                peak = max(peak, equity)
                max_drawdown = min(max_drawdown, equity - peak)
                trades += 1
                wins += int(won)
            cursor = end - train_end
            context.extend(ticks[absolute_start:end])

        if trades:
            total_trades += trades
            total_wins += wins
        fold_reports.append(
            {
                "fold": fold,
                "threshold": threshold,
                "in_sample_win_rate": in_sample_rate,
                "out_of_sample_trades": trades,
                "out_of_sample_win_rate": (
                    (Decimal(wins) / Decimal(trades)).quantize(Decimal("0.0001"))
                    if trades
                    else Decimal("0")
                ),
                "out_of_sample_roi": (
                    (fold_pnl / Decimal(trades)).quantize(Decimal("0.0001"))
                    if trades
                    else Decimal("0")
                ),
            }
        )

    return {
        "fold_reports": fold_reports,
        "out_of_sample_trades": total_trades,
        "out_of_sample_win_rate": (
            (Decimal(total_wins) / Decimal(total_trades)).quantize(Decimal("0.0001"))
            if total_trades
            else Decimal("0")
        ),
        "out_of_sample_roi": (
            (equity / Decimal(total_trades)).quantize(Decimal("0.0001"))
            if total_trades
            else Decimal("0")
        ),
        "max_drawdown": max_drawdown.quantize(Decimal("0.0001")),
    }
