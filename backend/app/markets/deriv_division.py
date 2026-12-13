"""Deriv division adapters.

These adapters expose the existing Deriv WebSocket integration through the
division contract. They do not add a new execution path: ``DerivExecutionAdapter``
reports health and declares the capability, while order submission remains in
``app.main.create_trade`` behind the risk and acknowledgement gates.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal

from app.deriv import DerivAPIError, DerivConnection
from app.enums import CapabilityState, MarketDivision
from app.integrations.deriv_adapter import DerivAdapter
from app.markets.contracts import (
    AdapterHealth,
    DataQuality,
    ExecutionAdapter,
    InstrumentDescriptor,
    MarketDataAdapter,
    MarketDataFrame,
    Tick,
)

CAPABILITIES = (
    CapabilityState.IMPLEMENTED,
    CapabilityState.TESTED,
)


def _division_for(market: str) -> MarketDivision:
    """Map a Deriv market name onto a platform division.

    Deriv symbols are attributed to the Deriv division. A Deriv-listed forex or
    crypto symbol is still a Deriv contract, not a native forex/crypto venue
    integration, so it must not be reported as those divisions being live.
    """

    return MarketDivision.DERIV


class DerivMarketDataAdapter(MarketDataAdapter):
    provider = "deriv"
    division = MarketDivision.DERIV
    capabilities = CAPABILITIES

    async def health(self) -> AdapterHealth:
        return await DerivAdapter().health()

    async def discover(self) -> Sequence[InstrumentDescriptor]:
        async with DerivConnection() as connection:
            symbols = await connection.active_symbols()
        instruments: list[InstrumentDescriptor] = []
        for item in symbols:
            symbol = item.get("symbol")
            if not symbol:
                continue
            instruments.append(
                InstrumentDescriptor(
                    symbol=str(symbol),
                    display_name=str(item.get("display_name") or symbol),
                    division=_division_for(str(item.get("market") or "")),
                    market=str(item.get("market") or ""),
                    submarket=str(item.get("submarket") or ""),
                    exchange_is_open=bool(item.get("exchange_is_open")),
                )
            )
        return instruments

    async def fetch_ticks(self, symbol: str, count: int) -> MarketDataFrame:
        try:
            async with DerivConnection() as connection:
                ticks = await connection.ticks_history(symbol, count)
        except DerivAPIError as exc:
            return MarketDataFrame.empty(symbol, self.division, self.provider, str(exc))
        if not ticks:
            return MarketDataFrame.empty(symbol, self.division, self.provider, "Deriv returned no ticks.")
        last_timestamp = ticks[-1][0]
        freshness = max(0.0, datetime.now(UTC).timestamp() - last_timestamp)
        return MarketDataFrame(
            symbol=symbol,
            division=self.division,
            source=self.provider,
            retrieved_at=datetime.now(UTC),
            ticks=tuple(
                Tick(timestamp=datetime.fromtimestamp(timestamp, tz=UTC), price=Decimal(str(price)))
                for timestamp, price in ticks
            ),
            quality=DataQuality.fresh(freshness),
        )


class DerivExecutionAdapter(ExecutionAdapter):
    provider = "deriv"
    divisions = (MarketDivision.DERIV,)
    state = CapabilityState.TESTED

    async def health(self) -> AdapterHealth:
        health = await DerivAdapter().health()
        detail = dict(health.detail)
        detail["execution"] = (
            "Order submission requires a per-user Deriv token and remains behind "
            "LIVE_TRADING_ENABLED and the explicit acknowledgement gate."
        )
        return AdapterHealth(
            provider=health.provider,
            state=health.state,
            authenticated=False,
            permissions=health.permissions,
            data_freshness_seconds=health.data_freshness_seconds,
            last_error=health.last_error,
            rate_limit=health.rate_limit,
            retry_policy=health.retry_policy,
            checked_at=health.checked_at,
            detail=detail,
        )
