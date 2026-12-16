"""Capital tiers.

A tier describes the constraints a small account imposes — instrument
minimums, spread and fees against a tiny risk budget — not a promised return.
Nothing here predicts profit.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


class CapitalTier(StrEnum):
    MICRO = "tier_a_micro"
    SMALL = "tier_b_small"
    DEVELOPING = "tier_c_developing"
    EXTENDED = "tier_d_extended"


@dataclass(frozen=True)
class TierProfile:
    tier: CapitalTier
    label: str
    lower: Decimal
    upper: Decimal | None
    focus: tuple[str, ...]
    caution: str


TIER_PROFILES: tuple[TierProfile, ...] = (
    TierProfile(
        tier=CapitalTier.MICRO,
        label="Tier A — micro capital (1–10)",
        lower=Decimal("1"),
        upper=Decimal("10"),
        focus=(
            "capital preservation",
            "instrument minimums versus the risk budget",
            "spread and fee drag per trade",
            "demo and paper testing before any live stake",
        ),
        caution=(
            "At this size a single spread can exceed a 1% risk budget. Many instruments "
            "are unsuitable regardless of the strategy."
        ),
    ),
    TierProfile(
        tier=CapitalTier.SMALL,
        label="Tier B — small capital (10–50)",
        lower=Decimal("10"),
        upper=Decimal("50"),
        focus=(
            "controlled position sizing",
            "few instruments, chosen for cost rather than excitement",
            "short and medium horizon planning",
            "concentration limits",
        ),
        caution="Diversification is not available at this size; treat it as single-idea risk.",
    ),
    TierProfile(
        tier=CapitalTier.DEVELOPING,
        label="Tier C — developing capital (50–100)",
        lower=Decimal("50"),
        upper=Decimal("100"),
        focus=(
            "strategy comparison where instrument minimums allow",
            "portfolio allocation research",
            "drawdown management",
        ),
        caution="Two correlated positions can still be one position in disguise.",
    ),
    TierProfile(
        tier=CapitalTier.EXTENDED,
        label="Tier D — extended capital (above 100)",
        lower=Decimal("100"),
        upper=None,
        focus=(
            "portfolio allocation",
            "multi-market research",
            "hedging where the instrument allows it",
            "longer-horizon planning",
        ),
        caution="Size does not remove risk; it changes which risks are affordable to measure.",
    ),
)


def profile_for(tier: CapitalTier) -> TierProfile:
    return next(profile for profile in TIER_PROFILES if profile.tier is tier)


def classify(amount: Decimal) -> CapitalTier:
    """The tier a balance falls in. No upper bound exists on purpose."""

    if amount <= 0:
        raise ValueError("capital must be positive")
    for profile in TIER_PROFILES:
        if profile.upper is None or amount <= profile.upper:
            return profile.tier
    return CapitalTier.EXTENDED  # pragma: no cover - the last profile is unbounded
