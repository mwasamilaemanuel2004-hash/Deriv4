"""Market-aware position sizing for the execution gateway.

Every formula lives in ``app.markets.sizing``. This module decides which one a
given order needs, feeds it the venue's contract specification, and returns a
record of what was used so the number can be audited later. It does not invent a
formula of its own and it never rounds a quantity up.

Two methods are possible, and the outcome always says which one ran:

``risk_budget``
    The venue publishes a contract specification and the intent carries a stop
    and a risk fraction. The size is whatever loses at most ``risk_fraction`` of
    equity if the stop is hit.

``notional_cap``
    No usable specification or no stop. The size is the risk-approved notional
    divided by the price. This is the honest fallback: it caps exposure but it
    cannot tell you what the trade risks, so ``estimated_risk`` stays ``None``.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from enum import StrEnum

from app.markets import sizing as market_sizing

ZERO = Decimal("0")
ONE = Decimal("1")


class SizingKind(StrEnum):
    """The contract mechanics a venue declares for an instrument."""

    SPOT = "spot"
    CFD = "cfd"
    FOREX = "forex"
    FUTURES = "futures"
    DERIV_STAKE = "deriv_stake"


class SizingSpecError(ValueError):
    """The declared contract specification is incomplete for its kind."""


@dataclass(frozen=True)
class ContractSpec:
    """A venue's contract specification, as far as sizing needs it.

    Fields are optional because each ``kind`` needs a different subset;
    ``validate`` enforces the subset instead of leaving a formula to read a
    ``None`` as zero.
    """

    kind: SizingKind
    source: str = ""
    contract_size: Decimal | None = None
    contract_multiplier: Decimal = ONE
    leverage: Decimal = ONE
    tick_value: Decimal | None = None
    pip_size: Decimal | None = None
    max_lot: Decimal | None = None
    inverse: bool = False
    initial_margin: Decimal | None = None
    maintenance_margin: Decimal | None = None
    min_stake: Decimal | None = None
    max_stake: Decimal | None = None
    stake_step: Decimal | None = None

    def validate(self) -> None:
        required: tuple[str, ...]
        if self.kind is SizingKind.FOREX:
            required = ("contract_size", "pip_size", "max_lot")
        elif self.kind is SizingKind.CFD:
            required = ("tick_value",)
        elif self.kind is SizingKind.FUTURES:
            required = ("initial_margin", "maintenance_margin", "tick_value")
        elif self.kind is SizingKind.DERIV_STAKE:
            required = ("min_stake", "max_stake", "stake_step")
        else:
            required = ()
        missing = [name for name in required if getattr(self, name) is None]
        if missing:
            raise SizingSpecError(f"{self.kind.value} spec is missing {', '.join(missing)}")
        if self.contract_multiplier <= ZERO:
            raise SizingSpecError("contract_multiplier must be positive")
        if self.leverage <= ZERO:
            raise SizingSpecError("leverage must be positive")

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind.value,
            "source": self.source,
            "contract_size": None if self.contract_size is None else str(self.contract_size),
            "contract_multiplier": str(self.contract_multiplier),
            "leverage": str(self.leverage),
            "tick_value": None if self.tick_value is None else str(self.tick_value),
            "pip_size": None if self.pip_size is None else str(self.pip_size),
            "inverse": self.inverse,
        }


@dataclass(frozen=True)
class SizingOutcome:
    """What was computed, from what inputs, and how it was rounded."""

    method: str
    quantity: Decimal
    units: str
    formula: str
    inputs: dict[str, str]
    rounding: str
    estimated_risk: Decimal | None
    verification: str
    notes: tuple[str, ...] = ()
    # The constraint that produced the final quantity. ``method`` names the
    # formula that ran; a risk-budget size trimmed by the notional cap has
    # ``method="risk_budget"`` and ``binding="notional_cap"``.
    binding: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "method": self.method,
            "binding": self.binding or self.method,
            "quantity": str(self.quantity),
            "units": self.units,
            "formula": self.formula,
            "inputs": dict(self.inputs),
            "rounding": self.rounding,
            "estimated_risk": None if self.estimated_risk is None else str(self.estimated_risk),
            "verification": self.verification,
            "notes": list(self.notes),
        }


def _cap_to_requested(
    outcome: SizingOutcome, *, requested_quantity: Decimal | None, step: Decimal
) -> SizingOutcome:
    """Lower the size to the strategy's request. Never raises it."""

    if requested_quantity is None or requested_quantity >= outcome.quantity:
        return outcome
    quantity = market_sizing.floor_to_step(requested_quantity, step)
    if quantity <= ZERO:
        raise market_sizing.SizingError("the requested quantity is below one quantity step")
    estimated_risk = (
        None if outcome.estimated_risk is None else outcome.estimated_risk * quantity / outcome.quantity
    )
    notes = outcome.notes + (f"quantity reduced from {outcome.quantity} to {quantity} by the requested size",)
    return replace(
        outcome, quantity=quantity, estimated_risk=estimated_risk, notes=notes, binding="requested"
    )


