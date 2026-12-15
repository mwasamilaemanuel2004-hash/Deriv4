"""Canonical price series for research, backtesting and behaviour profiles.

A series records where it came from. A synthetic series is allowed only for
tests and must say so in ``source``; the API never builds one from nothing.
"""

from dataclasses import dataclass

MIN_BARS = 32


class SeriesError(ValueError):
    """The series cannot support the requested research."""


@dataclass(frozen=True)
class PriceSeries:
    symbol: str
    division: str
    source: str
    prices: tuple[float, ...]
    timestamps: tuple[float, ...] = ()

    def __post_init__(self) -> None:
        if len(self.prices) < MIN_BARS:
            raise SeriesError(f"at least {MIN_BARS} prices are required, got {len(self.prices)}")
        if any(price <= 0 for price in self.prices):
            raise SeriesError("prices must be positive")
        if self.timestamps:
            if len(self.timestamps) != len(self.prices):
                raise SeriesError("timestamps and prices must have the same length")
            if any(
                later <= earlier for earlier, later in zip(self.timestamps, self.timestamps[1:], strict=False)
            ):
                raise SeriesError("timestamps must be strictly increasing")

    def __len__(self) -> int:
        return len(self.prices)

    @property
    def returns(self) -> tuple[float, ...]:
        return tuple(
            later / earlier - 1.0 for earlier, later in zip(self.prices, self.prices[1:], strict=False)
        )

    def slice(self, start: int, end: int | None = None) -> "PriceSeries":
        stop = len(self.prices) if end is None else end
        if start < 0 or stop > len(self.prices) or start >= stop:
            raise SeriesError(f"invalid slice [{start}:{stop}] for {len(self.prices)} bars")
        return PriceSeries(
            symbol=self.symbol,
            division=self.division,
            source=self.source,
            prices=self.prices[start:stop],
            timestamps=self.timestamps[start:stop] if self.timestamps else (),
        )

    def split(self, fraction: float) -> tuple["PriceSeries", "PriceSeries"]:
        if not 0.0 < fraction < 1.0:
            raise SeriesError("split fraction must be between 0 and 1")
        boundary = int(len(self.prices) * fraction)
        if boundary < MIN_BARS or len(self.prices) - boundary < MIN_BARS:
            raise SeriesError("both halves must hold at least the minimum number of bars")
        return self.slice(0, boundary), self.slice(boundary)


@dataclass(frozen=True)
class Candle:
    """One OHLCV bar. ``provider_timestamp`` keeps the provider's own value."""

    start: float
    open: float
    high: float
    low: float
    close: float
    volume: float
    provider_timestamp: object = None

    def as_row(self) -> list[float]:
        return [self.start, self.open, self.high, self.low, self.close, self.volume]


@dataclass(frozen=True)
class CandleSeries:
    """A validated OHLCV series that still knows where it came from.

    Validation happens here, not in the adapter, so every provider's candles are
    held to the same invariants before anything stores or backtests them.
    """

    symbol: str
    division: str
    source: str
    timeframe: str
    interval_seconds: float
    candles: tuple[Candle, ...]

    def __post_init__(self) -> None:
        if len(self.candles) < MIN_BARS:
            raise SeriesError(f"at least {MIN_BARS} candles are required, got {len(self.candles)}")
        if self.interval_seconds <= 0:
            raise SeriesError("interval_seconds must be positive")
        previous: float | None = None
        for index, candle in enumerate(self.candles):
            if min(candle.open, candle.high, candle.low, candle.close) <= 0:
                raise SeriesError(f"candle {index} has a non-positive price")
            if candle.volume < 0:
                raise SeriesError(f"candle {index} has a negative volume")
            if candle.low > min(candle.open, candle.close) or candle.high < max(candle.open, candle.close):
                raise SeriesError(f"candle {index} violates low <= open/close <= high")
            if previous is not None and candle.start <= previous:
                raise SeriesError(f"candle {index} is not strictly after its predecessor")
            previous = candle.start

    def __len__(self) -> int:
        return len(self.candles)

    @property
    def closes(self) -> tuple[float, ...]:
        return tuple(candle.close for candle in self.candles)

    @property
    def timestamps(self) -> tuple[float, ...]:
        return tuple(candle.start for candle in self.candles)

    def as_price_series(self) -> PriceSeries:
        """Close-only view, so every existing research path can use the data."""

        return PriceSeries(
            symbol=self.symbol,
            division=self.division,
            source=self.source,
            prices=self.closes,
            timestamps=self.timestamps,
        )

    def gaps(self) -> tuple[int, ...]:
        """Index positions where a window is missing (empty when contiguous)."""

        missing: list[int] = []
        for index, (previous, following) in enumerate(zip(self.candles, self.candles[1:], strict=False)):
            expected = self.interval_seconds
            if following.start - previous.start > expected * 1.5:
                missing.append(index + 1)
        return tuple(missing)
