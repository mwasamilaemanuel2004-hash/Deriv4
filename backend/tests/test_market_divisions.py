import unittest
from decimal import Decimal

from app.enums import CapabilityState, MarketDivision
from app.markets.contracts import (
    DivisionBundle,
    DivisionContractError,
    DivisionSpec,
    ExecutionAdapter,
    MarketDataAdapter,
    MarketDataFrame,
    MarketIntelligence,
    StrategyEngine,
    StrategyIntent,
)
from app.markets.registry import DIVISION_SPECS, DivisionRegistry, build_default_registry


class FakeMarketData(MarketDataAdapter):
    def __init__(self, division: MarketDivision) -> None:
        self.provider = "fake"
        self.division = division
        self.capabilities = (CapabilityState.EXPERIMENTAL,)

    async def health(self):  # type: ignore[no-untyped-def]
        raise NotImplementedError

    async def discover(self):  # type: ignore[no-untyped-def]
        return ()

    async def fetch_ticks(self, symbol: str, count: int) -> MarketDataFrame:
        return MarketDataFrame.empty(symbol, self.division, self.provider, "fake")


class FakeStrategy(StrategyEngine):
    def __init__(self, division: MarketDivision) -> None:
        self.key = "fake"
        self.division = division
        self.state = CapabilityState.EXPERIMENTAL

    def evaluate(self, intelligence: MarketIntelligence) -> StrategyIntent:
        return StrategyIntent(
            strategy_key=self.key,
            division=self.division,
            symbol=intelligence.symbol,
            direction="none",
            size=Decimal("0"),
            rationale="fake",
        )


class FakeExecution(ExecutionAdapter):
    def __init__(self, divisions: tuple[MarketDivision, ...]) -> None:
        self.provider = "fake"
        self.divisions = divisions
        self.state = CapabilityState.EXPERIMENTAL

    async def health(self):  # type: ignore[no-untyped-def]
        raise NotImplementedError


class MarketDivisionTests(unittest.TestCase):
    def test_all_seven_divisions_are_declared(self) -> None:
        self.assertEqual(len(DIVISION_SPECS), 7)
        self.assertEqual(
            {division.value for division in DIVISION_SPECS},
            {
                "deriv",
                "forex",
                "crypto",
                "stocks",
                "commodities",
                "indices",
                "metals",
            },
        )

    def test_deriv_and_crypto_are_the_only_implemented_divisions(self) -> None:
        implemented = [
            division for division, spec in DIVISION_SPECS.items() if spec.state is CapabilityState.IMPLEMENTED
        ]

        self.assertEqual(implemented, [MarketDivision.DERIV, MarketDivision.CRYPTO])
        for division, spec in DIVISION_SPECS.items():
            if division in (MarketDivision.DERIV, MarketDivision.CRYPTO):
                continue
            self.assertIs(spec.state, CapabilityState.UNAVAILABLE)

    def test_crypto_has_market_data_but_no_execution(self) -> None:
        bundle = build_default_registry().get(MarketDivision.CRYPTO)

        assert bundle is not None
        self.assertEqual(bundle.market_data.provider, "coinbase")
        self.assertIsNone(bundle.execution)
        self.assertFalse(bundle.capability_report()["execution_available"])

    def test_default_registry_reports_every_division(self) -> None:
        reports = build_default_registry().spec_reports()

        self.assertEqual(len(reports), 7)
        deriv = next(report for report in reports if report["division"] == "deriv")
        self.assertTrue(deriv["registered"])
        self.assertTrue(deriv["execution_available"])
        forex = next(report for report in reports if report["division"] == "forex")
        self.assertFalse(forex["registered"])
        self.assertFalse(forex["execution_available"])

    def test_cross_division_market_data_is_rejected(self) -> None:
        spec = DivisionSpec(
            division=MarketDivision.FOREX,
            title="Forex",
            scope="fx",
            providers=(),
            state=CapabilityState.UNAVAILABLE,
        )
        bundle = DivisionBundle(spec=spec, market_data=FakeMarketData(MarketDivision.DERIV))

        with self.assertRaises(DivisionContractError):
            bundle.validate()

    def test_cross_division_strategy_is_rejected(self) -> None:
        spec = DivisionSpec(
            division=MarketDivision.FOREX,
            title="Forex",
            scope="fx",
            providers=(),
            state=CapabilityState.UNAVAILABLE,
        )
        bundle = DivisionBundle(spec=spec, strategies=(FakeStrategy(MarketDivision.CRYPTO),))

        with self.assertRaises(DivisionContractError):
            bundle.validate()

    def test_execution_adapter_must_declare_division(self) -> None:
        spec = DivisionSpec(
            division=MarketDivision.METALS,
            title="Metals",
            scope="metals",
            providers=(),
            state=CapabilityState.UNAVAILABLE,
        )
        bundle = DivisionBundle(spec=spec, execution=FakeExecution((MarketDivision.DERIV,)))

        with self.assertRaises(DivisionContractError):
            bundle.validate()

    def test_duplicate_registration_is_rejected(self) -> None:
        registry = DivisionRegistry()
        spec = DIVISION_SPECS[MarketDivision.DERIV]
        registry.register(DivisionBundle(spec=spec))

        with self.assertRaises(DivisionContractError):
            registry.register(DivisionBundle(spec=spec))


if __name__ == "__main__":
    unittest.main()
