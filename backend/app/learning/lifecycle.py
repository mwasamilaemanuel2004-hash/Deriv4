"""Model lifecycle: the states a model may occupy and what each step requires.

The gap register said the distinctions the directive demands — configured, selected,
trained, evaluated, validated, deployed — were "not represented anywhere". They are
represented here, and each transition carries the evidence it needs. A model cannot
skip a stage, cannot be validated by its own author, and cannot be deployed without
an approval and something to roll back to.

This module holds no database session. It decides; the caller records.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum


class LifecycleError(ValueError):
    """A transition was attempted without the evidence it requires."""


class Stage(StrEnum):
    CONFIGURED = "configured"
    SELECTED = "selected"
    TRAINED = "trained"
    EVALUATED = "evaluated"
    VALIDATED = "validated"
    DEPLOYED = "deployed"
    ROLLED_BACK = "rolled_back"
    REJECTED = "rejected"


_ORDER: tuple[Stage, ...] = (
    Stage.CONFIGURED,
    Stage.SELECTED,
    Stage.TRAINED,
    Stage.EVALUATED,
    Stage.VALIDATED,
    Stage.DEPLOYED,
)


@dataclass(frozen=True)
class Review:
    """An independent check of a candidate."""

    reviewer: str
    author: str
    verdict: str
    notes: str = ""

    def __post_init__(self) -> None:
        if not self.reviewer or not self.author:
            raise LifecycleError("a review names both reviewer and author")
        if self.reviewer.strip().lower() == self.author.strip().lower():
            raise LifecycleError("a model cannot be independently reviewed by its own author")
        if self.verdict not in ("pass", "fail"):
            raise LifecycleError("review verdict must be 'pass' or 'fail'")

    def as_dict(self) -> dict[str, str]:
        return {
            "reviewer": self.reviewer,
            "author": self.author,
            "verdict": self.verdict,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class Approval:
    approver: str
    scope: str
    granted_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def __post_init__(self) -> None:
        if not self.approver or not self.scope:
            raise LifecycleError("an approval names an approver and a scope")

    def as_dict(self) -> dict[str, str]:
        return {"approver": self.approver, "scope": self.scope, "granted_at": self.granted_at}


@dataclass(frozen=True)
class ModelRecord:
    """A candidate model and the evidence collected about it so far."""

    name: str
    division: str
    version: str
    author: str
    stage: Stage = Stage.CONFIGURED
    dataset_version: str | None = None
    artifact_hash: str | None = None
    metrics: dict[str, float] = field(default_factory=dict)
    out_of_sample_metrics: dict[str, float] = field(default_factory=dict)
    review: Review | None = None
    approval: Approval | None = None
    rollback_target: str | None = None
    history: tuple[str, ...] = field(default_factory=tuple)
    rejection_reason: str | None = None

    def __post_init__(self) -> None:
        if not self.name or not self.division or not self.version:
            raise LifecycleError("a model record needs a name, a division and a version")
        if not self.author:
            raise LifecycleError("a model record needs an author")

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "division": self.division,
            "version": self.version,
            "author": self.author,
            "stage": str(self.stage),
            "dataset_version": self.dataset_version,
            "artifact_hash": self.artifact_hash,
            "metrics": dict(self.metrics),
            "out_of_sample_metrics": dict(self.out_of_sample_metrics),
            "review": None if self.review is None else self.review.as_dict(),
            "approval": None if self.approval is None else self.approval.as_dict(),
            "rollback_target": self.rollback_target,
            "rejection_reason": self.rejection_reason,
            "history": list(self.history),
        }


def _log(record: ModelRecord, note: str) -> tuple[str, ...]:
    stamp = datetime.now(UTC).isoformat()
    return (*record.history, f"{stamp} {record.stage} -> {note}")


def select(record: ModelRecord, *, dataset_version: str) -> ModelRecord:
    """CONFIGURED -> SELECTED: a named dataset has been chosen for this candidate."""
    _require(record, Stage.CONFIGURED, "select")
    if not dataset_version.strip():
        raise LifecycleError("selection needs the dataset version it will train on")
    return replace(
        record,
        stage=Stage.SELECTED,
        dataset_version=dataset_version,
        history=_log(record, f"selected on {dataset_version}"),
    )


def record_training(record: ModelRecord, *, artifact_hash: str, metrics: dict[str, float]) -> ModelRecord:
    """SELECTED -> TRAINED: an artifact exists and its training metrics are recorded."""
    _require(record, Stage.SELECTED, "record training")
    if not artifact_hash.strip():
        raise LifecycleError("training must produce an artifact hash")
    if "accuracy" not in metrics:
        raise LifecycleError("training metrics must include accuracy")
    return replace(
        record,
        stage=Stage.TRAINED,
        artifact_hash=artifact_hash,
        metrics=dict(metrics),
        history=_log(record, f"trained artifact {artifact_hash[:12]}"),
    )


def record_evaluation(record: ModelRecord, *, out_of_sample: dict[str, float]) -> ModelRecord:
    """TRAINED -> EVALUATED: out-of-sample rows were scored, and they are named."""
    _require(record, Stage.TRAINED, "record evaluation")
    if "accuracy" not in out_of_sample:
        raise LifecycleError("evaluation must record out-of-sample accuracy")
    if out_of_sample.get("rows", 0) <= 0:
        raise LifecycleError("evaluation must record how many out-of-sample rows were scored")
    if out_of_sample.get("split") != "test":
        raise LifecycleError("evaluation must name the test split; validation rows are not out of sample")
    return replace(
        record,
        stage=Stage.EVALUATED,
        out_of_sample_metrics=dict(out_of_sample),
        history=_log(record, f"evaluated on {int(out_of_sample['rows'])} test rows"),
    )


def validate(record: ModelRecord, review: Review, *, regression_gate_passed: bool) -> ModelRecord:
    """EVALUATED -> VALIDATED: an independent reviewer passed it and regression held."""
    _require(record, Stage.EVALUATED, "validate")
    if review.verdict != "pass":
        raise LifecycleError("a failed review cannot validate a model")
    if review.author.strip().lower() != record.author.strip().lower():
        raise LifecycleError("the review names a different author than the record")
    if not regression_gate_passed:
        raise LifecycleError("validation requires the regression gate to pass")
    return replace(
        record,
        stage=Stage.VALIDATED,
        review=review,
        history=_log(record, f"validated by {review.reviewer}"),
    )


def deploy(record: ModelRecord, approval: Approval, *, rollback_target: str) -> ModelRecord:
    """VALIDATED -> DEPLOYED: explicit approval and something to roll back to."""
    _require(record, Stage.VALIDATED, "deploy")
    if not rollback_target.strip():
        raise LifecycleError("deployment needs a rollback target")
    if approval.scope.strip().lower() not in ("deploy", "deployment"):
        raise LifecycleError("the approval scope must be 'deploy'")
    if approval.approver.strip().lower() == record.author.strip().lower():
        raise LifecycleError("the author cannot approve their own deployment")
    return replace(
        record,
        stage=Stage.DEPLOYED,
        approval=approval,
        rollback_target=rollback_target,
        history=_log(record, f"deployed by {approval.approver}, rollback {rollback_target}"),
    )


def roll_back(record: ModelRecord, *, reason: str, actor: str) -> ModelRecord:
    """DEPLOYED -> ROLLED_BACK: a deployment is withdrawn for a stated reason."""
    _require(record, Stage.DEPLOYED, "roll back")
    if not reason.strip():
        raise LifecycleError("a rollback needs a reason")
    if not actor.strip():
        raise LifecycleError("a rollback names who performed it")
    return replace(
        record,
        stage=Stage.ROLLED_BACK,
        history=_log(record, f"rolled back by {actor}: {reason}"),
    )


def reject(record: ModelRecord, *, reason: str) -> ModelRecord:
    """Any pre-deployment stage -> REJECTED: the candidate is not pursued."""
    if record.stage in (Stage.DEPLOYED, Stage.ROLLED_BACK):
        raise LifecycleError("a deployed model is withdrawn by rolling back, not by rejecting it")
    if record.stage is Stage.REJECTED:
        raise LifecycleError("the model is already rejected")
    if not reason.strip():
        raise LifecycleError("rejection needs a reason")
    return replace(
        record,
        stage=Stage.REJECTED,
        rejection_reason=reason,
        history=_log(record, f"rejected: {reason}"),
    )


def next_stage(stage: Stage) -> Stage | None:
    """The only forward transition available from ``stage``, if any."""
    if stage in _ORDER:
        index = _ORDER.index(stage)
        return _ORDER[index + 1] if index + 1 < len(_ORDER) else None
    return None


def _require(record: ModelRecord, expected: Stage, action: str) -> None:
    if record.stage is not expected:
        raise LifecycleError(
            f"cannot {action} a model in stage {record.stage}; it must be {expected} "
            f"(next legal stage is {next_stage(record.stage)})"
        )
