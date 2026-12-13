"""Contracts shared by every market intelligence division.

A division is a vertical slice: market data -> intelligence -> strategy ->
hard risk -> execution. The contracts below are the only approved way for a
division to plug into the platform. Nothing here executes a trade; execution
adapters receive already-approved intents and must report broker confirmation
before a fill is recorded.
"""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from app.enums import CapabilityState, MarketDivision
from app.health import AdapterHealth


class DivisionContractError(ValueError):
    """Raised when a division bundle violates the architecture contract."""


@dataclass(frozen=True)
class Tick:
    timestamp: datetime
    price: Decimal


@dataclass(frozen=True)
class DataQuality:
    state: CapabilityState
    usable: bool
    reason: str
    freshness_seconds: float | None = None

    @classmethod
    def unavailable(cls, reason: str) -> "DataQuality":
        return cls(state=CapabilityState.UNAVAILABLE, usable=False, reason=reason)

    @classmethod
    def fresh(cls, freshness_seconds: float) -> "DataQuality":
        return cls(
            state=CapabilityState.VERIFIED,
            usable=True,
            reason="Data retrieved within the freshness budget.",
            freshness_seconds=freshness_seconds,
        )


@dataclass(frozen=True)
class MarketDataFrame:
    symbol: str
    division: MarketDivision
    source: str
    retrieved_at: datetime
    ticks: tuple[Tick, ...]
    quality: DataQuality

    @classmethod
    def empty(cls, symbol: str, division: MarketDivision, source: str, reason: str) -> "MarketDataFrame":
        return cls(
            symbol=symbol,
            division=division,
            source=source,
            retrieved_at=datetime.now(UTC),
            ticks=(),
            quality=DataQuality.unavailable(reason),
        )


@dataclass(frozen=True)
class InstrumentDescriptor:
    symbol: str
    display_name: str
    division: MarketDivision
    market: str = ""
    submarket: str = ""
    exchange_is_open: bool = False


@dataclass(frozen=True)
class MarketIntelligence:
    """Output of MBPI / regime / pattern modules."""

    symbol: str
    division: MarketDivision
    regime: str
    confidence: Decimal
    features: dict[str, object] = field(default_factory=dict)
    state: CapabilityState = CapabilityState.EXPERIMENTAL
    notes: str = ""


@dataclass(frozen=True)
class StrategyIntent:
    """What a strategy wants to do. Never an executed order."""

    strategy_key: str
    division: MarketDivision
    symbol: str
    direction: str  # "long" | "short" | "none"
    size: Decimal
    rationale: str
    confidence: Decimal = Decimal("0")


class MarketDataAdapter(ABC):
    provider: str
    division: MarketDivision
    capabilities: tuple[CapabilityState, ...]

    @abstractmethod
    async def health(self) -> AdapterHealth: ...

    @abstractmethod
    async def discover(self) -> Sequence[InstrumentDescriptor]: ...

    @abstractmethod
    async def fetch_ticks(self, symbol: str, count: int) -> MarketDataFrame: ...


class IntelligenceModule(ABC):
    name: str
    division: MarketDivision
    state: CapabilityState

    @abstractmethod
    async def analyse(self, frame: MarketDataFrame) -> MarketIntelligence: ...


class StrategyEngine(ABC):
    key: str
    division: MarketDivision
    state: CapabilityState

    @abstractmethod
    def evaluate(self, intelligence: MarketIntelligence) -> StrategyIntent: ...


class ExecutionAdapter(ABC):
    """Broker execution boundary. Implementations must report confirmations."""

    provider: str
    divisions: tuple[MarketDivision, ...]
    state: CapabilityState

    @abstractmethod
    async def health(self) -> AdapterHealth: ...


@dataclass(frozen=True)
class DivisionSpec:
    division: MarketDivision
    title: str
    scope: str
    providers: tuple[str, ...]
    state: CapabilityState
    notes: str = ""


@dataclass
class DivisionBundle:
    """The complete, independently owned slice for one market division."""

    spec: DivisionSpec
    market_data: MarketDataAdapter | None = None
    intelligence: tuple[IntelligenceModule, ...] = ()
    strategies: tuple[StrategyEngine, ...] = ()
    execution: ExecutionAdapter | None = None

    @property
    def division(self) -> MarketDivision:
        return self.spec.division

    def validate(self) -> None:
        if self.market_data is not None and self.market_data.division is not self.division:
            raise DivisionContractError(
                f"{self.division.value}: market data adapter belongs to {self.market_data.division.value}"
            )
        for module in self.intelligence:
            if module.division is not self.division:
                raise DivisionContractError(
                    f"{self.division.value}: intelligence module {module.name} belongs to {module.division.value}"
                )
        for strategy in self.strategies:
            if strategy.division is not self.division:
                raise DivisionContractError(
                    f"{self.division.value}: strategy {strategy.key} belongs to {strategy.division.value}"
                )
        if self.execution is not None and self.division not in self.execution.divisions:
            raise DivisionContractError(
                f"{self.division.value}: execution adapter {self.execution.provider} does not declare this division"
            )

    def capability_report(self) -> dict[str, object]:
        self.validate()
        return {
            "division": self.division.value,
            "title": self.spec.title,
            "state": self.spec.state.value,
            "providers": list(self.spec.providers),
            "components": {
                "market_data": None if self.market_data is None else self.market_data.provider,
                "intelligence": [module.name for module in self.intelligence],
                "strategies": [strategy.key for strategy in self.strategies],
                "execution": None if self.execution is None else self.execution.provider,
            },
            "execution_available": self.execution is not None,
            "notes": self.spec.notes,
        }
