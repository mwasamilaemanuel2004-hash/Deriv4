import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Literal

import jwt

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request, Response, status
from sqlalchemy import distinct, func, inspect, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.backtest import run_walk_forward
from app.config import settings
from app.cookies import CsrfMiddleware, clear_session_cookies, issue_session_cookies
from app.agent_team import estimate_win_probability, horizon_scan, review_trade, volatility_regime
from app import binance, binance_spot, bybit, kraken, mt5_bridge, okx, oanda
from app.connection_api import funding_router, router as connections_router
from app.calibration import (
    backfill_from_trades,
    calibration_table,
    record_outcome,
    symbol_prior,
)
from app.database import Base, SessionLocal, engine, get_db
from app.deriv import DerivAPIError, DerivConnection, authorized_connection
from app.intelligence_api import router as intelligence_router
from app.live_setup import Readiness, build_readiness, connection_checks
from app.reconcile import extract_order_id, reconcile_user
from app.reconcile_scheduler import scheduler_loop as reconcile_scheduler_loop
from app.providers import (
    METHODS as PROVIDER_METHODS,
    PERMISSION_MODES as PROVIDER_PERMISSION_MODES,
    all_providers,
    categories as provider_categories,
    provider_by_id,
)
from app.venue_http import VenueHttpError
from app.venues import (
    VENUES,
    cached_probe,
    credentials_present,
    env_credentials,
    orders_allowed,
    probe_all,
    venue_by_id,
)
from app.locks import user_execution_lock
from app.models import (
    AgentRun,
    AgentSettings,
    OrderAudit,
    TickSample,
    Trade,
    TradingAccount,
    User,
)
from app.ratelimit import RateLimitMiddleware
from app.schemas import (
    AccountConnect,
    AccountOut,
    AccountSummaryOut,
    AgentReport,
    AgentRunOut,
    AgentScanRequest,
    AgentSettingsOut,
    AgentSettingsUpdate,
    AuditOut,
    BacktestFoldOut,
    BacktestOut,
    BacktestRequest,
    BinanceOrderIn,
    LiveReadinessOut,
    Mt5OrderIn,
    OandaOrderIn,
    ProviderCatalogueOut,
    ProviderOut,
    VenueOrderOut,
    VenueEnvOut,
    VenueOut,
    VenueTickerOut,
    MarketOut,
    Credentials,
    RefreshRequest,
    TokenOut,
    TradeCreate,
    TradeAnalysisOut,
    TradeAnalysisRequest,
    TradeOut,
    SystemStatusOut,
    UserOut,
)
from app.retention import purge_expired, retention_counts
from app.ticks import load_ticks, store_ticks, tick_coverage
from app.store import store
from app.upstream import markets_breaker
from app.security import (
    REFRESH_COOKIE,
    REFRESH,
    create_access_token,
    create_refresh_token,
    decode_token,
    user_from_token,
    decrypt_token,
    encrypt_token,
    get_current_user,
    hash_password,
    verify_password,
)


def ensure_schema_upgrades() -> None:
    """create_all never alters existing tables, so add columns released after the first deploy."""
    inspector = inspect(engine)
    if "agent_settings" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("agent_settings")}
    if "live_execution_enabled" not in columns:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "ALTER TABLE agent_settings "
                    "ADD COLUMN live_execution_enabled BOOLEAN NOT NULL DEFAULT FALSE"
                )
            )

    if "users" in inspector.get_table_names():
        user_columns = {column["name"] for column in inspector.get_columns("users")}
        if "token_version" not in user_columns:
            with engine.begin() as connection:
                connection.execute(
                    text("ALTER TABLE users ADD COLUMN token_version INTEGER NOT NULL DEFAULT 0")
                )

    if "order_audit" in inspector.get_table_names():
        audit_columns = {column["name"] for column in inspector.get_columns("order_audit")}
        with engine.begin() as connection:
            if "venue_order_id" not in audit_columns:
                connection.execute(text("ALTER TABLE order_audit ADD COLUMN venue_order_id VARCHAR(64)"))
                connection.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_order_audit_venue_order_id "
                        "ON order_audit (venue_order_id)"
                    )
                )
            if "venue_reported_status" not in audit_columns:
                connection.execute(
                    text("ALTER TABLE order_audit ADD COLUMN venue_reported_status VARCHAR(24)")
                )

    if "venue_connections" in inspector.get_table_names():
        connection_columns = {column["name"] for column in inspector.get_columns("venue_connections")}
        if "funding_permissions" not in connection_columns:
            with engine.begin() as connection:
                connection.execute(
                    text("ALTER TABLE venue_connections ADD COLUMN funding_permissions JSON")
                )

    if "trading_accounts" in inspector.get_table_names():
        account_columns = {column["name"] for column in inspector.get_columns("trading_accounts")}
        with engine.begin() as connection:
            if "is_active" not in account_columns:
                connection.execute(
                    text(
                        "ALTER TABLE trading_accounts "
                        "ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT TRUE"
                    )
                )
            connection.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_trading_accounts_user_login "
                    "ON trading_accounts (user_id, login_id)"
                )
            )
            if engine.dialect.name == "postgresql":
                legacy = [
                    constraint["name"]
                    for constraint in inspector.get_unique_constraints("trading_accounts")
                    if constraint["name"] == "uq_trading_accounts_user_id"
                ]
                for name in legacy:
                    connection.execute(
                        text(f'ALTER TABLE trading_accounts DROP CONSTRAINT "{name}"')
                    )


async def retention_loop() -> None:
    interval = settings.retention_interval_hours * 3600
    if interval <= 0:
        return
    while True:
        try:
            await asyncio.sleep(interval)
            await asyncio.to_thread(run_retention)
        except asyncio.CancelledError:
            raise
        except Exception:  # a purge failure must never take the API down
            logger.exception("retention purge failed")


def run_retention() -> None:
    with SessionLocal() as db:
        purge_expired(db)


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(bind=engine)
    ensure_schema_upgrades()
    configure_breakers()
    retention_task = asyncio.create_task(retention_loop())
    tasks = [retention_task]
    if settings.reconcile_scheduler_enabled:
        tasks.append(asyncio.create_task(reconcile_scheduler_loop()))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(
    title="Deriv4 API",
    version="0.1.0",
    lifespan=lifespan,
    openapi_url="/api/openapi.json",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
)
app.add_middleware(CsrfMiddleware)
app.add_middleware(RateLimitMiddleware)
app.include_router(connections_router)
app.include_router(funding_router)
app.include_router(intelligence_router)
logger = logging.getLogger("deriv4.api")
DbSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


def deriv_http_error(exc: DerivAPIError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))


def configure_breakers() -> None:
    markets_breaker.cooldown_seconds = settings.markets_error_cache_seconds
    markets_breaker.failure_threshold = settings.markets_circuit_failures


def ensure_execution_allowed() -> None:
    if settings.execution_halted:
        raise HTTPException(
            status_code=503,
            detail="Trading is halted by the operator. Try again once the halt is lifted.",
        )


