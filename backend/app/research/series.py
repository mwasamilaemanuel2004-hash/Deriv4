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
