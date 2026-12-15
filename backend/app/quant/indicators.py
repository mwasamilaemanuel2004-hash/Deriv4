"""Technical indicators.

Every function returns an array the same length as its input, padded with NaN
for the warm-up bars where the indicator is not yet defined. No function
truncates the series, so an indicator can be aligned with its prices by index and
a look-ahead bug shows up as a value at an index it should not have.
"""

import numpy as np
from numpy.typing import ArrayLike, NDArray


class IndicatorError(ValueError):
    """The indicator cannot be computed from these inputs."""


def _series(values: ArrayLike, name: str = "values", *, allow_gaps: bool = False) -> NDArray[np.float64]:
    array = np.asarray(values, dtype=float)
    if array.ndim != 1:
        raise IndicatorError(f"{name} must be one-dimensional")
    if array.size == 0:
        raise IndicatorError(f"{name} must not be empty")
    if not allow_gaps and not np.all(np.isfinite(array)):
        raise IndicatorError(f"{name} must be finite; fill or drop gaps first")
    return array


def _window(window: int, minimum: int = 1) -> int:
    if not isinstance(window, int | np.integer):
        raise IndicatorError("window must be an integer")
    if window < minimum:
        raise IndicatorError(f"window must be at least {minimum}")
    return int(window)


def _padded(length: int) -> NDArray[np.float64]:
    return np.full(length, np.nan)


def sma(values: ArrayLike, window: int) -> NDArray[np.float64]:
    """Simple moving average."""

    array = _series(values)
    size = _window(window)
    out = _padded(array.size)
    if array.size >= size:
        cumulative = np.concatenate(([0.0], np.cumsum(array)))
        out[size - 1 :] = (cumulative[size:] - cumulative[:-size]) / size
    return out


def ema(values: ArrayLike, window: int) -> NDArray[np.float64]:
    """Exponential moving average, seeded with the first window's mean."""

    array = _series(values)
    size = _window(window)
    out = _padded(array.size)
    if array.size < size:
        return out
    alpha = 2.0 / (size + 1.0)
    out[size - 1] = array[:size].mean()
    for index in range(size, array.size):
        out[index] = alpha * array[index] + (1.0 - alpha) * out[index - 1]
    return out


def wma(values: ArrayLike, window: int) -> NDArray[np.float64]:
    """Linearly weighted moving average (most recent bar has the largest weight)."""

    array = _series(values)
    size = _window(window)
    out = _padded(array.size)
    weights = np.arange(1, size + 1, dtype=float)
    denominator = weights.sum()
    if array.size >= size:
        windows = np.lib.stride_tricks.sliding_window_view(array, size)
        out[size - 1 :] = windows @ weights / denominator
    return out


def hma(values: ArrayLike, window: int) -> NDArray[np.float64]:
    """Hull moving average: WMA(2*WMA(n/2) - WMA(n), sqrt(n))."""

    array = _series(values)
    size = _window(window, minimum=2)
    half = max(size // 2, 1)
    root = max(int(round(np.sqrt(size))), 1)
    difference = 2.0 * wma(array, half) - wma(array, size)
    valid = np.isfinite(difference)
    if valid.sum() < root:
        return _padded(array.size)
    out = _padded(array.size)
    compressed = wma(difference[valid], root)
    out[valid] = compressed
    return out


def vwma(close: ArrayLike, volume: ArrayLike, window: int) -> NDArray[np.float64]:
    """Volume-weighted moving average."""

    prices = _series(close, "close")
    sizes = _series(volume, "volume")
    if prices.size != sizes.size:
        raise IndicatorError("close and volume must be the same length")
    if np.any(sizes < 0):
        raise IndicatorError("volume must not be negative")
    span = _window(window)
    out = _padded(prices.size)
    if prices.size < span:
        return out
    weights = np.lib.stride_tricks.sliding_window_view(sizes, span)
    values = np.lib.stride_tricks.sliding_window_view(prices, span)
    totals = weights.sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        out[span - 1 :] = np.where(totals > 0, (values * weights).sum(axis=1) / totals, np.nan)
    return out


def crossover(fast: ArrayLike, slow: ArrayLike) -> NDArray[np.int64]:
    """Cross events: +1 when ``fast`` crosses above ``slow``, -1 below, else 0."""

    first = _series(fast, "fast", allow_gaps=True)
    second = _series(slow, "slow", allow_gaps=True)
    if first.size != second.size:
        raise IndicatorError("fast and slow must be the same length")
    out = np.zeros(first.size, dtype=np.int64)
    both = np.isfinite(first) & np.isfinite(second)
    above = np.where(both, first > second, False)
    for index in range(1, first.size):
        if not (both[index] and both[index - 1]):
            continue
        if above[index] and not above[index - 1]:
            out[index] = 1
        elif not above[index] and above[index - 1]:
            out[index] = -1
    return out


def atr(high: ArrayLike, low: ArrayLike, close: ArrayLike, window: int) -> NDArray[np.float64]:
    """Average true range over ``window`` bars."""

    highs = _series(high, "high")
    lows = _series(low, "low")
    closes = _series(close, "close")
    if not (highs.size == lows.size == closes.size):
        raise IndicatorError("high, low and close must be the same length")
    if np.any(highs < lows):
        raise IndicatorError("high must not be below low")
    span = _window(window)
    true_range = np.empty(highs.size)
    true_range[0] = highs[0] - lows[0]
    previous_close = closes[:-1]
    true_range[1:] = np.maximum.reduce(
        [highs[1:] - lows[1:], np.abs(highs[1:] - previous_close), np.abs(lows[1:] - previous_close)]
    )
    return sma(true_range, span)


def trend_strength(values: ArrayLike, window: int) -> NDArray[np.float64]:
    """Absolute correlation between price and time inside the window.

    ``1`` is a perfect straight line, ``0`` is no linear trend. It answers "is
    this a trend or chop" without assuming the trend's slope.
    """

    array = _series(values)
    span = _window(window, minimum=3)
    out = _padded(array.size)
    if array.size < span:
        return out
    time = np.arange(span, dtype=float)
    centred_time = time - time.mean()
    time_norm = np.sqrt((centred_time**2).sum())
    windows = np.lib.stride_tricks.sliding_window_view(array, span)
    centred = windows - windows.mean(axis=1, keepdims=True)
    numerator = np.abs(centred @ centred_time)
    denominator = np.sqrt((centred**2).sum(axis=1)) * time_norm
    with np.errstate(invalid="ignore", divide="ignore"):
        out[span - 1 :] = np.where(denominator > 0, numerator / denominator, 0.0)
    return out
