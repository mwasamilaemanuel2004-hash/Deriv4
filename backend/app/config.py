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
    rate_limit_auth_per_minute: int = Field(default=10, ge=1)
    rate_limit_default_per_minute: int = Field(default=120, ge=1)
    audit_log_enabled: bool = True
    # Identifies this worker process in job_runs and worker_heartbeats.
    worker_id: str = "worker-1"
    db_pool_size: int = 5
    db_max_overflow: int = 10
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
