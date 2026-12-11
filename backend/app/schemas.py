from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints
from typing_extensions import Annotated


Password = Annotated[str, StringConstraints(min_length=10, max_length=128)]


class Credentials(BaseModel):
    email: EmailStr
    password: Password


class UserOut(BaseModel):
    id: int
    email: EmailStr

    model_config = ConfigDict(from_attributes=True)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class AccountConnect(BaseModel):
    token: str = Field(min_length=10, max_length=512)
    account_type: Literal["demo", "live"]


class AccountOut(BaseModel):
    account_type: Literal["demo", "live"]
    login_id: str
    currency: str
    balance: Decimal


class MarketOut(BaseModel):
    symbol: str
    display_name: str
    market: str
    market_name: str
    submarket: str
    submarket_name: str
    exchange_is_open: bool


class TradeCreate(BaseModel):
    symbol: str = Field(pattern=r"^[A-Z0-9_]{2,32}$")
    contract_type: Literal["CALL", "PUT"]
    stake: Decimal = Field(ge=Decimal("0.35"), max_digits=12, decimal_places=2)
    duration: int = Field(ge=1, le=365)
    duration_unit: Literal["t", "s", "m", "h", "d"] = "t"
    acknowledge_live_risk: bool = False


class TradeOut(BaseModel):
    id: int
    symbol: str
    contract_type: str
    stake: Decimal
    currency: str
    duration: int
    duration_unit: str
    contract_id: str | None
    buy_price: Decimal | None
    payout: Decimal | None
    profit: Decimal | None
    status: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class TradeAnalysisRequest(BaseModel):
    symbol: str = Field(pattern=r"^[A-Z0-9_]{2,32}$")
    contract_type: Literal["CALL", "PUT"]
    stake: Decimal = Field(ge=Decimal("0.35"), max_digits=12, decimal_places=2)
    duration: int = Field(ge=1, le=365)
    duration_unit: Literal["t", "s", "m", "h", "d"] = "t"


class TradeAnalysisOut(BaseModel):
    symbol: str
    contract_type: Literal["CALL", "PUT"]
    probability: Decimal
    ev: Decimal
    confidence: int
    sample_size: int
    last_tick: Decimal | None
    payout: Decimal
    recommendation: Literal["enter", "wait"]