def _notional_per_unit(*, kind: SizingKind, entry: Decimal, spec: ContractSpec) -> Decimal:
    """Notional carried by one unit of the quantity the venue quotes."""

    if kind is SizingKind.FOREX:
        assert spec.contract_size is not None
        return spec.contract_size
    if kind is SizingKind.FUTURES:
        return entry * spec.contract_multiplier
    if kind is SizingKind.SPOT:
        return entry * spec.contract_multiplier
    return entry


def _risk_per_unit(
    *, kind: SizingKind, entry: Decimal, stop: Decimal, spec: ContractSpec, rules_tick: Decimal
) -> Decimal:
    """Money lost per unit of quantity if the stop is hit."""

    distance = abs(entry - stop)
    if kind is SizingKind.FOREX:
        assert spec.contract_size is not None
        return distance * spec.contract_size
    if kind is SizingKind.CFD:
        assert spec.tick_value is not None
        return (distance / rules_tick) * spec.tick_value
    if kind is SizingKind.FUTURES:
        assert spec.tick_value is not None
        return (distance / rules_tick) * spec.tick_value
    if spec.inverse:
        return abs(spec.contract_multiplier * (ONE - stop / entry))
    return distance * spec.contract_multiplier


def size_position(
    *,
    quantity_step: Decimal,
    min_quantity: Decimal,
    min_notional: Decimal,
    tick_size: Decimal,
    approved_notional: Decimal,
    equity: Decimal,
    entry: Decimal | None,
    stop: Decimal | None,
    risk_fraction: Decimal | None,
    spec: ContractSpec | None,
    requested_quantity: Decimal | None = None,
) -> SizingOutcome:
    """Size an order from a risk budget, then cap it by the risk-approved notional.

    ``requested_quantity`` is the size the strategy asked for. It can only lower
    the result: sizing never sends more than either the budget or the request.

    Raises ``market_sizing.RiskBudgetError`` when the smallest order the venue
    accepts is larger than the budget, and ``market_sizing.SizingError`` when the
    inputs cannot produce an order at all.
    """

    if spec is not None:
        spec.validate()

    if spec is not None and spec.kind is SizingKind.DERIV_STAKE and risk_fraction is not None:
        return _cap_to_requested(
            _risk_budget_size(
                spec=spec,
                quantity_step=quantity_step,
                min_quantity=min_quantity,
                min_notional=min_notional,
                tick_size=tick_size,
                approved_notional=approved_notional,
                equity=equity,
                entry=None,
                stop=None,
                risk_fraction=risk_fraction,
            ),
            requested_quantity=requested_quantity,
            step=quantity_step,
        )

    if (
        spec is not None
        and spec.kind is not SizingKind.DERIV_STAKE
        and risk_fraction is not None
        and entry is not None
        and stop is not None
        and entry != stop
    ):
        return _cap_to_requested(
            _risk_budget_size(
                spec=spec,
                quantity_step=quantity_step,
                min_quantity=min_quantity,
                min_notional=min_notional,
                tick_size=tick_size,
                approved_notional=approved_notional,
                equity=equity,
                entry=entry,
                stop=stop,
                risk_fraction=risk_fraction,
            ),
            requested_quantity=requested_quantity,
            step=quantity_step,
        )

    return _cap_to_requested(
        _notional_cap_size(
            quantity_step=quantity_step,
            min_quantity=min_quantity,
            min_notional=min_notional,
            tick_size=tick_size,
            approved_notional=approved_notional,
            entry=entry,
            stop=stop,
            spec=spec,
        ),
        requested_quantity=requested_quantity,
        step=quantity_step,
    )