def record_order_attempt(
    db: Session,
    user: User,
    account: TradingAccount | None,
    body: TradeCreate | TradeAnalysisRequest,
    *,
    source: str,
    outcome: str,
    reason: str | None = None,
    trade_id: int | None = None,
) -> None:
    db.add(
        OrderAudit(
            user_id=user.id,
            trade_id=trade_id,
            source=source,
            account_type=account.account_type if account else "none",
            symbol=body.symbol,
            contract_type=body.contract_type,
            stake=body.stake,
            currency=account.currency if account else "USD",
            outcome=outcome,
            reason=(reason or "")[:512] or None,
        )
    )
    db.commit()


def user_accounts(db: Session, user: User) -> list[TradingAccount]:
    return list(
        db.scalars(
            select(TradingAccount)
            .where(TradingAccount.user_id == user.id)
            .order_by(TradingAccount.created_at.asc())
        )
    )


def require_account(db: Session, user: User) -> TradingAccount:
    accounts = user_accounts(db, user)
    if not accounts:
        raise HTTPException(status_code=404, detail="Connect a Deriv account first.")
    active = next((account for account in accounts if account.is_active), None)
    if active is not None:
        return active
    # Older rows predate is_active: promote the newest account so the desk keeps working.
    accounts[-1].is_active = True
    db.commit()
    return accounts[-1]


def activate_account(db: Session, user: User, account: TradingAccount) -> None:
    for other in user_accounts(db, user):
        other.is_active = other.id == account.id
    db.commit()


def account_token(account: TradingAccount) -> str:
    return decrypt_token(account.encrypted_token)


@app.get("/api/healthz")
def healthz(db: DbSession) -> dict[str, str]:
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="Database is unavailable.") from exc
    return {"status": "ok"}


CRYPTO_MARKETS = {"cryptocurrency", "crypto", "cryptos"}


def is_crypto_market(market: str, market_name: str = "") -> bool:
    return market.lower() in CRYPTO_MARKETS or "crypto" in market_name.lower()


STALE_SUBMISSION_MINUTES = 5


def expire_stale_submissions(db: Session) -> None:
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=STALE_SUBMISSION_MINUTES)
    stale = list(
        db.scalars(
            select(Trade).where(Trade.status == "submitting", Trade.created_at < cutoff)
        )
    )
    if not stale:
        return
    for trade in stale:
        trade.status = "failed"
    db.commit()


MARKETS_CACHE_KEY = "markets:catalogue"
_markets_lock = asyncio.Lock()


async def load_active_markets() -> list[MarketOut]:
    cached = await store.get(MARKETS_CACHE_KEY)
    if cached:
        return [MarketOut(**item) for item in cached]
    await markets_breaker.check()
    async with _markets_lock:
        cached = await store.get(MARKETS_CACHE_KEY)
        if cached:
            return [MarketOut(**item) for item in cached]
        await markets_breaker.check()
        companies = tuple(
            company.strip()
            for company in settings.deriv_landing_companies.split(",")
            if company.strip()
        )
        try:
            async with DerivConnection() as connection:
                symbols = await connection.all_active_symbols(companies)
        except DerivAPIError as exc:
            await markets_breaker.record_failure()
            raise deriv_http_error(exc) from exc
        await markets_breaker.record_success()

        markets: list[MarketOut] = []
        for item in symbols:
            if not item.get("display_name") or not item.get("symbol"):
                continue
            markets.append(
                MarketOut(
                    symbol=str(item["symbol"]),
                    display_name=str(item["display_name"]),
                    market=str(item.get("market") or "other"),
                    market_name=str(item.get("market_display_name") or item.get("market") or "Other"),
                    submarket=str(item.get("submarket") or "other"),
                    submarket_name=str(item.get("submarket_display_name") or item.get("submarket") or "Other"),
                    exchange_is_open=bool(item.get("exchange_is_open")),
                )
            )
        markets.sort(key=lambda market: (market.market_name, market.submarket_name, market.display_name))
        if settings.markets_cache_seconds > 0:
            await store.set(
                MARKETS_CACHE_KEY,
                [market.model_dump(mode="json") for market in markets],
                settings.markets_cache_seconds,
            )
        return markets


@app.get("/api/markets", response_model=list[MarketOut])
async def list_markets(
    market: str | None = Query(default=None, max_length=48),
    open_only: bool = Query(default=False),
) -> list[MarketOut]:
    markets = await load_active_markets()
    if market:
        wanted = market.lower()
        markets = [
            item
            for item in markets
            if wanted in {item.market.lower(), item.market_name.lower(), item.submarket.lower()}
        ]
    if open_only:
        markets = [item for item in markets if item.exchange_is_open]
    return markets


@app.get("/api/system/status", response_model=SystemStatusOut)
def system_status() -> SystemStatusOut:
    return SystemStatusOut(
        execution_halted=settings.execution_halted,
        rate_limit_per_minute=settings.rate_limit_per_minute,
        min_trade_stake=settings.min_trade_stake,
        max_trade_stake=settings.max_trade_stake,
        min_crypto_trade_stake=settings.min_crypto_trade_stake,
        max_orders_per_hour=settings.max_orders_per_hour,
        rate_limit_backend=store.backend,
    )


@app.get("/api/quant/calibration")
def quant_calibration(
    user: CurrentUser,
    db: DbSession,
    limit: int | None = Query(default=None, ge=1),
) -> list[dict[str, object]]:
    return calibration_table(db, limit)


@app.post("/api/quant/calibration/backfill")
def quant_calibration_backfill(user: CurrentUser, db: DbSession) -> dict[str, int]:
    return {"symbols_updated": backfill_from_trades(db)}


@app.get("/api/venues", response_model=list[VenueOut])
async def list_venues(user: CurrentUser, probe: bool = False) -> list[VenueOut]:
    """Every venue Deriv4 knows about, in both environments, with credentials and egress status.

    `probe=true` re-tests reachability (cached for five minutes); the default only reports cached results
    so loading the dashboard never waits on a burst of TLS handshakes.
    """
    if probe:
        results = await probe_all()
    else:
        cached = []
        for venue in VENUES:
            for env in venue.environments():
                result = await cached_probe(venue.id, env.mode)
                if result is not None:
                    cached.append(result)
        results = cached
    probes = {(result["venue"], result["mode"]): result for result in results}
    return [
        VenueOut(
            id=venue.id,
            name=venue.name,
            asset_classes=list(venue.asset_classes),
            market_data=venue.market_data,
            trading=venue.trading,
            auth=venue.auth,
            docs=venue.docs,
            notes=venue.notes,
            read_only_ready=venue.read_only_ready,
            trade_path=venue.trade_path,
            environments=[
                VenueEnvOut(
                    mode=env.mode,
                    host=env.host,
                    probe_url=env.probe_url,
                    credentials=list(env.credentials),
                    credentials_present=credentials_present(venue.id, env.mode),
                    order_ready=env.order_ready,
                    orders_allowed=orders_allowed(venue.id, env.mode),
                    notes=env.notes,
                    probe=probes.get((venue.id, env.mode)),
                )
                for env in venue.environments()
            ],
        )
        for venue in VENUES
    ]


