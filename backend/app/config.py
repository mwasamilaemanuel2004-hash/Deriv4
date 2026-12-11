from decimal import Decimal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str
    jwt_secret: str = Field(min_length=32)
    token_encryption_key: str
    deriv_app_id: str = "1089"
    min_trade_stake: Decimal = Decimal("0.35")
    min_crypto_trade_stake: Decimal = Decimal("5")
    max_trade_stake: Decimal = Decimal("100")
    live_auto_trading_enabled: bool = False
    jwt_expire_minutes: int = 60 * 24

    model_config = SettingsConfigDict(case_sensitive=False)


settings = Settings()
