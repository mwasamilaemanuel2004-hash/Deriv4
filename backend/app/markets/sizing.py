"""Market-aware position sizing.

One formula cannot size every market: a forex lot is 100,000 units of the base
currency, a crypto order is a base-asset quantity with a step size and a minimum
notional, a futures contract is an integer multiple of a multiplier and a tick,
and a Deriv contract is a stake with a payout.

Every function here:

* sizes from a risk budget, never from a desired notional;
* rounds **down** to the provider's step, never up;
* raises ``RiskBudgetError`` when the smallest valid order exceeds the budget,
  instead of silently increasing risk;
* returns Decimal, so a caller cannot reintroduce a float rounding error.

Hard Risk still has the final veto: this module computes a size, it does not
approve a trade.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal

ZERO = Decimal(0)
ONE = Decimal(1)


class RiskBudgetError(ValueError):
    """The smallest order the provider accepts is larger than the risk budget."""


class SizingError(ValueError):
    """The inputs cannot produce a valid order."""


def _positive(name: str, value: Decimal) -> Decimal:
    if value <= ZERO:
        raise SizingError(f"{name} must be positive, got {value}")
    return value


def _check_risk(risk_fraction: Decimal) -> Decimal:
    if not ZERO < risk_fraction <= ONE:
        raise SizingError(f"risk_fraction must be in (0, 1], got {risk_fraction}")
    return risk_fraction


def floor_to_step(quantity: Decimal, step: Decimal) -> Decimal:
    """Round a quantity down to the provider's step size."""

    _positive("step", step)
    return (quantity / step).to_integral_value(rounding=ROUND_DOWN) * step


def notional_exposure(quantity: Decimal, price: Decimal, contract_multiplier: Decimal = ONE) -> Decimal:
    return quantity * price * contract_multiplier


def margin_required(notional: Decimal, leverage: Decimal) -> Decimal:
    _positive("leverage", leverage)
    return notional / leverage


def risk_budget(equity: Decimal, risk_fraction: Decimal) -> Decimal:
    """The money a single trade may lose if the stop is hit."""

    return _positive("equity", equity) * _check_risk(risk_fraction)


# --- forex ------------------------------------------------------------------


@dataclass(frozen=True)
class ForexSpec:
    """A forex contract, as the broker publishes it."""

    symbol: str
    contract_size: Decimal
    pip_size: Decimal
    min_lot: Decimal
    max_lot: Decimal
    lot_step: Decimal
    leverage: Decimal

    def pip_value(self, quote_to_account_rate: Decimal = ONE) -> Decimal:
        """Value of one pip for one lot, in the account currency."""

        return self.contract_size * self.pip_size * quote_to_account_rate


def forex_position_size(
    *,
    equity: Decimal,
    risk_fraction: Decimal,
    stop_pips: Decimal,
    spec: ForexSpec,
    quote_to_account_rate: Decimal = ONE,
) -> Decimal:
    """Lots such that a stop of ``stop_pips`` loses at most the risk budget.

    Example: equity 10,000, risk 1%, stop 20 pips, EURUSD (pip value 10 USD per
    standard lot) -> 100 / (20 * 10) = 0.5 lots.
    """

    budget = risk_budget(equity, risk_fraction)
    per_lot = _positive("stop_pips", stop_pips) * spec.pip_value(quote_to_account_rate)
    lots = floor_to_step(budget / per_lot, spec.lot_step)
    if lots < spec.min_lot:
        raise RiskBudgetError(
            f"{spec.symbol}: risk budget {budget} buys {lots} lots, below the minimum {spec.min_lot}"
        )
    if lots > spec.max_lot:
        lots = floor_to_step(spec.max_lot, spec.lot_step)
    notional = notional_exposure(lots * spec.contract_size, ONE)
    if margin_required(notional, spec.leverage) > equity:
        raise RiskBudgetError(f"{spec.symbol}: {lots} lots needs more margin than the equity provides")
    return lots


# --- contracts for difference and indices -----------------------------------


@dataclass(frozen=True)
class CfdSpec:
    symbol: str
    tick_size: Decimal
    tick_value: Decimal
    min_quantity: Decimal
    quantity_step: Decimal
    leverage: Decimal


def cfd_position_size(
    *,
    equity: Decimal,
    risk_fraction: Decimal,
    stop_ticks: Decimal,
    spec: CfdSpec,
) -> Decimal:
    """Units such that a stop of ``stop_ticks`` loses at most the risk budget."""

    budget = risk_budget(equity, risk_fraction)
    risk_per_unit = _positive("stop_ticks", stop_ticks) * spec.tick_value
    quantity = floor_to_step(budget / risk_per_unit, spec.quantity_step)
    if quantity < spec.min_quantity:
        raise RiskBudgetError(
            f"{spec.symbol}: risk budget {budget} buys {quantity}, below the minimum {spec.min_quantity}"
        )
    notional = quantity * spec.tick_size
    if margin_required(notional, spec.leverage) > equity:
        raise RiskBudgetError(f"{spec.symbol}: {quantity} units needs more margin than the equity provides")
    return quantity


# --- crypto -----------------------------------------------------------------


@dataclass(frozen=True)
class CryptoSpec:
    symbol: str
    quantity_step: Decimal
    min_quantity: Decimal
    min_notional: Decimal
    contract_multiplier: Decimal = ONE
    inverse: bool = False
    leverage: Decimal = ONE