def venue_config_guard(venue_id: str, mode: str) -> None:
    """Switch, allowlist, kill switch and credentials: all checked before any venue call."""
    if not settings.venue_orders_enabled:
        raise HTTPException(
            status_code=409,
            detail="Venue order routing is off. Set VENUE_ORDERS_ENABLED=true to allow demo orders.",
        )
    if not orders_allowed(venue_id, mode):
        raise HTTPException(
            status_code=409,
            detail=(
                f"Live order routing for {venue_id} is not enabled. Demo works out of the box; "
                "live needs the venue listed in VENUE_LIVE_ENABLED."
            ),
        )
    ensure_execution_allowed()
    if not provider_supports(venue_id, mode):
        raise HTTPException(
            status_code=409,
            detail=(
                f"{venue_id} does not declare {'DEMO_TRADING' if mode == 'demo' else 'LIVE_TRADING'} "
                "in its capability record, so no order can be sent. See /api/providers."
            ),
        )
    if not credentials_present(venue_id, mode):
        raise HTTPException(
            status_code=409,
            detail=(
                f"Missing credentials for {venue_id} {mode}: "
                f"{', '.join(env_credentials(venue_id, mode))}."
            ),
        )


def provider_supports(venue_id: str, mode: str) -> bool:
    """A catalogue row must declare the mode before an order may use it — the matrix is not decorative."""
    row = provider_by_id(venue_id)
    if row is None:
        return False
    return row.can("DEMO_TRADING" if mode == "demo" else "LIVE_TRADING")


def venue_size_guard(stake: Decimal) -> None:
    """Stake caps are shared with Deriv, so a venue order cannot outsize a Deriv one."""
    if stake < settings.min_crypto_trade_stake:
        raise HTTPException(
            status_code=422,
            detail=f"Minimum venue order size is {settings.min_crypto_trade_stake}.",
        )
    if stake > settings.max_trade_stake:
        raise HTTPException(
            status_code=422,
            detail=f"Venue order exceeds the configured maximum of {settings.max_trade_stake}.",
        )


def venue_order_guard(venue_id: str, mode: str, stake: Decimal) -> None:
    venue_config_guard(venue_id, mode)
    venue_size_guard(stake)


def venue_orders_last_hour(db: Session, user_id: int, source: str) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=1)
    return int(
        db.scalar(
            select(func.count(OrderAudit.id)).where(
                OrderAudit.user_id == user_id,
                OrderAudit.source == source,
                OrderAudit.outcome == "submitted",
                OrderAudit.created_at >= cutoff,
            )
        )
        or 0
    )


def record_venue_attempt(
    db: Session,
    user: User,
    *,
    venue_id: str,
    mode: str,
    symbol: str,
    contract_type: str,
    stake: Decimal,
    currency: str,
    outcome: str,
    reason: str | None = None,
    venue_order_id: str | None = None,
) -> None:
    db.add(
        OrderAudit(
            user_id=user.id,
            trade_id=None,
            source=f"{venue_id}-{mode}",
            account_type=mode,
            symbol=symbol[:32],
            contract_type=contract_type[:16],
            stake=stake,
            currency=currency,
            outcome=outcome,
            reason=(reason or "")[:512] or None,
            venue_order_id=(str(venue_order_id)[:64] if venue_order_id else None),
        )
    )
    db.commit()


async def venue_order(
    db: Session,
    user: User,
    *,
    venue_id: str,
    mode: str,
    symbol: str,
    contract_type: str,
    stake: Decimal,
    place,
) -> VenueOrderOut:
    venue_order_guard(venue_id, mode, stake)
    source = f"{venue_id}-{mode}"
    if venue_orders_last_hour(db, user.id, source) >= settings.max_orders_per_hour:
        raise HTTPException(
            status_code=422,
            detail=f"Hourly cap reached for {source} ({settings.max_orders_per_hour} per hour).",
        )
    async with user_execution_lock(user.id):
        try:
            order = await place()
        except (
            VenueHttpError,
            binance_spot.BinanceSpotError,
            bybit.BybitError,
            mt5_bridge.Mt5BridgeError,
            oanda.OandaError,
        ) as exc:
            record_venue_attempt(
                db,
                user,
                venue_id=venue_id,
                mode=mode,
                symbol=symbol,
                contract_type=contract_type,
                stake=stake,
                currency="USD",
                outcome="rejected",
                reason=str(exc),
            )
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        record_venue_attempt(
            db,
            user,
            venue_id=venue_id,
            mode=mode,
            symbol=symbol,
            contract_type=contract_type,
            stake=stake,
            currency="USD",
            outcome="submitted",
            venue_order_id=extract_order_id(venue_id, order),
        )
    return VenueOrderOut(
        venue=venue_id, mode=mode, accepted=True, stake=stake, currency="USD", order=order
    )


VenueMode = Annotated[Literal["demo", "live"], Path()]


@app.get("/api/venues/{venue_id}/{mode}/account")
@app.get("/api/providers", response_model=ProviderCatalogueOut)
async def list_providers(user: CurrentUser) -> ProviderCatalogueOut:
    """Every provider Deriv4 catalogues, with connection methods, permission modes and an honest status.

    A provider that ships an adapter also reports its running order state (`order_ready`, `adapters`); the
    rest report what they would need. Nothing here is a claim of a live connection.
    """
    rows = all_providers()
    adapters = {
        "deriv": ["app/deriv.py"],
        "binance": ["app/binance.py", "app/binance_spot.py"],
        "bybit": ["app/bybit.py"],
        "oanda": ["app/oanda.py"],
        "mt5_exness": ["app/mt5_bridge.py", "integrations/mt5_bridge/bridge.py"],
    }
    status_counts: dict[str, int] = {}
    for row in rows:
        status_counts[row.status] = status_counts.get(row.status, 0) + 1
    return ProviderCatalogueOut(
        providers=[
            ProviderOut(
                id=row.id,
                name=row.name,
                category=row.category,
                official_url=row.official_url,
                api_docs=row.api_docs,
                methods=list(row.methods),
                oauth=row.oauth,
                environments=list(row.environments),
                permission_modes=list(row.permission_modes),
                enabled_modes=list(row.enabled_modes),
                status=row.status,
                notes=row.notes,
                venue_id=row.venue_id,
                country=row.country,
                order_ready=bool(row.venue_id and (env := venue_by_id(row.venue_id))
                                 and (env.demo.order_ready or env.live.order_ready)),
                adapters=adapters.get(row.id, []),
            )
            for row in rows
        ],
        categories=provider_categories(),
        statuses=status_counts,
        permission_modes=list(PROVIDER_PERMISSION_MODES),
        methods=list(PROVIDER_METHODS),
    )


