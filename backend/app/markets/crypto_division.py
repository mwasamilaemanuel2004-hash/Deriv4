"""Crypto division adapters.

Coinbase Exchange supplies the public market data. There is no execution
adapter for this division: ``DivisionBundle.execution`` stays ``None``, which is
what makes ``execution_available`` false in every report. Live orders remain
unavailable by design, not by omission.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal

from app.enums import CapabilityState, MarketDivision
from app.integrations.coinbase import (
    CoinbaseAdapter,
    CoinbaseAPIError,
    CoinbaseDataError,
    CoinbasePublicClient,
    normalise_product_id,
    normalise_timestamp,
)
from app.markets.contracts import (
    AdapterHealth,
    DataQuality,
    InstrumentDescriptor,
    MarketDataAdapter,
    MarketDataFrame,
    Tick,
)

CAPABILITIES = (CapabilityState.IMPLEMENTED, CapabilityState.TESTED)


class CoinbaseMarketDataAdapter(MarketDataAdapter):
    """Public trades and product discovery. Ticks are trades, never candle closes."""

    provider = "coinbase"
    division = MarketDivision.CRYPTO
    capabilities = CAPABILITIES

    def __init__(self, client: CoinbasePublicClient | None = None) -> None:
        self._client = client or CoinbasePublicClient()

    async def health(self) -> AdapterHealth:
        return await CoinbaseAdapter(self._client).health()

    async def discover(self) -> Sequence[InstrumentDescriptor]:
        products = await self._client.products()
        instruments: list[InstrumentDescriptor] = []
        for item in products:
            product_id = item.get("id")
            if not product_id:
                continue
            status = str(item.get("status") or "")
            instruments.append(
                InstrumentDescriptor(
                    symbol=normalise_product_id(str(product_id)),
                    display_name=str(item.get("display_name") or product_id),
                    division=self.division,
                    market="crypto",
                    submarket=str(item.get("quote_currency") or ""),
                    exchange_is_open=status == "online" and not bool(item.get("trading_disabled")),
                )
            )
        return instruments

    async def fetch_ticks(self, symbol: str, count: int) -> MarketDataFrame:
        try:
            trades = await self._client.trades(symbol, limit=count)
        except (CoinbaseAPIError, CoinbaseDataError) as error:
            return MarketDataFrame.empty(symbol, self.division, self.provider, str(error))
        ticks: list[Tick] = []
        for trade in reversed(trades):
            price = trade.get("price")
            if price is None:
                continue
            ticks.append(
                Tick(
                    timestamp=datetime.fromtimestamp(normalise_timestamp(trade.get("time")), tz=UTC),
                    price=Decimal(str(price)),
                )
            )
        if not ticks:
            return MarketDataFrame.empty(symbol, self.division, self.provider, "Coinbase returned no trades.")
        freshness = max(0.0, datetime.now(UTC).timestamp() - ticks[-1].timestamp.timestamp())
        return MarketDataFrame(
            symbol=normalise_product_id(symbol),
            division=self.division,
            source=self.provider,
            retrieved_at=datetime.now(UTC),
            ticks=tuple(ticks),
            quality=DataQuality.fresh(freshness),
        )
