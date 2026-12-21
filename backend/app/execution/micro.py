"""What a small account can actually do at a venue, computed instead of hoped for.

The question "can this trade from 1 to 1000" has an arithmetic answer, and it is not
about strategy quality. It is about the venue's floor: a 5 USDT minimum notional, a
0.0001 BTC quantity step, a 0.1% fee on each side and a spread that must be crossed
twice. Below the floor no signal matters, because the order cannot be sent.

This module computes, for a given capital, price and venue rule set:

- the largest quantity that respects the step and fits the capital,
- whether that quantity clears the venue's minimum quantity and minimum notional,
- the round-trip cost in basis points and the move needed just to break even,
- how many full-size losing trades it takes to lose half the account, with and
  without a stop,
- the capital needed before the instrument is tradeable at all.

It never assumes a win rate, never projects a balance, and never rounds a quantity up
to make an order fit. Every number it prints is a function of the inputs it was given,
and the inputs carry a ``source`` so a reader can check them against the venue's own
exchange information.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_DOWN, Decimal

ZERO = Decimal("0")
ONE = Decimal("1")
HUNDRED = Decimal("100")
HALF = Decimal("0.5")


class MicroCapitalError(ValueError):
    """The rule set or the request cannot describe a real order."""


@dataclass(frozen=True)
class MicroRules:
    """One instrument's floor and costs at one venue.

    ``source`` is not decoration: a minimum notional copied from a blog is not the
    same evidence as one read from the venue's exchange information endpoint, and the
    plan prints the source it was given.
    """

    venue: str
    symbol: str
    min_notional: Decimal
    min_quantity: Decimal
    quantity_step: Decimal
    fee_bps: Decimal
    spread_bps: Decimal
    slippage_bps: Decimal
    source: str

    def __post_init__(self) -> None:
        if self.min_notional < ZERO:
            raise MicroCapitalError("min_notional cannot be negative")
        if self.min_quantity <= ZERO:
            raise MicroCapitalError("min_quantity must be positive")
        if self.quantity_step <= ZERO:
            raise MicroCapitalError("quantity_step must be positive")
        for name in ("fee_bps", "spread_bps", "slippage_bps"):
            if getattr(self, name) < ZERO:
                raise MicroCapitalError(f"{name} cannot be negative")
        if not self.source:
            raise MicroCapitalError("a rule set must name its source")

    @property
    def round_trip_cost_bps(self) -> Decimal:
        """Fee on both sides, slippage on both sides, and the spread crossed once."""
        return self.fee_bps * 2 + self.slippage_bps * 2 + self.spread_bps

    @property
    def round_trip_cost_fraction(self) -> Decimal:
        return self.round_trip_cost_bps / Decimal("10000")

    def as_dict(self) -> dict[str, object]:
        return {
            "venue": self.venue,
            "symbol": self.symbol,
            "min_notional": str(self.min_notional),
            "min_quantity": str(self.min_quantity),
            "quantity_step": str(self.quantity_step),
            "fee_bps": str(self.fee_bps),
            "spread_bps": str(self.spread_bps),
            "slippage_bps": str(self.slippage_bps),
            "round_trip_cost_bps": str(self.round_trip_cost_bps),
            "source": self.source,
        }


@dataclass(frozen=True)
class MicroPlan:
    """The arithmetic for one capital level. No forecast is included, by design."""

    capital: Decimal
    price: Decimal
    rules: MicroRules
    quantity: Decimal | None
    notional: Decimal | None
    executable: bool
    reason: str
    capital_required: Decimal
    breakeven_move_pct: Decimal
    cost_fraction_of_capital: Decimal | None
    losses_to_halve_with_stop: int | None
    adverse_move_to_halve_pct: Decimal | None

    def as_dict(self) -> dict[str, object]:
        return {
            "capital": str(self.capital),
            "price": str(self.price),
            "venue": self.rules.venue,
            "symbol": self.rules.symbol,
            "quantity": None if self.quantity is None else str(self.quantity),
            "notional": None if self.notional is None else str(self.notional),
            "executable": self.executable,
            "reason": self.reason,
            "capital_required": str(self.capital_required),
            "breakeven_move_pct": str(self.breakeven_move_pct),
            "cost_fraction_of_capital": (
                None if self.cost_fraction_of_capital is None else str(self.cost_fraction_of_capital)
            ),
            "losses_to_halve_with_stop": self.losses_to_halve_with_stop,
            "adverse_move_to_halve_pct": (
                None if self.adverse_move_to_halve_pct is None else str(self.adverse_move_to_halve_pct)
            ),
        }


def _align_down(value: Decimal, step: Decimal) -> Decimal:
    if step <= ZERO:
        raise MicroCapitalError("step must be positive")
    return (value / step).to_integral_value(rounding=ROUND_DOWN) * step


def capital_required(rules: MicroRules, price: Decimal) -> Decimal:
    """The smallest capital that can clear the venue floor, costs included."""
    if price <= ZERO:
        raise MicroCapitalError("price must be positive")
    by_notional = rules.min_notional
    by_quantity = rules.min_quantity * price
    floor = max(by_notional, by_quantity)
    # Rounded up: a "required" figure that is a cent short would not actually clear the
    # floor once costs are taken out of it.
    return (floor / (ONE - rules.round_trip_cost_fraction)).quantize(Decimal("0.01"), rounding=ROUND_CEILING)


def plan_micro_trade(
    *,
    capital: Decimal,
    price: Decimal,
    rules: MicroRules,
    stop_pct: Decimal | None = None,
) -> MicroPlan:
    """Size the largest order this capital can send, or say why it cannot send one."""
    if capital <= ZERO:
        raise MicroCapitalError("capital must be positive")
    if price <= ZERO:
        raise MicroCapitalError("price must be positive")
    if rules.round_trip_cost_fraction >= ONE:
        raise MicroCapitalError("round-trip costs consume the whole position")

    required = capital_required(rules, price)
    breakeven = rules.round_trip_cost_bps / HUNDRED

    spendable = capital * (ONE - rules.round_trip_cost_fraction)
    raw_quantity = spendable / price
    quantity = _align_down(raw_quantity, rules.quantity_step)
    if quantity <= ZERO:
        return MicroPlan(
            capital=capital,
            price=price,
            rules=rules,
            quantity=None,
            notional=None,
            executable=False,
            reason=(
                f"capital {capital} is below the venue floor: {rules.venue} needs at least "
                f"{required} for {rules.symbol} (min notional {rules.min_notional}, "
                f"min quantity {rules.min_quantity})"
            ),
            capital_required=required,
            breakeven_move_pct=breakeven,
            cost_fraction_of_capital=None,
            losses_to_halve_with_stop=None,
            adverse_move_to_halve_pct=None,
        )

    notional = quantity * price
    below_quantity = quantity < rules.min_quantity
    below_notional = notional < rules.min_notional
    executable = not (below_quantity or below_notional)
    if executable:
        reason = "clears the venue floor"
    elif below_quantity:
        reason = (
            f"quantity {quantity} is below the venue minimum {rules.min_quantity}; "
            f"{required} of capital is needed"
        )
    else:
        reason = (
            f"notional {notional} is below the venue minimum {rules.min_notional}; "
            f"{required} of capital is needed"
        )

    cost_fraction = (notional * rules.round_trip_cost_fraction) / capital
    losses_to_halve: int | None = None
    if stop_pct is not None:
        if stop_pct <= ZERO or stop_pct >= HUNDRED:
            raise MicroCapitalError("stop_pct must be between 0 and 100")
        per_loss_pct = stop_pct + breakeven
        losses_to_halve = int((HALF * HUNDRED / per_loss_pct).to_integral_value(rounding=ROUND_DOWN)) + 1
    adverse_move = HALF * HUNDRED - breakeven

    return MicroPlan(
        capital=capital,
        price=price,
        rules=rules,
        quantity=quantity,
        notional=notional,
        executable=executable,
        reason=reason,
        capital_required=required,
        breakeven_move_pct=breakeven,
        cost_fraction_of_capital=cost_fraction,
        losses_to_halve_with_stop=losses_to_halve,
        adverse_move_to_halve_pct=adverse_move,
    )


DEFAULT_LADDER: tuple[Decimal, ...] = (
    Decimal("1"),
    Decimal("5"),
    Decimal("10"),
    Decimal("25"),
    Decimal("50"),
    Decimal("100"),
    Decimal("250"),
    Decimal("500"),
    Decimal("1000"),
)


def capital_ladder(
    *,
    rules: MicroRules,
    price: Decimal,
    capitals: tuple[Decimal, ...] = DEFAULT_LADDER,
    stop_pct: Decimal | None = None,
) -> list[MicroPlan]:
    """The same arithmetic across a range of account sizes, smallest first."""
    ordered = tuple(sorted(capitals))
    return [
        plan_micro_trade(capital=capital, price=price, rules=rules, stop_pct=stop_pct) for capital in ordered
    ]


def first_tradeable_capital(
    *, rules: MicroRules, price: Decimal, capitals: tuple[Decimal, ...] = DEFAULT_LADDER
) -> Decimal | None:
    """The smallest capital in the ladder that can actually send an order."""
    for plan in capital_ladder(rules=rules, price=price, capitals=capitals):
        if plan.executable:
            return plan.capital
    return None


#: Rule sets for venues whose floors are published. The ``source`` field is the point:
#: these are inputs to arithmetic, and a caller must re-read them from the venue's own
#: exchange information before trading, because minimums change.
MICRO_REFERENCE_RULES: tuple[MicroRules, ...] = (
    MicroRules(
        venue="binance_spot",
        symbol="BTC/USDT",
        min_notional=Decimal("5"),
        min_quantity=Decimal("0.00001"),
        quantity_step=Decimal("0.00001"),
        fee_bps=Decimal("10"),
        spread_bps=Decimal("1"),
        slippage_bps=Decimal("2"),
        source=(
            "documented: Binance spot LOT_SIZE stepSize 0.00001 and MIN_NOTIONAL 5 USDT "
            "for BTCUSDT; 0.1% maker/taker base fee. Re-read from /api/v3/exchangeInfo "
            "before use."
        ),
    ),
    MicroRules(
        venue="coinbase_spot",
        symbol="BTC/USD",
        min_notional=Decimal("1"),
        min_quantity=Decimal("0.00000001"),
        quantity_step=Decimal("0.00000001"),
        fee_bps=Decimal("60"),
        spread_bps=Decimal("2"),
        slippage_bps=Decimal("3"),
        source=(
            "documented: Coinbase Exchange product BTC-USD base_min_size 0.00000001 and "
            "1 USD minimum order value; 0.6% taker fee at the base tier. Re-read from "
            "/products/BTC-USD before use."
        ),
    ),
    MicroRules(
        venue="kraken_spot",
        symbol="BTC/USD",
        min_notional=Decimal("0"),
        min_quantity=Decimal("0.0001"),
        quantity_step=Decimal("0.00000001"),
        fee_bps=Decimal("26"),
        spread_bps=Decimal("2"),
        slippage_bps=Decimal("3"),
        source=(
            "documented: Kraken XBTUSD ordermin 0.0001 BTC; 0.26% taker at the lowest "
            "volume tier. Re-read from /0/public/AssetPairs before use."
        ),
    ),
)


def micro_reference(venue: str) -> MicroRules:
    for rules in MICRO_REFERENCE_RULES:
        if rules.venue == venue:
            return rules
    raise MicroCapitalError(f"no reference rule set for {venue!r}")
