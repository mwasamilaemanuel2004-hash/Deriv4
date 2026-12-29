from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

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
    refresh_token: str | None = None
    expires_in: int = 0
    user: UserOut


class RefreshRequest(BaseModel):
    refresh_token: str | None = None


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
    symbol: str = Field(pattern=r"^[A-Za-z0-9_]{2,32}$")
    contract_type: Literal["CALL", "PUT"]
    stake: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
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
    symbol: str = Field(pattern=r"^[A-Za-z0-9_]{2,32}$")
    contract_type: Literal["CALL", "PUT"]
    stake: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    duration: int = Field(ge=1, le=365)
    duration_unit: Literal["t", "s", "m", "h", "d"] = "t"
    auto_horizon: bool = False


class HorizonOption(BaseModel):
    duration: int
    duration_unit: str
    probability: Decimal
    ev: Decimal
    sample_size: int
    wins: int
    confidence: int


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
    volatility_regime: Literal["calm", "normal", "volatile"] = "normal"
    realized_volatility: Decimal = Decimal("0")
    last_tick: Decimal | None
    payout: Decimal
    recommendation: Literal["enter", "wait"]
    duration: int = 1
    duration_unit: str = "t"
    horizon_scan: list[HorizonOption] = []
    selected_horizon: HorizonOption | None = None
    auto_horizon: bool = False
    prior_wins: int = 0
    prior_losses: int = 0


class AgentReport(BaseModel):
    name: str
    role: str
    status: Literal["pass", "block", "signal"]
    summary: str


class AgentSettingsUpdate(BaseModel):
    daily_profit_target: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    daily_loss_limit: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    demo_automation_enabled: bool = False
    live_execution_enabled: bool = False


class AgentSettingsOut(BaseModel):
    daily_profit_target: Decimal | None
    daily_loss_limit: Decimal | None
    demo_automation_enabled: bool
    live_execution_enabled: bool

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


class AuditOut(BaseModel):
    id: int
    trade_id: int | None
    source: str
    account_type: str
    symbol: str
    contract_type: str
    stake: Decimal
    currency: str
    outcome: str
    reason: str | None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class SystemStatusOut(BaseModel):
    execution_halted: bool
    rate_limit_per_minute: int
    min_trade_stake: Decimal
    max_trade_stake: Decimal
    min_crypto_trade_stake: Decimal
    max_orders_per_hour: int
    rate_limit_backend: str


class ReadinessCheckOut(BaseModel):
    id: str
    label: str
    status: Literal["pass", "warn", "block"]
    detail: str


class LiveReadinessOut(BaseModel):
    ready: bool
    checks: list[ReadinessCheckOut]


class VenueProbeOut(BaseModel):
    venue: str
    mode: Literal["demo", "live"] = "live"
    reachability: Literal[
        "reachable", "auth_required", "denied", "region_blocked", "edge_blocked", "unreachable"
    ]
    http_status: int | None = None
    latency_ms: int
    detail: str
    probe_url: str


class VenueEnvOut(BaseModel):
    mode: Literal["demo", "live"]
    host: str
    probe_url: str
    credentials: list[str]
    credentials_present: bool
    order_ready: bool
    orders_allowed: bool
    notes: str
    probe: VenueProbeOut | None = None


class VenueOut(BaseModel):
    id: str
    name: str
    asset_classes: list[str]
    market_data: str
    trading: str
    auth: str
    docs: str
    notes: str
    read_only_ready: bool
    trade_path: str
    environments: list[VenueEnvOut]


class VenueTickerOut(BaseModel):
    venue: str
    symbol: str
    last_price: str
    price_change_percent: str | None = None
    high_price: str | None = None
    low_price: str | None = None
    quote_volume: str | None = None


class ProviderOut(BaseModel):
    id: str
    name: str
    category: str
    official_url: str
    api_docs: str
    methods: list[str]
    oauth: bool
    environments: list[str]
    permission_modes: list[str]
    enabled_modes: list[str]
    status: str
    notes: str
    venue_id: str | None = None
    country: str = ""
    order_ready: bool = False
    adapters: list[str] = []


class ProviderCatalogueOut(BaseModel):
    providers: list[ProviderOut]
    categories: dict[str, int]
    statuses: dict[str, int]
    permission_modes: list[str]
    methods: list[str]


class VenueOrderOut(BaseModel):
    venue: str
    mode: Literal["demo", "live"]
    accepted: bool
    stake: Decimal
    currency: str
    order: dict[str, Any]


class BinanceOrderIn(BaseModel):
    symbol: str = Field(min_length=3, max_length=24)
    side: Literal["BUY", "SELL"]
    quote_amount: Decimal = Field(gt=0)


class OandaOrderIn(BaseModel):
    instrument: str = Field(min_length=3, max_length=16)
    units: int


class Mt5OrderIn(BaseModel):
    symbol: str = Field(min_length=3, max_length=16)
    side: Literal["BUY", "SELL"]
    volume: Decimal = Field(gt=0)


class BacktestRequest(BaseModel):
    symbol: str = Field(pattern=r"^[A-Za-z0-9_]{2,32}$")
    contract_type: Literal["CALL", "PUT"]
    duration: int = Field(ge=1, le=365)
    duration_unit: Literal["t", "s", "m", "h", "d"] = "t"
    folds: int = Field(default=4, ge=2, le=10)
    payout_ratio: Decimal = Field(default=Decimal("1.25"), gt=0, le=10)


class BacktestFoldOut(BaseModel):
    fold: int
    threshold: Decimal
    in_sample_win_rate: Decimal
    out_of_sample_trades: int
    out_of_sample_win_rate: Decimal
    out_of_sample_roi: Decimal


class BacktestOut(BaseModel):
    symbol: str
    contract_type: Literal["CALL", "PUT"]
    ticks: int
    folds: list[BacktestFoldOut]
    out_of_sample_trades: int
    out_of_sample_win_rate: Decimal
    out_of_sample_roi: Decimal
    max_drawdown: Decimal


class AccountSummaryOut(BaseModel):
    id: int
    account_type: Literal["demo", "live"]
    login_id: str
    currency: str
    is_active: bool

    model_config = ConfigDict(from_attributes=True)
