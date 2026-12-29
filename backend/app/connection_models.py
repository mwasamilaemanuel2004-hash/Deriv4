"""Request/response shapes for /api/connections. Response model has no field that could carry a secret."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class ConnectionCreateIn(BaseModel):
    provider_id: str = Field(min_length=2, max_length=32)
    account_name: str = Field(min_length=1, max_length=64)
    environment: Literal["demo", "live"]
    permission_mode: Literal["READ_ONLY", "READ_TRADE", "LIVE_TRADING"]
    credentials: dict[str, str] = Field(default_factory=dict)
    confirm_live: bool = False


class ConnectionUpdateIn(BaseModel):
    permission_mode: Literal["READ_ONLY", "READ_TRADE", "LIVE_TRADING"] | None = None
    account_name: str | None = Field(default=None, min_length=1, max_length=64)
    confirm_live: bool = False


class FundingPermissionIn(BaseModel):
    permissions: list[str] = Field(default_factory=list)
    confirm: bool = False


class CredentialRotationIn(BaseModel):
    """New secret values only. The permission mode and account identity are unchanged by a rotation."""

    credentials: dict[str, str] = Field(default_factory=dict)


class ConnectionOut(BaseModel):
    id: int
    provider_id: str
    account_name: str
    account_label: str | None = None
    environment: Literal["demo", "live"]
    permission_mode: str
    credential_fields: list[str]
    funding_permissions: list[str] = Field(default_factory=list)
    connection_status: str
    validation_status: str
    orders_allowed: bool
    last_balance: dict | None = None
    last_connected_at: datetime | None = None
    last_sync_at: datetime | None = None
    last_error: str | None = None
    revoked_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
