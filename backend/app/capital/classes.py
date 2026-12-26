"""Capital classes: what an account of this size may reasonably attempt.

`app/capital/tiers.py` already classified capital into four overlapping bands (1-10, 10-50,
50-100, 100+). Overlap is not cosmetic: "10" appeared in two bands, so two readers of the same
table could disagree, and nothing above 100 changed behaviour at all.

This module is the authoritative classification. Nine classes, contiguous, inclusive at the
top and exclusive at the bottom, so every positive amount belongs to exactly one class and
each boundary is testable. The legacy tiers stay in place because existing callers use them;
they remain a coarser view of the same money.

Capital is a Decimal, never a float: 0.1 + 0.2 must not decide whether an account can trade.
A currency is never inferred. Mixing currencies requires an explicit rate with a timestamp,
and a stale rate is refused.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

MINIMUM_CAPITAL = Decimal("1")


class CapitalError(ValueError):
    """The amount or rate cannot be classified or converted as described."""


class CapitalClass(StrEnum):
    A = "class_a"
    B = "class_b"
    C = "class_c"
    D = "class_d"
    E = "class_e"
    F = "class_f"
    G = "class_g"
    H = "class_h"
    I = "class_i"  # noqa: E741 - the class is named I


@dataclass(frozen=True)
class Band:
    """One class. ``lower`` is exclusive, ``upper`` inclusive; ``None`` upper is unbounded."""

    letter: CapitalClass
    lower: Decimal
    upper: Decimal | None
    label: str
    risk_per_trade_pct: Decimal
    max_concurrent_positions: int
    min_edge_multiple: Decimal
    allows_multi_strategy: bool
    focus: tuple[str, ...]
    caution: str

    def contains(self, amount: Decimal) -> bool:
        if amount <= self.lower:
            return False
        return self.upper is None or amount <= self.upper

    def as_dict(self) -> dict[str, object]:
        return {
            "class": self.letter.value,
            "label": self.label,
            "lower_exclusive": str(self.lower),
            "upper_inclusive": None if self.upper is None else str(self.upper),
            "risk_per_trade_pct": str(self.risk_per_trade_pct),
            "max_concurrent_positions": self.max_concurrent_positions,
            "min_edge_multiple": str(self.min_edge_multiple),
            "allows_multi_strategy": self.allows_multi_strategy,
            "focus": list(self.focus),
            "caution": self.caution,
        }


#: Ascending bands. Risk per trade never exceeds 1% of equity, whatever the size: larger
#: capital buys diversification and better execution, not more risk per trade.
BANDS: tuple[Band, ...] = (
    Band(
        CapitalClass.A,
        Decimal("0"),
        Decimal("50"),
        "Class A - micro capital (1-50)",
        Decimal("0.5"),
        1,
        Decimal("4.0"),
        False,
        (
            "capital preservation",
            "instrument minimums versus the risk budget",
            "spread and fee drag",
            "paper testing before any live stake",
        ),
        "One position at a time, and often none: at this size a single spread can exceed the risk budget.",
    ),
    Band(
        CapitalClass.B,
        Decimal("50"),
        Decimal("120"),
        "Class B - small capital (51-120)",
        Decimal("0.75"),
        2,
        Decimal("3.5"),
        False,
        ("controlled sizing", "few instruments chosen for cost", "short and medium horizons"),
        "Two correlated positions can still be one position in disguise.",
    ),
    Band(
        CapitalClass.C,
        Decimal("120"),
        Decimal("500"),
        "Class C - developing capital (121-500)",
        Decimal("1.0"),
        3,
        Decimal("3.0"),
        False,
        ("multi-strategy comparison", "portfolio allocation", "drawdown management"),
        "Diversification exists but is thin; costs still dominate at high turnover.",
    ),
    Band(
        CapitalClass.D,
        Decimal("500"),
        Decimal("1000"),
        "Class D - intermediate capital (501-1000)",
        Decimal("1.0"),
        4,
        Decimal("2.5"),
        False,
        ("portfolio risk budgeting", "regime-aware allocation", "execution selection"),
        "Capacity, not conviction, becomes the binding constraint.",
    ),
    Band(
        CapitalClass.E,
        Decimal("1000"),
        Decimal("10000"),
        "Class E - advanced capital (1001-10000)",
        Decimal("1.0"),
        6,
        Decimal("2.0"),
        True,
        ("risk parity research", "hedging where instruments allow", "capital efficiency"),
        "More instruments available does not mean more edges are real.",
    ),
    Band(
        CapitalClass.F,
        Decimal("10000"),
        Decimal("50000"),
        "Class F - large capital (10001-50000)",
        Decimal("1.0"),
        8,
        Decimal("2.0"),
        True,
        ("correlation-aware exposure", "liquidity-aware execution", "capacity analysis"),
        "Market impact starts to matter; backtests without it flatter the strategy.",
    ),
    Band(
        CapitalClass.G,
        Decimal("50000"),
        Decimal("250000"),
        "Class G - professional capital (50001-250000)",
        Decimal("1.0"),
        10,
        Decimal("1.75"),
        True,
        ("smart order routing where supported", "multi-account exposure", "stress testing"),
        "Operational risk grows faster than alpha at this size.",
    ),
    Band(
        CapitalClass.H,
        Decimal("250000"),
        Decimal("1000000"),
        "Class H - institutional-oriented (250001-1000000)",
        Decimal("1.0"),
        12,
        Decimal("1.5"),
        True,
        ("institutional risk reporting", "cross-venue liquidity", "capacity planning"),
        "Counterparty and settlement risk are now first-class concerns.",
    ),
    Band(
        CapitalClass.I,
        Decimal("1000000"),
        None,
        "Class I - enterprise scale (above 1000000)",
        Decimal("1.0"),
        16,
        Decimal("1.5"),
        True,
        ("governance", "multi-desk coordination", "regulatory and audit obligations"),
        "Scale multiplies operational risk; a bug costs more here than anywhere.",
    ),
)


def _check_contiguous(bands: tuple[Band, ...]) -> None:
    for previous, current in zip(bands, bands[1:], strict=False):
        if current.lower != previous.upper:
            raise CapitalError(
                f"bands must be contiguous: {previous.letter} ends at {previous.upper}, "
                f"{current.letter} starts after {current.lower}"
            )
    if bands[0].lower != Decimal("0"):
        raise CapitalError("the first band must start above the minimum capital")


_check_contiguous(BANDS)


@dataclass(frozen=True)
class CapitalLevel:
    """A sub-band inside Class A or B, where behaviour changes fastest."""

    code: str
    lower: Decimal
    upper: Decimal
    note: str

    def contains(self, amount: Decimal) -> bool:
        return amount > self.lower and amount <= self.upper


LEVELS: dict[CapitalClass, tuple[CapitalLevel, ...]] = {
    CapitalClass.A: (
        CapitalLevel("A1", Decimal("0"), Decimal("20"), "preserve first: one instrument, one idea"),
        CapitalLevel("A2", Decimal("20"), Decimal("30"), "one idea, evidence before a second"),
        CapitalLevel("A3", Decimal("30"), Decimal("50"), "wider universe, same 0.5% risk per trade"),
    ),
    CapitalClass.B: (
        CapitalLevel("B1", Decimal("50"), Decimal("89"), "cost-driven instrument choice"),
        CapitalLevel("B2", Decimal("89"), Decimal("120"), "two ideas only when uncorrelated"),
    ),
}


@dataclass(frozen=True)
class CapitalPosition:
    band: Band
    level: str | None
    equity: Decimal

    @property
    def risk_budget(self) -> Decimal:
        return self.equity * self.band.risk_per_trade_pct / Decimal("100")

    def as_dict(self) -> dict[str, object]:
        return {
            "equity": str(self.equity),
            "class": self.band.letter.value,
            "level": self.level,
            "risk_budget": str(self.risk_budget),
            "profile": self.band.as_dict(),
        }


def classify(amount: Decimal) -> CapitalPosition:
    """The single class and level for an equity figure. Refuses anything unclassifiable."""
    if not isinstance(amount, Decimal):
        raise CapitalError("capital must be a Decimal, not a float")
    if not amount.is_finite():
        raise CapitalError("capital must be a finite number")
    if amount < MINIMUM_CAPITAL:
        raise CapitalError(f"minimum classifiable capital is {MINIMUM_CAPITAL}")
    for band in BANDS:
        if band.contains(amount):
            level = None
            for candidate in LEVELS.get(band.letter, ()):
                if candidate.contains(amount):
                    level = candidate.code
            return CapitalPosition(band=band, level=level, equity=amount)
    raise CapitalError(f"no band covers {amount}")  # pragma: no cover - last band is unbounded


@dataclass(frozen=True)
class FxRate:
    base: str
    quote: str
    rate: Decimal
    as_of: datetime

    def __post_init__(self) -> None:
        if not self.base.strip() or not self.quote.strip():
            raise CapitalError("an FX rate needs both currencies")
        if self.base.upper() == self.quote.upper():
            raise CapitalError("an FX rate needs two different currencies")
        if not self.rate.is_finite() or self.rate <= 0:
            raise CapitalError("an FX rate must be positive")
        if self.as_of.tzinfo is None:
            raise CapitalError("an FX rate needs a timestamp with a timezone")


def convert(amount: Decimal, rate: FxRate, *, now: datetime, max_age_seconds: int = 300) -> Decimal:
    """Convert across currencies, refusing a rate older than the staleness budget."""
    if not amount.is_finite() or amount < 0:
        raise CapitalError("amount must be a finite non-negative number")
    age = (now - rate.as_of).total_seconds()
    if age > max_age_seconds:
        raise CapitalError(
            f"FX rate {rate.base}/{rate.quote} is {age:.0f}s old, budget is {max_age_seconds}s"
        )
    if age < -60:
        raise CapitalError("FX rate is timestamped in the future")
    return amount * rate.rate


def now_utc() -> datetime:
    return datetime.now(UTC)
