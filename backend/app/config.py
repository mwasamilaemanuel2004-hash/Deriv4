from decimal import Decimal
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str
    jwt_secret: str = Field(min_length=32)
    token_encryption_key: str
    deriv_app_id: str = "1089"
    deriv_ws_url: str = "wss://ws.derivws.com/websockets/v3"
    min_trade_stake: Decimal = Decimal("0.35")
    min_crypto_trade_stake: Decimal = Decimal("5")
    max_trade_stake: Decimal = Decimal("100")
    jwt_expire_minutes: int = 60 * 24

    environment: Literal["development", "test", "production"] = "development"
    # Comma-separated. Empty means no cross-origin browser access is allowed.
    cors_allowed_origins: str = ""
    # Additional Fernet keys used only for decryption during key rotation.
    token_encryption_rotation_keys: str = ""
    # Live broker orders stay disabled unless an operator opts in explicitly.
    live_trading_enabled: bool = False
    #: Mother Brain may route decisions to the live gateway only when the operator turns both switches on.
    mother_brain_live_routing: bool = False

    # Official SEC EDGAR read-only filings adapter. Empty means unavailable.
    sec_user_agent: str = ""
    sec_company_cik: str = ""
    sec_timeout_seconds: float = Field(default=8.0, ge=0.5, le=20.0)

    # Venue connectivity. Empty means "not configured", never "enabled": a connector with no
    # credential stays unavailable and says so.
    bybit_demo_url: str = "https://api-demo.bybit.com"
    bybit_live_url: str = "https://api.bybit.com"
    bybit_demo_api_key: str = ""
    bybit_demo_api_secret: str = ""
    bybit_api_key: str = ""
    bybit_api_secret: str = ""
    mt5_demo_bridge_url: str = ""
    mt5_live_bridge_url: str = ""
    mt5_bridge_secret: str = ""
    rate_limit_auth_per_minute: int = Field(default=10, ge=1)
    rate_limit_default_per_minute: int = Field(default=120, ge=1)
    audit_log_enabled: bool = True
    # Identifies this worker process in job_runs and worker_heartbeats.
    worker_id: str = "worker-1"
    # Connection pool. The defaults assume one API worker; raise the pool with the
    # worker count, not instead of it, and keep the total under the database's
    # max_connections.
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_pool_timeout_seconds: float = 30.0
    # Recycle before the database or a proxy drops an idle connection.
    db_pool_recycle_seconds: int = 1800
    # A request that runs longer than this is a bug, not a slow query. Postgres only.
    db_statement_timeout_ms: int = 15000
    db_connect_timeout_seconds: int = 10
    db_application_name: str = "mwasa-ai"
    ultron_mcp_url: str = "https://automations.51ultron.com/mcp"
    ultron_enabled: bool = False
    ultron_token: str | None = None
    # Alert webhook. Empty means the channel reports "unconfigured" and no
    # request is attempted; the local sink always records the alert.
    alert_webhook_url: str | None = None
    alert_webhook_timeout_seconds: float = 5.0

    model_config = SettingsConfigDict(case_sensitive=False, extra="ignore")

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_allowed_origins.split(",") if origin.strip()]

    @property
    def rotation_keys(self) -> list[str]:
        return [key.strip() for key in self.token_encryption_rotation_keys.split(",") if key.strip()]


settings = Settings()
