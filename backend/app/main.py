from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import Base, engine, get_db
from app.deriv import DerivAPIError, DerivConnection, authorized_connection
from app.models import Trade, TradingAccount, User
from app.schemas import (
    AccountConnect,
    AccountOut,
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


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(title="Deriv4 API", version="0.1.0", lifespan=lifespan)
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
def healthz() -> dict[str, str]:
    return {"status": "ok"}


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
    return sorted(markets, key=lambda market: (market.market_name, market.submarket_name, market.display_name))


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
async def trade_history(user: CurrentUser, db: DbSession) -> list[Trade]:
    account = db.scalar(select(TradingAccount).where(TradingAccount.user_id == user.id))
    trades = list(
        db.scalars(
            select(Trade)
            .where(Trade.user_id == user.id)
            .order_by(Trade.created_at.desc())
            .limit(50)
        )
    )
    active = [trade for trade in trades if trade.status in {"open", "submitting"}]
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
        async with DerivConnection() as connection:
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

            prices = await connection.ticks_history(body.symbol, 500)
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
    except DerivAPIError as exc:
        raise deriv_http_error(exc) from exc

    if len(prices) < 100:
        probability = Decimal("0.50")
        confidence = 0
    else:
        moves = sum(
            1
            for previous, current in zip(prices, prices[1:])
            if (current - previous) > 0
        )
        sample_size = len(prices) - 1
        up_probability = moves / sample_size
        probability_float = up_probability if body.contract_type == "CALL" else (1 - up_probability)
        probability = Decimal(str(round(probability_float, 6)))
        margin = abs(probability_float - 0.5)
        confidence = min(99, max(0, round((margin * 200) + min(sample_size, 500) / 25)))
        sample_size = sample_size

    proposal = proposal_response["proposal"]
    payout = Decimal(str(proposal.get("payout", "0")))
    probability_decimal = probability
    ev = (probability_decimal * payout) - body.stake
    recommendation: Literal["enter", "wait"]
    recommendation = "enter" if probability >= Decimal("0.58") and ev > 0 and confidence >= 55 else "wait"

    return TradeAnalysisOut(
        symbol=body.symbol,
        contract_type=body.contract_type,
        probability=probability,
        ev=ev,
        confidence=confidence,
        sample_size=max(0, len(prices) - 1),
        last_tick=Decimal(str(prices[-1])) if prices else None,
        payout=payout,
        recommendation=recommendation,
    )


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
    account = require_account(db, user)
    if account.account_type != "demo":
        raise HTTPException(
            status_code=400,
            detail="Demo-only automation is disabled for live accounts.",
        )
    analysis = await build_trade_analysis(
        account,
        TradeAnalysisRequest(
            symbol=body.symbol,
            contract_type=body.contract_type,
            stake=body.stake,
            duration=body.duration,
            duration_unit=body.duration_unit,
        ),
    )
    if analysis.recommendation != "enter":
        raise HTTPException(
            status_code=422,
            detail="No positive-expected-value entry passed the demo risk gates.",
        )
    return await create_trade(body, user, db)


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