def crypto_position_size(
    *,
    equity: Decimal,
    risk_fraction: Decimal,
    entry: Decimal,
    stop: Decimal,
    spec: CryptoSpec,
) -> Decimal:
    """Base-asset quantity for a long or short with a stop.

    Linear contracts: quantity is the base asset, and the loss per unit is the
    stop distance. Inverse contracts: quantity is a number of contracts, each
    worth ``multiplier`` units of the quote currency, so the loss per contract is
    ``multiplier * |1 - stop/entry|``.
    """

    _positive("entry", entry)
    _positive("stop", stop)
    if entry == stop:
        raise SizingError("entry and stop cannot be equal")
    budget = risk_budget(equity, risk_fraction)
    if spec.inverse:
        risk_per_contract = abs(spec.contract_multiplier * (ONE - stop / entry))
    else:
        risk_per_contract = abs(entry - stop) * spec.contract_multiplier
    quantity = floor_to_step(budget / risk_per_contract, spec.quantity_step)
    if quantity < spec.min_quantity:
        raise RiskBudgetError(
            f"{spec.symbol}: risk budget {budget} buys {quantity}, below the minimum {spec.min_quantity}"
        )
    # An inverse contract is quoted in the quote currency, so its notional is the
    # contract count times the multiplier; a linear contract is quantity * price.
    notional = (
        quantity * spec.contract_multiplier
        if spec.inverse
        else notional_exposure(quantity, entry, spec.contract_multiplier)
    )
    if notional < spec.min_notional:
        raise RiskBudgetError(
            f"{spec.symbol}: notional {notional} is below the exchange minimum {spec.min_notional}"
        )
    if margin_required(notional, spec.leverage) > equity:
        raise RiskBudgetError(f"{spec.symbol}: {quantity} needs more margin than the equity provides")
    return quantity


# --- futures ----------------------------------------------------------------


@dataclass(frozen=True)
class FuturesSpec:
    symbol: str
    multiplier: Decimal
    tick_size: Decimal
    tick_value: Decimal
    initial_margin: Decimal
    maintenance_margin: Decimal


def futures_position_size(
    *,
    equity: Decimal,
    risk_fraction: Decimal,
    stop_ticks: Decimal,
    spec: FuturesSpec,
) -> int:
    """Whole contracts. Never fractional, never rounded up."""

    budget = risk_budget(equity, risk_fraction)
    risk_per_contract = _positive("stop_ticks", stop_ticks) * spec.tick_value
    contracts = int(budget // risk_per_contract)
    if contracts < 1:
        raise RiskBudgetError(
            f"{spec.symbol}: risk budget {budget} is below one contract ({risk_per_contract} per contract)"
        )
    if contracts * spec.initial_margin > equity:
        raise RiskBudgetError(
            f"{spec.symbol}: {contracts} contracts need more initial margin than the equity"
        )
    return contracts


# --- Deriv ------------------------------------------------------------------


@dataclass(frozen=True)
class DerivSpec:
    symbol: str
    min_stake: Decimal
    max_stake: Decimal
    stake_step: Decimal


def deriv_stake_size(*, equity: Decimal, risk_fraction: Decimal, spec: DerivSpec) -> Decimal:
    """A stake is the maximum loss on a Deriv contract, so the budget is the stake."""

    budget = risk_budget(equity, risk_fraction)
    stake = floor_to_step(budget, spec.stake_step)
    if stake < spec.min_stake:
        raise RiskBudgetError(
            f"{spec.symbol}: risk budget {budget} is below the minimum stake {spec.min_stake}"
        )
    return min(stake, spec.max_stake)


# --- risk measures ----------------------------------------------------------


def atr_stop_distance(atr: Decimal, multiple: Decimal = Decimal("1.5")) -> Decimal:
    """Stop distance in price units from an ATR."""

    return _positive("atr", atr) * _positive("multiple", multiple)


def volatility_adjusted_quantity(
    *,
    equity: Decimal,
    risk_fraction: Decimal,
    atr: Decimal,
    multiple: Decimal,
    quantity_step: Decimal,
) -> Decimal:
    """Quantity whose ATR-based stop loses at most the risk budget."""

    budget = risk_budget(equity, risk_fraction)
    return floor_to_step(budget / atr_stop_distance(atr, multiple), quantity_step)


def portfolio_exposure(positions: list[tuple[Decimal, Decimal]]) -> tuple[Decimal, Decimal]:
    """(gross, net) notional from a list of (signed_quantity, price)."""

    gross = sum((abs(quantity) * price for quantity, price in positions), ZERO)
    net = sum((quantity * price for quantity, price in positions), ZERO)
    return gross, net


def correlated_risk(positions: list[tuple[Decimal, Decimal]], correlation: Decimal) -> Decimal:
    """Risk of two correlated legs: sqrt(a^2 + b^2 + 2ab*rho) with a, b notional."""

    if len(positions) != 2:
        raise SizingError("correlated_risk needs exactly two positions")
    if not -ONE <= correlation <= ONE:
        raise SizingError(f"correlation must be in [-1, 1], got {correlation}")
    a = abs(positions[0][0] * positions[0][1])
    b = abs(positions[1][0] * positions[1][1])
    return (a * a + b * b + 2 * a * b * correlation).sqrt()


def risk_of_ruin(win_rate: Decimal, payoff_ratio: Decimal, risk_fraction: Decimal) -> Decimal:
    """Probability of losing the account under a fixed-fractional bet.

    Uses the gambler's-ruin approximation with independent trades, a constant
    win rate and a constant payoff. It is an estimate, not a prediction: real
    returns are not independent and the win rate is not known.
    """

    if not ZERO < win_rate < ONE:
        raise SizingError("win_rate must be in (0, 1)")
    _positive("payoff_ratio", payoff_ratio)
    _check_risk(risk_fraction)
    if payoff_ratio * win_rate <= ONE - win_rate:
        return ONE
    edge = win_rate * payoff_ratio - (ONE - win_rate)
    exponent = (ONE - risk_fraction) / risk_fraction
    return (ONE / (ONE + edge)) ** exponent if edge > ZERO else ONE
