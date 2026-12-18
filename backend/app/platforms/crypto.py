"""The crypto instrument inventory: what each thing is, and what data exists for it.

Spot, perpetual, dated future and option are four different instruments with four
different risk mechanics. This inventory keeps them apart and records, per
instrument, whether a decision-grade dataset is registered.

The deployment registers one crypto dataset (`hf_crypto_3ltrashpanda`) covering
spot bars. No funding, open interest, liquidation or options dataset is
registered, so every derivative here is ``DATA_REQUIRED`` and says so. That is not
a gap in the taxonomy; it is the taxonomy telling the truth.

Contract values (tick size, contract size, fees, maintenance margin) are left
unset. They differ per venue and per account tier, and inventing a plausible value
would be the fabrication the directive forbids. They are read from an authorized
exchange account, which this deployment does not hold.
"""

from __future__ import annotations

from app.capabilities.contracts import OperationalState
from app.enums import MarketDivision
from app.platforms.contracts import (
    InstrumentCatalogue,
    InstrumentKind,
    InstrumentSpec,
    MarginMode,
    validate_spec,
)

SPOT_DATA = OperationalState.APPROVAL_REQUIRED
DERIVATIVE_DATA = OperationalState.DATA_REQUIRED

CRYPTO_INSTRUMENTS: tuple[InstrumentSpec, ...] = (
    InstrumentSpec(
        symbol="BTC/USDT",
        display_name="Bitcoin / Tether (spot)",
        venue="binance",
        division=MarketDivision.CRYPTO,
        kind=InstrumentKind.SPOT,
        underlying="BTC",
        quote_currency="USDT",
        volume_semantics="spot base volume",
        data_state=SPOT_DATA,
        notes="Spot ownership. No funding, no liquidation, no leverage in this inventory.",
    ),
    InstrumentSpec(
        symbol="ETH/USDT",
        display_name="Ether / Tether (spot)",
        venue="binance",
        division=MarketDivision.CRYPTO,
        kind=InstrumentKind.SPOT,
        underlying="ETH",
        quote_currency="USDT",
        volume_semantics="spot base volume",
        data_state=SPOT_DATA,
    ),
    InstrumentSpec(
        symbol="SOL/USDT",
        display_name="Solana / Tether (spot)",
        venue="binance",
        division=MarketDivision.CRYPTO,
        kind=InstrumentKind.SPOT,
        underlying="SOL",
        quote_currency="USDT",
        volume_semantics="spot base volume",
        data_state=SPOT_DATA,
        notes="A large-cap altcoin: same instrument kind, different liquidity. The kind "
        "does not imply the risk profile.",
    ),
    InstrumentSpec(
        symbol="USDC/USDT",
        display_name="USD Coin / Tether (stablecoin pair)",
        venue="binance",
        division=MarketDivision.CRYPTO,
        kind=InstrumentKind.SPOT,
        underlying="USDC",
        quote_currency="USDT",
        volume_semantics="spot base volume",
        data_state=SPOT_DATA,
        notes="A stablecoin pair is a basis instrument, not a directional one; a trend "
        "strategy tested here would be measuring noise.",
    ),
    InstrumentSpec(
        symbol="BTC/USDT:PERP",
        display_name="Bitcoin perpetual (USDT-margined)",
        venue="binance",
        division=MarketDivision.CRYPTO,
        kind=InstrumentKind.PERPETUAL,
        underlying="BTC",
        quote_currency="USDT",
        volume_semantics="contracts",
        margin_mode=MarginMode.CROSS,
        funding_interval_hours=8,
        data_state=DERIVATIVE_DATA,
        notes="Funding every 8 hours. Leverage and maintenance margin are account-specific "
        "and unset, so liquidation cannot be modelled until an account supplies them.",
    ),
    InstrumentSpec(
        symbol="ETH/USDT:PERP",
        display_name="Ether perpetual (USDT-margined)",
        venue="binance",
        division=MarketDivision.CRYPTO,
        kind=InstrumentKind.PERPETUAL,
        underlying="ETH",
        quote_currency="USDT",
        volume_semantics="contracts",
        margin_mode=MarginMode.ISOLATED,
        funding_interval_hours=8,
        data_state=DERIVATIVE_DATA,
        notes="Isolated margin: a liquidation here cannot draw on the rest of the account.",
    ),
    InstrumentSpec(
        symbol="BTC/USDT:PERP",
        display_name="Bitcoin perpetual (USDT-margined, OKX)",
        venue="okx",
        division=MarketDivision.CRYPTO,
        kind=InstrumentKind.PERPETUAL,
        underlying="BTC",
        quote_currency="USDT",
        volume_semantics="contracts",
        margin_mode=MarginMode.CROSS,
        funding_interval_hours=8,
        data_state=DERIVATIVE_DATA,
        notes="The same economic instrument on another venue: fees, funding schedule and "
        "contract size differ, so a backtest is not portable between them.",
    ),
    InstrumentSpec(
        symbol="BTC/USDT:PERP",
        display_name="Bitcoin perpetual (USDT-margined, Bybit)",
        venue="bybit",
        division=MarketDivision.CRYPTO,
        kind=InstrumentKind.PERPETUAL,
        underlying="BTC",
        quote_currency="USDT",
        volume_semantics="contracts",
        margin_mode=MarginMode.CROSS,
        funding_interval_hours=8,
        data_state=DERIVATIVE_DATA,
    ),
    InstrumentSpec(
        symbol="BTC/USDT:QUARTERLY",
        display_name="Bitcoin dated future (quarterly)",
        venue="binance",
        division=MarketDivision.CRYPTO,
        kind=InstrumentKind.DATED_FUTURE,
        underlying="BTC",
        quote_currency="USDT",
        volume_semantics="contracts",
        expiry="quarterly",
        data_state=DERIVATIVE_DATA,
        notes="A dated future converges at expiry and has a basis. The roll is a cost the "
        "backtest must model; the expiry date itself is set per listing.",
    ),
    InstrumentSpec(
        symbol="BTC/USDT:OPTION",
        display_name="Bitcoin option (European, USDT-settled)",
        venue="binance",
        division=MarketDivision.CRYPTO,
        kind=InstrumentKind.OPTION,
        underlying="BTC",
        quote_currency="USDT",
        volume_semantics="contracts",
        expiry="per listing",
        option_type="call or put",
        data_state=DERIVATIVE_DATA,
        notes="No chain, implied volatility or open interest is registered, so only the "
        "theoretical mathematics in app/quant/options.py can be used.",
    ),
)