async def venue_account(venue_id: str, mode: VenueMode, user: CurrentUser) -> dict:
    """Balances for a venue environment, so an operator can confirm which account is wired."""
    if venue_id == "binance":
        return await binance_spot.account(mode)
    if venue_id == "oanda":
        return await oanda.account_summary(mode)
    if venue_id == "bybit":
        return await bybit.account(mode)
    if venue_id == "okx":
        return await okx.account(mode)
    if venue_id == "kraken":
        return await kraken.account(mode)
    if venue_id == "mt5_exness":
        return await mt5_bridge.account(mode)
    raise HTTPException(
        status_code=501, detail=f"Account lookup is not wired for {venue_id} yet; see /api/venues."
    )


@app.post("/api/venues/binance/{mode}/orders", response_model=VenueOrderOut)
async def binance_venue_order(
    mode: VenueMode, body: BinanceOrderIn, user: CurrentUser, db: DbSession
) -> VenueOrderOut:
    stake = body.quote_amount.quantize(Decimal("0.01"))

    async def place() -> dict:
        return await binance_spot.place_market_order(
            body.symbol, body.side, str(stake), mode=mode
        )

    return await venue_order(
        db,
        user,
        venue_id="binance",
        mode=mode,
        symbol=body.symbol.upper(),
        contract_type=body.side,
        stake=stake,
        place=place,
    )


@app.post("/api/venues/oanda/{mode}/orders", response_model=VenueOrderOut)
async def oanda_venue_order(
    mode: VenueMode, body: OandaOrderIn, user: CurrentUser, db: DbSession
) -> VenueOrderOut:
    if body.units == 0:
        raise HTTPException(status_code=422, detail="units must be non-zero.")
    venue_config_guard("oanda", mode)
    try:
        stake = await oanda.notional(body.instrument.upper(), body.units, mode)
    except (VenueHttpError, oanda.OandaError) as exc:
        raise HTTPException(status_code=502, detail=f"Could not price the order: {exc}") from exc

    async def place() -> dict:
        return await oanda.place_market_order(body.instrument.upper(), body.units, mode)

    venue_size_guard(stake)
    return await venue_order(
        db,
        user,
        venue_id="oanda",
        mode=mode,
        symbol=body.instrument.upper(),
        contract_type="BUY" if body.units > 0 else "SELL",
        stake=stake,
        place=place,
    )


@app.post("/api/venues/bybit/{mode}/orders", response_model=VenueOrderOut)
async def bybit_venue_order(
    mode: VenueMode, body: BinanceOrderIn, user: CurrentUser, db: DbSession
) -> VenueOrderOut:
    stake = body.quote_amount.quantize(Decimal("0.01"))

    async def place() -> dict:
        return await bybit.place_market_order(body.symbol, body.side, str(stake), mode=mode)

    return await venue_order(
        db,
        user,
        venue_id="bybit",
        mode=mode,
        symbol=body.symbol.upper(),
        contract_type=body.side,
        stake=stake,
        place=place,
    )


@app.post("/api/venues/okx/{mode}/orders", response_model=VenueOrderOut)
async def okx_venue_order(
    mode: VenueMode, body: BinanceOrderIn, user: CurrentUser, db: DbSession
) -> VenueOrderOut:
    stake = body.quote_amount.quantize(Decimal("0.01"))

    async def place() -> dict:
        return await okx.place_market_order(body.symbol, body.side, str(stake), mode=mode)

    return await venue_order(
        db,
        user,
        venue_id="okx",
        mode=mode,
        symbol=body.symbol.upper(),
        contract_type=body.side,
        stake=stake,
        currency="USD",
        place=place,
    )


@app.post("/api/venues/kraken/{mode}/orders", response_model=VenueOrderOut)
async def kraken_venue_order(
    mode: VenueMode, body: BinanceOrderIn, user: CurrentUser, db: DbSession
) -> VenueOrderOut:
    stake = body.quote_amount.quantize(Decimal("0.01"))

    async def place() -> dict:
        return await kraken.place_market_order(body.symbol, body.side, str(stake), mode=mode)

    return await venue_order(
        db,
        user,
        venue_id="kraken",
        mode=mode,
        symbol=body.symbol.upper(),
        contract_type=body.side,
        stake=stake,
        currency="USD",
        place=place,
    )


@app.post("/api/venues/mt5_exness/{mode}/orders", response_model=VenueOrderOut)
async def mt5_venue_order(
    mode: VenueMode, body: Mt5OrderIn, user: CurrentUser, db: DbSession
) -> VenueOrderOut:
    venue_config_guard("mt5_exness", mode)
    try:
        stake = await mt5_bridge.notional(body.symbol.upper(), body.volume, mode)
    except (VenueHttpError, mt5_bridge.Mt5BridgeError) as exc:
        raise HTTPException(status_code=502, detail=f"Could not price the order: {exc}") from exc
    venue_size_guard(stake)

    async def place() -> dict:
        return await mt5_bridge.place_market_order(body.symbol.upper(), body.side, body.volume, mode)

    return await venue_order(
        db,
        user,
        venue_id="mt5_exness",
        mode=mode,
        symbol=body.symbol.upper(),
        contract_type=body.side,
        stake=stake,
        place=place,
    )


@app.get("/api/venues/{venue_id}/ticker", response_model=VenueTickerOut)
async def venue_ticker(venue_id: str, user: CurrentUser, symbol: str) -> VenueTickerOut:
    """Read-only price check. Only Binance is wired today; Deriv prices come from the agent desk."""
    venue = venue_by_id(venue_id)
    if venue is None:
        raise HTTPException(status_code=404, detail=f"Unknown venue {venue_id}.")
    if venue_id != "binance":
        raise HTTPException(
            status_code=501,
            detail=f"Read-only market data is not wired for {venue.name} yet; see /api/venues.",
        )
    try:
        return VenueTickerOut(**await binance.ticker_24h(symbol))
    except binance.SymbolNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except binance.VenueUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/api/system/live-readiness", response_model=LiveReadinessOut)
def live_readiness(user: CurrentUser, db: DbSession) -> LiveReadinessOut:
    """Everything that must be true before a real-money order can be placed, in one place."""
    accounts = user_accounts(db, user)
    active = next((account for account in accounts if account.is_active), None) or (accounts[-1] if accounts else None)
    agent_settings = db.scalar(select(AgentSettings).where(AgentSettings.user_id == user.id))
    ticks = db.scalar(select(func.count()).select_from(TickSample)) or 0
    symbols = db.scalar(select(func.count(distinct(TickSample.symbol)))) or 0
    readiness = build_readiness(
        account_type=active.account_type if active else None,
        live_execution_enabled=bool(agent_settings and agent_settings.live_execution_enabled),
        daily_profit_target=agent_settings.daily_profit_target if agent_settings else None,
        daily_loss_limit=agent_settings.daily_loss_limit if agent_settings else None,
        stored_ticks=int(ticks),
        stored_symbols=int(symbols),
    )
    extra = connection_checks(db, user.id)
    readiness = Readiness(
        ready=readiness.ready and not any(check.status == "block" for check in extra),
        checks=[*readiness.checks, *extra],
    )
    return LiveReadinessOut(
        ready=readiness.ready,
        checks=[
            {
                "id": check.id,
                "label": check.label,
                "status": check.status,
                "detail": check.detail,
            }
            for check in readiness.checks
        ],
    )


