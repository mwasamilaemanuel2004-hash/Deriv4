"""Temperament: the part of emotion that protects capital.

An agent with no temperament takes every trade its rules permit. An agent with
unmanaged temperament takes the wrong ones: it doubles down after a loss to get even,
and it increases size after a winning streak because it feels invincible. Both are
well documented ways to lose an account that had an edge.

This module models the protective half only:

* fear of a drawdown, which shrinks the next position;
* patience after consecutive losses, which eventually refuses new entries;
* distrust of a winning streak, which forbids raising risk while it lasts;
* caution in a volatile market, which shrinks the next position again.

The invariant is enforced, not promised: :class:`TemperamentState` refuses a
multiplier outside ``(0, 1]``, so no path through this module can enlarge a position,
raise a limit or overrule Hard Risk. Emotion here is a brake and a veto, never an
accelerator. Exits are never blocked: an agent must always be able to reduce risk.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

ZERO = Decimal("0")
ONE = Decimal("1")


class TemperamentError(ValueError):
    """The temperament inputs or output are outside their permitted range."""


@dataclass(frozen=True)
class TemperamentLimits:
    """Where each feeling begins, in percent of equity unless stated otherwise."""

    mild_drawdown_pct: Decimal = Decimal("2")
    severe_drawdown_pct: Decimal = Decimal("5")
    deep_drawdown_pct: Decimal = Decimal("10")
    losses_to_halve: int = 2
    losses_to_block: int = 3
    wins_for_euphoria: int = 4
    daily_loss_pct: Decimal = Decimal("2")
    high_volatility_ratio: Decimal = Decimal("1.5")

    def validate(self) -> None:
        if not ZERO < self.mild_drawdown_pct < self.severe_drawdown_pct < self.deep_drawdown_pct:
            raise TemperamentError("drawdown thresholds must increase from mild to deep")
        if not 1 <= self.losses_to_halve < self.losses_to_block:
            raise TemperamentError("losses_to_halve must be at least 1 and below losses_to_block")
        if self.wins_for_euphoria < 1:
            raise TemperamentError("wins_for_euphoria must be at least 1")
        if self.daily_loss_pct <= ZERO:
            raise TemperamentError("daily_loss_pct must be positive")
        if self.high_volatility_ratio <= ONE:
            raise TemperamentError("high_volatility_ratio must exceed 1")


@dataclass(frozen=True)
class TemperamentState:
    """A caution level and the restrictions that follow from it.

    ``size_multiplier`` is applied to the risk-approved size. It is always in
    ``(0, 1]``; a value above 1 is a programming error and raises here rather than
    silently enlarging a position.
    """

    caution: Decimal
    size_multiplier: Decimal
    prohibitions: tuple[str, ...]
    reasons: tuple[str, ...]

    def __post_init__(self) -> None:
        if not ZERO <= self.caution <= ONE:
            raise TemperamentError(f"caution {self.caution} is outside [0, 1]")
        if not ZERO < self.size_multiplier <= ONE:
            raise TemperamentError(
                f"size multiplier {self.size_multiplier} is outside (0, 1]; "
                "temperament may not enlarge a position"
            )

    def permits_new_entry(self) -> bool:
        return "no_new_entry" not in self.prohibitions

    def permits_size_increase(self) -> bool:
        return "no_size_increase" not in self.prohibitions

    def applied_to(self, approved_size: Decimal) -> Decimal:
        """The approved size after caution, never larger than what Risk Guardian allowed."""
        if approved_size <= ZERO:
            return ZERO
        return min(approved_size, approved_size * self.size_multiplier)

    def as_dict(self) -> dict[str, object]:
        return {
            "caution": str(self.caution),
            "size_multiplier": str(self.size_multiplier),
            "prohibitions": list(self.prohibitions),
            "reasons": list(self.reasons),
            "permits_new_entry": self.permits_new_entry(),
            "permits_size_increase": self.permits_size_increase(),
        }


def assess(
    *,
    drawdown_pct: Decimal = ZERO,
    consecutive_losses: int = 0,
    daily_pnl: Decimal = ZERO,
    equity: Decimal = ZERO,
    win_streak: int = 0,
    volatility_ratio: Decimal | None = None,
    limits: TemperamentLimits | None = None,
) -> TemperamentState:
    """Read the recent record and return the restrictions it justifies.

    Every input is a fact about what happened, not a forecast. A calm record returns a
    multiplier of exactly 1 and no prohibitions, so a strategy that is doing fine is
    left alone.
    """
    rules = limits or TemperamentLimits()
    rules.validate()
    if drawdown_pct < ZERO:
        raise TemperamentError("drawdown_pct cannot be negative")
    if consecutive_losses < 0 or win_streak < 0:
        raise TemperamentError("streaks cannot be negative")

    multiplier = ONE
    reasons: list[str] = []
    prohibitions: set[str] = set()

    if drawdown_pct >= rules.deep_drawdown_pct:
        multiplier = min(multiplier, Decimal("0.25"))
        reasons.append(f"drawdown {drawdown_pct}% is deep; size cut to a quarter")
    elif drawdown_pct >= rules.severe_drawdown_pct:
        multiplier = min(multiplier, Decimal("0.5"))
        reasons.append(f"drawdown {drawdown_pct}% is severe; size halved")
    elif drawdown_pct >= rules.mild_drawdown_pct:
        multiplier = min(multiplier, Decimal("0.75"))
        reasons.append(f"drawdown {drawdown_pct}% is mild; size cut by a quarter")

    if consecutive_losses >= rules.losses_to_block:
        multiplier = min(multiplier, Decimal("0.5"))
        prohibitions.add("no_new_entry")
        reasons.append(f"{consecutive_losses} consecutive losses: no new entries until a win is recorded")
    elif consecutive_losses >= rules.losses_to_halve:
        multiplier = min(multiplier, Decimal("0.5"))
        reasons.append(f"{consecutive_losses} consecutive losses: size halved")
    elif consecutive_losses == 1:
        multiplier = min(multiplier, Decimal("0.9"))
        reasons.append("one loss since the last win: size reduced slightly")

    if equity > ZERO and daily_pnl < ZERO:
        daily_loss_pct = (-daily_pnl / equity) * Decimal("100")
        if daily_loss_pct >= rules.daily_loss_pct:
            multiplier = min(multiplier, Decimal("0.5"))
            reasons.append(f"daily loss {daily_loss_pct:.2f}% reached the caution threshold")

    if win_streak >= rules.wins_for_euphoria:
        prohibitions.add("no_size_increase")
        reasons.append(f"{win_streak} consecutive wins: risk may not be raised while the streak lasts")

    if volatility_ratio is not None and volatility_ratio >= rules.high_volatility_ratio:
        multiplier = min(multiplier, Decimal("0.75"))
        reasons.append(f"volatility {volatility_ratio}x its baseline; size cut by a quarter")

    caution = (ONE - multiplier).quantize(Decimal("0.01"))
    return TemperamentState(
        caution=caution,
        size_multiplier=multiplier,
        prohibitions=tuple(sorted(prohibitions)),
        reasons=tuple(reasons),
    )


def calm() -> TemperamentState:
    """The state of an agent with nothing to be cautious about."""
    return TemperamentState(caution=ZERO, size_multiplier=ONE, prohibitions=(), reasons=())
