"""Real market data for research jobs.

Only divisions with a working adapter have a source. A division without one
raises ``DataUnavailable``; the scheduler records that as ``skipped`` and no
synthetic series is ever substituted.

Two providers are wired today: Deriv (tick history) and Coinbase Exchange
(public OHLCV candles and trades, crypto division). Coinbase is public market
data only; it has no account or execution path.
"""

from dataclasses import dataclass
from typing import Protocol

from app.deriv import DerivAPIError, DerivConnection
from app.enums import MarketDivision
from app.integrations.coinbase import (
    GRANULARITIES,
    CoinbaseAPIError,
    CoinbaseDataError,
    CoinbasePublicClient,
    normalise_product_id,
)
from app.research.series import MIN_BARS, Candle, CandleSeries, PriceSeries


class DataUnavailable(RuntimeError):
    """No adapter, credentials or data exist for this request."""


@dataclass(frozen=True)
class SeriesRequest:
    division: str
    symbol: str
    count: int = 500
    timeframe: str = "1m"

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


class CoinbaseSeriesSource:
    """Public OHLCV candles from Coinbase Exchange. No key, no account.

    ``fetch`` returns the close-only series that the research engine already
    understands; ``fetch_candles`` returns the full OHLCV so a dataset can keep
    every field the provider gave. A gap is reported, never filled.
    """

    name = "coinbase.candles"

    def __init__(self, client: CoinbasePublicClient | None = None) -> None:
        self._client = client or CoinbasePublicClient()

    async def fetch_candles(self, request: SeriesRequest) -> CandleSeries:
        if request.division != MarketDivision.CRYPTO.value:
            raise DataUnavailable(
                f"the Coinbase adapter only serves the crypto division, not {request.division}"
            )
        if request.timeframe not in GRANULARITIES:
            raise DataUnavailable(
                f"Coinbase does not publish {request.timeframe!r} candles; "
                f"supported timeframes are {sorted(GRANULARITIES)}"
            )
        symbol = normalise_product_id(request.symbol)
        try:
            page = await self._client.candles_window(symbol, timeframe=request.timeframe, count=request.count)
        except CoinbaseAPIError as error:
            raise DataUnavailable(f"Coinbase rejected the candles request: {error}") from error
        except CoinbaseDataError as error:
            raise DataUnavailable(f"Coinbase returned unusable candles: {error}") from error
        if len(page.candles) < MIN_BARS:
            raise DataUnavailable(
                f"Coinbase returned {len(page.candles)} candles for {symbol}; "
                f"at least {MIN_BARS} are required"
            )
        if page.rejected:
            raise DataUnavailable(
                f"Coinbase returned {len(page.rejected)} unusable rows for {symbol}: {page.rejected[0]}"
            )
        return CandleSeries(
            symbol=symbol,
            division=request.division,
            source=self.name,
            timeframe=request.timeframe,
            interval_seconds=float(GRANULARITIES[request.timeframe]),
            candles=tuple(
                Candle(
                    start=candle.start,
                    open=candle.open,
                    high=candle.high,
                    low=candle.low,
                    close=candle.close,
                    volume=candle.volume,
                    provider_timestamp=candle.provider_timestamp,
                )
                for candle in page.candles
            ),
        )

    async def fetch(self, request: SeriesRequest) -> PriceSeries:
        return (await self.fetch_candles(request)).as_price_series()


def source_for(division: str) -> SeriesSource:
    if division == MarketDivision.DERIV.value:
        return DerivSeriesSource()
    if division == MarketDivision.CRYPTO.value:
        return CoinbaseSeriesSource()
    raise DataUnavailable(
        f"no market data adapter exists for the {division} division; it stays UNAVAILABLE "
        "until a provider is integrated and verified"
    )