@app.get("/api/system/retention")
def retention_status(user: CurrentUser, db: DbSession) -> dict[str, object]:
    return {
        **retention_counts(db),
        "tick_retention_days": settings.tick_retention_days,
        "audit_retention_days": settings.audit_retention_days,
        "interval_hours": settings.retention_interval_hours,
    }


@app.post("/api/system/retention/purge")
def retention_purge(user: CurrentUser, db: DbSession) -> dict[str, int]:
    result = purge_expired(db)
    return {"ticks_deleted": result.ticks_deleted, "audit_deleted": result.audit_deleted}


@app.get("/api/audit/orders", response_model=list[AuditOut])
def list_order_audit(
    user: CurrentUser,
    db: DbSession,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[OrderAudit]:
    return list(
        db.scalars(
            select(OrderAudit)
            .where(OrderAudit.user_id == user.id)
            .order_by(OrderAudit.id.desc())
            .limit(limit)
        )
    )


@app.get("/api/quant/symbols")
def quant_symbols(
    user: CurrentUser,
    db: DbSession,
    limit: int | None = Query(default=None, ge=1),
) -> list[dict[str, object]]:
    return tick_coverage(db, limit)


@app.post("/api/quant/backtest", response_model=BacktestOut)
def quant_backtest(body: BacktestRequest, user: CurrentUser, db: DbSession) -> BacktestOut:
    ticks = load_ticks(db, body.symbol)
    if len(ticks) < 500:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Only {len(ticks)} stored ticks for {body.symbol}. "
                "Run an analysis or agent scan on that symbol to collect history first."
            ),
        )
    try:
        result = run_walk_forward(
            ticks,
            body.contract_type,
            body.duration,
            body.duration_unit,
            body.folds,
            body.payout_ratio,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return BacktestOut(
        symbol=body.symbol,
        contract_type=body.contract_type,
        ticks=len(ticks),
        folds=[BacktestFoldOut(**fold) for fold in result["fold_reports"]],
        out_of_sample_trades=result["out_of_sample_trades"],
        out_of_sample_win_rate=result["out_of_sample_win_rate"],
        out_of_sample_roi=result["out_of_sample_roi"],
        max_drawdown=result["max_drawdown"],
    )


def _issue_tokens(response, user: User) -> TokenOut:
    access = create_access_token(user.id, user.token_version)
    refresh = create_refresh_token(user.id, user.token_version)
    issue_session_cookies(response, access, refresh)
    return TokenOut(
        access_token=access,
        refresh_token=refresh,
        expires_in=settings.jwt_expire_minutes * 60,
        user=UserOut.model_validate(user),
    )


@app.post("/api/auth/register", response_model=TokenOut, status_code=201)
def register(body: Credentials, response: Response, db: DbSession) -> TokenOut:
    email = str(body.email).lower()
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    user = User(email=email, password_hash=hash_password(body.password))
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="An account with this email already exists.") from exc
    db.refresh(user)
    return _issue_tokens(response, user)


@app.post("/api/auth/login", response_model=TokenOut)
def login(body: Credentials, response: Response, db: DbSession) -> TokenOut:
    email = str(body.email).lower()
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Incorrect email or password.")
    return _issue_tokens(response, user)


@app.post("/api/auth/refresh", response_model=TokenOut)
def refresh_session(
    request: Request,
    response: Response,
    db: DbSession,
    body: RefreshRequest | None = None,
) -> TokenOut:
    token = request.cookies.get(REFRESH_COOKIE) or (body.refresh_token if body else None)
    if not token:
        raise HTTPException(status_code=401, detail="No refresh token supplied.")
    user = user_from_token(db, token, REFRESH)
    return _issue_tokens(response, user)


@app.post("/api/auth/logout", status_code=204)
def logout(request: Request, response: Response, db: DbSession) -> None:
    """Revoke every token issued for this account, then clear the cookies."""
    token = request.cookies.get(REFRESH_COOKIE) or request.cookies.get("deriv4_session")
    if token is None:
        clear_session_cookies(response)
        return
    try:
        payload = decode_token(token, REFRESH)
    except jwt.InvalidTokenError:
        try:
            payload = decode_token(token, "access")
        except jwt.InvalidTokenError:
            clear_session_cookies(response)
            return
    user = db.get(User, int(payload["sub"]))
    if user is not None:
        user.token_version += 1
        db.commit()
    clear_session_cookies(response)


@app.get("/api/auth/me", response_model=UserOut)
def me(user: CurrentUser) -> User:
    return user


@app.get("/api/accounts", response_model=list[AccountSummaryOut])
def list_accounts(user: CurrentUser, db: DbSession) -> list[TradingAccount]:
    return user_accounts(db, user)


@app.post("/api/accounts/{account_id}/activate", response_model=AccountSummaryOut)
def switch_account(account_id: int, user: CurrentUser, db: DbSession) -> TradingAccount:
    account = db.get(TradingAccount, account_id)
    if account is None or account.user_id != user.id:
        raise HTTPException(status_code=404, detail="Account not found.")
    activate_account(db, user, account)
    db.refresh(account)
    return account


@app.delete("/api/accounts/{account_id}", status_code=204)
def delete_account(account_id: int, user: CurrentUser, db: DbSession) -> None:
    account = db.get(TradingAccount, account_id)
    if account is None or account.user_id != user.id:
        raise HTTPException(status_code=404, detail="Account not found.")
    db.delete(account)
    db.commit()
    remaining = user_accounts(db, user)
    if remaining and not any(item.is_active for item in remaining):
        activate_account(db, user, remaining[-1])


@app.post("/api/account", response_model=AccountOut)
async def connect_account(body: AccountConnect, user: CurrentUser, db: DbSession) -> AccountOut:
    try:
        async with authorized_connection(body.token) as (connection, authorize):
            is_virtual = bool(authorize.get("is_virtual"))
            actual_type = "demo" if is_virtual else "live"
            if actual_type != body.account_type:
                raise HTTPException(
                    status_code=400,
                    detail=f"This token belongs to a {actual_type} account, not {body.account_type}.",
                )
            balance_response = await connection.call({"balance": 1})
    except DerivAPIError as exc:
        raise deriv_http_error(exc) from exc

    balance = balance_response["balance"]
    login_id = str(authorize["loginid"])
    existing = db.scalar(
        select(TradingAccount).where(
            TradingAccount.user_id == user.id, TradingAccount.login_id == login_id
        )
    )
    if existing is None:
        existing = TradingAccount(user_id=user.id, login_id=login_id)
        db.add(existing)
    existing.account_type = actual_type
    existing.currency = balance.get("currency") or authorize.get("currency") or "USD"
    existing.encrypted_token = encrypt_token(body.token)
    existing.is_active = True
    db.commit()
    activate_account(db, user, existing)
    return AccountOut(
        account_type=actual_type,
        login_id=existing.login_id,
        currency=existing.currency,
        balance=Decimal(str(balance["balance"])),
    )


