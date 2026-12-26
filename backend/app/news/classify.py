"""Deterministic classification: category, entities and affected markets.

A keyword model is used on purpose. It is inspectable, testable and cannot
hallucinate: for every label the code records the phrase that produced it, and
when no phrase matches the item is ``other`` rather than guessed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.news.contracts import EventCategory

#: Order matters: the first matching rule wins, so the most specific comes first.
_RULES: tuple[tuple[EventCategory, tuple[str, ...]], ...] = (
    (
        EventCategory.MONETARY_POLICY,
        (
            "interest rate",
            "rate decision",
            "rate hike",
            "rate cut",
            "central bank",
            "federal reserve",
            "fed ",
            "ecb",
            "boj",
            "boe",
            "pboc",
            "monetary policy",
            "quantitative easing",
            "quantitative tightening",
            "fomc",
        ),
    ),
    (
        EventCategory.INFLATION,
        ("inflation", "cpi", "ppi", "pce", "consumer price", "producer price", "deflation"),
    ),
    (
        EventCategory.EMPLOYMENT,
        ("nonfarm", "non-farm", "payroll", "unemployment", "jobless", "employment", "labour market"),
    ),
    (
        EventCategory.GROWTH,
        ("gdp", "pmi", "recession", "growth", "retail sales", "industrial production"),
    ),
    (
        EventCategory.EARNINGS,
        ("earnings", "quarterly results", "guidance", "revenue beat", "profit warning", "eps"),
    ),
    (
        EventCategory.MERGER_ACQUISITION,
        ("merger", "acquisition", "takeover", "buyout", "stake sale"),
    ),
    (
        EventCategory.DIVIDEND_CORPORATE_ACTION,
        ("dividend", "share split", "stock split", "buyback", "rights issue", "delisting"),
    ),
    (
        EventCategory.ENERGY_INVENTORY,
        ("inventory", "inventories", "crude stocks", "opec", "eia report", "natural gas storage"),
    ),
    (
        EventCategory.SUPPLY_DISRUPTION,
        (
            "supply disruption",
            "pipeline",
            "mine closure",
            "strike",
            "port closure",
            "refinery outage",
            "production cut",
        ),
    ),
    (
        EventCategory.CONFLICT_SANCTIONS,
        ("sanction", "embargo", "war", "missile", "military", "conflict", "invasion"),
    ),
    (
        EventCategory.TRADE_RESTRICTION,
        ("tariff", "export ban", "import ban", "trade war", "quota"),
    ),
    (
        EventCategory.GEOPOLITICS,
        ("election", "geopolitical", "summit", "treaty", "coup", "political crisis"),
    ),
    (
        EventCategory.REGULATION,
        ("regulat", "sec ", "lawsuit", "antitrust", "licence", "license", "compliance", "ban on"),
    ),
    (
        EventCategory.EXCHANGE_OUTAGE,
        ("outage", "halted trading", "trading halt", "system failure", "downtime"),
    ),
    (
        EventCategory.CYBER_INCIDENT,
        ("hack", "cyber", "exploit", "breach", "stolen funds", "security incident"),
    ),
    (
        EventCategory.TOKEN_UNLOCK,
        ("token unlock", "vesting", "cliff unlock", "supply increase"),
    ),
    (
        EventCategory.PROTOCOL_UPGRADE,
        ("hard fork", "protocol upgrade", "network upgrade", "mainnet launch", "halving"),
    ),
    (
        EventCategory.LIQUIDATION_EVENT,
        ("liquidation", "margin call", "forced selling", "cascade"),
    ),
)

#: Division vocabulary. A hit adds a division to the affected set.
_DIVISION_TERMS: dict[str, tuple[str, ...]] = {
    "forex": ("usd", "eur", "jpy", "gbp", "currency", "dollar", "euro", "yen", "fx"),
    "crypto": ("bitcoin", "btc", "ethereum", "eth", "crypto", "token", "blockchain", "stablecoin"),
    "commodities": ("oil", "crude", "brent", "wti", "gas", "corn", "wheat", "copper"),
    "stocks": ("equity", "equities", "shares", "stock", "earnings", "company"),
    "indices": ("index", "indices", "s&p", "nasdaq", "dow", "ftse", "nikkei", "dax"),
    "metals": ("gold", "silver", "platinum", "palladium", "bullion"),
    "deriv": ("volatility index", "boom", "crash", "synthetic", "step index", "jump index"),
}

#: Category to the divisions it usually reaches, used when the text is silent.
_CATEGORY_DIVISIONS: dict[EventCategory, tuple[str, ...]] = {
    EventCategory.MONETARY_POLICY: ("forex", "indices", "metals", "crypto"),
    EventCategory.INFLATION: ("forex", "indices", "metals"),
    EventCategory.EMPLOYMENT: ("forex", "indices"),
    EventCategory.GROWTH: ("forex", "indices", "stocks", "commodities"),
    EventCategory.EARNINGS: ("stocks", "indices"),
    EventCategory.MERGER_ACQUISITION: ("stocks", "indices"),
    EventCategory.DIVIDEND_CORPORATE_ACTION: ("stocks", "indices"),
    EventCategory.REGULATION: ("crypto", "stocks"),
    EventCategory.GEOPOLITICS: ("forex", "metals", "commodities", "indices"),
    EventCategory.CONFLICT_SANCTIONS: ("metals", "commodities", "forex", "indices"),
    EventCategory.TRADE_RESTRICTION: ("forex", "stocks", "commodities"),
    EventCategory.SUPPLY_DISRUPTION: ("commodities", "metals"),
    EventCategory.ENERGY_INVENTORY: ("commodities", "forex"),
    EventCategory.EXCHANGE_OUTAGE: ("crypto", "stocks"),
    EventCategory.CYBER_INCIDENT: ("crypto", "stocks"),
    EventCategory.TOKEN_UNLOCK: ("crypto",),
    EventCategory.PROTOCOL_UPGRADE: ("crypto",),
    EventCategory.LIQUIDATION_EVENT: ("crypto", "deriv"),
    EventCategory.OTHER: (),
}

_TICKER = re.compile(r"\b[A-Z]{2,5}-(?:USD|EUR|JPY|GBP)\b|\b[A-Z]{3,5}\b")

#: Word-boundary matching, so "war" does not fire inside "award" and "fed" does
#: not fire inside "federal" twice.
_PATTERNS: dict[str, re.Pattern[str]] = {}


def _phrase_in(phrase: str, text: str) -> bool:
    pattern = _PATTERNS.get(phrase)
    if pattern is None:
        pattern = re.compile(rf"(?<!\w){re.escape(phrase.strip())}(?!\w)")
        _PATTERNS[phrase] = pattern
    return pattern.search(text) is not None


@dataclass(frozen=True)
class Classification:
    category: EventCategory
    matched: tuple[str, ...]
    divisions: tuple[str, ...]
    entities: tuple[str, ...]


def classify(headline: str, body: str = "", declared_divisions: tuple[str, ...] = ()) -> Classification:
    text = f"{headline} {body}".lower()

    category = EventCategory.OTHER
    matched: list[str] = []
    for candidate, phrases in _RULES:
        hits = [phrase for phrase in phrases if _phrase_in(phrase, text)]
        if hits:
            category = candidate
            matched = hits
            break

    divisions: list[str] = [name for name in declared_divisions if name in _DIVISION_TERMS]
    for division, terms in _DIVISION_TERMS.items():
        if division in divisions:
            continue
        if any(_phrase_in(term, text) for term in terms):
            divisions.append(division)
    if not divisions:
        divisions = list(_CATEGORY_DIVISIONS[category])

    entities = sorted({token for token in _TICKER.findall(headline) if len(token) > 2})
    return Classification(
        category=category,
        matched=tuple(matched),
        divisions=tuple(divisions),
        entities=tuple(entities),
    )


def default_divisions(category: EventCategory) -> tuple[str, ...]:
    return _CATEGORY_DIVISIONS[category]
