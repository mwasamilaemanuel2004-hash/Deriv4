from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, time
from decimal import Decimal
from time import perf_counter
from typing import Annotated, Literal, cast

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agent_team import estimate_win_probability, review_trade
from app.api.admin import router as admin_router
from app.api.agents_policy import router as agents_policy_router
from app.api.agents_runtime import router as agents_runtime_router
from app.api.alerts import router as alerts_router
from app.api.appearance import router as appearance_router
from app.api.auth_mfa import router as auth_mfa_router
from app.api.backtesting import router as backtesting_router
from app.api.bt import router as bt_router
from app.api.capabilities import router as capabilities_router
from app.api.capital import router as capital_router
from app.api.commands import router as commands_router
from app.api.connections import router as connections_router
from app.api.execution import router as execution_router
from app.api.governance import router as governance_router
from app.api.hmaca import router as hmaca_router
from app.api.intelligence import router as intelligence_router
from app.api.news import router as news_router
from app.api.platforms import router as platforms_router
from app.api.provenance import router as provenance_router
from app.api.quant import router as quant_router
from app.api.quantum import router as quantum_router
from app.api.research import router as research_router
from app.api.risk import router as risk_router
from app.api.schedule import router as schedule_router
from app.api.stocks import router as stocks_router
from app.api.super_agent import router as super_agent_router
from app.api.super_agent import security_router
from app.api.system import router as system_router
from app.api.validation import router as validation_router
from app.config import settings
from app.database import SessionLocal, get_db, pool_status
from app.deriv import DerivAPIError, DerivConnection, authorized_connection
from app.enums import AuditOutcome
from app.migrations import run_migrations
from app.models import AgentRun, AgentSettings, Trade, TradingAccount, User
from app.observability.latency import RECORDER, Stage
from app.schemas import (
    AccessOut,
    AccountConnect,
    AccountOut,
    AgentReport,
    AgentRunOut,
    AgentScanRequest,
    AgentSettingsOut,
    AgentSettingsUpdate,
    Credentials,
    LoginOut,
    MarketOut,
    TokenOut,
    TradeAnalysisOut,
    TradeAnalysisRequest,
    TradeCreate,
    TradeOut,
    UserOut,
)
from app.security import (
    DEFAULT_ROLE,
    MFA_CHALLENGE_MINUTES,
    RateLimitMiddleware,
    SecurityHeadersMiddleware,
    assign_role,
    create_access_token,
    create_mfa_challenge_token,
    decrypt_token,
    encrypt_token,
    ensure_default_roles,
    get_current_user,
    hash_password,
    mfa,
    record_audit,
    user_permissions,
    user_role_names,
    verify_password,
)
from app.security.redaction import redact


@asynccontextmanager
async def lifespan(_: FastAPI):
    run_migrations()
    with SessionLocal() as db:
        ensure_default_roles(db)
    yield


app = FastAPI(
    title="Deriv4 API",
    version="0.2.0",
    lifespan=lifespan,
    openapi_url="/api/openapi.json",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
)

if settings.cors_origin_list:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )
app.add_middleware(
    RateLimitMiddleware,
    auth_limit=settings.rate_limit_auth_per_minute,
    default_limit=settings.rate_limit_default_per_minute,
)
app.add_middleware(SecurityHeadersMiddleware)