def catalogue() -> InstrumentCatalogue:
    states: dict[str, int] = {}
    for spec in CRYPTO_INSTRUMENTS:
        states[spec.data_state.value] = states.get(spec.data_state.value, 0) + 1
    return InstrumentCatalogue(
        venue="crypto exchanges",
        division=MarketDivision.CRYPTO,
        instruments=CRYPTO_INSTRUMENTS,
        states=dict(sorted(states.items())),
        note=(
            "Spot instruments have a registered decision-grade source; every derivative is "
            "DATA_REQUIRED because no funding, open interest, liquidation or options dataset "
            "is registered. Contract specifications are unset until an authorized account "
            "supplies them."
        ),
    )


def problems() -> tuple[str, ...]:
    """Instruments whose own fields contradict each other. Empty is the only good answer."""

    findings: list[str] = []
    for spec in CRYPTO_INSTRUMENTS:
        for finding in validate_spec(spec):
            findings.append(f"{spec.venue}:{spec.symbol}: {finding}")
    return tuple(findings)


def spot_volume_is_not_futures_volume() -> bool:
    """Every instrument states what its volume column means, and spot says spot."""

    return all(
        spec.volume_semantics != "unknown"
        and (spec.kind is not InstrumentKind.SPOT or spec.volume_semantics == "spot base volume")
        for spec in CRYPTO_INSTRUMENTS
    )
