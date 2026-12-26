"""Weltrade: a selectable platform whose specifications are not yet read.

Weltrade trades through MetaTrader 4 and 5. This deployment holds no Weltrade
credentials and no terminal bridge, so nothing about a Weltrade account can be
asserted: not the symbol names, not the contract sizes, not the spreads, not the
leverage, not the swap. Every one of those is a property of the account, the
server and the region, and a plausible default would be a fabricated one.

What this module does provide is the part that does not depend on a connection:

* the account types and platforms a Weltrade account can be, so the selection
  screen can ask the right question;
* the instrument categories the broker documents, with the distinction between an
  index CFD and an index, and between a crypto CFD and a coin, made explicit;
* the SyntX families, kept distinct from Deriv's synthetic indices, with reuse of
  a Deriv synthetic strategy explicitly refused.

Every category reports ``CONFIGURATION_REQUIRED`` and zero asserted
specifications. When an authorized MT5 terminal is connected, the discovery
function is where the real values would be read; until then it returns nothing
rather than guesses.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.capabilities.contracts import OperationalState
from app.enums import MarketDivision
from app.platforms.contracts import Environment, InstrumentKind

#: Account types a Weltrade account can hold. Which of them a given client can
#: open depends on the region and the entity, so the list is offered, not assumed.
ACCOUNT_TYPES: tuple[str, ...] = ("micro", "pro", "raw_spread", "cent", "syntx")

#: Trading platforms. Both are MetaTrader; neither is a REST API.
TRADING_PLATFORMS: tuple[str, ...] = ("mt4", "mt5")

ENVIRONMENTS: tuple[Environment, ...] = (Environment.DEMO, Environment.REAL)


@dataclass(frozen=True)
class Category:
    """One documented instrument family, with nothing asserted about its members."""

    category_id: str
    title: str
    division: MarketDivision
    kind: InstrumentKind
    #: True when the instrument is a contract on an underlying the broker does not
    #: hold. An index CFD is not the index; a crypto CFD is not a coin.
    is_derivative_of_external_underlying: bool
    documented_examples: tuple[str, ...] = ()
    state: OperationalState = OperationalState.CONFIGURATION_REQUIRED
    symbols_known: int = 0
    specs_asserted: int = 0
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "category_id": self.category_id,
            "title": self.title,
            "division": self.division.value,
            "kind": self.kind.value,
            "is_derivative_of_external_underlying": self.is_derivative_of_external_underlying,
            "documented_examples": list(self.documented_examples),
            "state": self.state.value,
            "symbols_known": self.symbols_known,
            "specs_asserted": self.specs_asserted,
            "notes": list(self.notes),
        }


CATEGORIES: tuple[Category, ...] = (
    Category(
        category_id="weltrade.forex",
        title="Forex",
        division=MarketDivision.FOREX,
        kind=InstrumentKind.CFD,
        is_derivative_of_external_underlying=True,
        documented_examples=("EURUSD", "GBPUSD", "USDJPY"),
        notes=(
            "Currency pairs are the broker's own quoted contracts; the symbol names and the "
            "contract size must be read from the account, not assumed from another broker.",
        ),
    ),
    Category(
        category_id="weltrade.metals",
        title="Metals",
        division=MarketDivision.METALS,
        kind=InstrumentKind.CFD,
        is_derivative_of_external_underlying=True,
        documented_examples=("XAUUSD", "XAGUSD"),
        notes=(
            "A gold CFD is not an ounce of gold. Contract size, swap and trading hours are account-specific.",
        ),
    ),
    Category(
        category_id="weltrade.indices",
        title="Stock index CFDs",
        division=MarketDivision.INDICES,
        kind=InstrumentKind.CFD,
        is_derivative_of_external_underlying=True,
        documented_examples=("US Tech 100", "S&P 500", "Dow Jones 30", "DAX 40", "Nikkei 225"),
        notes=(
            "These are CFDs referencing an index, not exchange-traded index products and not "
            "futures. There is no expiry, no roll and no dividend: the broker's financing "
            "charge replaces them, and it must be read from the account.",
            "The broker's symbol (for example a USD-denominated tech-100 CFD) is not NDX, "
            "NQ or QQQ. They differ in hours, financing and settlement.",
        ),
    ),
    Category(
        category_id="weltrade.commodities",
        title="Commodity CFDs",
        division=MarketDivision.COMMODITIES,
        kind=InstrumentKind.CFD,
        is_derivative_of_external_underlying=True,
        documented_examples=("Brent", "WTI", "Natural Gas"),
        notes=("Energy CFDs may reference a specific futures month; the reference must be read.",),
    ),
    Category(
        category_id="weltrade.crypto_cfd",
        title="Crypto CFDs",
        division=MarketDivision.CRYPTO,
        kind=InstrumentKind.CFD,
        is_derivative_of_external_underlying=True,
        documented_examples=("BTCUSD", "ETHUSD"),
        notes=(
            "A crypto CFD is not a coin: no wallet, no withdrawal, no spot ownership. Funding "
            "is the broker's financing charge, not an exchange funding rate.",
        ),
    ),
    Category(
        category_id="weltrade.shares",
        title="Share CFDs",
        division=MarketDivision.STOCKS,
        kind=InstrumentKind.CFD,
        is_derivative_of_external_underlying=True,
        documented_examples=(),
        notes=(
            "Share CFDs carry dividend adjustments and corporate-action handling that must be "
            "read per instrument; no share symbols are asserted here.",
        ),
    ),
    Category(
        category_id="weltrade.syntx",
        title="SyntX synthetic instruments",
        division=MarketDivision.DERIV,
        kind=InstrumentKind.SYNTHETIC,
        is_derivative_of_external_underlying=False,
        documented_examples=(),
        notes=(
            "SyntX prices are generated by the broker, so they have no underlying market and "
            "no economic link to any real instrument.",
            "SyntX is NOT Deriv synthetic indices. The price-generation rules, tick behaviour "
            "and payout structure differ, so a Deriv synthetic strategy or risk profile "
            "transferred here would be untested.",
        ),
    ),
)

#: The SyntX families the broker documents. A family being documented does not
#: mean a symbol in it is available to a given account; that is read at connection.
SYNTX_FAMILIES: tuple[str, ...] = (
    "FX Vol",
    "SFX Vol",
    "PainX / GainX",
    "FlipX",
    "SwitchX",
    "BreakX",
    "TrendX",
)


@dataclass(frozen=True)
class Discovery:
    """What a connection would have told us, and what it did not."""

    state: OperationalState
    account_types: tuple[str, ...]
    trading_platforms: tuple[str, ...]
    environments: tuple[Environment, ...]
    categories: tuple[Category, ...]
    syntx_families: tuple[str, ...]
    symbols_known: int
    specs_asserted: int
    reason: str
    notes: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, object]:
        return {
            "state": self.state.value,
            "account_types": list(self.account_types),
            "trading_platforms": list(self.trading_platforms),
            "environments": [item.value for item in self.environments],
            "categories": [item.as_dict() for item in self.categories],
            "syntx_families": list(self.syntx_families),
            "symbols_known": self.symbols_known,
            "specs_asserted": self.specs_asserted,
            "reason": self.reason,
            "notes": list(self.notes),
        }


def discovery() -> Discovery:
    """The state of Weltrade knowledge in this deployment.

    No credentials, no terminal, no account: the categories are known because the
    broker documents them, and every symbol, contract size and fee is unknown
    because only an authorized account can supply them.
    """

    return Discovery(
        state=OperationalState.CONFIGURATION_REQUIRED,
        account_types=ACCOUNT_TYPES,
        trading_platforms=TRADING_PLATFORMS,
        environments=ENVIRONMENTS,
        categories=CATEGORIES,
        syntx_families=SYNTX_FAMILIES,
        symbols_known=0,
        specs_asserted=0,
        reason=(
            "no Weltrade credentials and no MT4/MT5 terminal bridge are configured, so no "
            "symbol, contract size, spread, swap or margin value can be read"
        ),
        notes=(
            "Selection is available; connection, market data and execution are not.",
            "A demo account must be connected before any real account is considered, and the "
            "two must never share a credential store entry.",
        ),
    )


def deriv_synthetic_strategy_reuse_allowed() -> bool:
    """Whether a Deriv synthetic-index strategy may be applied to SyntX unchanged.

    False, and not configurable: the two venues generate prices by different rules,
    so reuse without independent validation would be an untested claim.
    """

    return False


def is_exchange_traded(category_id: str) -> bool:
    """Every Weltrade category is a contract with the broker; none is exchange-traded."""

    for category in CATEGORIES:
        if category.category_id == category_id:
            return False
    raise KeyError(category_id)