@app.get("/api/account", response_model=AccountOut)
async def get_account(user: CurrentUser, db: DbSession) -> AccountOut:
    account = require_account(db, user)
    try:
        async with authorized_connection(account_token(account)) as (connection, _):
            response = await connection.call({"balance": 1})
    except DerivAPIError as exc:
        raise deriv_http_error(exc) from exc
    balance = response["balance"]
    return AccountOut(
        account_type=account.account_type,
        login_id=account.login_id,
        currency=balance.get("currency") or account.currency,
        balance=Decimal(str(balance["balance"])),
    )


@app.delete("/api/account", status_code=204)
def disconnect_account(user: CurrentUser, db: DbSession) -> None:
    accounts = user_accounts(db, user)
    if not accounts:
        return
    active = next((account for account in accounts if account.is_active), accounts[-1])
    db.delete(active)
    db.commit()
    remaining = user_accounts(db, user)
    if remaining and not any(item.is_active for item in remaining):
        activate_account(db, user, remaining[-1])


@app.get("/api/trades", response_model=list[TradeOut])
async def trade_history(
    user: CurrentUser,
    db: DbSession,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[Trade]:
    expire_stale_submissions(db)
    account = db.scalar(
        select(TradingAccount)
        .where(TradingAccount.user_id == user.id, TradingAccount.is_active.is_(True))
    )
    trades = list(
        db.scalars(
            select(Trade)
            .where(Trade.user_id == user.id)
            .order_by(Trade.created_at.desc())
            .limit(limit)
        )
    )
    active = list(
        db.scalars(
            select(Trade).where(
                Trade.user_id == user.id,
                Trade.status == "open",
            )
        )
    )
    if account is not None and active:
        try:
            async with authorized_connection(account_token(account)) as (connection, _):
                for trade in active:
                    if trade.contract_id is None:
                        continue
                    response = await connection.call(
                        {"proposal_open_contract": 1, "contract_id": int(trade.contract_id)}
                    )
                    contract = response["proposal_open_contract"]
                    if contract.get("is_sold"):
                        previous_status = trade.status
                        trade.status = contract.get("status", "sold")
                        trade.profit = Decimal(str(contract.get("profit", "0")))
                        if previous_status == "open" and trade.status in ("won", "lost"):
                            record_outcome(db, trade.symbol, won=trade.profit > 0)
                    else:
                        trade.status = "open"
            db.commit()
        except DerivAPIError as exc:
            raise deriv_http_error(exc) from exc
    return trades


async def build_trade_analysis(
    account: TradingAccount,
    body: TradeAnalysisRequest,
    db: Session | None = None,
) -> TradeAnalysisOut:
    try:
        async with authorized_connection(account_token(account)) as (connection, _):
            symbols = await connection.active_symbols()
            available_symbol = next(
                (item for item in symbols if str(item.get("symbol")) == body.symbol),
                None,
            )
            if available_symbol is None:
                raise HTTPException(
                    status_code=422,
                    detail="This market symbol is not available for the connected Deriv account.",
                )

            ticks = await connection.ticks_history(body.symbol, 1000)
            proposal_response = await connection.call(
                {
                    "proposal": 1,
                    "amount": float(body.stake),
                    "basis": "stake",
                    "contract_type": body.contract_type,
                    "currency": account.currency,
                    "duration": body.duration,
                    "duration_unit": body.duration_unit,
                    "symbol": body.symbol,
                }
            )
            balance_response = await connection.call({"balance": 1})
    except DerivAPIError as exc:
        raise deriv_http_error(exc) from exc

    if db is not None and settings.store_ticks:
        store_ticks(db, body.symbol, ticks)

    prior_wins, prior_losses = symbol_prior(db, body.symbol) if db is not None else (0, 0)
    probability, sample_size, _, confidence = estimate_win_probability(
        ticks,
        body.contract_type,
        body.duration,
        body.duration_unit,
        prior_wins=prior_wins,
        prior_losses=prior_losses,
    )
    regime, realized_volatility = volatility_regime(ticks)

    proposal = proposal_response["proposal"]
    payout = Decimal(str(proposal.get("payout", "0")))
    payout_ratio = (payout / body.stake) if body.stake else Decimal("0")

    scan: list[dict[str, object]] = []
    selected: dict[str, object] | None = None
    if body.duration_unit == "t":
        scan = horizon_scan(
            ticks,
            body.contract_type,
            payout_ratio,
            prior_wins=prior_wins,
            prior_losses=prior_losses,
        )
        if body.auto_horizon and scan:
            best = scan[0]
            if best["duration"] != body.duration:
                # Re-price the chosen horizon: payout per tick changes with duration.
                async with authorized_connection(account_token(account)) as (connection, _):
                    repriced = await connection.call(
                        {
                            "proposal": 1,
                            "amount": float(body.stake),
                            "basis": "stake",
                            "contract_type": body.contract_type,
                            "currency": account.currency,
                            "duration": int(best["duration"]),
                            "duration_unit": best["duration_unit"],
                            "symbol": body.symbol,
                        }
                    )
                repriced_payout = Decimal(str(repriced["proposal"].get("payout", "0")))
                body = body.model_copy(update={"duration": int(best["duration"])})
                payout = repriced_payout
                payout_ratio = (payout / body.stake) if body.stake else Decimal("0")
                scan = horizon_scan(
                    ticks,
                    body.contract_type,
                    payout_ratio,
                    prior_wins=prior_wins,
                    prior_losses=prior_losses,
                )
            selected = next(
                (option for option in scan if option["duration"] == body.duration), scan[0]
            )
            probability = selected["probability"]
            sample_size = int(selected["sample_size"])
            confidence = int(selected["confidence"])
            ev = (probability * payout) - body.stake
        else:
            ev = (probability * payout) - body.stake
    else:
        ev = (probability * payout) - body.stake

    recommendation: Literal["enter", "wait"]
    recommendation = (
        "enter" if probability >= Decimal("0.58") and ev > 0 and confidence >= 55 else "wait"
    )

    return TradeAnalysisOut(
        symbol=body.symbol,
        market_name=str(
            available_symbol.get("market_display_name")
            or available_symbol.get("market")
            or "Other"
        ),
        exchange_is_open=bool(available_symbol.get("exchange_is_open")),
        balance=Decimal(str(balance_response["balance"]["balance"])),
        contract_type=body.contract_type,
        probability=probability,
        ev=ev,
        confidence=confidence,
        sample_size=sample_size,
        volatility_regime=regime,
        realized_volatility=realized_volatility,
        last_tick=Decimal(str(ticks[-1][1])) if ticks else None,
        payout=payout,
        recommendation=recommendation,
        duration=body.duration,
        duration_unit=body.duration_unit,
        horizon_scan=scan,
        selected_horizon=selected,
        auto_horizon=body.auto_horizon,
        prior_wins=prior_wins,
        prior_losses=prior_losses,
    )


def orders_last_hour(db: Session, user_id: int, account_id: int) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=1)
    return int(
        db.scalar(
            select(func.count(Trade.id)).where(
                Trade.user_id == user_id,
                Trade.account_id == account_id,
                Trade.created_at >= cutoff,
            )
        )
        or 0
    )


