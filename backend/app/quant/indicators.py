"""Technical indicators.

Every function returns an array the same length as its input, padded with NaN
for the warm-up bars where the indicator is not yet defined. No function
truncates the series, so an indicator can be aligned with its prices by index and
a look-ahead bug shows up as a value at an index it should not have.
"""

import warnings
from typing import NamedTuple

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


def _true_range(
    highs: NDArray[np.float64], lows: NDArray[np.float64], closes: NDArray[np.float64]
) -> NDArray[np.float64]:
    true_range = np.empty(highs.size)
    true_range[0] = highs[0] - lows[0]
    previous_close = closes[:-1]
    true_range[1:] = np.maximum.reduce(
        [highs[1:] - lows[1:], np.abs(highs[1:] - previous_close), np.abs(lows[1:] - previous_close)]
    )
    return true_range


def _rolling_extreme(values: NDArray[np.float64], span: int, *, maximum: bool) -> NDArray[np.float64]:
    out = _padded(values.size)
    if values.size >= span:
        windows = np.lib.stride_tricks.sliding_window_view(values, span)
        out[span - 1 :] = windows.max(axis=1) if maximum else windows.min(axis=1)
    return out


def _rolling_max(values: NDArray[np.float64], span: int) -> NDArray[np.float64]:
    return _rolling_extreme(values, span, maximum=True)


def _rolling_min(values: NDArray[np.float64], span: int) -> NDArray[np.float64]:
    return _rolling_extreme(values, span, maximum=False)


def _wilder(values: NDArray[np.float64], span: int) -> NDArray[np.float64]:
    """Wilder's smoothing: a running sum, then ``previous - previous/span + value``."""

    out = _padded(values.size)
    if values.size < span:
        return out
    out[span - 1] = values[:span].sum()
    for index in range(span, values.size):
        out[index] = out[index - 1] - out[index - 1] / span + values[index]
    return out


