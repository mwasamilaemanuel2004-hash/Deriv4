"""Chronological splits with an embargo, and the leakage checks that guard them.

A shuffled split is the most common way to make a time-series model look better
than it is, so this module cannot produce one. Training rows always precede
validation rows, validation rows always precede test rows, and an embargo of
``embargo_bars`` rows is dropped between them so a feature window cannot straddle
the boundary it is being evaluated across.
"""

from __future__ import annotations

from dataclasses import dataclass


class SplitError(ValueError):
    """The requested split would leak future information into training."""


@dataclass(frozen=True)
class Split:
    """Row indices into one chronologically ordered series."""

    train: tuple[int, ...]
    validation: tuple[int, ...]
    test: tuple[int, ...]
    embargo_bars: int

    def __post_init__(self) -> None:
        if not self.train or not self.validation or not self.test:
            raise SplitError("every split needs at least one row")
        if max(self.train) >= min(self.validation):
            raise SplitError("training rows must all precede validation rows")
        if max(self.validation) >= min(self.test):
            raise SplitError("validation rows must all precede test rows")
        if min(self.validation) - max(self.train) <= self.embargo_bars:
            raise SplitError("the embargo between train and validation is too small")
        if min(self.test) - max(self.validation) <= self.embargo_bars:
            raise SplitError("the embargo between validation and test is too small")
        overlap = set(self.train) & set(self.validation) | set(self.train) & set(self.test)
        if overlap:
            raise SplitError(f"rows appear in more than one split: {sorted(overlap)[:5]}")

    @property
    def total(self) -> int:
        return len(self.train) + len(self.validation) + len(self.test)

    def as_dict(self) -> dict[str, object]:
        return {
            "train_rows": len(self.train),
            "validation_rows": len(self.validation),
            "test_rows": len(self.test),
            "embargo_bars": self.embargo_bars,
            "train_span": [min(self.train), max(self.train)],
            "validation_span": [min(self.validation), max(self.validation)],
            "test_span": [min(self.test), max(self.test)],
        }


def chronological_split(
    rows: int,
    *,
    train_fraction: float = 0.6,
    validation_fraction: float = 0.2,
    embargo_bars: int = 5,
) -> Split:
    """Split ``rows`` in time order, dropping ``embargo_bars`` rows at each boundary."""
    if rows <= 0:
        raise SplitError("rows must be positive")
    if not 0.0 < train_fraction < 1.0:
        raise SplitError("train_fraction must be between 0 and 1")
    if not 0.0 < validation_fraction < 1.0:
        raise SplitError("validation_fraction must be between 0 and 1")
    if train_fraction + validation_fraction >= 1.0:
        raise SplitError("train and validation fractions must leave a test segment")
    if embargo_bars < 0:
        raise SplitError("embargo_bars cannot be negative")

    train_stop = int(rows * train_fraction)
    validation_stop = int(rows * (train_fraction + validation_fraction))
    train = tuple(range(0, max(0, train_stop - embargo_bars)))
    validation = tuple(range(train_stop, max(train_stop, validation_stop - embargo_bars)))
    test = tuple(range(validation_stop, rows))
    if min(len(train), len(validation), len(test)) == 0:
        raise SplitError(f"{rows} rows is too few for a three-way split with a {embargo_bars}-bar embargo")
    return Split(train=train, validation=validation, test=test, embargo_bars=embargo_bars)


def assert_no_leakage(split: Split, *, feature_window: int) -> None:
    """Refuse a split whose embargo is shorter than the feature window.

    A feature at row ``t`` that looks back ``feature_window`` bars would reach into
    the previous segment unless that many rows are dropped between segments.
    """
    if feature_window < 0:
        raise SplitError("feature_window cannot be negative")
    if split.embargo_bars < feature_window:
        raise SplitError(
            f"embargo of {split.embargo_bars} bars is shorter than the {feature_window}-bar "
            "feature window, so a feature would span the boundary"
        )