@app.middleware("http")
async def measure_request(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    started = perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        RECORDER.observe(Stage.HTTP, perf_counter() - started, error=True)
        RECORDER.observe(Stage.END_TO_END, perf_counter() - started, error=True)
        raise
    elapsed = perf_counter() - started
    RECORDER.observe(Stage.HTTP, elapsed, error=response.status_code >= 500)
    RECORDER.observe(Stage.END_TO_END, elapsed, error=response.status_code >= 500)
    return response


app.include_router(stocks_router)
app.include_router(commands_router)
app.include_router(system_router)
app.include_router(capabilities_router)
app.include_router(hmaca_router)
app.include_router(backtesting_router)
app.include_router(quantum_router)
app.include_router(research_router)
app.include_router(validation_router)
app.include_router(intelligence_router)
app.include_router(bt_router)
app.include_router(governance_router)
app.include_router(quant_router)
app.include_router(execution_router)
app.include_router(risk_router)
app.include_router(super_agent_router)
app.include_router(security_router)
app.include_router(news_router)
app.include_router(alerts_router)
app.include_router(appearance_router)
app.include_router(agents_policy_router)
app.include_router(agents_runtime_router)
app.include_router(admin_router)
app.include_router(auth_mfa_router)
app.include_router(capital_router)
app.include_router(schedule_router)
app.include_router(platforms_router)
app.include_router(connections_router)
app.include_router(provenance_router)

DbSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


def deriv_http_error(exc: DerivAPIError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=redact(str(exc)))


def require_account(db: Session, user: User) -> TradingAccount:
    account = db.scalar(select(TradingAccount).where(TradingAccount.user_id == user.id))
    if account is None:
        raise HTTPException(status_code=404, detail="Connect a Deriv account first.")
    return account


def account_token(account: TradingAccount) -> str:
    return decrypt_token(account.encrypted_token)


@app.get("/api/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/healthz/pool")
def healthz_pool() -> dict[str, object]:
    """Pool occupancy: the first number to look at when latency climbs under load.

    Kept off ``/api/healthz`` because that response is a published contract and a
    load balancer probe should not have to parse a pool report.
    """
    return {"status": "ok", "pool": pool_status()}


@app.get("/api/markets", response_model=list[MarketOut])
async def list_markets() -> list[MarketOut]:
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
    return sorted(
        markets, key=lambda market: (market.market_name, market.submarket_name, market.display_name)
    )


@app.post("/api/auth/register", response_model=TokenOut, status_code=201)
def register(body: Credentials, request: Request, db: DbSession) -> TokenOut:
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
    assign_role(db, user.id, DEFAULT_ROLE)
    db.commit()
    record_audit(
        action="auth.register",
        actor_user_id=user.id,
        resource_type="user",
        resource_id=user.id,
        request=request,
    )
    return TokenOut(access_token=create_access_token(user.id), user=UserOut.model_validate(user))


@app.post("/api/auth/login", response_model=LoginOut)
def login(body: Credentials, request: Request, db: DbSession) -> LoginOut:
    email = str(body.email).lower()
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not verify_password(body.password, user.password_hash):
        record_audit(
            action="auth.login",
            outcome=AuditOutcome.DENIED,
            resource_type="user",
            request=request,
        )
        raise HTTPException(status_code=401, detail="Incorrect email or password.")

    if mfa.is_required(db, user.id):
        if not mfa.VERIFICATION_IMPLEMENTED:
            # Fail closed: an account with a confirmed factor never falls back to
            # a password-only session because a build lost the verifier.
            record_audit(
                action="auth.login",
                actor_user_id=user.id,
                resource_type="user",
                resource_id=user.id,
                outcome=AuditOutcome.DENIED,
                detail={"reason": "mfa_unavailable"},
                request=request,
            )
            raise HTTPException(
                status_code=503,
                detail="This account requires a second factor that this build cannot verify.",
            )
        record_audit(
            action="auth.mfa.challenge.issued",
            actor_user_id=user.id,
            resource_type="user",
            resource_id=user.id,
            request=request,
        )
        return LoginOut(
            mfa_required=True,
            challenge_token=create_mfa_challenge_token(user.id),
            expires_in=MFA_CHALLENGE_MINUTES * 60,
        )

    record_audit(
        action="auth.login",
        actor_user_id=user.id,
        resource_type="user",
        resource_id=user.id,
        request=request,
    )
    return LoginOut(
        access_token=create_access_token(user.id),
        user=UserOut.model_validate(user),
    )


@app.get("/api/auth/me", response_model=UserOut)
def me(user: CurrentUser) -> User:
    return user


@app.get("/api/auth/access", response_model=AccessOut)
def access(user: CurrentUser, db: DbSession) -> AccessOut:
    """What this account may do. The interface hides a workspace it cannot use."""

    return AccessOut(
        roles=sorted(user_role_names(db, user.id)),
        permissions=sorted(user_permissions(db, user.id)),
    )


@app.post("/api/account", response_model=AccountOut)
async def connect_account(
    body: AccountConnect, request: Request, user: CurrentUser, db: DbSession
) -> AccountOut:
    try:
        async with authorized_connection(body.token) as (connection, authorize):
            is_virtual = bool(authorize.get("is_virtual"))
            actual_type: Literal["demo", "live"] = "demo" if is_virtual else "live"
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
    record_audit(
        action="account.connect",
        actor_user_id=user.id,
        resource_type="trading_account",
        resource_id=existing.id,
        request=request,
        detail={"account_type": actual_type},
    )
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
        account_type=cast(Literal["demo", "live"], account.account_type),
        login_id=account.login_id,
        currency=balance.get("currency") or account.currency,
        balance=Decimal(str(balance["balance"])),
    )