def _ohlc(
    high: ArrayLike, low: ArrayLike, close: ArrayLike
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    highs = _series(high, "high")
    lows = _series(low, "low")
    closes = _series(close, "close")
    if not (highs.size == lows.size == closes.size):
        raise IndicatorError("high, low and close must be the same length")
    if np.any(highs < lows):
        raise IndicatorError("high must not be below low")
    return highs, lows, closes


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
    return sma(_true_range(highs, lows, closes), span)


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


# --------------------------------------------------------------------------
# Multi-line results
# --------------------------------------------------------------------------


class Stochastic(NamedTuple):
    percent_k: NDArray[np.float64]
    percent_d: NDArray[np.float64]


class Macd(NamedTuple):
    line: NDArray[np.float64]
    signal: NDArray[np.float64]
    histogram: NDArray[np.float64]


class Adx(NamedTuple):
    adx: NDArray[np.float64]
    plus_di: NDArray[np.float64]
    minus_di: NDArray[np.float64]


class Aroon(NamedTuple):
    up: NDArray[np.float64]
    down: NDArray[np.float64]
    oscillator: NDArray[np.float64]


class Bollinger(NamedTuple):
    middle: NDArray[np.float64]
    upper: NDArray[np.float64]
    lower: NDArray[np.float64]
    percent_b: NDArray[np.float64]


class Keltner(NamedTuple):
    middle: NDArray[np.float64]
    upper: NDArray[np.float64]
    lower: NDArray[np.float64]


class Donchian(NamedTuple):
    upper: NDArray[np.float64]
    lower: NDArray[np.float64]
    middle: NDArray[np.float64]


class Ichimoku(NamedTuple):
    conversion: NDArray[np.float64]
    base: NDArray[np.float64]
    span_a: NDArray[np.float64]
    span_b: NDArray[np.float64]


# --------------------------------------------------------------------------
# Adaptive and reduced-lag moving averages
# --------------------------------------------------------------------------


def dema(values: ArrayLike, window: int) -> NDArray[np.float64]:
    """Double exponential moving average: ``2*EMA(n) - EMA(EMA(n))``."""

    array = _series(values)
    size = _window(window)
    out = _padded(array.size)
    first = ema(array, size)
    tail = first[size - 1 :]
    if tail.size < size:
        return out
    second = ema(tail, size)
    start = 2 * (size - 1)
    out[start:] = 2.0 * first[start:] - second[size - 1 :]
    return out


def tema(values: ArrayLike, window: int) -> NDArray[np.float64]:
    """Triple exponential moving average: ``3*EMA1 - 3*EMA2 + EMA3``."""

    array = _series(values)
    size = _window(window)
    out = _padded(array.size)
    first = ema(array, size)
    tail1 = first[size - 1 :]
    if tail1.size < size:
        return out
    second = ema(tail1, size)
    tail2 = second[size - 1 :]
    if tail2.size < size:
        return out
    third = ema(tail2, size)
    start = 3 * (size - 1)
    out[start:] = 3.0 * first[start:] - 3.0 * second[2 * (size - 1) :] + third[size - 1 :]
    return out


def kama(values: ArrayLike, window: int = 10, fast: int = 2, slow: int = 30) -> NDArray[np.float64]:
    """Kaufman adaptive moving average.

    The smoothing constant scales with the efficiency ratio, so the average
    tracks a clean trend and flattens in chop. It is seeded with the mean of the
    first ``window + 1`` bars, the first point where the ratio exists.
    """

    array = _series(values)
    span = _window(window, minimum=2)
    fast_span = _window(fast)
    slow_span = _window(slow, minimum=2)
    if fast_span >= slow_span:
        raise IndicatorError("fast must be below slow")
    out = _padded(array.size)
    if array.size <= span:
        return out
    fast_constant = 2.0 / (fast_span + 1.0)
    slow_constant = 2.0 / (slow_span + 1.0)
    out[span] = array[: span + 1].mean()
    for index in range(span + 1, array.size):
        change = abs(array[index] - array[index - span])
        path = float(np.abs(np.diff(array[index - span : index + 1])).sum())
        efficiency = change / path if path > 0 else 0.0
        smoothing = (efficiency * (fast_constant - slow_constant) + slow_constant) ** 2
        out[index] = out[index - 1] + smoothing * (array[index] - out[index - 1])
    return out


# --------------------------------------------------------------------------
# Oscillators
# --------------------------------------------------------------------------


def _rsi_value(average_gain: float, average_loss: float) -> float:
    if average_gain == 0.0 and average_loss == 0.0:
        return 50.0
    if average_loss == 0.0:
        return 100.0
    return 100.0 - 100.0 / (1.0 + average_gain / average_loss)


def rsi(values: ArrayLike, window: int = 14) -> NDArray[np.float64]:
    """Relative strength index with Wilder's smoothing."""

    array = _series(values)
    span = _window(window, minimum=2)
    out = _padded(array.size)
    if array.size <= span:
        return out
    deltas = np.diff(array)
    gains = np.clip(deltas, 0.0, None)
    losses = np.clip(-deltas, 0.0, None)
    average_gain = float(gains[:span].mean())
    average_loss = float(losses[:span].mean())
    out[span] = _rsi_value(average_gain, average_loss)
    for index in range(span, deltas.size):
        average_gain = (average_gain * (span - 1) + gains[index]) / span
        average_loss = (average_loss * (span - 1) + losses[index]) / span
        out[index + 1] = _rsi_value(average_gain, average_loss)
    return out


def stochastic(
    high: ArrayLike, low: ArrayLike, close: ArrayLike, window: int = 14, smooth: int = 3
) -> Stochastic:
    """Stochastic oscillator.

    ``%K`` is the close's position inside the window's range. A window with no
    range has no position, so ``%K`` is NaN there rather than an invented 50.
    """

    highs, lows, closes = _ohlc(high, low, close)
    span = _window(window, minimum=2)
    smoothing = _window(smooth)
    highest = _rolling_max(highs, span)
    lowest = _rolling_min(lows, span)
    spread = highest - lowest
    with np.errstate(invalid="ignore", divide="ignore"):
        percent_k = np.where(spread > 0, 100.0 * (closes - lowest) / spread, np.nan)
    percent_d = _padded(closes.size)
    if closes.size >= smoothing:
        windows = np.lib.stride_tricks.sliding_window_view(percent_k, smoothing)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            percent_d[smoothing - 1 :] = np.nanmean(windows, axis=1)
    return Stochastic(percent_k=percent_k, percent_d=percent_d)


def macd(values: ArrayLike, fast: int = 12, slow: int = 26, signal: int = 9) -> Macd:
    """Moving average convergence divergence."""

    array = _series(values)
    fast_span = _window(fast, minimum=2)
    slow_span = _window(slow, minimum=2)
    signal_span = _window(signal, minimum=2)
    if fast_span >= slow_span:
        raise IndicatorError("fast must be below slow")
    line = ema(array, fast_span) - ema(array, slow_span)
    signal_line = _padded(array.size)
    valid = line[slow_span - 1 :]
    if valid.size >= signal_span:
        smoothed = ema(valid, signal_span)
        signal_line[slow_span - 1 + signal_span - 1 :] = smoothed[signal_span - 1 :]
    return Macd(line=line, signal=signal_line, histogram=line - signal_line)


def adx(high: ArrayLike, low: ArrayLike, close: ArrayLike, window: int = 14) -> Adx:
    """Average directional index with ``+DI`` and ``-DI``.

    ``+DI`` and ``-DI`` are written at the bar they describe; ``ADX`` averages
    ``window`` directional-index bars, so it starts one window later again.
    """

    highs, lows, closes = _ohlc(high, low, close)
    span = _window(window, minimum=2)
    size = closes.size
    plus_di = _padded(size)
    minus_di = _padded(size)
    adx_out = _padded(size)
    if size <= span:
        return Adx(adx=adx_out, plus_di=plus_di, minus_di=minus_di)

    up_move = np.diff(highs)
    down_move = -np.diff(lows)
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
    true_range = _true_range(highs, lows, closes)[1:]

    smoothed_range = _wilder(true_range, span)
    smoothed_plus = _wilder(plus_dm, span)
    smoothed_minus = _wilder(minus_dm, span)
    finite = np.isfinite(smoothed_range) & (smoothed_range > 0)
    plus_di[1:][finite] = 100.0 * smoothed_plus[finite] / smoothed_range[finite]
    minus_di[1:][finite] = 100.0 * smoothed_minus[finite] / smoothed_range[finite]

    total = plus_di + minus_di
    with np.errstate(invalid="ignore", divide="ignore"):
        dx = np.where(total > 0, 100.0 * np.abs(plus_di - minus_di) / total, np.nan)
    first = int(np.argmax(np.isfinite(dx)))
    if np.isfinite(dx[first]):
        adx_out[first:] = _wilder(dx[first:], span) / span
    return Adx(adx=adx_out, plus_di=plus_di, minus_di=minus_di)


def aroon(high: ArrayLike, low: ArrayLike, window: int = 25) -> Aroon:
    """Aroon up/down: how recently the window's extreme was set.

    ``100`` means the extreme is the current bar, ``0`` means it is the oldest bar
    in the window. Ties take the most recent occurrence.
    """

    highs, lows, _ = _ohlc(high, low, low)
    span = _window(window, minimum=2)
    size = highs.size
    up = _padded(size)
    down = _padded(size)
    if size > span:
        high_windows = np.lib.stride_tricks.sliding_window_view(highs, span + 1)
        low_windows = np.lib.stride_tricks.sliding_window_view(lows, span + 1)
        high_position = span - high_windows[:, ::-1].argmax(axis=1)
        low_position = span - low_windows[:, ::-1].argmin(axis=1)
        up[span:] = 100.0 * high_position / span
        down[span:] = 100.0 * low_position / span
    return Aroon(up=up, down=down, oscillator=up - down)


# --------------------------------------------------------------------------
# Bands and channels
# --------------------------------------------------------------------------


def bollinger(values: ArrayLike, window: int = 20, deviations: float = 2.0) -> Bollinger:
    """Bollinger bands and ``%B``, the position between the bands.

    The deviation is the population deviation of the window, the convention
    Bollinger defined, not the sample deviation.
    """

    array = _series(values)
    span = _window(window, minimum=2)
    width = float(deviations)
    if not np.isfinite(width) or width <= 0:
        raise IndicatorError("deviations must be a positive number")
    middle = sma(array, span)
    deviation = _padded(array.size)
    if array.size >= span:
        windows = np.lib.stride_tricks.sliding_window_view(array, span)
        deviation[span - 1 :] = windows.std(axis=1)
    upper = middle + width * deviation
    lower = middle - width * deviation
    band_width = upper - lower
    with np.errstate(invalid="ignore", divide="ignore"):
        percent_b = np.where(band_width > 0, (array - lower) / band_width, np.nan)
    return Bollinger(middle=middle, upper=upper, lower=lower, percent_b=percent_b)


def keltner(
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    window: int = 20,
    multiplier: float = 2.0,
    atr_window: int | None = None,
) -> Keltner:
    """Keltner channels: an EMA of the close with ATR-scaled bands."""

    highs, lows, closes = _ohlc(high, low, close)
    span = _window(window, minimum=2)
    atr_span = _window(atr_window if atr_window is not None else window)
    width = float(multiplier)
    if not np.isfinite(width) or width <= 0:
        raise IndicatorError("multiplier must be a positive number")
    middle = ema(closes, span)
    band = width * atr(highs, lows, closes, atr_span)
    return Keltner(middle=middle, upper=middle + band, lower=middle - band)


def donchian(high: ArrayLike, low: ArrayLike, window: int = 20) -> Donchian:
    """Donchian channel: the window's highest high and lowest low."""

    highs, lows, _ = _ohlc(high, low, low)
    span = _window(window)
    upper = _rolling_max(highs, span)
    lower = _rolling_min(lows, span)
    return Donchian(upper=upper, lower=lower, middle=(upper + lower) / 2.0)


def ichimoku(
    high: ArrayLike,
    low: ArrayLike,
    close: ArrayLike,
    conversion: int = 9,
    base: int = 26,
    span_b: int = 52,
    displacement: int = 26,
) -> Ichimoku:
    """Ichimoku Kinko Hyo.

    ``span_a`` and ``span_b`` are displaced forward by ``displacement`` bars, as
    the chart plots them, so the value at index ``i`` uses data up to
    ``i - displacement`` and cannot leak the future. The lagging span is not
    returned: it is future price by construction.
    """

    highs, lows, closes = _ohlc(high, low, close)
    conversion_span = _window(conversion)
    base_span = _window(base)
    span_b_span = _window(span_b)
    shift = int(displacement)
    if shift < 0:
        raise IndicatorError("displacement must not be negative")

    tenkan = (_rolling_max(highs, conversion_span) + _rolling_min(lows, conversion_span)) / 2.0
    kijun = (_rolling_max(highs, base_span) + _rolling_min(lows, base_span)) / 2.0
    span_a_raw = (tenkan + kijun) / 2.0
    span_b_raw = (_rolling_max(highs, span_b_span) + _rolling_min(lows, span_b_span)) / 2.0
    span_a = _padded(closes.size)
    span_b_values = _padded(closes.size)
    if shift < closes.size:
        span_a[shift:] = span_a_raw[: closes.size - shift]
        span_b_values[shift:] = span_b_raw[: closes.size - shift]
    return Ichimoku(conversion=tenkan, base=kijun, span_a=span_a, span_b=span_b_values)


# --------------------------------------------------------------------------
# Volume
# --------------------------------------------------------------------------


def vwap(
    high: ArrayLike, low: ArrayLike, close: ArrayLike, volume: ArrayLike, *, anchor: int = 0
) -> NDArray[np.float64]:
    """Cumulative volume-weighted average price, reset at ``anchor``.

    ``anchor`` is the index the accumulation starts from, so a session VWAP is
    computed by passing the index of the session's first bar.
    """

    highs, lows, closes = _ohlc(high, low, close)
    sizes = _series(volume, "volume")
    if sizes.size != closes.size:
        raise IndicatorError("volume must be the same length as the prices")
    if np.any(sizes < 0):
        raise IndicatorError("volume must not be negative")
    start = int(anchor)
    if start < 0 or start >= closes.size:
        raise IndicatorError("anchor must be an index inside the series")
    typical = (highs + lows + closes) / 3.0
    traded = np.cumsum(typical[start:] * sizes[start:])
    total_volume = np.cumsum(sizes[start:])
    out = _padded(closes.size)
    with np.errstate(invalid="ignore", divide="ignore"):
        out[start:] = np.where(total_volume > 0, traded / total_volume, np.nan)
    return out


def obv(close: ArrayLike, volume: ArrayLike) -> NDArray[np.float64]:
    """On-balance volume: cumulative volume signed by the close-to-close change."""

    closes = _series(close, "close")
    sizes = _series(volume, "volume")
    if closes.size != sizes.size:
        raise IndicatorError("close and volume must be the same length")
    if np.any(sizes < 0):
        raise IndicatorError("volume must not be negative")
    out = np.zeros(closes.size)
    out[1:] = np.cumsum(np.sign(np.diff(closes)) * sizes[1:])
    return out
