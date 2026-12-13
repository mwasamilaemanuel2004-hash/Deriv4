"""Real market data for research jobs.

Only divisions with a working adapter have a source. A division without one
raises ``DataUnavailable``; the scheduler records that as ``skipped`` and no
synthetic series is ever substituted.
"""

from dataclasses import dataclass
from typing import Protocol

from app.deriv import DerivAPIError, DerivConnection
from app.enums import MarketDivision
from app.research.series import MIN_BARS, PriceSeries


class DataUnavailable(RuntimeError):
    """No adapter, credentials or data exist for this request."""


@dataclass(frozen=True)
class SeriesRequest:
    division: str
    symbol: str
    count: int = 500

    def __post_init__(self) -> None:
        if self.count < MIN_BARS:
            raise ValueError(f"count must be at least {MIN_BARS}")
        if not self.symbol:
            raise ValueError("symbol is required")


class SeriesSource(Protocol):
    name: str

    async def fetch(self, request: SeriesRequest) -> PriceSeries: ...


class DerivSeriesSource:
    """Tick history from the Deriv WebSocket API. Public market data, no token."""

    name = "deriv.ticks_history"

    async def fetch(self, request: SeriesRequest) -> PriceSeries:
        if request.division != MarketDivision.DERIV.value:
            raise DataUnavailable(f"the Deriv adapter only serves the deriv division, not {request.division}")
        try:
            async with DerivConnection() as connection:
                ticks = await connection.ticks_history(request.symbol, count=request.count)
        except DerivAPIError as error:
            raise DataUnavailable(f"Deriv rejected the history request: {error}") from error
        if len(ticks) < MIN_BARS:
            raise DataUnavailable(
                f"Deriv returned {len(ticks)} ticks for {request.symbol}; at least {MIN_BARS} are required"
            )
        return PriceSeries(
            symbol=request.symbol,
            division=request.division,
            source=self.name,
            prices=tuple(price for _, price in ticks),
            timestamps=tuple(float(timestamp) for timestamp, _ in ticks),
        )


def source_for(division: str) -> SeriesSource:
    if division == MarketDivision.DERIV.value:
        return DerivSeriesSource()
    raise DataUnavailable(
        f"no market data adapter exists for the {division} division; it stays UNAVAILABLE "
        "until a provider is integrated and verified"
    )
