"""Deriv contract probabilities and expected value, measured rather than assumed.

Deriv's digit contracts have exact probabilities *if* the last digit is uniform. The
claim "uniform" is testable, so this module tests it on the ticks actually received and
reports the measurement with its sample size. A contract is called favourable only when
the measured probability beats the break-even probability implied by the live payout, on
a sample of at least 30 observations.

Two numbers are never conflated:

* **break-even probability** — ``stake / payout``, which the quote fixes;
* **measured probability** — from the tick sample, which the market fixes.

Expected value per unit staked is ``p * payout / stake - 1``. With no quote there is no
payout, so there is no EV, and the answer says ``quote_required`` rather than guessing.

Nothing here places a trade. It answers "is this contract priced in our favour, and how
confident are we", and refuses to answer when the sample is too small.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

MIN_SAMPLE = 30

#: Bonferroni-corrected two-sided threshold for ten digit buckets at alpha 0.05.
#: ``z`` must exceed this before a digit bias is reported at all.
BIAS_Z_THRESHOLD = 2.81

ContractKind = Literal[
    "DIGIT_MATCHES",
    "DIGIT_DIFFERS",
    "DIGIT_OVER",
    "DIGIT_UNDER",
    "DIGIT_EVEN",
    "DIGIT_ODD",
    "RISE",
    "FALL",
]


class ContractError(ValueError):
    """The contract cannot be evaluated as asked."""


@dataclass(frozen=True)
class DigitSample:
    digits: tuple[int, ...]

    @property
    def n(self) -> int:
        return len(self.digits)

    def counts(self) -> dict[int, int]:
        counts = dict.fromkeys(range(10), 0)
        for digit in self.digits:
            counts[digit] += 1
        return counts

    def frequency(self, digit: int) -> float:
        if not 0 <= digit <= 9:
            raise ContractError(f"a digit is 0 to 9, got {digit}")
        return self.counts()[digit] / self.n if self.n else 0.0

    def chi_square(self) -> float:
        """Chi-square statistic against a uniform distribution over ten digits."""
        if not self.n:
            return 0.0
        expected = self.n / 10
        return sum((count - expected) ** 2 / expected for count in self.counts().values())

    def worst_z(self) -> tuple[int, float]:
        """The digit furthest from uniform, and its z score."""
        if not self.n:
            return 0, 0.0
        p = 0.1
        sigma = math.sqrt(self.n * p * (1 - p))
        if sigma == 0:
            return 0, 0.0
        counts = self.counts()
        digit = max(counts, key=lambda key: abs(counts[key] - self.n * p))
        return digit, (counts[digit] - self.n * p) / sigma

    def bias_report(self) -> dict[str, object]:
        digit, z = self.worst_z()
        return {
            "n": self.n,
            "chi_square": round(self.chi_square(), 4),
            "worst_digit": digit,
            "worst_z": round(z, 4),
            "threshold_z": BIAS_Z_THRESHOLD,
            "bias_detected": abs(z) > BIAS_Z_THRESHOLD,
            "verdict": (
                "a digit bias is reported"
                if abs(z) > BIAS_Z_THRESHOLD
                else "no digit bias survives the Bonferroni threshold"
            ),
            "note": (
                "Ten digits are tested at once, so a single |z| above 2.81 is required "
                "before any bias is reported."
            ),
        }


def digits_from_ticks(ticks: list[float], *, decimals: int = 2) -> DigitSample:
    """The last quoted digit of each tick.

    ``decimals`` is the instrument's quote precision. It is a parameter because the same
    price printed with two or five decimals has a different last digit, and guessing it
    would silently change every probability downstream.
    """
    if decimals < 0:
        raise ContractError("decimals must be zero or more")
    scale = 10**decimals
    digits: list[int] = []
    for tick in ticks:
        scaled = int(round(tick * scale))
        digits.append(abs(scaled) % 10)
    return DigitSample(tuple(digits))


def exact_probability(kind: ContractKind, *, digit: int = 0, barrier: int = 5) -> float:
    """The probability the contract has **if** digits are uniform."""
    if kind == "DIGIT_MATCHES":
        return 0.1
    if kind == "DIGIT_DIFFERS":
        return 0.9
    if kind == "DIGIT_OVER":
        return max(0.0, (9 - barrier) / 10)
    if kind == "DIGIT_UNDER":
        return max(0.0, barrier / 10)
    if kind in ("DIGIT_EVEN", "DIGIT_ODD"):
        return 0.5
    if kind in ("RISE", "FALL"):
        return 0.5
    raise ContractError(f"unknown contract kind {kind!r}")


def measured_probability(
    kind: ContractKind,
    sample: DigitSample,
    *,
    digit: int = 0,
    barrier: int = 5,
) -> float:
    """The probability measured from the sample, using the contract's own definition."""
    if kind == "DIGIT_MATCHES":
        return sample.frequency(digit)
    if kind == "DIGIT_DIFFERS":
        return 1.0 - sample.frequency(digit)
    if kind == "DIGIT_OVER":
        return sum(sample.frequency(value) for value in range(barrier + 1, 10))
    if kind == "DIGIT_UNDER":
        return sum(sample.frequency(value) for value in range(0, barrier))
    if kind == "DIGIT_EVEN":
        return sum(sample.frequency(value) for value in range(0, 10, 2))
    if kind == "DIGIT_ODD":
        return sum(sample.frequency(value) for value in range(1, 10, 2))
    raise ContractError(f"{kind} needs a price sample, not a digit sample")