@app.delete("/api/account", status_code=204)
def disconnect_account(request: Request, user: CurrentUser, db: DbSession) -> None:
    account = db.scalar(select(TradingAccount).where(TradingAccount.user_id == user.id))
    if account is not None:
        account_id = account.id
        db.delete(account)
        db.commit()
        record_audit(
            action="account.disconnect",
            actor_user_id=user.id,
            resource_type="trading_account",
            resource_id=account_id,
            request=request,
        )


@app.get("/api/trades", response_model=list[TradeOut])
async def trade_history(user: CurrentUser, db: DbSession) -> list[Trade]:
    account = db.scalar(select(TradingAccount).where(TradingAccount.user_id == user.id))
    trades = list(
        db.scalars(select(Trade).where(Trade.user_id == user.id).order_by(Trade.created_at.desc()).limit(50))
    )
    active = list(
        db.scalars(
            select(Trade).where(
                Trade.user_id == user.id,
                Trade.status.in_(("open", "submitting")),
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
            available_symbol.get("market_display_name") or available_symbol.get("market") or "Other"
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
    start = datetime.combine(datetime.now(UTC).date(), time.min, tzinfo=UTC)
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
    await trade_history(user, db)
    analysis = await build_trade_analysis(account, body)
    agent_settings = db.scalar(select(AgentSettings).where(AgentSettings.user_id == user.id))
    today_profit = current_day_profit(db, user.id, account.id)
    open_trades = list(
        db.scalars(
            select(Trade).where(
                Trade.user_id == user.id,
                Trade.status.in_(("open", "submitting")),
            )
        )
    )
    open_exposure = sum((trade.stake for trade in open_trades), Decimal("0"))
    decision, reports = review_trade(
        analysis=analysis,
        account_type=cast(Literal["demo", "live"], account.account_type),
        stake=body.stake,
        balance=analysis.balance,
        max_trade_stake=settings.max_trade_stake,
        min_trade_stake=(
            settings.min_crypto_trade_stake
            if "crypto" in analysis.market_name.lower()
            else settings.min_trade_stake
        ),
        open_contracts=len(open_trades),
        open_exposure=open_exposure,
        daily_profit=today_profit,
        daily_profit_target=agent_settings.daily_profit_target if agent_settings else None,
        daily_loss_limit=agent_settings.daily_loss_limit if agent_settings else None,
        demo_automation_enabled=agent_settings.demo_automation_enabled if agent_settings else False,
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
        )
    return AgentSettingsOut.model_validate(agent_settings)


@app.put("/api/agents/settings", response_model=AgentSettingsOut)
def update_agent_settings(
    body: AgentSettingsUpdate,
    request: Request,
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
    db.commit()
    db.refresh(agent_settings)
    record_audit(
        action="agents.settings.update",
        actor_user_id=user.id,
        resource_type="agent_settings",
        resource_id=agent_settings.id,
        request=request,
        detail={
            "demo_automation_enabled": body.demo_automation_enabled,
            "daily_profit_target": str(body.daily_profit_target),
            "daily_loss_limit": str(body.daily_loss_limit),
        },
    )
    return AgentSettingsOut.model_validate(agent_settings)


@app.get("/api/agents/runs", response_model=list[AgentRunOut])
def list_agent_runs(user: CurrentUser, db: DbSession) -> list[AgentRun]:
    return list(
        db.scalars(
            select(AgentRun).where(AgentRun.user_id == user.id).order_by(AgentRun.created_at.desc()).limit(20)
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


@app.post("/api/agents/demo-cycle", response_model=AgentRunOut, status_code=201)
async def run_demo_agent_cycle(
    body: AgentScanRequest,
    request: Request,
    user: CurrentUser,
    db: DbSession,
) -> AgentRunOut:
    account = require_account(db, user)
    if account.account_type != "demo":
        raise HTTPException(status_code=400, detail="Agent execution is demo-only.")
    analysis, decision, reports = await evaluate_agent_team(db, user, account, body)
    run = persist_agent_run(db, user, account, analysis, decision, reports)
    if decision != "enter":
        record_audit(
            action="agents.demo_cycle",
            actor_user_id=user.id,
            resource_type="agent_run",
            resource_id=run.id,
            request=request,
            detail={"decision": decision, "executed": False, "symbol": body.symbol},
        )
        return AgentRunOut.model_validate(run)

    trade_body = TradeCreate(
        symbol=body.symbol,
        contract_type=body.contract_type,
        stake=body.stake,
        duration=body.duration,
        duration_unit=body.duration_unit,
    )
    try:
        trade = await create_trade(trade_body, request, user, db)
    except HTTPException as exc:
        run.agents = [
            *run.agents[:-1],
            {
                **run.agents[-1],
                "status": "block",
                "summary": f"Demo order was rejected: {exc.detail}",
            },
        ]
        db.commit()
        raise
    run.executed = True
    run.trade_id = trade.id
    db.commit()
    db.refresh(run)
    record_audit(
        action="agents.demo_cycle",
        actor_user_id=user.id,
        resource_type="agent_run",
        resource_id=run.id,
        request=request,
        detail={
            "decision": decision,
            "executed": True,
            "symbol": body.symbol,
            "trade_id": trade.id,
        },
    )
    return AgentRunOut.model_validate(run)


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
    request: Request,
    user: CurrentUser,
    db: DbSession,
) -> Trade:
    run = await run_demo_agent_cycle(
        AgentScanRequest(
            symbol=body.symbol,
            contract_type=body.contract_type,
            stake=body.stake,
            duration=body.duration,
            duration_unit=body.duration_unit,
        ),
        request,
        user,
        db,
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
async def create_trade(body: TradeCreate, request: Request, user: CurrentUser, db: DbSession) -> Trade:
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
    if account.account_type == "live" and not settings.live_trading_enabled:
        raise HTTPException(
            status_code=403,
            detail=(
                "Live trading is disabled on this deployment. "
                "Set LIVE_TRADING_ENABLED=true to permit real-funds orders."
            ),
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
            market = str(available_symbol.get("market") or "").lower()
            crypto_markets = {"cryptocurrency", "crypto", "cryptos"}
            if market in crypto_markets and body.stake < settings.min_crypto_trade_stake:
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
            buy_response = await connection.call({"buy": proposal["id"], "price": proposal["ask_price"]})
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
    record_audit(
        action="trade.submit",
        actor_user_id=user.id,
        resource_type="trade",
        resource_id=trade.id,
        request=request,
        detail={
            "symbol": trade.symbol,
            "contract_type": trade.contract_type,
            "stake": str(trade.stake),
            "account_type": account.account_type,
            "contract_id": trade.contract_id,
        },
    )
    return trade
