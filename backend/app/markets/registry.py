"""The seven market divisions and their declared, honest capabilities.

Only Deriv has a working market-data and execution path today. The other six
divisions are declared boundaries: they exist so that adding a provider is an
additive change, and they report ``unavailable`` until an adapter is actually
implemented and verified.
"""

from app.enums import CapabilityState, MarketDivision
from app.markets.contracts import DivisionBundle, DivisionContractError, DivisionSpec
from app.markets.crypto_division import CoinbaseMarketDataAdapter
from app.markets.deriv_division import DerivExecutionAdapter, DerivMarketDataAdapter

DIVISION_SPECS: dict[MarketDivision, DivisionSpec] = {
    MarketDivision.DERIV: DivisionSpec(
        division=MarketDivision.DERIV,
        title="Deriv Intelligence",
        scope="Deriv synthetic indices and Deriv-listed contracts",
        providers=("deriv",),
        state=CapabilityState.IMPLEMENTED,
        notes="WebSocket market data, proposals and contract execution exist in this release.",
    ),
    MarketDivision.FOREX: DivisionSpec(
        division=MarketDivision.FOREX,
        title="Forex Intelligence",
        scope="Spot FX majors, minors and exotics",
        providers=("oanda", "fxcm", "exness_mt5"),
        state=CapabilityState.UNAVAILABLE,
        notes="No forex adapter is implemented or credentialled in Phase 1.",
    ),
    MarketDivision.CRYPTO: DivisionSpec(
        division=MarketDivision.CRYPTO,
        title="Crypto Intelligence",
        scope="Spot and perpetual crypto venues",
        providers=("coinbase", "binance", "okx", "bybit"),
        state=CapabilityState.IMPLEMENTED,
        notes=(
            "Public market data (candles, trades, ticker stream) via Coinbase Exchange. "
            "No execution adapter exists for this division; live orders stay UNAVAILABLE."
        ),
    ),
    MarketDivision.STOCKS: DivisionSpec(
        division=MarketDivision.STOCKS,
        title="Stocks Intelligence",
        scope="Cash equities and equity market data",
        providers=("interactive_brokers", "dse"),
        state=CapabilityState.UNAVAILABLE,
        notes="No equities adapter is implemented or credentialled in Phase 1.",
    ),
    MarketDivision.COMMODITIES: DivisionSpec(
        division=MarketDivision.COMMODITIES,
        title="Commodities Intelligence",
        scope="Energy, agriculture and soft commodities",
        providers=(),
        state=CapabilityState.UNAVAILABLE,
        notes="No commodities provider has been selected.",
    ),
    MarketDivision.INDICES: DivisionSpec(
        division=MarketDivision.INDICES,
        title="Indices Intelligence",
        scope="Cash indices and index futures",
        providers=(),
        state=CapabilityState.UNAVAILABLE,
        notes="No indices provider has been selected.",
    ),
    MarketDivision.METALS: DivisionSpec(
        division=MarketDivision.METALS,
        title="Metals Intelligence",
        scope="Spot and futures precious/base metals",
        providers=(),
        state=CapabilityState.UNAVAILABLE,
        notes="No metals provider has been selected.",
    ),
}


class DivisionRegistry:
    def __init__(self) -> None:
        self._bundles: dict[MarketDivision, DivisionBundle] = {}

    def register(self, bundle: DivisionBundle) -> None:
        bundle.validate()
        if bundle.division in self._bundles:
            raise DivisionContractError(f"Division {bundle.division.value} is already registered")
        self._bundles[bundle.division] = bundle

    def get(self, division: MarketDivision) -> DivisionBundle | None:
        return self._bundles.get(division)

    def divisions(self) -> tuple[MarketDivision, ...]:
        return tuple(self._bundles)

    def reports(self) -> list[dict[str, object]]:
        return [bundle.capability_report() for bundle in self._bundles.values()]

    def spec_reports(self) -> list[dict[str, object]]:
        """Declared boundaries for all seven divisions, including empty ones."""

        reports: list[dict[str, object]] = []
        for division, spec in DIVISION_SPECS.items():
            bundle = self._bundles.get(division)
            reports.append(
                {
                    "division": division.value,
                    "title": spec.title,
                    "scope": spec.scope,
                    "state": spec.state.value,
                    "providers": list(spec.providers),
                    "registered": bundle is not None,
                    "execution_available": bool(bundle and bundle.execution),
                    "notes": spec.notes,
                }
            )
        return reports


def build_default_registry() -> DivisionRegistry:
    """Register the division boundaries that exist today.

    Deriv has market data and execution; crypto has public market data only. The
    remaining divisions are reported from :data:`DIVISION_SPECS` so they are
    visible without being presented as working integrations.
    """

    registry = DivisionRegistry()
    registry.register(
        DivisionBundle(
            spec=DIVISION_SPECS[MarketDivision.DERIV],
            market_data=DerivMarketDataAdapter(),
            execution=DerivExecutionAdapter(),
        )
    )
    registry.register(
        DivisionBundle(
            spec=DIVISION_SPECS[MarketDivision.CRYPTO],
            market_data=CoinbaseMarketDataAdapter(),
        )
    )
    return registry


division_registry = build_default_registry()