def rise_fall_probability(
    prices: list[float], *, direction: Literal["RISE", "FALL"], allow_equals: bool = False
) -> float:
    """Share of steps that moved in ``direction``.

    A tie is a loss unless ``allow_equals`` is set, which is how Deriv prices the
    contract. Ties are therefore removed from the winning numerator and kept in the
    denominator when ``allow_equals`` is false.
    """
    steps = list(zip(prices, prices[1:], strict=False))
    if not steps:
        raise ContractError("a rise/fall probability needs at least two prices")
    wins = sum(1 for a, b in steps if (b > a if direction == "RISE" else b < a))
    ties = sum(1 for a, b in steps if a == b)
    if allow_equals:
        return (wins + ties) / len(steps)
    return wins / len(steps)


@dataclass(frozen=True)
class ContractVerdict:
    kind: ContractKind
    probability: float
    exact_probability: float
    n: int
    payout: float | None
    stake: float | None
    breakeven_probability: float | None
    expected_value: float | None
    edge: float | None
    status: Literal["favourable", "unfavourable", "quote_required", "insufficient_sample"]
    reason: str

    def as_dict(self) -> dict[str, object]:
        return {
            "contract": self.kind,
            "measured_probability": round(self.probability, 6),
            "uniform_probability": round(self.exact_probability, 6),
            "sample_size": self.n,
            "payout": self.payout,
            "stake": self.stake,
            "breakeven_probability": (
                None if self.breakeven_probability is None else round(self.breakeven_probability, 6)
            ),
            "expected_value": None if self.expected_value is None else round(self.expected_value, 6),
            "edge": None if self.edge is None else round(self.edge, 6),
            "status": self.status,
            "reason": self.reason,
        }


def evaluate_contract(
    kind: ContractKind,
    *,
    probability: float,
    exact: float,
    n: int,
    payout: float | None = None,
    stake: float | None = None,
) -> ContractVerdict:
    """Compare the measured probability with the break-even the quote implies.

    The payout is only knowable from a live quote, so without one the verdict is
    ``quote_required``. That is not a failure: it is the honest state of a contract whose
    price has not been requested.
    """
    if not 0.0 <= probability <= 1.0:
        raise ContractError("a probability is between 0 and 1")
    if n < MIN_SAMPLE:
        return ContractVerdict(
            kind=kind,
            probability=probability,
            exact_probability=exact,
            n=n,
            payout=payout,
            stake=stake,
            breakeven_probability=None,
            expected_value=None,
            edge=None,
            status="insufficient_sample",
            reason=f"{n} observations is below the {MIN_SAMPLE} needed to judge a probability",
        )
    if payout is None or stake is None or stake <= 0 or payout <= 0:
        return ContractVerdict(
            kind=kind,
            probability=probability,
            exact_probability=exact,
            n=n,
            payout=payout,
            stake=stake,
            breakeven_probability=None,
            expected_value=None,
            edge=None,
            status="quote_required",
            reason="expected value needs a live payout quote; none was supplied",
        )
    breakeven = stake / payout
    expected_value = probability * payout - stake
    edge = probability - breakeven
    favourable = expected_value > 0
    return ContractVerdict(
        kind=kind,
        probability=probability,
        exact_probability=exact,
        n=n,
        payout=payout,
        stake=stake,
        breakeven_probability=breakeven,
        expected_value=expected_value,
        edge=edge,
        status="favourable" if favourable else "unfavourable",
        reason=(
            f"measured {probability:.4f} against a break-even of {breakeven:.4f} "
            f"(payout {payout:.2f} on a stake of {stake:.2f})"
        ),
    )


def digit_table(
    sample: DigitSample,
    *,
    digit: int = 0,
    barrier: int = 5,
    payout: float | None = None,
    stake: float | None = None,
) -> list[ContractVerdict]:
    """Every digit contract, measured on the same sample, so they can be compared."""
    rows: list[ContractVerdict] = []
    for kind in ("DIGIT_MATCHES", "DIGIT_DIFFERS", "DIGIT_OVER", "DIGIT_UNDER", "DIGIT_EVEN", "DIGIT_ODD"):
        rows.append(
            evaluate_contract(
                kind,  # type: ignore[arg-type]
                probability=measured_probability(kind, sample, digit=digit, barrier=barrier),  # type: ignore[arg-type]
                exact=exact_probability(kind, digit=digit, barrier=barrier),  # type: ignore[arg-type]
                n=sample.n,
                payout=payout,
                stake=stake,
            )
        )
    return rows
