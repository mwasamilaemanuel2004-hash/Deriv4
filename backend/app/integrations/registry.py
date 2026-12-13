"""Integration registry.

The registry is the only place that knows which providers exist. Callers ask it
for descriptors (static truth) or a health probe (live truth). It never invents
a connected state.
"""

from app.enums import MarketDivision
from app.health import AdapterHealth
from app.integrations.contracts import IntegrationAdapter, ProbeNotSupported
from app.integrations.deriv_adapter import DerivAdapter
from app.integrations.ultron import UltronMcpAdapter
from app.integrations.unavailable import UnavailableAdapter

CRYPTO = (MarketDivision.CRYPTO,)
FOREX = (MarketDivision.FOREX,)
STOCKS = (MarketDivision.STOCKS,)


def build_registry() -> dict[str, IntegrationAdapter]:
    adapters: list[IntegrationAdapter] = [
        DerivAdapter(),
        UltronMcpAdapter(),
        UnavailableAdapter(
            provider="binance",
            display_name="Binance",
            kind="market_data+execution",
            divisions=CRYPTO,
            docs_url="https://developers.binance.com/docs",
            credential_requirements=("BINANCE_API_KEY", "BINANCE_API_SECRET"),
        ),
        UnavailableAdapter(
            provider="okx",
            display_name="OKX",
            kind="market_data+execution",
            divisions=CRYPTO,
            docs_url="https://www.okx.com/docs-v5/en/",
            credential_requirements=("OKX_API_KEY", "OKX_API_SECRET", "OKX_PASSPHRASE"),
        ),
        UnavailableAdapter(
            provider="bybit",
            display_name="Bybit",
            kind="market_data+execution",
            divisions=CRYPTO,
            docs_url="https://bybit-exchange.github.io/docs/v5/intro",
            credential_requirements=("BYBIT_API_KEY", "BYBIT_API_SECRET"),
        ),
        UnavailableAdapter(
            provider="coinbase",
            display_name="Coinbase",
            kind="market_data+execution",
            divisions=CRYPTO,
            docs_url="https://docs.cdp.coinbase.com/",
            credential_requirements=("COINBASE_API_KEY", "COINBASE_API_SECRET"),
        ),
        UnavailableAdapter(
            provider="exness_mt5",
            display_name="Exness / MetaTrader 5",
            kind="market_data+execution",
            divisions=FOREX,
            docs_url="https://www.mql5.com/en/docs/python_metatrader5",
            credential_requirements=("MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER"),
        ),
        UnavailableAdapter(
            provider="oanda",
            display_name="OANDA",
            kind="market_data+execution",
            divisions=FOREX,
            docs_url="https://developer.oanda.com/rest-live-v20/introduction/",
            credential_requirements=("OANDA_API_TOKEN", "OANDA_ACCOUNT_ID"),
        ),
        UnavailableAdapter(
            provider="fxcm",
            display_name="FXCM",
            kind="market_data+execution",
            divisions=FOREX,
            docs_url="https://fxcm.github.io/rest-api-docs/",
            credential_requirements=("FXCM_ACCESS_TOKEN",),
        ),
        UnavailableAdapter(
            provider="interactive_brokers",
            display_name="Interactive Brokers",
            kind="market_data+execution",
            divisions=STOCKS,
            docs_url="https://www.interactivebrokers.com/campus/ibkr-api-page/",
            credential_requirements=("IBKR_HOST", "IBKR_PORT", "IBKR_CLIENT_ID"),
        ),
        UnavailableAdapter(
            provider="dse",
            display_name="Dar es Salaam Stock Exchange",
            kind="market_data",
            divisions=STOCKS,
            docs_url="https://www.dse.co.tz/",
            credential_requirements=(),
            notes="No public trading API; market data access is not established.",
        ),
    ]
    return {adapter.provider: adapter for adapter in adapters}


class IntegrationRegistry:
    def __init__(self, adapters: dict[str, IntegrationAdapter] | None = None) -> None:
        self._adapters = adapters if adapters is not None else build_registry()

    def get(self, provider: str) -> IntegrationAdapter | None:
        return self._adapters.get(provider)

    def providers(self) -> tuple[str, ...]:
        return tuple(sorted(self._adapters))

    def describe(self) -> list[dict[str, object]]:
        return [adapter.descriptor().as_dict() for adapter in self._adapters.values()]

    async def probe(self, provider: str) -> AdapterHealth:
        adapter = self._adapters.get(provider)
        if adapter is None:
            raise KeyError(provider)
        probe = getattr(adapter, "probe", None)
        if probe is None:
            raise ProbeNotSupported(f"{provider} does not support health probes.")
        return await probe()

    async def health(self, provider: str) -> AdapterHealth:
        adapter = self._adapters.get(provider)
        if adapter is None:
            raise KeyError(provider)
        return await adapter.health()


integration_registry = IntegrationRegistry()