def _risk_budget_size(
    *,
    spec: ContractSpec,
    quantity_step: Decimal,
    min_quantity: Decimal,
    min_notional: Decimal,
    tick_size: Decimal,
    approved_notional: Decimal,
    equity: Decimal,
    entry: Decimal | None,
    stop: Decimal | None,
    risk_fraction: Decimal,
) -> SizingOutcome:
    budget = market_sizing.risk_budget(equity, risk_fraction)
    binding = "risk_budget"
    notes: list[str] = []
    quantity: Decimal
    units: str
    formula: str
    # Dispatch guarantees a stake has no entry or stop and the other kinds do.
    entry_value = entry if entry is not None else ZERO
    stop_value = stop if stop is not None else ZERO

    if spec.kind is SizingKind.FOREX:
        assert spec.contract_size is not None and spec.pip_size is not None and spec.max_lot is not None
        stop_pips = abs(entry_value - stop_value) / spec.pip_size
        quantity = market_sizing.forex_position_size(
            equity=equity,
            risk_fraction=risk_fraction,
            stop_pips=stop_pips,
            spec=market_sizing.ForexSpec(
                symbol="",
                contract_size=spec.contract_size,
                pip_size=spec.pip_size,
                min_lot=min_quantity,
                max_lot=spec.max_lot,
                lot_step=quantity_step,
                leverage=spec.leverage,
            ),
        )
        units = "lots"
        formula = "floor(budget / (stop_pips * pip_value), lot_step)"
    elif spec.kind is SizingKind.CFD:
        assert spec.tick_value is not None
        stop_ticks = abs(entry_value - stop_value) / tick_size
        quantity = market_sizing.cfd_position_size(
            equity=equity,
            risk_fraction=risk_fraction,
            stop_ticks=stop_ticks,
            spec=market_sizing.CfdSpec(
                symbol="",
                tick_size=tick_size,
                tick_value=spec.tick_value,
                min_quantity=min_quantity,
                quantity_step=quantity_step,
                leverage=spec.leverage,
            ),
        )
        units = "units"
        formula = "floor(budget / (stop_ticks * tick_value), quantity_step)"
    elif spec.kind is SizingKind.FUTURES:
        assert spec.tick_value is not None
        assert spec.initial_margin is not None and spec.maintenance_margin is not None
        stop_ticks = abs(entry_value - stop_value) / tick_size
        contracts = market_sizing.futures_position_size(
            equity=equity,
            risk_fraction=risk_fraction,
            stop_ticks=stop_ticks,
            spec=market_sizing.FuturesSpec(
                symbol="",
                multiplier=spec.contract_multiplier,
                tick_size=tick_size,
                tick_value=spec.tick_value,
                initial_margin=spec.initial_margin,
                maintenance_margin=spec.maintenance_margin,
            ),
        )
        quantity = Decimal(contracts)
        units = "contracts"
        formula = "floor(budget / (stop_ticks * tick_value))"
    elif spec.kind is SizingKind.DERIV_STAKE:
        assert spec.min_stake is not None and spec.max_stake is not None and spec.stake_step is not None
        quantity = market_sizing.deriv_stake_size(
            equity=equity,
            risk_fraction=risk_fraction,
            spec=market_sizing.DerivSpec(
                symbol="",
                min_stake=spec.min_stake,
                max_stake=spec.max_stake,
                stake_step=spec.stake_step,
            ),
        )
        units = "stake"
        formula = "min(floor(budget, stake_step), max_stake)"
        if approved_notional < quantity:
            capped = market_sizing.floor_to_step(approved_notional, spec.stake_step)
            if capped < spec.min_stake:
                raise market_sizing.RiskBudgetError(
                    f"risk cap {approved_notional} is below the minimum stake {spec.min_stake}"
                )
            notes.append(f"stake reduced from {quantity} to {capped} by the risk-approved notional")
            quantity = capped
            binding = "notional_cap"
        return SizingOutcome(
            method="risk_budget",
            quantity=quantity,
            units=units,
            formula=formula,
            inputs=_inputs(
                equity=equity,
                risk_fraction=risk_fraction,
                budget=budget,
                entry=entry_value,
                stop=stop_value,
                approved_notional=approved_notional,
            ),
            rounding=f"floor to stake step {spec.stake_step}",
            estimated_risk=quantity,
            verification="venue_spec",
            notes=tuple(notes),
            binding=binding,
        )
    else:
        quantity = market_sizing.crypto_position_size(
            equity=equity,
            risk_fraction=risk_fraction,
            entry=entry_value,
            stop=stop_value,
            spec=market_sizing.CryptoSpec(
                symbol="",
                quantity_step=quantity_step,
                min_quantity=min_quantity,
                min_notional=min_notional,
                contract_multiplier=spec.contract_multiplier,
                inverse=spec.inverse,
                leverage=spec.leverage,
            ),
        )
        units = "contracts" if spec.inverse else "base units"
        formula = (
            "floor(budget / |multiplier * (1 - stop/entry)|, quantity_step)"
            if spec.inverse
            else "floor(budget / (|entry - stop| * multiplier), quantity_step)"
        )

    capped_quantity = market_sizing.floor_to_step(
        approved_notional / _notional_per_unit(kind=spec.kind, entry=entry_value, spec=spec), quantity_step
    )
    if capped_quantity < quantity:
        if capped_quantity < min_quantity:
            raise market_sizing.RiskBudgetError(
                f"risk cap {approved_notional} is below the minimum quantity {min_quantity}"
            )
        notes.append(f"quantity reduced from {quantity} to {capped_quantity} by the risk-approved notional")
        quantity = capped_quantity
        binding = "notional_cap"

    risk_per_unit = _risk_per_unit(
        kind=spec.kind, entry=entry_value, stop=stop_value, spec=spec, rules_tick=tick_size
    )
    return SizingOutcome(
        method="risk_budget",
        quantity=quantity,
        units=units,
        formula=formula,
        inputs=_inputs(
            equity=equity,
            risk_fraction=risk_fraction,
            budget=budget,
            entry=entry_value,
            stop=stop_value,
            approved_notional=approved_notional,
        ),
        rounding=f"floor to quantity step {quantity_step}",
        estimated_risk=quantity * risk_per_unit,
        verification="venue_spec",
        notes=tuple(notes),
        binding=binding,
    )


