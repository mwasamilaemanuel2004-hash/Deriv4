"""One small, deterministic trainer.

Logistic regression fitted by full-batch gradient descent. It is deliberately
simple: the point is to have a model whose training is reproducible, whose scaler is
fitted on training rows only, and whose out-of-sample score is honest. A larger
model would change the numbers, not the governance around them.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field, replace

from app.learning.features import FEATURE_NAMES, FeatureRow


class TrainingError(ValueError):
    """The rows cannot support training."""


@dataclass(frozen=True)
class Hyperparameters:
    learning_rate: float = 0.15
    iterations: int = 600
    l2: float = 0.001

    def __post_init__(self) -> None:
        if self.learning_rate <= 0:
            raise TrainingError("learning_rate must be positive")
        if self.iterations < 1:
            raise TrainingError("iterations must be at least 1")
        if self.l2 < 0:
            raise TrainingError("l2 cannot be negative")

    def as_dict(self) -> dict[str, float]:
        return {"learning_rate": self.learning_rate, "iterations": self.iterations, "l2": self.l2}


@dataclass(frozen=True)
class Metrics:
    rows: int
    accuracy: float
    log_loss: float
    base_rate: float

    def as_dict(self) -> dict[str, float]:
        return {
            "rows": self.rows,
            "accuracy": self.accuracy,
            "log_loss": self.log_loss,
            "base_rate": self.base_rate,
        }


@dataclass(frozen=True)
class TrainedModel:
    name: str
    division: str
    version: str
    weights: tuple[float, ...]
    bias: float
    means: tuple[float, ...]
    deviations: tuple[float, ...]
    hyperparameters: Hyperparameters
    train_metrics: Metrics
    validation_metrics: Metrics
    dataset_version: str
    train_rows: int
    validation_rows: int
    feature_names: tuple[str, ...] = FEATURE_NAMES

    def score(self, values: tuple[float, ...]) -> float:
        """Probability that the label is 1."""
        total = self.bias
        for weight, value, mean, deviation in zip(
            self.weights, values, self.means, self.deviations, strict=True
        ):
            total += weight * ((value - mean) / deviation)
        return 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, total))))

    def predict(self, values: tuple[float, ...]) -> int:
        return int(self.score(values) >= 0.5)

    def content_hash(self) -> str:
        payload = {
            "name": self.name,
            "division": self.division,
            "version": self.version,
            "weights": [repr(value) for value in self.weights],
            "bias": repr(self.bias),
            "means": [repr(value) for value in self.means],
            "deviations": [repr(value) for value in self.deviations],
            "hyperparameters": self.hyperparameters.as_dict(),
            "dataset_version": self.dataset_version,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "division": self.division,
            "version": self.version,
            "feature_names": list(self.feature_names),
            "weights": list(self.weights),
            "bias": self.bias,
            "hyperparameters": self.hyperparameters.as_dict(),
            "train_metrics": self.train_metrics.as_dict(),
            "validation_metrics": self.validation_metrics.as_dict(),
            "train_rows": self.train_rows,
            "validation_rows": self.validation_rows,
            "dataset_version": self.dataset_version,
            "artifact_hash": self.content_hash(),
        }


@dataclass(frozen=True)
class _Scaler:
    means: tuple[float, ...]
    deviations: tuple[float, ...] = field(default_factory=tuple)


def _labelled(rows: tuple[FeatureRow, ...], name: str) -> list[FeatureRow]:
    kept = [row for row in rows if row.label is not None]
    if not kept:
        raise TrainingError(f"{name} has no labelled rows")
    return kept


def _scaler(rows: list[FeatureRow]) -> _Scaler:
    width = len(rows[0].values)
    means = tuple(sum(row.values[column] for row in rows) / len(rows) for column in range(width))
    deviations = tuple(
        max(
            1e-12,
            math.sqrt(sum((row.values[column] - means[column]) ** 2 for row in rows) / len(rows)),
        )
        for column in range(width)
    )
    return _Scaler(means=means, deviations=deviations)


def _metrics(model: TrainedModel, rows: list[FeatureRow]) -> Metrics:
    correct = 0
    loss = 0.0
    positives = 0
    for row in rows:
        probability = model.score(row.values)
        predicted = int(probability >= 0.5)
        assert row.label is not None
        correct += int(predicted == row.label)
        positives += row.label
        clipped = min(1.0 - 1e-12, max(1e-12, probability))
        loss -= row.label * math.log(clipped) + (1 - row.label) * math.log(1.0 - clipped)
    return Metrics(
        rows=len(rows),
        accuracy=correct / len(rows),
        log_loss=loss / len(rows),
        base_rate=positives / len(rows),
    )


def train(
    rows: tuple[FeatureRow, ...],
    train_indices: tuple[int, ...],
    validation_indices: tuple[int, ...],
    *,
    name: str,
    division: str,
    version: str,
    dataset_version: str,
    hyperparameters: Hyperparameters | None = None,
) -> TrainedModel:
    """Fit on ``train_indices`` only; report validation separately.

    ``train_indices`` and ``validation_indices`` are row indices into ``rows``, so a
    caller cannot pass an already-sliced frame and lose the boundary check.
    """
    settings = hyperparameters or Hyperparameters()
    overlap = set(train_indices) & set(validation_indices)
    if overlap:
        raise TrainingError(f"rows {sorted(overlap)[:5]} are in both train and validation")
    if max(train_indices) >= min(validation_indices):
        raise TrainingError("training rows must precede validation rows")

    train_rows = _labelled(tuple(rows[index] for index in train_indices), "training split")
    validation_rows = _labelled(tuple(rows[index] for index in validation_indices), "validation split")
    if len({row.label for row in train_rows}) < 2:
        raise TrainingError("training labels contain a single class, so nothing can be learned")

    scaler = _scaler(train_rows)
    width = len(scaler.means)
    weights = [0.0] * width
    bias = 0.0

    for _ in range(settings.iterations):
        gradient = [0.0] * width
        bias_gradient = 0.0
        for row in train_rows:
            assert row.label is not None
            total = bias + sum(
                weight * ((value - mean) / deviation)
                for weight, value, mean, deviation in zip(
                    weights, row.values, scaler.means, scaler.deviations, strict=True
                )
            )
            probability = 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, total))))
            error = probability - row.label
            bias_gradient += error
            for column in range(width):
                gradient[column] += error * (
                    (row.values[column] - scaler.means[column]) / scaler.deviations[column]
                )
        scale = 1.0 / len(train_rows)
        bias -= settings.learning_rate * bias_gradient * scale
        for column in range(width):
            penalty = settings.l2 * weights[column]
            weights[column] -= settings.learning_rate * (gradient[column] * scale + penalty)

    candidate = TrainedModel(
        name=name,
        division=division,
        version=version,
        weights=tuple(weights),
        bias=bias,
        means=scaler.means,
        deviations=scaler.deviations,
        hyperparameters=settings,
        train_metrics=Metrics(rows=0, accuracy=0.0, log_loss=0.0, base_rate=0.0),
        validation_metrics=Metrics(rows=0, accuracy=0.0, log_loss=0.0, base_rate=0.0),
        dataset_version=dataset_version,
        train_rows=len(train_rows),
        validation_rows=len(validation_rows),
    )
    return replace(
        candidate,
        train_metrics=_metrics(candidate, train_rows),
        validation_metrics=_metrics(candidate, validation_rows),
    )


def evaluate(model: TrainedModel, rows: tuple[FeatureRow, ...], indices: tuple[int, ...]) -> Metrics:
    """Score a set of rows. The caller is responsible for them being out of sample."""
    return _metrics(model, _labelled(tuple(rows[index] for index in indices), "evaluation split"))
