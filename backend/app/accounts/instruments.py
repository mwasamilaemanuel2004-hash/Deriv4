"""Public instrument metadata and provider filters, per venue.

Phase 7/8 carried Binance's exchangeInfo parsing in `app/binance_spot.py`. Phase 4 owns the venue catalogue and the
`VenueClient` protocol, so the filters live next to them here and are keyed by the venue id from `VENUES`.

Two rules this module exists to enforce:
  * numbers are parsed with `Decimal`, never `float`, because a tick size of 0.00000001 must not round to zero;
  * stale metadata cannot authorise an order. `check_order()` reports a stale snapshot as a violation, so a caller
    that ignores freshness fails closed rather than trading on yesterday's filters.
"""

import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.venue_http import request_json

DEFAULT_TTL = timedelta(minutes=5)
BINANCE_EXCHANGE_INFO = "/api/v3/exchangeInfo"

#: A public metadata response can prove instrument discovery. It can never prove authenticated trading.
PUBLIC_ONLY_EVIDENCE = "public metadata only"


@dataclass(frozen=True)
class SymbolRules:
    symbol: str
    status: str
    base_asset: str
    quote_asset: str
    min_qty: Decimal
    max_qty: Decimal
    step_size: Decimal
    min_notional: Decimal
    tick_size: Decimal
    price_precision: int
    qty_precision: int
    market_order_allowed: bool
    trading_allowed: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "status": self.status,
            "base_asset": self.base_asset,
            "quote_asset": self.quote_asset,
            "min_qty": str(self.min_qty),
            "max_qty": str(self.max_qty),
            "step_size": str(self.step_size),
            "min_notional": str(self.min_notional),
            "tick_size": str(self.tick_size),
            "price_precision": self.price_precision,
            "qty_precision": self.qty_precision,
            "market_order_allowed": self.market_order_allowed,
            "trading_allowed": self.trading_allowed,
        }


@dataclass(frozen=True)
class Snapshot:
    venue: str
    fetched_at: datetime
    rules: dict[str, SymbolRules]
    expires_at: datetime | None = None

    def age(self, now: datetime | None = None) -> timedelta:
        moment = now or datetime.now(UTC)
        fetched = self.fetched_at.replace(tzinfo=UTC) if self.fetched_at.tzinfo is None else self.fetched_at
        moment = moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment
        return moment - fetched

    def is_stale(self, now: datetime | None = None, ttl: timedelta = DEFAULT_TTL) -> bool:
        moment = now or datetime.now(UTC)
        moment = moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment
        if self.expires_at is not None:
            expiry = (
                self.expires_at.replace(tzinfo=UTC) if self.expires_at.tzinfo is None else self.expires_at
            )
            return moment >= expiry
        return self.age(moment) > ttl


_CACHE: dict[str, Snapshot] = {}
#: Serialises refresh so two processes cannot interleave a snapshot write.
_REFRESH_LOCK = threading.Lock()


