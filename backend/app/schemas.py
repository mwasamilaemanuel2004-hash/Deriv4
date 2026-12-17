from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints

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


class AccessOut(BaseModel):
    roles: list[str]
    permissions: list[str]


class LoginOut(BaseModel):
    """A sign-in either completes, or stops at a second factor.

    ``access_token`` is null when ``mfa_required`` is true: the only thing the
    caller receives is a short-lived challenge token that opens one route.
    """

    access_token: str | None = None
    token_type: str = "bearer"
    user: UserOut | None = None
    mfa_required: bool = False
    challenge_token: str | None = None
    expires_in: int | None = None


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
    market_name: str
    exchange_is_open: bool
    balance: Decimal
    contract_type: Literal["CALL", "PUT"]
    probability: Decimal
    ev: Decimal
    confidence: int
    sample_size: int
    last_tick: Decimal | None
    payout: Decimal
    recommendation: Literal["enter", "wait"]


class AgentReport(BaseModel):
    name: str
    role: str
    status: Literal["pass", "block", "signal"]
    summary: str


class AgentSettingsUpdate(BaseModel):
    daily_profit_target: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    daily_loss_limit: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    demo_automation_enabled: bool = False


class AgentSettingsOut(BaseModel):
    daily_profit_target: Decimal | None
    daily_loss_limit: Decimal | None
    demo_automation_enabled: bool

    model_config = ConfigDict(from_attributes=True)


class AgentScanRequest(TradeAnalysisRequest):
    pass


class AgentRunOut(BaseModel):
    id: int
    symbol: str
    decision: Literal["enter", "signal", "wait"]
    account_type: Literal["demo", "live"]
    executed: bool
    trade_id: int | None
    agents: list[AgentReport]
    analysis: TradeAnalysisOut
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
