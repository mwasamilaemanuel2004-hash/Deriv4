"""Skills people teach, held to the same gate as everything else.

A trading course, a forum post, a video, a book: each of them proposes a rule. This module
is where such a proposal enters the system. It does not matter who taught it. It enters as
``UNVALIDATED``, it is compiled into a rule the engine already understands, and it is run
through the same walk-forward gates as a rule written here. Only a claim that survives
becomes ``VALIDATED``, and only a validated claim can be activated.

What this deliberately does not do:

* it does not scrape a video platform or a course site — there is no legal or reliable
  way to turn a video into a rule, so a human transcribes the rule and names the source;
* it does not accept a claim because it is popular, well produced, or repeated often;
* it does not activate a rejected claim, and there is no override argument to try.

The point is that "everyone teaches it" and "it survives out-of-sample" are different
claims, and only the second one is allowed to move money.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from app.research.backtest import ProofReport, ValidationPolicy, evaluate
from app.research.series import PriceSeries
from app.research.strategies import FAMILIES, StrategyError, StrategySpec


class ClaimError(ValueError):
    """The claim cannot be compiled or is not allowed to advance."""


class ClaimState(StrEnum):
    UNVALIDATED = "UNVALIDATED"
    VALIDATED = "VALIDATED"
    REJECTED = "REJECTED"
    ACTIVATED = "ACTIVATED"


@dataclass(frozen=True)
class Claim:
    """One rule as somebody teaches it.

    ``taught_by`` is a free-text attribution. It is recorded so a reader can go and check
    the source, not because the source carries any weight in the verdict.
    """

    claim_id: str
    name: str
    taught_by: str
    market: str
    family: str
    params: dict[str, float] = field(default_factory=dict)
    allow_short: bool = True
    notes: str = ""

    def __post_init__(self) -> None:
        if not self.claim_id or len(self.claim_id) > 64:
            raise ClaimError("claim_id must be 1-64 characters")
        if self.family not in FAMILIES:
            raise ClaimError(f"unknown strategy family: {self.family}")
        if not self.name.strip():
            raise ClaimError("a claim needs a name")
        if not self.taught_by.strip():
            raise ClaimError("a claim needs the source it was taught from")

    def spec(self) -> StrategySpec:
        """Compile the claim into the engine's own specification."""
        try:
            spec = StrategySpec(
                key=self.claim_id,
                family=self.family,
                params=dict(self.params),
                allow_short=self.allow_short,
            )
            spec.resolved()  # reject unknown or impossible parameters now, not mid-backtest
        except StrategyError as error:
            raise ClaimError(f"{self.claim_id}: {error}") from error
        return spec

    def as_dict(self) -> dict[str, object]:
        return {
            "claim_id": self.claim_id,
            "name": self.name,
            "taught_by": self.taught_by,
            "market": self.market,
            "family": self.family,
            "params": dict(sorted(self.params.items())),
            "allow_short": self.allow_short,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class ClaimVerdict:
    claim: Claim
    state: ClaimState
    status: str
    sample_size: int
    out_of_sample: dict[str, float | int | None]
    reasons: tuple[str, ...]
    report: ProofReport | None = None
    decided_at: datetime | None = None

    @property
    def activatable(self) -> bool:
        return self.state in (ClaimState.VALIDATED, ClaimState.ACTIVATED)

    def as_dict(self) -> dict[str, object]:
        return {
            "claim": self.claim.as_dict(),
            "state": self.state.value,
            "status": self.status,
            "sample_size": self.sample_size,
            "out_of_sample": dict(self.out_of_sample),
            "reasons": list(self.reasons),
            "activatable": self.activatable,
            "decided_at": None if self.decided_at is None else self.decided_at.isoformat(),
        }


#: Rules that are taught widely enough that they are worth checking first. Each entry is
#: a rule, not an endorsement: they are here so the platform can say, with numbers, which
#: of them survive on a given market instead of repeating what a course claims.
COMMON_CLAIMS: tuple[Claim, ...] = (
    Claim(
        claim_id="taught.ma-cross-50-200",
        name="Golden cross: buy when the 50-period average crosses above the 200-period",
        taught_by="widely taught in technical-analysis curricula; no single originator",
        market="any",
        family="trend",
        params={"fast": 50, "slow": 200},
        notes="The daily-chart version of the rule is the one usually shown in courses.",
    ),
    Claim(
        claim_id="taught.ma-cross-9-21",
        name="Fast/slow average crossover on short timeframes",
        taught_by="widely taught in short-term trading courses",
        market="any",
        family="trend",
        params={"fast": 9, "slow": 21},
    ),
    Claim(
        claim_id="taught.breakout-20",
        name="Buy a break of the 20-period high, exit on the 10-period low",
        taught_by="Donchian channel breakout, popularised by trend-following literature",
        market="any",
        family="breakout",
        params={"lookback": 20, "exit_lookback": 10},
    ),
    Claim(
        claim_id="taught.mean-reversion-20",
        name="Buy two standard deviations below the 20-period mean, exit at half a deviation",
        taught_by="widely taught in statistical mean-reversion material",
        market="range-bound",
        family="mean_reversion",
        params={"lookback": 20, "entry_z": 2.0, "exit_z": 0.5},
    ),
    Claim(
        claim_id="taught.momentum-12",
        name="Buy when the last 12 periods are up, sell when they are down",
        taught_by="time-series momentum literature and its popular retellings",
        market="trending",
        family="momentum",
        params={"lookback": 12, "threshold": 0.0},
    ),
)


def claim(claim_id: str) -> Claim | None:
    for entry in COMMON_CLAIMS:
        if entry.claim_id == claim_id:
            return entry
    return None


def validate_claim(
    entry: Claim,
    series: PriceSeries,
    *,
    policy: ValidationPolicy | None = None,
    costs=None,
    bars_per_year: float = 252.0,
    now: datetime | None = None,
) -> ClaimVerdict:
    """Run the claim through the same gates as any other rule."""
    spec = entry.spec()
    report = evaluate(
        series,
        spec,
        costs=costs,
        policy=policy,
        bars_per_year=bars_per_year,
    )
    state = ClaimState.VALIDATED if report.status == "validated" else ClaimState.REJECTED
    reasons = report.reasons or (() if state is ClaimState.VALIDATED else (f"status was {report.status}",))
    return ClaimVerdict(
        claim=entry,
        state=state,
        status=str(report.status),
        sample_size=report.sample_size,
        out_of_sample=report.out_of_sample,
        reasons=tuple(reasons),
        report=report,
        decided_at=now or datetime.now(UTC),
    )


def validate_all(
    series: PriceSeries,
    *,
    claims: tuple[Claim, ...] = COMMON_CLAIMS,
    policy: ValidationPolicy | None = None,
    costs=None,
    bars_per_year: float = 252.0,
    now: datetime | None = None,
) -> tuple[ClaimVerdict, ...]:
    """Validate a set of claims on one series, keeping every verdict."""
    return tuple(
        validate_claim(
            entry,
            series,
            policy=policy,
            costs=costs,
            bars_per_year=bars_per_year,
            now=now,
        )
        for entry in claims
    )


def activate(verdict: ClaimVerdict) -> StrategySpec:
    """Hand a validated claim to the strategy layer, or refuse with the reason."""
    if not verdict.activatable:
        detail = "; ".join(verdict.reasons) or verdict.status
        raise ClaimError(
            f"{verdict.claim.claim_id} cannot be activated: it is {verdict.state.value} ({detail})"
        )
    return verdict.claim.spec()
