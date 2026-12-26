"""Hypothesis-driven research: register the claim, then try to break it.

The difference between a trading bot and a research platform is not the number of
indicators. It is whether an idea must survive falsification before it earns capital. This
module is that gate.

The lifecycle:

``PROPOSED`` -> an idea with a prediction and a falsification condition, registered before
the experiment. Registering first is the point: a hypothesis written after the result is a
description of the result.

``TESTED`` -> evidence has been recorded. Evidence must state its dataset hash, whether the
period was out of sample, whether costs were included, how many trials produced the best
result, and the net metrics.

``SUPPORTED`` / ``REJECTED`` / ``INCONCLUSIVE`` -> decided by rules, not by whoever is
presenting. A single dataset can never produce ``SUPPORTED``: an edge that exists in one
sample and nowhere else is a sample, not an edge.

What this does not do: it does not run the backtest, compute the Sharpe ratio, or decide
that a strategy is good. It records what was run and refuses a conclusion the evidence does
not support. ``app/quant/overfitting.py`` computes the deflated figures; this module
requires them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

MIN_TRADES = 100
MIN_DEFLATED_PROBABILITY = 0.95
MAX_PBO = 0.5
MIN_DATASET_HASH = 8


class ResearchError(ValueError):
    """The hypothesis or evidence cannot exist as described."""


class HypothesisState(StrEnum):
    PROPOSED = "proposed"
    TESTED = "tested"
    SUPPORTED = "supported"
    REJECTED = "rejected"
    INCONCLUSIVE = "inconclusive"
    RETIRED = "retired"


@dataclass(frozen=True)
class Hypothesis:
    """A falsifiable claim, registered before its experiment."""

    hypothesis_id: str
    statement: str
    prediction: str
    falsification: str
    method: str
    market: str
    dataset_hash: str
    registered_at: datetime
    registered_by: str = ""
    notes: str = ""

    def __post_init__(self) -> None:
        if not self.hypothesis_id.strip() or len(self.hypothesis_id) > 64:
            raise ResearchError("hypothesis_id must be 1-64 characters")
        for name, value in (
            ("statement", self.statement),
            ("prediction", self.prediction),
            ("falsification", self.falsification),
            ("method", self.method),
            ("market", self.market),
        ):
            if not value.strip():
                raise ResearchError(f"a hypothesis needs a {name}")
        if len(self.dataset_hash) < MIN_DATASET_HASH:
            raise ResearchError(
                "a hypothesis needs the dataset hash it was registered against, "
                "so the same data can be found again"
            )
        if self.registered_at.tzinfo is None:
            raise ResearchError("registered_at must carry a timezone")

    def as_dict(self) -> dict[str, object]:
        return {
            "hypothesis_id": self.hypothesis_id,
            "statement": self.statement,
            "prediction": self.prediction,
            "falsification": self.falsification,
            "method": self.method,
            "market": self.market,
            "dataset_hash": self.dataset_hash,
            "registered_at": self.registered_at.astimezone(UTC).isoformat(),
            "registered_by": self.registered_by,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class Evidence:
    """One experiment, stated in the units the decision uses: net, out of sample, counted."""

    hypothesis_id: str
    run_id: str
    tested_at: datetime
    period: str
    dataset_hash: str
    trials: int
    out_of_sample: bool
    costs_included: bool
    trades: int
    net_sharpe: float
    gross_sharpe: float = 0.0
    deflated_sharpe_probability: float = 0.0
    pbo: float = 1.0
    max_drawdown: float = 0.0
    cost_bps_per_trade: float = 0.0

    def __post_init__(self) -> None:
        if not self.run_id.strip():
            raise ResearchError("evidence needs a run id")
        if self.tested_at.tzinfo is None:
            raise ResearchError("tested_at must carry a timezone")
        if self.trials < 0 or self.trades < 0:
            raise ResearchError("trials and trades cannot be negative")
        if len(self.dataset_hash) < MIN_DATASET_HASH:
            raise ResearchError("evidence must name the dataset hash it was produced from")
        if not 0.0 <= self.deflated_sharpe_probability <= 1.0:
            raise ResearchError("deflated_sharpe_probability is a probability, between 0 and 1")
        if not 0.0 <= self.pbo <= 1.0:
            raise ResearchError("pbo is a probability, between 0 and 1")
        if self.max_drawdown < 0.0:
            raise ResearchError("max_drawdown is a positive fraction")

    def as_dict(self) -> dict[str, object]:
        return {
            "hypothesis_id": self.hypothesis_id,
            "run_id": self.run_id,
            "tested_at": self.tested_at.astimezone(UTC).isoformat(),
            "period": self.period,
            "dataset_hash": self.dataset_hash,
            "trials": self.trials,
            "out_of_sample": self.out_of_sample,
            "costs_included": self.costs_included,
            "trades": self.trades,
            "net_sharpe": round(self.net_sharpe, 6),
            "gross_sharpe": round(self.gross_sharpe, 6),
            "deflated_sharpe_probability": round(self.deflated_sharpe_probability, 6),
            "pbo": round(self.pbo, 6),
            "max_drawdown": round(self.max_drawdown, 6),
            "cost_bps_per_trade": round(self.cost_bps_per_trade, 6),
        }


@dataclass(frozen=True)
class Decision:
    hypothesis_id: str
    state: HypothesisState
    reasons: tuple[str, ...]
    evidence_count: int
    independent_datasets: int
    decided_at: datetime

    @property
    def may_advance(self) -> bool:
        """Only a supported hypothesis may move to strategy construction."""
        return self.state is HypothesisState.SUPPORTED

    def as_dict(self) -> dict[str, object]:
        return {
            "hypothesis_id": self.hypothesis_id,
            "state": self.state.value,
            "may_advance": self.may_advance,
            "reasons": list(self.reasons),
            "evidence_count": self.evidence_count,
            "independent_datasets": self.independent_datasets,
            "decided_at": self.decided_at.astimezone(UTC).isoformat(),
            "note": (
                "advancing means an experiment, not capital: promotion still requires the "
                "acceptance ladder and Hard Risk"
            ),
        }


@dataclass
class HypothesisBook:
    """Registered hypotheses. Append-only ids; a hypothesis is never rewritten."""

    hypotheses: dict[str, Hypothesis] = field(default_factory=dict)

    def register(self, hypothesis: Hypothesis) -> Hypothesis:
        if hypothesis.hypothesis_id in self.hypotheses:
            raise ResearchError(f"{hypothesis.hypothesis_id} is already registered")
        self.hypotheses[hypothesis.hypothesis_id] = hypothesis
        return hypothesis

    def get(self, hypothesis_id: str) -> Hypothesis:
        try:
            return self.hypotheses[hypothesis_id]
        except KeyError as error:
            raise ResearchError(f"unknown hypothesis: {hypothesis_id}") from error

    def ids(self) -> tuple[str, ...]:
        return tuple(sorted(self.hypotheses))


@dataclass
class ExperimentLog:
    """Every experiment, with duplicate run ids refused."""

    evidence: list[Evidence] = field(default_factory=list)

    def record(self, evidence: Evidence, *, book: HypothesisBook) -> Evidence:
        book.get(evidence.hypothesis_id)
        if any(existing.run_id == evidence.run_id for existing in self.evidence):
            raise ResearchError(f"run {evidence.run_id} has already been recorded")
        self.evidence.append(evidence)
        return evidence

    def history(self, hypothesis_id: str) -> list[Evidence]:
        return [item for item in self.evidence if item.hypothesis_id == hypothesis_id]


def evaluate(
    hypothesis: Hypothesis,
    evidence: list[Evidence],
    *,
    now: datetime | None = None,
) -> Decision:
    """Decide from the evidence, listing every reason the decision could not be stronger."""
    decided_at = now or datetime.now(UTC)
    reasons: list[str] = []

    relevant = [item for item in evidence if item.hypothesis_id == hypothesis.hypothesis_id]
    if not relevant:
        return Decision(
            hypothesis.hypothesis_id,
            HypothesisState.INCONCLUSIVE,
            ("NO_EVIDENCE",),
            0,
            0,
            decided_at,
        )

    usable: list[Evidence] = []
    for item in relevant:
        item_reasons: list[str] = []
        if not item.out_of_sample:
            item_reasons.append("IN_SAMPLE_ONLY")
        if not item.costs_included:
            item_reasons.append("COSTS_NOT_INCLUDED")
        if item.trials < 1:
            item_reasons.append("TRIALS_UNDECLARED")
        if item.trades < MIN_TRADES:
            item_reasons.append("INSUFFICIENT_TRADES")
        if item_reasons:
            reasons.extend(f"{item.run_id}:{reason}" for reason in item_reasons)
        else:
            usable.append(item)

    if not usable:
        return Decision(
            hypothesis.hypothesis_id,
            HypothesisState.INCONCLUSIVE,
            tuple(dict.fromkeys(reasons)),
            len(relevant),
            0,
            decided_at,
        )

    failures: list[str] = []
    for item in usable:
        if item.net_sharpe <= 0.0:
            failures.append(f"{item.run_id}:NET_EDGE_NON_POSITIVE")
        if item.pbo > MAX_PBO:
            failures.append(f"{item.run_id}:OVERFIT_PBO")
        if item.deflated_sharpe_probability < MIN_DEFLATED_PROBABILITY:
            failures.append(f"{item.run_id}:NOT_DEFLATED")
        if item.net_sharpe > item.gross_sharpe and item.gross_sharpe > 0.0:
            failures.append(f"{item.run_id}:NET_EXCEEDS_GROSS")
    if failures:
        return Decision(
            hypothesis.hypothesis_id,
            HypothesisState.REJECTED,
            tuple(dict.fromkeys(failures)),
            len(relevant),
            len({item.dataset_hash for item in usable}),
            decided_at,
        )

    datasets = {item.dataset_hash for item in usable}
    if len(datasets) < 2:
        return Decision(
            hypothesis.hypothesis_id,
            HypothesisState.INCONCLUSIVE,
            ("SINGLE_DATASET",),
            len(relevant),
            len(datasets),
            decided_at,
        )
    return Decision(
        hypothesis.hypothesis_id,
        HypothesisState.SUPPORTED,
        ("OOS_AND_COSTS_AND_DEFLATED_ACROSS_TWO_DATASETS",),
        len(relevant),
        len(datasets),
        decided_at,
    )


def full_report(
    book: HypothesisBook, log: ExperimentLog, hypothesis_id: str, *, now: datetime | None = None
) -> dict[str, object]:
    """Hypothesis, its experiments and the decision, in one reviewable payload."""
    hypothesis = book.get(hypothesis_id)
    decision = evaluate(hypothesis, log.history(hypothesis_id), now=now)
    return {
        "hypothesis": hypothesis.as_dict(),
        "evidence": [item.as_dict() for item in log.history(hypothesis_id)],
        "decision": decision.as_dict(),
    }
