from decimal import Decimal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str
    jwt_secret: str = Field(min_length=32)
    token_encryption_key: str
    deriv_app_id: str = "1089"
    deriv_ws_url: str = "wss://ws.derivws.com/websockets/v3"
    deriv_request_timeout: float = Field(default=20.0, gt=0)
    markets_cache_seconds: float = Field(default=30.0, ge=0)
    min_trade_stake: Decimal = Decimal("0.35")
    min_crypto_trade_stake: Decimal = Decimal("5")
    max_trade_stake: Decimal = Decimal("100")
    jwt_expire_minutes: int = 60
    jwt_refresh_days: int = Field(default=30, ge=1)
    cookie_secure: bool = False
    binance_data_url: str = "https://data-api.binance.vision"
    venue_orders_enabled: bool = False
    venue_live_enabled: str = ""
    binance_demo_url: str = "https://testnet.binance.vision"
    binance_live_url: str = "https://api.binance.com"
    binance_api_key: str = ""
    binance_api_secret: str = ""
    binance_live_api_key: str = ""
    binance_live_api_secret: str = ""
    oanda_demo_url: str = "https://api-fxpractice.oanda.com"
    oanda_live_url: str = "https://api-fxtrade.oanda.com"
    oanda_account_id: str = ""
    oanda_api_token: str = ""
    oanda_live_account_id: str = ""
    oanda_live_api_token: str = ""
    bybit_demo_url: str = "https://api-demo.bybit.com"
    bybit_live_url: str = "https://api.bybit.com"
    bybit_demo_api_key: str = ""
    bybit_demo_api_secret: str = ""
    bybit_api_key: str = ""
    bybit_api_secret: str = ""
    okx_url: str = "https://www.okx.com"
    okx_demo_api_key: str = ""
    okx_demo_api_secret: str = ""
    okx_demo_passphrase: str = ""
    okx_api_key: str = ""
    okx_api_secret: str = ""
    okx_passphrase: str = ""
    kraken_url: str = "https://api.kraken.com"
    kraken_api_key: str = ""
    kraken_api_private_key: str = ""
    mt5_demo_bridge_url: str = ""
    mt5_live_bridge_url: str = ""
    mt5_bridge_secret: str = ""
    rate_limit_per_minute: int = Field(default=120, ge=0)
    execution_halted: bool = False
    store_ticks: bool = True
    deriv_landing_companies: str = "svg,iom,malta,maltainvest,vanuatu,labuan,samoa,seychelles,virtual,cfd"
    markets_error_cache_seconds: float = Field(default=15.0, ge=0)
    markets_circuit_failures: int = Field(default=3, ge=1)
    max_orders_per_hour: int = Field(default=10, ge=1)
    redis_url: str = ""
    audit_retention_days: int = Field(default=365, ge=1)
    retention_interval_hours: float = Field(default=6.0, ge=0)
    tick_retention_days: int = Field(default=30, ge=1)
    # Scheduled reconciliation is provider-facing work, so it is opt-in (AGENTS.md).
    reconcile_scheduler_enabled: bool = False
    reconcile_interval_seconds: float = Field(default=300.0, ge=30)
    reconcile_min_age_seconds: int = Field(default=120, ge=0)
    reconcile_recheck_seconds: int = Field(default=300, ge=0)
    reconcile_max_users_per_cycle: int = Field(default=25, ge=1)
    reconcile_max_orders_per_cycle: int = Field(default=200, ge=1)
    # A connection whose last successful provider call is older than this is reported as stale, not healthy.
    connection_stale_seconds: int = Field(default=900, ge=30)

    model_config = SettingsConfigDict(case_sensitive=False)


settings = Settings()