def current_day_profit(db: Session, user_id: int, account_id: int) -> Decimal:
    start = datetime.combine(datetime.now(timezone.utc).date(), time.min, tzinfo=timezone.utc)
    profits = db.scalars(
        select(Trade.profit).where(
            Trade.user_id == user_id,
            Trade.account_id == account_id,
            Trade.created_at >= start,
            Trade.profit.is_not(None),
        )
    )
    return sum((profit for profit in profits if profit is not None), Decimal("0"))


async def evaluate_agent_team(
    db: Session,
    user: User,
    account: TradingAccount,
    body: AgentScanRequest,
    *,
    reconcile: bool = True,
) -> tuple[TradeAnalysisOut, Literal["enter", "signal", "wait"], list[AgentReport]]:
    if reconcile:
        await trade_history(user, db, 200)
    analysis = await build_trade_analysis(account, body, db)
    agent_settings = db.scalar(select(AgentSettings).where(AgentSettings.user_id == user.id))
    today_profit = current_day_profit(db, user.id, account.id)
    open_trades = list(
        db.scalars(
            select(Trade).where(
                Trade.user_id == user.id,
                Trade.status == "open",
            )
        )
    )
    open_exposure = sum((trade.stake for trade in open_trades), Decimal("0"))
    decision, reports = review_trade(
        analysis=analysis,
        account_type=account.account_type,
        stake=body.stake,
        balance=analysis.balance,
        max_trade_stake=settings.max_trade_stake,
        min_trade_stake=(
            settings.min_crypto_trade_stake
            if is_crypto_market("", analysis.market_name)
            else settings.min_trade_stake
        ),
        open_contracts=len(open_trades),
        open_exposure=open_exposure,
        daily_profit=today_profit,
        daily_profit_target=agent_settings.daily_profit_target if agent_settings else None,
        daily_loss_limit=agent_settings.daily_loss_limit if agent_settings else None,
        demo_automation_enabled=agent_settings.demo_automation_enabled if agent_settings else False,
        live_execution_enabled=agent_settings.live_execution_enabled if agent_settings else False,
        orders_last_hour=orders_last_hour(db, user.id, account.id),
        max_orders_per_hour=settings.max_orders_per_hour,
    )
    return analysis, decision, reports


def persist_agent_run(
    db: Session,
    user: User,
    account: TradingAccount,
    analysis: TradeAnalysisOut,
    decision: Literal["enter", "signal", "wait"],
    reports: list[AgentReport],
) -> AgentRun:
    run = AgentRun(
        user_id=user.id,
        symbol=analysis.symbol,
        decision=decision,
        account_type=account.account_type,
        executed=False,
        agents=[report.model_dump(mode="json") for report in reports],
        analysis=analysis.model_dump(mode="json"),
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


@app.get("/api/agents/team")
def agent_team(_: CurrentUser) -> list[dict[str, str]]:
    return [
        {"name": "Market Scout", "role": "Market availability and exchange status"},
        {"name": "Quant Analyst", "role": "Historical tick statistics and proposal EV"},
        {"name": "Risk Officer", "role": "Stake, exposure, daily target and loss limits"},
        {"name": "Profit Goal Manager", "role": "Daily profit target and stop controls"},
        {"name": "Execution Supervisor", "role": "Demo execution policy; live signal only"},
    ]


@app.get("/api/agents/settings", response_model=AgentSettingsOut)
def get_agent_settings(user: CurrentUser, db: DbSession) -> AgentSettingsOut:
    agent_settings = db.scalar(select(AgentSettings).where(AgentSettings.user_id == user.id))
    if agent_settings is None:
        return AgentSettingsOut(
            daily_profit_target=None,
            daily_loss_limit=None,
            demo_automation_enabled=False,
            live_execution_enabled=False,
        )
    return AgentSettingsOut.model_validate(agent_settings)


@app.put("/api/agents/settings", response_model=AgentSettingsOut)
def update_agent_settings(
    body: AgentSettingsUpdate,
    user: CurrentUser,
    db: DbSession,
) -> AgentSettingsOut:
    agent_settings = db.scalar(select(AgentSettings).where(AgentSettings.user_id == user.id))
    if agent_settings is None:
        agent_settings = AgentSettings(user_id=user.id)
        db.add(agent_settings)
    agent_settings.daily_profit_target = body.daily_profit_target
    agent_settings.daily_loss_limit = body.daily_loss_limit
    agent_settings.demo_automation_enabled = body.demo_automation_enabled
    agent_settings.live_execution_enabled = body.live_execution_enabled
    db.commit()
    db.refresh(agent_settings)
    return AgentSettingsOut.model_validate(agent_settings)


@app.get("/api/agents/runs", response_model=list[AgentRunOut])
def list_agent_runs(
    user: CurrentUser,
    db: DbSession,
    limit: int = Query(default=20, ge=1, le=100),
) -> list[AgentRun]:
    return list(
        db.scalars(
            select(AgentRun)
            .where(AgentRun.user_id == user.id)
            .order_by(AgentRun.created_at.desc())
            .limit(limit)
        )
    )


@app.post("/api/agents/scan", response_model=AgentRunOut, status_code=201)
async def scan_with_agent_team(
    body: AgentScanRequest,
    user: CurrentUser,
    db: DbSession,
) -> AgentRunOut:
    account = require_account(db, user)
    analysis, decision, reports = await evaluate_agent_team(db, user, account, body)
    run = persist_agent_run(db, user, account, analysis, decision, reports)
    return AgentRunOut.model_validate(run)


async def run_agent_cycle(
    body: AgentScanRequest,
    user: User,
    db: Session,
    *,
    live: bool,
    source: str | None = None,
) -> AgentRun:
    account = require_account(db, user)
    if live and account.account_type != "live":
        raise HTTPException(status_code=400, detail="Live agent cycles need a live account.")
    if not live and account.account_type != "demo":
        raise HTTPException(
            status_code=400,
            detail="Use /api/agents/live-cycle with live execution enabled for a live account.",
        )
    ensure_execution_allowed()
    source = source or ("live-cycle" if live else "demo-cycle")

    # Reconcile before taking the lock: reconciliation commits, which would release it.
    await trade_history(user, db, 200)
    async with user_execution_lock(user.id):
        analysis, decision, reports = await evaluate_agent_team(
            db, user, account, body, reconcile=False
        )
        run = persist_agent_run(db, user, account, analysis, decision, reports)
        if decision != "enter":
            record_order_attempt(
                db,
                user,
                account,
                body,
                source=source,
                outcome="blocked",
                reason=reports[-1].summary,
            )
            return run

        duration, duration_unit = body.duration, body.duration_unit
        if body.auto_horizon and analysis.selected_horizon is not None:
            duration = analysis.selected_horizon.duration
            duration_unit = analysis.selected_horizon.duration_unit
        trade_body = TradeCreate(
            symbol=body.symbol,
            contract_type=body.contract_type,
            stake=body.stake,
            duration=duration,
            duration_unit=duration_unit,
            acknowledge_live_risk=live,
        )
        try:
            trade = await create_trade(trade_body, user, db, source=source)
        except HTTPException as exc:
            run.agents = [
                *run.agents[:-1],
                {
                    **run.agents[-1],
                    "status": "block",
                    "summary": f"Agent order was rejected: {exc.detail}",
                },
            ]
            db.commit()
            raise
        run.executed = True
        run.trade_id = trade.id
        db.commit()
        db.refresh(run)
        return run


@app.post("/api/agents/demo-cycle", response_model=AgentRunOut, status_code=201)
async def run_demo_agent_cycle(
    body: AgentScanRequest,
    user: CurrentUser,
    db: DbSession,
) -> AgentRunOut:
    return AgentRunOut.model_validate(await run_agent_cycle(body, user, db, live=False))


@app.post("/api/agents/live-cycle", response_model=AgentRunOut, status_code=201)
async def run_live_agent_cycle(
    body: AgentScanRequest,
    user: CurrentUser,
    db: DbSession,
) -> AgentRunOut:
    return AgentRunOut.model_validate(await run_agent_cycle(body, user, db, live=True))


@app.post("/api/trades/analyze", response_model=TradeAnalysisOut)
async def analyze_trade(
    body: TradeAnalysisRequest,
    user: CurrentUser,
    db: DbSession,
) -> TradeAnalysisOut:
    account = require_account(db, user)
    return await build_trade_analysis(account, body, db)


@app.post("/api/trades/demo-auto", response_model=TradeOut, status_code=201)
async def demo_auto_trade(
    body: TradeCreate,
    user: CurrentUser,
    db: DbSession,
) -> Trade:
    run = await run_agent_cycle(
        AgentScanRequest(
            symbol=body.symbol,
            contract_type=body.contract_type,
            stake=body.stake,
            duration=body.duration,
            duration_unit=body.duration_unit,
        ),
        user,
        db,
        live=False,
        source="demo-auto",
    )
    if not run.executed or run.trade_id is None:
        raise HTTPException(
            status_code=422,
            detail="Agent team held the demo trade; review the saved agent run.",
        )
    trade = db.get(Trade, run.trade_id)
    if trade is None:
        raise HTTPException(status_code=500, detail="Agent trade record could not be loaded.")
    return trade


async def create_trade(
    body: TradeCreate,
    user: User,
    db: Session,
    *,
    source: str = "manual",
) -> Trade:
    account = require_account(db, user)
    ensure_execution_allowed()
    if orders_last_hour(db, user.id, account.id) >= settings.max_orders_per_hour:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Hourly order cap reached ({settings.max_orders_per_hour} per hour). "
                "Wait for older orders to age out or raise MAX_ORDERS_PER_HOUR."
            ),
        )
    try:
        trade = await place_trade(body, user, db, account)
    except HTTPException as exc:
        record_order_attempt(
            db,
            user,
            account,
            body,
            source=source,
            outcome="rejected",
            reason=str(exc.detail),
        )
        raise
    record_order_attempt(
        db, user, account, body, source=source, outcome="submitted", trade_id=trade.id
    )
    return trade


