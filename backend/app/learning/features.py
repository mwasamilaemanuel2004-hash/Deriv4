"""Deterministic features from a price series.

Every feature at row ``t`` is computed from prices at or before ``t``. The label is
the only thing that looks forward, and it is the thing being predicted. A test
perturbs future prices and asserts the earlier feature rows are unchanged, which is
the property that makes walk-forward evaluation meaningful.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from app.research.series import PriceSeries

FEATURE_NAMES: tuple[str, ...] = ("return_1", "vol_10", "momentum_20")

#: The longest look-back any feature uses. Splits must embargo at least this much.
FEATURE_WINDOW = 20


class FeatureError(ValueError):
    """The series is too short for the requested features."""


@dataclass(frozen=True)
class FeatureRow:
    index: int
    values: tuple[float, ...]
    label: int | None

    def as_dict(self) -> dict[str, object]:
        return {
            "index": self.index,
            "values": dict(zip(FEATURE_NAMES, self.values, strict=True)),
            "label": self.label,
        }


def _log_returns(prices: tuple[float, ...], index: int, span: int) -> list[float]:
    return [math.log(prices[offset] / prices[offset - 1]) for offset in range(index - span + 1, index + 1)]


def build_features(
    series: PriceSeries,
    *,
    label_horizon: int = 1,
    minimum_rows: int = 60,
) -> tuple[FeatureRow, ...]:
    """Feature rows for every index with a full look-back window.

    ``label`` is ``1`` when the close ``label_horizon`` bars later is higher, else
    ``0``, and ``None`` for the final rows where that bar does not exist.
    """
    if label_horizon < 1:
        raise FeatureError("label_horizon must be at least 1")
    prices = series.prices
    rows: list[FeatureRow] = []
    for index in range(FEATURE_WINDOW, len(prices)):
        one_bar = _log_returns(prices, index, 1)[0]
        ten = _log_returns(prices, index, 10)
        mean = sum(ten) / len(ten)
        vol = math.sqrt(sum((value - mean) ** 2 for value in ten) / (len(ten) - 1))
        momentum = math.log(prices[index] / prices[index - FEATURE_WINDOW])
        future = index + label_horizon
        label = None if future >= len(prices) else int(prices[future] > prices[index])
        rows.append(FeatureRow(index=index, values=(one_bar, vol, momentum), label=label))
    if len(rows) < minimum_rows:
        raise FeatureError(f"only {len(rows)} feature rows; at least {minimum_rows} are required")
    return tuple(rows)
