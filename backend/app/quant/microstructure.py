"""Market microstructure measurements.

These functions measure what a feed provides. Footprint, aggressor-side volume
and dark-pool activity need trade-level or venue-level data that this deployment
does not receive, so the functions exist and are tested on synthetic fixtures,
while the capability registry reports them as ``DATA_REQUIRED``. A metric that
was never applied to a real book must not be presented as an observation.

``slippage_bps`` is an explicit model, not a measurement: it says what a given
participation rate would cost under a square-root impact assumption.
"""

import numpy as np
from numpy.typing import ArrayLike, NDArray


class MicrostructureError(ValueError):
    """The inputs are not a valid book, trade or volume series."""


def _positive(values: ArrayLike, name: str) -> NDArray[np.float64]:
    array = np.asarray(values, dtype=float)
    if array.ndim != 1 or array.size == 0:
        raise MicrostructureError(f"{name} must be a non-empty 1-D array")
    if not np.all(np.isfinite(array)):
        raise MicrostructureError(f"{name} must be finite")
    if np.any(array <= 0):
        raise MicrostructureError(f"{name} must be strictly positive")
    return array


def quoted_spread(best_bid: float, best_ask: float) -> float:
    """Absolute spread in price units."""

    if best_bid <= 0 or best_ask <= 0:
        raise MicrostructureError("quotes must be positive")
    if best_ask < best_bid:
        raise MicrostructureError("best_ask must not be below best_bid")
    return float(best_ask - best_bid)


def relative_spread_bps(best_bid: float, best_ask: float) -> float:
    """Spread as basis points of the mid price."""

    mid = 0.5 * (best_bid + best_ask)
    if mid <= 0:
        raise MicrostructureError("mid price must be positive")
    return float(quoted_spread(best_bid, best_ask) / mid * 1e4)


def book_imbalance(bid_size: float, ask_size: float) -> float:
    """Depth imbalance in ``[-1, 1]``: positive means bid-heavy."""

    if bid_size < 0 or ask_size < 0:
        raise MicrostructureError("sizes must not be negative")
    total = bid_size + ask_size
    if total == 0:
        raise MicrostructureError("book is empty")
    return float((bid_size - ask_size) / total)


def microprice(best_bid: float, best_ask: float, bid_size: float, ask_size: float) -> float:
    """Size-weighted mid: leans towards the side with less size."""

    if bid_size < 0 or ask_size < 0:
        raise MicrostructureError("sizes must not be negative")
    total = bid_size + ask_size
    if total == 0:
        raise MicrostructureError("book is empty")
    return float((best_bid * ask_size + best_ask * bid_size) / total)


def vwap(prices: ArrayLike, volumes: ArrayLike) -> float:
    """Volume-weighted average price over the whole sample."""

    values = _positive(prices, "prices")
    sizes = np.asarray(volumes, dtype=float)
    if sizes.shape != values.shape:
        raise MicrostructureError("prices and volumes must have the same shape")
    if np.any(sizes < 0):
        raise MicrostructureError("volumes must not be negative")
    total = float(sizes.sum())
    if total == 0:
        raise MicrostructureError("total volume is zero")
    return float((values * sizes).sum() / total)


def anchored_vwap(prices: ArrayLike, volumes: ArrayLike, start_index: int = 0) -> NDArray[np.float64]:
    """Running VWAP from ``start_index`` to each bar, NaN before it starts."""

    values = _positive(prices, "prices")
    sizes = np.asarray(volumes, dtype=float)
    if sizes.shape != values.shape:
        raise MicrostructureError("prices and volumes must have the same shape")
    if not 0 <= start_index < values.size:
        raise MicrostructureError("start_index is outside the series")
    out = np.full(values.size, np.nan)
    cumulative_volume = np.cumsum(sizes[start_index:])
    cumulative_value = np.cumsum(values[start_index:] * sizes[start_index:])
    with np.errstate(invalid="ignore", divide="ignore"):
        out[start_index:] = np.where(cumulative_volume > 0, cumulative_value / cumulative_volume, np.nan)
    return out


def volume_profile(
    prices: ArrayLike, volumes: ArrayLike, *, bins: int = 20
) -> tuple[tuple[float, float], ...]:
    """Traded volume per price bucket, ascending by price."""

    values = _positive(prices, "prices")
    sizes = np.asarray(volumes, dtype=float)
    if sizes.shape != values.shape:
        raise MicrostructureError("prices and volumes must have the same shape")
    if bins < 1:
        raise MicrostructureError("bins must be at least 1")
    edges = np.linspace(values.min(), values.max(), bins + 1)
    if np.allclose(edges, edges[0]):
        return ((float(edges[0]), float(sizes.sum())),)
    centres = 0.5 * (edges[:-1] + edges[1:])
    index = np.clip(np.digitize(values, edges) - 1, 0, bins - 1)
    totals = np.bincount(index, weights=sizes, minlength=bins)
    return tuple((float(centre), float(total)) for centre, total in zip(centres, totals, strict=True))


def point_of_control(profile: tuple[tuple[float, float], ...]) -> float:
    """Price bucket with the most traded volume."""

    if not profile:
        raise MicrostructureError("profile is empty")
    return float(max(profile, key=lambda entry: entry[1])[0])


def order_flow_imbalance(buy_volume: float, sell_volume: float) -> float:
    """Aggressor imbalance in ``[-1, 1]``: positive means buyer-initiated."""

    if buy_volume < 0 or sell_volume < 0:
        raise MicrostructureError("volumes must not be negative")
    total = buy_volume + sell_volume
    if total == 0:
        raise MicrostructureError("no traded volume")
    return float((buy_volume - sell_volume) / total)


def amihud_illiquidity(returns: ArrayLike, dollar_volume: ArrayLike) -> float:
    """Mean absolute return per unit of dollar volume (scaled by 1e6)."""

    moves = np.asarray(returns, dtype=float)
    volumes = np.asarray(dollar_volume, dtype=float)
    if moves.shape != volumes.shape or moves.ndim != 1 or moves.size == 0:
        raise MicrostructureError("returns and dollar_volume must be equal 1-D arrays")
    if np.any(volumes <= 0):
        raise MicrostructureError("dollar_volume must be strictly positive")
    return float(np.mean(np.abs(moves) / volumes) * 1e6)


def slippage_bps(
    order_size: float, average_daily_volume: float, spread_bps: float, *, coefficient: float = 0.1
) -> float:
    """Modelled cost in bps: half-spread plus square-root impact.

    ``coefficient`` is an assumption, not a fitted value. Calibrating it needs
    real fills, which this deployment does not have.
    """

    if order_size <= 0 or average_daily_volume <= 0:
        raise MicrostructureError("sizes must be positive")
    if spread_bps < 0:
        raise MicrostructureError("spread_bps must not be negative")
    participation = min(order_size / average_daily_volume, 1.0)
    return float(0.5 * spread_bps + coefficient * 1e4 * np.sqrt(participation))


def execution_cost_bps(slippage: float, fee_bps: float = 0.0, funding_bps: float = 0.0) -> float:
    """Total round-trip cost estimate from its components."""

    if slippage < 0 or fee_bps < 0 or funding_bps < 0:
        raise MicrostructureError("cost components must not be negative")
    return float(slippage + fee_bps + funding_bps)