def _notional_cap_size(
    *,
    quantity_step: Decimal,
    min_quantity: Decimal,
    min_notional: Decimal,
    tick_size: Decimal,
    approved_notional: Decimal,
    entry: Decimal | None,
    stop: Decimal | None,
    spec: ContractSpec | None,
) -> SizingOutcome:
    if entry is None or entry <= ZERO:
        raise market_sizing.SizingError("a notional cap needs a reference price")
    raw = approved_notional / entry
    quantity = market_sizing.floor_to_step(raw, quantity_step)
    if quantity < min_quantity:
        raise market_sizing.RiskBudgetError(
            f"risk cap {approved_notional} buys {quantity}, below the minimum quantity {min_quantity}"
        )
    notional = quantity * entry
    if min_notional > ZERO and notional < min_notional:
        raise market_sizing.RiskBudgetError(
            f"risk cap {approved_notional} is below the venue minimum notional {min_notional}"
        )
    estimated_risk: Decimal | None = None
    notes = ["no verified contract specification was used, so the risk of the trade is unknown"]
    if stop is not None and spec is not None:
        estimated_risk = quantity * _risk_per_unit(
            kind=spec.kind, entry=entry, stop=stop, spec=spec, rules_tick=tick_size
        )
        notes = []
    return SizingOutcome(
        method="notional_cap",
        quantity=quantity,
        units="base units",
        formula="floor(approved_notional / price, quantity_step)",
        inputs={
            "approved_notional": str(approved_notional),
            "price": str(entry),
            "quantity_step": str(quantity_step),
        },
        rounding=f"floor to quantity step {quantity_step}",
        estimated_risk=estimated_risk,
        verification="notional_cap",
        notes=tuple(notes),
        binding="notional_cap",
    )


def _inputs(
    *,
    equity: Decimal,
    risk_fraction: Decimal,
    budget: Decimal,
    entry: Decimal | None,
    stop: Decimal | None,
    approved_notional: Decimal,
) -> dict[str, str]:
    distance = "n/a" if entry is None or stop is None else str(abs(entry - stop))
    return {
        "equity": str(equity),
        "risk_fraction": str(risk_fraction),
        "risk_budget": str(budget),
        "entry": "n/a" if entry is None else str(entry),
        "stop": "n/a" if stop is None else str(stop),
        "stop_distance": distance,
        "approved_notional": str(approved_notional),
    }