def _decimal(value: object, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def _filter(filters: list[dict[str, Any]], kind: str) -> dict[str, Any]:
    for item in filters:
        if item.get("filterType") == kind:
            return item
    return {}


def parse_exchange_info(payload: dict[str, Any]) -> dict[str, SymbolRules]:
    """Turn a Binance `exchangeInfo` payload into rules. Symbols without a LOT_SIZE are skipped, not guessed."""
    parsed: dict[str, SymbolRules] = {}
    for symbol in payload.get("symbols") or []:
        if not isinstance(symbol, dict):
            continue
        filters = [item for item in symbol.get("filters") or [] if isinstance(item, dict)]
        lot = _filter(filters, "LOT_SIZE")
        if not lot:
            continue
        price_filter = _filter(filters, "PRICE_FILTER")
        notional = _filter(filters, "NOTIONAL") or _filter(filters, "MIN_NOTIONAL")
        market_lot = _filter(filters, "MARKET_LOT_SIZE")
        step = _decimal(lot.get("stepSize"), "0")
        if step <= 0:
            continue
        parsed[str(symbol.get("symbol"))] = SymbolRules(
            symbol=str(symbol.get("symbol")),
            status=str(symbol.get("status") or "UNKNOWN"),
            base_asset=str(symbol.get("baseAsset") or ""),
            quote_asset=str(symbol.get("quoteAsset") or ""),
            min_qty=_decimal(lot.get("minQty")),
            max_qty=_decimal(market_lot.get("maxQty") or lot.get("maxQty")),
            step_size=step,
            min_notional=_decimal(notional.get("minNotional")),
            tick_size=_decimal(price_filter.get("tickSize"), "0"),
            price_precision=int(symbol.get("quoteAssetPrecision") or 0),
            qty_precision=int(symbol.get("baseAssetPrecision") or 0),
            market_order_allowed=bool(symbol.get("isSpotTradingAllowed")),
            trading_allowed=str(symbol.get("status") or "") == "TRADING",
        )
    return parsed


def refresh(
    venue: str,
    *,
    base_url: str,
    fetch: Callable[[str], dict[str, Any]] | None = None,
    now: datetime | None = None,
    session: Session | None = None,
    ttl: timedelta = DEFAULT_TTL,
) -> Snapshot:
    """Fetch and cache public metadata. `fetch` is injectable so tests never touch the network."""
    payload = (fetch or _fetch_exchange_info)(base_url)
    fetched_at = now or datetime.now(UTC)
    snapshot = Snapshot(
        venue=venue,
        fetched_at=fetched_at,
        rules=parse_exchange_info(payload),
        expires_at=fetched_at + ttl,
    )
    with _REFRESH_LOCK:
        _CACHE[venue] = snapshot
        if session is not None:
            persist(session, snapshot, ttl=ttl)
    return snapshot


def _fetch_exchange_info(base_url: str) -> dict[str, Any]:
    payload = request_json("GET", f"{base_url.rstrip('/')}{BINANCE_EXCHANGE_INFO}", timeout=10.0)
    if not isinstance(payload, dict):
        raise ValueError("instrument metadata is not an object")
    return payload


def persist(session: Session, snapshot: Snapshot, *, ttl: timedelta = DEFAULT_TTL) -> int:
    """Write a snapshot into the instruments table and return how many rows were stored.

    Rules live in the same `instruments` catalogue the platform already had: one row per provider and symbol, with the
    provider's own values, the source and the moment they were fetched. A failed fetch never reaches this function, so
    the last valid snapshot survives a provider outage.
    """
    from app.models import Instrument

    expires_at = snapshot.expires_at or snapshot.fetched_at + ttl
    stored = 0
    for symbol, rules in snapshot.rules.items():
        row = session.execute(
            select(Instrument).where(Instrument.provider == snapshot.venue, Instrument.symbol == symbol)
        ).scalar_one_or_none()
        if row is None:
            row = Instrument(
                provider=snapshot.venue,
                symbol=symbol,
                display_name=symbol,
                division="crypto",
                market="spot",
            )
            session.add(row)
        row.tick_size = rules.tick_size
        row.step_size = rules.step_size
        row.min_qty = rules.min_qty
        row.max_qty = rules.max_qty
        row.min_notional = rules.min_notional
        row.price_precision = rules.price_precision
        row.qty_precision = rules.qty_precision
        row.base_asset = rules.base_asset
        row.quote_asset = rules.quote_asset
        row.market_order_allowed = rules.market_order_allowed
        row.trading_allowed = rules.trading_allowed
        row.rules_source = f"{snapshot.venue}:exchangeInfo"
        row.rules_fetched_at = snapshot.fetched_at
        row.rules_expires_at = expires_at
        row.rules_version = int(row.rules_version or 0) + 1
        row.metadata_json = {**(row.metadata_json or {}), "rules": rules.as_dict()}
        stored += 1
    session.commit()
    return stored


def load(session: Session, venue: str) -> Snapshot | None:
    """Rebuild only the newest complete metadata generation from the database."""
    from app.models import Instrument

    rows = list(session.execute(select(Instrument).where(Instrument.provider == venue)).scalars())
    fetched_times = [row.rules_fetched_at for row in rows if row.rules_fetched_at is not None]
    if not fetched_times:
        return None
    fetched = max(fetched_times)
    if fetched.tzinfo is None:
        fetched = fetched.replace(tzinfo=UTC)
    generation = [row for row in rows if row.rules_fetched_at == max(fetched_times)]
    rules: dict[str, SymbolRules] = {}
    for row in generation:
        if row.tick_size is None or row.step_size is None:
            continue
        rules[row.symbol] = SymbolRules(
            symbol=row.symbol,
            status="TRADING" if row.trading_allowed else "UNKNOWN",
            base_asset=row.base_asset or "",
            quote_asset=row.quote_asset or "",
            min_qty=row.min_qty or Decimal("0"),
            max_qty=row.max_qty or Decimal("0"),
            step_size=row.step_size,
            min_notional=row.min_notional or Decimal("0"),
            tick_size=row.tick_size,
            price_precision=int(row.price_precision or 0),
            qty_precision=int(row.qty_precision or 0),
            market_order_allowed=bool(row.market_order_allowed),
            trading_allowed=bool(row.trading_allowed),
        )
    if not rules:
        return None
    expiries = [row.rules_expires_at for row in generation if row.rules_expires_at is not None]
    expires_at = min(expiries) if expiries else None
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    return Snapshot(venue=venue, fetched_at=fetched, rules=rules, expires_at=expires_at)


def cached(venue: str, session: Session | None = None, *, now: datetime | None = None) -> Snapshot | None:
    """Return the newest snapshot for a venue: memory first, database second.

    A snapshot older than the TTL is returned but marked stale by `is_stale`, so callers refuse rather than borrow
    another provider's rules or an expired one.
    """
    in_memory = _CACHE.get(venue)
    if in_memory is not None and not in_memory.is_stale(now):
        return in_memory
    if session is None:
        return in_memory
    persisted = load(session, venue)
    if persisted is not None:
        _CACHE[venue] = persisted
        return persisted
    return in_memory


def clear_cache(venue: str | None = None) -> None:
    if venue is None:
        _CACHE.clear()
    else:
        _CACHE.pop(venue, None)


def check_order(
    snapshot: Snapshot | None,
    *,
    symbol: str,
    quantity: Decimal,
    price: Decimal | None = None,
    market: bool = False,
    now: datetime | None = None,
    ttl: timedelta = DEFAULT_TTL,
) -> list[str]:
    """Return every reason this order must be refused. An empty list means "no metadata objection"."""
    if snapshot is None:
        return ["instrument metadata is missing; refresh before trading"]
    if snapshot.is_stale(now, ttl):
        return [f"instrument metadata is stale ({snapshot.age(now)} old)"]
    rules = snapshot.rules.get(symbol)
    if rules is None:
        return [f"{symbol} is not listed in this venue's metadata"]
    problems: list[str] = []
    if not rules.trading_allowed:
        problems.append(f"{symbol} status is {rules.status}")
    if quantity < rules.min_qty:
        problems.append(f"quantity {quantity} is below the minimum {rules.min_qty}")
    if rules.max_qty and quantity > rules.max_qty:
        problems.append(f"quantity {quantity} is above the maximum {rules.max_qty}")
    if rules.step_size and (quantity % rules.step_size) != 0:
        problems.append(f"quantity {quantity} is not a multiple of the step size {rules.step_size}")
    if market:
        if not rules.market_order_allowed:
            problems.append(f"{symbol} does not permit market orders")
    elif price is not None:
        if price <= 0:
            problems.append("price must be positive")
        elif rules.tick_size and (price % rules.tick_size) != 0:
            problems.append(f"price {price} is not a multiple of the tick size {rules.tick_size}")
        if rules.min_notional and (price * quantity) < rules.min_notional:
            problems.append(f"notional {price * quantity} is below the minimum {rules.min_notional}")
    return problems
