import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from time import monotonic
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, status
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import settings
from app.agent_team import estimate_win_probability, review_trade
from app.database import Base, engine, get_db
from app.deriv import DerivAPIError, DerivConnection, authorized_connection
from app.models import AgentRun, AgentSettings, Trade, TradingAccount, User
from app.schemas import (
    AccountConnect,
    AccountOut,
    AgentReport,
    AgentRunOut,
    AgentScanRequest,
    AgentSettingsOut,
    AgentSettingsUpdate,
    MarketOut,
    Credentials,
    TokenOut,
    TradeCreate,
    TradeAnalysisOut,
    TradeAnalysisRequest,
    TradeOut,
    UserOut,
)
from app.security import (
    create_access_token,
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


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(bind=engine)
    ensure_schema_upgrades()
    yield


app = FastAPI(
    title="Deriv4 API",
    version="0.1.0",
    lifespan=lifespan,
    openapi_url="/api/openapi.json",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
)
DbSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


def deriv_http_error(exc: DerivAPIError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))


def require_account(db: Session, user: User) -> TradingAccount:
    account = db.scalar(select(TradingAccount).where(TradingAccount.user_id == user.id))
    if account is None:
        raise HTTPException(status_code=404, detail="Connect a Deriv account first.")
    return account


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


_markets_cache: tuple[float, list[MarketOut]] = (0.0, [])
_markets_lock = asyncio.Lock()


async def load_active_markets() -> list[MarketOut]:
    global _markets_cache
    expires_at, cached = _markets_cache
    if cached and monotonic() < expires_at:
        return cached
    async with _markets_lock:
        expires_at, cached = _markets_cache
        if cached and monotonic() < expires_at:
            return cached
        try:
            async with DerivConnection() as connection:
                symbols = await connection.active_symbols()
        except DerivAPIError as exc:
            raise deriv_http_error(exc) from exc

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
        _markets_cache = (monotonic() + settings.markets_cache_seconds, markets)
        return markets


@app.get("/api/markets", response_model=list[MarketOut])
async def list_markets() -> list[MarketOut]:
    return await load_active_markets()


@app.post("/api/auth/register", response_model=TokenOut, status_code=201)
def register(body: Credentials, db: DbSession) -> TokenOut:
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
    return TokenOut(access_token=create_access_token(user.id), user=UserOut.model_validate(user))


@app.post("/api/auth/login", response_model=TokenOut)
def login(body: Credentials, db: DbSession) -> TokenOut:
    email = str(body.email).lower()
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Incorrect email or password.")
    return TokenOut(access_token=create_access_token(user.id), user=UserOut.model_validate(user))


@app.get("/api/auth/me", response_model=UserOut)
def me(user: CurrentUser) -> User:
    return user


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
    existing = db.scalar(select(TradingAccount).where(TradingAccount.user_id == user.id))
    if existing is None:
        existing = TradingAccount(user_id=user.id)
        db.add(existing)
    existing.account_type = actual_type
    existing.login_id = authorize["loginid"]
    existing.currency = balance.get("currency") or authorize.get("currency") or "USD"
    existing.encrypted_token = encrypt_token(body.token)
    db.commit()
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
    account = db.scalar(select(TradingAccount).where(TradingAccount.user_id == user.id))
    if account is not None:
        db.delete(account)
        db.commit()


@app.get("/api/trades", response_model=list[TradeOut])
async def trade_history(
    user: CurrentUser,
    db: DbSession,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[Trade]:
    expire_stale_submissions(db)
    account = db.scalar(select(TradingAccount).where(TradingAccount.user_id == user.id))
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
                        trade.status = contract.get("status", "sold")
                        trade.profit = Decimal(str(contract.get("profit", "0")))
                    else:
                        trade.status = "open"
            db.commit()
        except DerivAPIError as exc:
            raise deriv_http_error(exc) from exc
    return trades


async def build_trade_analysis(
    account: TradingAccount,
    body: TradeAnalysisRequest,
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

    probability, sample_size, _, confidence = estimate_win_probability(
        ticks,
        body.contract_type,
        body.duration,
        body.duration_unit,
    )

    proposal = proposal_response["proposal"]
    payout = Decimal(str(proposal.get("payout", "0")))
    probability_decimal = probability
    ev = (probability_decimal * payout) - body.stake
    recommendation: Literal["enter", "wait"]
    recommendation = "enter" if probability >= Decimal("0.58") and ev > 0 and confidence >= 55 else "wait"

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
        last_tick=Decimal(str(ticks[-1][1])) if ticks else None,
        payout=payout,
        recommendation=recommendation,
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
) -> tuple[TradeAnalysisOut, Literal["enter", "signal", "wait"], list[AgentReport]]:
    await trade_history(user, db, 200)
    analysis = await build_trade_analysis(account, body)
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
) -> AgentRun:
    account = require_account(db, user)
    if live and account.account_type != "live":
        raise HTTPException(status_code=400, detail="Live agent cycles need a live account.")
    if not live and account.account_type != "demo":
        raise HTTPException(
            status_code=400,
            detail="Use /api/agents/live-cycle with live execution enabled for a live account.",
        )
    analysis, decision, reports = await evaluate_agent_team(db, user, account, body)
    run = persist_agent_run(db, user, account, analysis, decision, reports)
    if decision != "enter":
        return run

    trade_body = TradeCreate(
        symbol=body.symbol,
        contract_type=body.contract_type,
        stake=body.stake,
        duration=body.duration,
        duration_unit=body.duration_unit,
        acknowledge_live_risk=live,
    )
    try:
        trade = await create_trade(trade_body, user, db)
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
    return await build_trade_analysis(account, body)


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


@app.post("/api/trades", response_model=TradeOut, status_code=201)
async def create_trade(body: TradeCreate, user: CurrentUser, db: DbSession) -> Trade:
    account = require_account(db, user)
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