async def place_trade(
    body: TradeCreate,
    user: User,
    db: Session,
    account: TradingAccount,
) -> Trade:
    if body.stake < settings.min_trade_stake:
        raise HTTPException(
            status_code=422,
            detail=f"Minimum stake is {settings.min_trade_stake}.",
        )
    if body.stake > settings.max_trade_stake:
        raise HTTPException(
            status_code=422,
            detail=f"Stake exceeds the configured maximum of {settings.max_trade_stake}.",
        )
    if account.account_type == "live" and not body.acknowledge_live_risk:
        raise HTTPException(
            status_code=400,
            detail="Explicit live-trade risk acknowledgement is required.",
        )

    trade = Trade(
        user_id=user.id,
        account_id=account.id,
        symbol=body.symbol,
        contract_type=body.contract_type,
        stake=body.stake,
        currency=account.currency,
        duration=body.duration,
        duration_unit=body.duration_unit,
        status="submitting",
    )
    db.add(trade)
    db.commit()
    db.refresh(trade)

    try:
        async with authorized_connection(account_token(account)) as (connection, _):
            symbols = await connection.active_symbols()
            available_symbol = next(
                (item for item in symbols if str(item.get("symbol")) == body.symbol),
                None,
            )
            if available_symbol is None:
                trade.status = "failed"
                db.commit()
                raise HTTPException(
                    status_code=422,
                    detail="This market symbol is not available for the connected Deriv account.",
                )
            market = str(available_symbol.get("market") or "")
            market_name = str(available_symbol.get("market_display_name") or "")
            if is_crypto_market(market, market_name) and body.stake < settings.min_crypto_trade_stake:
                trade.status = "failed"
                db.commit()
                raise HTTPException(
                    status_code=422,
                    detail=f"Crypto minimum stake is {settings.min_crypto_trade_stake} {account.currency}.",
                )
            proposal_response = await connection.call(
                {
                    "proposal": 1,
                    "amount": float(body.stake),
                    "basis": "stake",
                    "contract_type": body.contract_type,
                    "currency": account.currency,
                    "duration": body.duration,
                    "duration_unit": body.duration_unit,
                    "symbol": body.symbol,
                }
            )
            proposal = proposal_response["proposal"]
            buy_response = await connection.call(
                {"buy": proposal["id"], "price": proposal["ask_price"]}
            )
    except DerivAPIError as exc:
        trade.status = "failed"
        db.commit()
        raise deriv_http_error(exc) from exc

    buy = buy_response["buy"]
    trade.contract_id = str(buy["contract_id"])
    trade.buy_price = Decimal(str(buy.get("buy_price", body.stake)))
    trade.payout = Decimal(str(buy.get("payout", proposal.get("payout", 0))))
    trade.status = "open"
    db.commit()
    db.refresh(trade)
    return trade


@app.post("/api/trades", response_model=TradeOut, status_code=201)
async def submit_trade(
    body: TradeCreate,
    user: CurrentUser,
    db: DbSession,
) -> Trade:
    async with user_execution_lock(user.id):
        return await create_trade(body, user, db, source="manual")
