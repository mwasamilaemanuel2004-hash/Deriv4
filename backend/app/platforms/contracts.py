"""Instrument identity: what a tradable thing is, and what it is not.

The directive's warning is the design rule here: spot is not a perpetual, a
perpetual is not a dated future, a future is not an option, an index CFD is not
an index, a crypto CFD is not a coin, and one venue's synthetic index is not
another's. Every one of those distinctions is a field, so a report cannot blur
them by accident.

An :class:`InstrumentSpec` carries only what a source actually said. A field that
was not read from an authorized account or a documented dataset is ``None``, and
``asserted`` says whether any value came from a source at all. Nothing is filled
in with a plausible default.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum

from app.capabilities.contracts import OperationalState
from app.enums import MarketDivision


class InstrumentKind(StrEnum):
    SPOT = "spot"
    PERPETUAL = "perpetual"
    DATED_FUTURE = "dated_future"
    OPTION = "option"
    CFD = "cfd"
    SYNTHETIC = "synthetic"


class Environment(StrEnum):
    DEMO = "demo"
    REAL = "real"


class MarginMode(StrEnum):
    NONE = "none"
    CROSS = "cross"
    ISOLATED = "isolated"


@dataclass(frozen=True)
class InstrumentSpec:
    """One instrument on one venue. Unset means unknown, never "typical"."""

    symbol: str
    display_name: str
    venue: str
    division: MarketDivision
    kind: InstrumentKind
    underlying: str = ""
    quote_currency: str = ""
    contract_size: Decimal | None = None
    tick_size: Decimal | None = None
    min_volume: Decimal | None = None
    volume_step: Decimal | None = None
    max_leverage: Decimal | None = None
    maintenance_margin_rate: Decimal | None = None
    margin_mode: MarginMode = MarginMode.NONE
    maker_fee_bps: Decimal | None = None
    taker_fee_bps: Decimal | None = None
    funding_interval_hours: int | None = None
    expiry: str | None = None
    strike: Decimal | None = None
    option_type: str | None = None
    #: What the volume column means for this instrument, if anything.
    #: "spot base volume", "contracts", "quote volume", "unknown".
    volume_semantics: str = "unknown"
    #: Whether a dataset for this instrument is registered and decision-grade.
    data_state: OperationalState = OperationalState.DATA_REQUIRED
    #: Where the values above came from. Empty when nothing was read.
    source: str = ""
    notes: str = ""

    @property
    def asserted(self) -> bool:
        """True only when a source supplied at least one contract value."""

        values = (
            self.contract_size,
            self.tick_size,
            self.min_volume,
            self.volume_step,
            self.max_leverage,
            self.maintenance_margin_rate,
            self.maker_fee_bps,
            self.taker_fee_bps,
        )
        return bool(self.source) and any(value is not None for value in values)

    def as_dict(self) -> dict[str, object]:
        def number(value: Decimal | None) -> str | None:
            return str(value) if value is not None else None

        return {
            "symbol": self.symbol,
            "display_name": self.display_name,
            "venue": self.venue,
            "division": self.division.value,
            "kind": self.kind.value,
            "underlying": self.underlying,
            "quote_currency": self.quote_currency,
            "contract_size": number(self.contract_size),
            "tick_size": number(self.tick_size),
            "min_volume": number(self.min_volume),
            "volume_step": number(self.volume_step),
            "max_leverage": number(self.max_leverage),
            "maintenance_margin_rate": number(self.maintenance_margin_rate),
            "margin_mode": self.margin_mode.value,
            "maker_fee_bps": number(self.maker_fee_bps),
            "taker_fee_bps": number(self.taker_fee_bps),
            "funding_interval_hours": self.funding_interval_hours,
            "expiry": self.expiry,
            "strike": number(self.strike),
            "option_type": self.option_type,
            "volume_semantics": self.volume_semantics,
            "data_state": self.data_state.value,
            "source": self.source,
            "asserted": self.asserted,
            "notes": self.notes,
        }


def validate_spec(spec: InstrumentSpec) -> tuple[str, ...]:
    """Semantic checks that no amount of documentation can satisfy.

    Each finding is a claim the instrument makes that cannot be true, not a
    missing field: an unasserted spec is already visible as ``asserted=False``.
    """

    findings: list[str] = []
    if spec.kind is InstrumentKind.SPOT:
        if spec.funding_interval_hours is not None:
            findings.append("spot pays no funding; a funding interval is meaningless")
        if spec.maintenance_margin_rate is not None:
            findings.append("spot has no liquidation price; a maintenance margin is meaningless")
        if spec.margin_mode is not MarginMode.NONE:
            findings.append("spot in this inventory is unlevered; margin mode must be none")
    if spec.kind is InstrumentKind.PERPETUAL:
        if spec.funding_interval_hours is None:
            findings.append("a perpetual needs its funding interval")
        if spec.expiry is not None:
            findings.append("a perpetual has no expiry")
        if spec.max_leverage is not None and spec.maintenance_margin_rate is None:
            findings.append("leverage without a maintenance margin rate cannot be liquidated correctly")
    if spec.kind in {InstrumentKind.DATED_FUTURE, InstrumentKind.OPTION} and not spec.expiry:
        findings.append(f"a {spec.kind.value} needs an expiry")
    if spec.kind is InstrumentKind.OPTION and spec.asserted and (spec.strike is None or not spec.option_type):
        findings.append("an asserted option needs a strike and a call/put flag")
    if spec.kind is InstrumentKind.OPTION and spec.funding_interval_hours is not None:
        findings.append("an option pays no funding")
    if spec.kind is InstrumentKind.CFD and spec.underlying == "":
        findings.append("a CFD must name the underlying it references")
    if spec.kind is InstrumentKind.CFD and spec.contract_size is None and spec.asserted:
        findings.append("an asserted CFD without a contract size cannot be sized")
    if not spec.quote_currency:
        findings.append("the quote currency is unknown")
    return tuple(findings)


@dataclass(frozen=True)
class InstrumentCatalogue:
    """A venue's instruments, each with the state of its evidence."""

    venue: str
    division: MarketDivision
    instruments: tuple[InstrumentSpec, ...]
    states: dict[str, int] = field(default_factory=dict)
    note: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "venue": self.venue,
            "division": self.division.value,
            "instruments": [spec.as_dict() for spec in self.instruments],
            "states": self.states,
            "note": self.note,
        }


@dataclass(frozen=True)
class PlatformRecord:
    """A selectable platform, with what is known and what is not."""

    platform_id: str
    display_name: str
    kind: str
    state: OperationalState
    environments: tuple[Environment, ...]
    divisions: tuple[MarketDivision, ...]
    account_types: tuple[str, ...]
    instrument_count: int
    integration_provider: str | None
    reason: str
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "platform_id": self.platform_id,
            "display_name": self.display_name,
            "kind": self.kind,
            "state": self.state.value,
            "environments": [item.value for item in self.environments],
            "divisions": [item.value for item in self.divisions],
            "account_types": list(self.account_types),
            "instrument_count": self.instrument_count,
            "integration_provider": self.integration_provider,
            "reason": self.reason,
            "notes": list(self.notes),
        }
