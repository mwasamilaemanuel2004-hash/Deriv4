from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utc_now() -> datetime:
    return datetime.now(UTC)


# ---------------------------------------------------------------------------
# Existing Deriv4 tables. Column definitions are unchanged so that databases
# created by earlier releases keep working.
# ---------------------------------------------------------------------------


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    accounts: Mapped[list["TradingAccount"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    trades: Mapped[list["Trade"]] = relationship(back_populates="user", cascade="all, delete-orphan")

    @property
    def account(self) -> "TradingAccount | None":
        """Legacy single-account view; deliberately returns None when the user has multiple accounts."""
        return self.accounts[0] if len(self.accounts) == 1 else None


class TradingAccount(Base):
    __tablename__ = "trading_accounts"
    __table_args__ = (
        UniqueConstraint("user_id", "connection_id", name="uq_trading_accounts_user_connection"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    connection_id: Mapped[int | None] = mapped_column(
        ForeignKey("broker_connections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    account_type: Mapped[str] = mapped_column(String(8))
    login_id: Mapped[str] = mapped_column(String(128))
    currency: Mapped[str] = mapped_column(String(16))
    encrypted_token: Mapped[str] = mapped_column(String(1024))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    user: Mapped[User] = relationship(back_populates="accounts")
    trades: Mapped[list["Trade"]] = relationship(back_populates="account")


class Trade(Base):
    __tablename__ = "trades"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[int | None] = mapped_column(
        ForeignKey("trading_accounts.id", ondelete="SET NULL"), index=True, nullable=True
    )
    symbol: Mapped[str] = mapped_column(String(32))
    contract_type: Mapped[str] = mapped_column(String(16))
    stake: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(16))
    duration: Mapped[int] = mapped_column(Integer)
    duration_unit: Mapped[str] = mapped_column(String(4))
    contract_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    buy_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    payout: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    profit: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="submitting")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    user: Mapped[User] = relationship(back_populates="trades")
    account: Mapped[TradingAccount | None] = relationship(back_populates="trades")


class AgentRun(Base):
    __tablename__ = "agent_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    symbol: Mapped[str] = mapped_column(String(32))
    decision: Mapped[str] = mapped_column(String(16))
    account_type: Mapped[str] = mapped_column(String(8))
    executed: Mapped[bool] = mapped_column(default=False)
    trade_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    agents: Mapped[list[dict[str, str]]] = mapped_column(JSON)
    analysis: Mapped[dict[str, object]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class AgentSettings(Base):
    __tablename__ = "agent_settings"
    __table_args__ = (UniqueConstraint("user_id", name="uq_agent_settings_user_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    daily_profit_target: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    daily_loss_limit: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    demo_automation_enabled: Mapped[bool] = mapped_column(default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


# ---------------------------------------------------------------------------
# Control plane: identity, access control, audit, automation jobs.
# ---------------------------------------------------------------------------

role_permissions = Table(
    "role_permissions",
    Base.metadata,
    Column("role_id", ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
    Column("permission_id", ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True),
)


class Permission(Base):
    __tablename__ = "permissions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    description: Mapped[str] = mapped_column(String(255), default="")


class Role(Base):
    __tablename__ = "roles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    description: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    permissions: Mapped[list[Permission]] = relationship(secondary=role_permissions)


class UserRole(Base):
    __tablename__ = "user_roles"
    __table_args__ = (UniqueConstraint("user_id", "role_id", name="uq_user_roles_user_role"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"), index=True)
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    granted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class ApiKey(Base):
    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(64))
    key_prefix: Mapped[str] = mapped_column(String(12), index=True)
    hashed_key: Mapped[str] = mapped_column(String(128), unique=True)
    scopes: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MfaCredential(Base):
    """One TOTP enrolment per user.

    ``confirmed_at`` is the activation point: before it the secret is a pending
    enrolment and cannot be used to sign in. ``last_used_step`` is the replay
    guard — a code whose time step is at or below it has already been accepted.
    """

    __tablename__ = "mfa_credentials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    method: Mapped[str] = mapped_column(String(16), default="totp")
    secret_encrypted: Mapped[str] = mapped_column(String(1024))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_step: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class MfaRecoveryCode(Base):
    """A single-use recovery code. Only the hash is stored, never the code."""

    __tablename__ = "mfa_recovery_codes"
    __table_args__ = (
        Index("ix_mfa_recovery_codes_user_batch", "user_id", "batch"),
        Index("ix_mfa_recovery_codes_user_used", "user_id", "used_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    batch: Mapped[str] = mapped_column(String(36))
    code_hash: Mapped[str] = mapped_column(String(255))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_events_created_at", "created_at"),
        Index("ix_audit_events_actor_action", "actor_user_id", "action"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    actor_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(64), index=True)
    resource_type: Mapped[str] = mapped_column(String(48), default="")
    resource_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    outcome: Mapped[str] = mapped_column(String(16), default="success")
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    detail: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class AutomationJob(Base):
    __tablename__ = "automation_jobs"
    __table_args__ = (
        UniqueConstraint("name", name="uq_automation_jobs_name"),
        Index("ix_automation_jobs_kind_status", "kind", "status"),
        Index("ix_automation_jobs_next_run", "next_run_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(96))
    kind: Mapped[str] = mapped_column(String(48), default="scheduled")
    schedule: Mapped[str | None] = mapped_column(String(64), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    payload: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    priority: Mapped[int] = mapped_column(Integer, default=100, index=True)
    claimed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class SystemHealthSnapshot(Base):
    __tablename__ = "system_health_snapshots"
    __table_args__ = (Index("ix_health_component_created", "component", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    component: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16))
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detail: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


# ---------------------------------------------------------------------------
# Market data and intelligence.
# ---------------------------------------------------------------------------


class BrokerConnection(Base):
    __tablename__ = "broker_connections"
    __table_args__ = (
        UniqueConstraint("user_id", "provider", "environment", "label", name="uq_broker_connection_owner"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(32), index=True)
    environment: Mapped[str] = mapped_column(String(8), default="demo")
    #: Distinguishes two accounts at the same venue. Empty is the account without a name,
    #: so an existing row keeps working after the migration.
    label: Mapped[str] = mapped_column(String(32), default="")
    status: Mapped[str] = mapped_column(String(16), default="disconnected")
    encrypted_credentials: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    metadata_json: Mapped[dict[str, object]] = mapped_column("metadata", JSON, default=dict)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class LiveActivation(Base):
    """A per-account, owner-set switch. Its existence is never enough: readiness re-checks every other gate."""

    __tablename__ = "live_activations"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "venue", "environment", "connection_id", name="uq_live_activation_connection"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    venue: Mapped[str] = mapped_column(String(32), index=True)
    environment: Mapped[str] = mapped_column(String(8), default="live")
    connection_id: Mapped[int | None] = mapped_column(
        ForeignKey("broker_connections.id", ondelete="CASCADE"), nullable=True, index=True
    )
    active: Mapped[bool] = mapped_column(Boolean, default=False)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str] = mapped_column(String(200), default="")


class ConnectionHealth(Base):
    """The latest probe result per broker connection, updated in place."""

    __tablename__ = "connection_health"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "venue", "environment", "connection_id", name="uq_connection_health_connection"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    venue: Mapped[str] = mapped_column(String(32), index=True)
    environment: Mapped[str] = mapped_column(String(8), default="live")
    connection_id: Mapped[int | None] = mapped_column(
        ForeignKey("broker_connections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(16), default="UNKNOWN")
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_failure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failure_reason: Mapped[str] = mapped_column(String(200), default="")


class CredentialAudit(Base):
    """Every credential lifecycle event: stored, rotated, revoked. Never carries a secret."""

    __tablename__ = "credential_audit"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    connection_id: Mapped[int | None] = mapped_column(
        ForeignKey("broker_connections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    venue: Mapped[str] = mapped_column(String(32), index=True)
    environment: Mapped[str] = mapped_column(String(8), default="live")
    action: Mapped[str] = mapped_column(String(32))
    outcome: Mapped[str] = mapped_column(String(16), default="success")
    detail: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class Instrument(Base):
    __tablename__ = "instruments"
    __table_args__ = (UniqueConstraint("provider", "symbol", name="uq_instruments_provider_symbol"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), index=True)
    symbol: Mapped[str] = mapped_column(String(48), index=True)
    display_name: Mapped[str] = mapped_column(String(128))
    division: Mapped[str] = mapped_column(String(16), index=True)
    market: Mapped[str] = mapped_column(String(48), default="")
    submarket: Mapped[str] = mapped_column(String(48), default="")
    currency: Mapped[str] = mapped_column(String(16), default="")
    exchange_is_open: Mapped[bool] = mapped_column(Boolean, default=False)
    metadata_json: Mapped[dict[str, object]] = mapped_column("metadata", JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)
    #: Trading rules as the provider published them. Null until a snapshot is stored, and a null rule refuses orders.
    tick_size: Mapped[Decimal | None] = mapped_column(Numeric(20, 10), nullable=True)
    step_size: Mapped[Decimal | None] = mapped_column(Numeric(20, 10), nullable=True)
    min_qty: Mapped[Decimal | None] = mapped_column(Numeric(24, 10), nullable=True)
    max_qty: Mapped[Decimal | None] = mapped_column(Numeric(24, 10), nullable=True)
    min_notional: Mapped[Decimal | None] = mapped_column(Numeric(24, 10), nullable=True)
    price_precision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    qty_precision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    base_asset: Mapped[str | None] = mapped_column(String(16), nullable=True)
    quote_asset: Mapped[str | None] = mapped_column(String(16), nullable=True)
    market_order_allowed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    trading_allowed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    rules_source: Mapped[str | None] = mapped_column(String(48), nullable=True)
    rules_fetched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    rules_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rules_version: Mapped[int] = mapped_column(Integer, default=0)


class MarketDataCursor(Base):
    """Freshness metadata for a market-data stream. Raw ticks are not stored here."""

    __tablename__ = "market_data_cursors"
    __table_args__ = (UniqueConstraint("provider", "symbol", "timeframe", name="uq_market_data_cursor"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), index=True)
    symbol: Mapped[str] = mapped_column(String(48), index=True)
    timeframe: Mapped[str] = mapped_column(String(16), default="tick")
    last_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 8), nullable=True)
    last_tick_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    source: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(16), default="unverified")
    detail: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)


class MarketBehaviourProfile(Base):
    __tablename__ = "market_behaviour_profiles"
    __table_args__ = (Index("ix_mbp_division_symbol", "division", "symbol"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    division: Mapped[str] = mapped_column(String(16), index=True)
    symbol: Mapped[str] = mapped_column(String(48), index=True)
    regime: Mapped[str] = mapped_column(String(32), default="unknown")
    volatility: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    trend_strength: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    features: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    version: Mapped[int] = mapped_column(Integer, default=1)
    sample_size: Mapped[int] = mapped_column(Integer, default=0)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class PatternRecord(Base):
    __tablename__ = "pattern_records"
    __table_args__ = (Index("ix_pattern_symbol_key", "symbol", "pattern_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    division: Mapped[str] = mapped_column(String(16), index=True)
    symbol: Mapped[str] = mapped_column(String(48), index=True)
    pattern_key: Mapped[str] = mapped_column(String(64))
    occurrences: Mapped[int] = mapped_column(Integer, default=0)
    success_rate: Mapped[Decimal | None] = mapped_column(Numeric(6, 4), nullable=True)
    sample_size: Mapped[int] = mapped_column(Integer, default=0)
    context: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class StrategyDefinition(Base):
    __tablename__ = "strategy_definitions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    division: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="draft")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    versions: Mapped[list["StrategyVersion"]] = relationship(
        back_populates="strategy", cascade="all, delete-orphan"
    )


class StrategyVersion(Base):
    __tablename__ = "strategy_versions"
    __table_args__ = (UniqueConstraint("strategy_id", "version", name="uq_strategy_version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    strategy_id: Mapped[int] = mapped_column(
        ForeignKey("strategy_definitions.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    parameters: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    code_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="draft")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    strategy: Mapped[StrategyDefinition] = relationship(back_populates="versions")


class Bot(Base):
    """A bot/agent registry entry. Live execution is off unless explicitly enabled."""

    __tablename__ = "bots"
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_bots_user_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(64))
    division: Mapped[str] = mapped_column(String(16), index=True)
    strategy_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("strategy_versions.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(16), default="paused")
    live_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    config: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class Signal(Base):
    __tablename__ = "signals"
    __table_args__ = (Index("ix_signals_symbol_created", "symbol", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bot_id: Mapped[int | None] = mapped_column(
        ForeignKey("bots.id", ondelete="SET NULL"), nullable=True, index=True
    )
    division: Mapped[str] = mapped_column(String(16), index=True)
    symbol: Mapped[str] = mapped_column(String(48), index=True)
    direction: Mapped[str] = mapped_column(String(8))
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(6, 4), nullable=True)
    strategy_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("strategy_versions.id", ondelete="SET NULL"), nullable=True
    )
    features: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ---------------------------------------------------------------------------
# Execution, portfolio and risk records.
# ---------------------------------------------------------------------------


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_orders_idempotency_key"),
        CheckConstraint("quantity > 0", name="ck_orders_quantity_positive"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[int | None] = mapped_column(
        ForeignKey("trading_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    bot_id: Mapped[int | None] = mapped_column(ForeignKey("bots.id", ondelete="SET NULL"), nullable=True)
    signal_id: Mapped[int | None] = mapped_column(
        ForeignKey("signals.id", ondelete="SET NULL"), nullable=True
    )
    provider: Mapped[str] = mapped_column(String(32), index=True)
    symbol: Mapped[str] = mapped_column(String(48), index=True)
    side: Mapped[str] = mapped_column(String(8))
    order_type: Mapped[str] = mapped_column(String(16), default="market")
    quantity: Mapped[Decimal] = mapped_column(Numeric(20, 8))
    limit_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 8), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    idempotency_key: Mapped[str] = mapped_column(String(96))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)
    # Execution gateway fields. Nullable so orders written by earlier releases
    # stay readable; every order created through the gateway sets them.
    division: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    agent_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    strategy_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    execution_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    state: Mapped[str | None] = mapped_column(String(24), nullable=True, index=True)
    stop_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 8), nullable=True)
    take_profit_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 8), nullable=True)
    time_in_force: Mapped[str | None] = mapped_column(String(8), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    risk_approval_ref: Mapped[str | None] = mapped_column(String(96), nullable=True)
    risk_verdict: Mapped[str | None] = mapped_column(String(16), nullable=True)
    provider_order_id: Mapped[str | None] = mapped_column(String(96), nullable=True, index=True)
    notional: Mapped[Decimal | None] = mapped_column(Numeric(20, 8), nullable=True)
    reference_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 8), nullable=True)
    venue_capability: Mapped[str | None] = mapped_column(String(32), nullable=True)
    #: Which account and connection placed this order. Identifiers only: no secret is persisted on an order.
    connection_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    connection_label: Mapped[str | None] = mapped_column(String(32), nullable=True)
    connection_method: Mapped[str | None] = mapped_column(String(16), nullable=True)
    #: How the quantity was produced (``risk_budget`` or ``notional_cap``) and the
    #: inputs, formula, rounding and estimated risk behind it.
    sizing_method: Mapped[str | None] = mapped_column(String(24), nullable=True)
    sizing_detail: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    #: Kill switch, strategy proof standing and quote age as the gateway read
    #: them. Recorded for every order so a paper order cannot look proven.
    evidence: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    quote_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(String(256), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(256), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Execution(Base):
    __tablename__ = "executions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(32), index=True)
    provider_execution_id: Mapped[str | None] = mapped_column(String(96), nullable=True, index=True)
    filled_quantity: Mapped[Decimal] = mapped_column(Numeric(20, 8), default=Decimal("0"))
    fill_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 8), nullable=True)
    fee: Mapped[Decimal] = mapped_column(Numeric(20, 8), default=Decimal("0"))
    status: Mapped[str] = mapped_column(String(20), default="submitted")
    raw: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    executed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    commission: Mapped[Decimal] = mapped_column(Numeric(20, 8), default=Decimal("0"))
    funding: Mapped[Decimal] = mapped_column(Numeric(20, 8), default=Decimal("0"))
    slippage_bps: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    liquidity_role: Mapped[str] = mapped_column(String(16), default="unknown")
    verification_status: Mapped[str] = mapped_column(String(20), default="unverified")


class OrderEvent(Base):
    """Append-only record of every order state change.

    Rows are never updated or deleted by the gateway: an order's history is the
    evidence that a state was reached, and rewriting it would destroy that.
    """

    __tablename__ = "order_events"
    __table_args__ = (Index("ix_order_events_order_created", "order_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    from_state: Mapped[str | None] = mapped_column(String(24), nullable=True)
    to_state: Mapped[str] = mapped_column(String(24))
    actor: Mapped[str] = mapped_column(String(96), default="execution.gateway")
    reason: Mapped[str] = mapped_column(String(256), default="")
    detail: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ExecutionReconciliation(Base):
    __tablename__ = "execution_reconciliations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int | None] = mapped_column(
        ForeignKey("trading_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    provider: Mapped[str] = mapped_column(String(32), index=True)
    orders_checked: Mapped[int] = mapped_column(Integer, default=0)
    fills_checked: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="unknown")
    discrepancies: Mapped[list[dict[str, object]]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)
    #: Who ran the sweep, on which connection, and what went wrong if it did.
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    environment: Mapped[str | None] = mapped_column(String(16), nullable=True)
    connection_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_class: Mapped[str | None] = mapped_column(String(48), nullable=True)
    incidents: Mapped[int] = mapped_column(Integer, default=0)


class Position(Base):
    __tablename__ = "positions"
    __table_args__ = (Index("ix_positions_account_symbol", "account_id", "symbol"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("trading_accounts.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(32), index=True)
    symbol: Mapped[str] = mapped_column(String(48), index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(20, 8), default=Decimal("0"))
    average_price: Mapped[Decimal] = mapped_column(Numeric(20, 8), default=Decimal("0"))
    unrealized_pnl: Mapped[Decimal] = mapped_column(Numeric(20, 8), default=Decimal("0"))
    realized_pnl: Mapped[Decimal] = mapped_column(Numeric(20, 8), default=Decimal("0"))
    #: Policy classification for the weekly cycle. Never inferred from age.
    horizon: Mapped[str] = mapped_column(String(16), default="unclassified", index=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class PortfolioSnapshot(Base):
    __tablename__ = "portfolio_snapshots"
    __table_args__ = (Index("ix_portfolio_account_taken", "account_id", "taken_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("trading_accounts.id", ondelete="CASCADE"), index=True)
    equity: Mapped[Decimal] = mapped_column(Numeric(20, 8), default=Decimal("0"))
    cash: Mapped[Decimal] = mapped_column(Numeric(20, 8), default=Decimal("0"))
    gross_exposure: Mapped[Decimal] = mapped_column(Numeric(20, 8), default=Decimal("0"))
    drawdown: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=Decimal("0"))
    currency: Mapped[str] = mapped_column(String(16), default="USD")
    taken_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    provenance: Mapped[str] = mapped_column(String(64), default="unknown")


class RiskProfile(Base):
    """One version of a risk profile. Rows are append-only: an update writes a new version and supersedes the old."""

    __tablename__ = "risk_profiles"
    __table_args__ = (
        UniqueConstraint("owner_key", "version", name="uq_risk_profiles_owner_version"),
        Index("ix_risk_profiles_lookup", "owner_key", "enabled", "effective_from"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: GLOBAL | USER | ACCOUNT | STRATEGY | ACCOUNT_STRATEGY, plus the identifiers that make the owner unique.
    scope: Mapped[str] = mapped_column(String(20), index=True)
    owner_key: Mapped[str] = mapped_column(String(160))
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    account_id: Mapped[int | None] = mapped_column(
        ForeignKey("trading_accounts.id", ondelete="CASCADE"), nullable=True, index=True
    )
    connection_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    strategy_key: Mapped[str | None] = mapped_column(String(48), nullable=True, index=True)
    venue: Mapped[str | None] = mapped_column(String(32), nullable=True)
    environment: Mapped[str | None] = mapped_column(String(16), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    parameters: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    approval_state: Mapped[str] = mapped_column(String(16), default="approved")
    effective_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    effective_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    change_reason: Mapped[str] = mapped_column(String(256), default="")
    created_by: Mapped[str] = mapped_column(String(96), default="system")
    updated_by: Mapped[str] = mapped_column(String(96), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class RiskDecisionRecord(Base):
    """A decision Risk Guardian actually made, bound to the order it was made for."""

    __tablename__ = "risk_decisions"
    __table_args__ = (Index("ix_risk_decisions_account_time", "account_id", "decided_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    account_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    connection_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    venue: Mapped[str] = mapped_column(String(32), default="")
    environment: Mapped[str] = mapped_column(String(16), default="")
    strategy_key: Mapped[str] = mapped_column(String(48), default="")
    symbol: Mapped[str] = mapped_column(String(48), default="")
    verdict: Mapped[str] = mapped_column(String(24))
    reason_codes: Mapped[list[str]] = mapped_column(JSON, default=list)
    profile_versions: Mapped[dict[str, int]] = mapped_column(JSON, default=dict)
    approved_quantity: Mapped[Decimal] = mapped_column(Numeric(24, 10), default=Decimal("0"))
    binding_hash: Mapped[str] = mapped_column(String(64), default="", index=True)
    detail: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)
    #: Set exactly once, by the submission that claims this approval. A second claim must find it non-null.
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    consumed_order_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class RiskAssessment(Base):
    __tablename__ = "risk_assessments"
    __table_args__ = (Index("ix_risk_subject", "subject_type", "subject_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    subject_type: Mapped[str] = mapped_column(String(24))
    subject_id: Mapped[str] = mapped_column(String(64))
    scope: Mapped[str] = mapped_column(String(16), index=True)
    verdict: Mapped[str] = mapped_column(String(20), index=True)
    score: Mapped[Decimal | None] = mapped_column(Numeric(8, 4), nullable=True)
    breaches: Mapped[list[dict[str, object]]] = mapped_column(JSON, default=list)
    inputs: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class BacktestRecord(Base):
    __tablename__ = "backtest_records"
    __table_args__ = (
        Index("ix_backtest_records_symbol_status", "symbol", "status"),
        Index("ix_backtest_records_status_finished", "status", "finished_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    strategy_version_id: Mapped[int] = mapped_column(
        ForeignKey("strategy_versions.id", ondelete="CASCADE"), index=True
    )
    symbol: Mapped[str] = mapped_column(String(48), index=True)
    timeframe: Mapped[str] = mapped_column(String(16), default="1h")
    data_range_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    data_range_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    metrics: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    #: Engine version and series fingerprint behind ``metrics``. NULL on records
    #: written before stamping, which reads as "cannot be checked".
    provenance: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ModelVersion(Base):
    __tablename__ = "model_versions"
    __table_args__ = (UniqueConstraint("division", "name", "version", name="uq_model_version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    division: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(96))
    version: Mapped[str] = mapped_column(String(32))
    artifact_uri: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="experimental")
    metrics: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


# ---------------------------------------------------------------------------
# Phase 3: quantum research records.
#
# These tables store what was actually run: the experiment spec, the provider
# that executed it, whether that provider was a simulator or hardware, and the
# measured metrics. A row can never claim hardware execution unless the provider
# kind recorded here is ``hardware``.
# ---------------------------------------------------------------------------


class QuantumExperiment(Base):
    __tablename__ = "quantum_experiments"
    __table_args__ = (UniqueConstraint("key", "spec_hash", name="uq_quantum_experiment_spec"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(24), index=True)
    division: Mapped[str] = mapped_column(String(16), index=True)
    symbol: Mapped[str] = mapped_column(String(48), index=True)
    seed: Mapped[int] = mapped_column(Integer, default=0)
    spec_hash: Mapped[str] = mapped_column(String(64), index=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="registered")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    runs: Mapped[list["QuantumRun"]] = relationship(back_populates="experiment", cascade="all, delete-orphan")


class QuantumRun(Base):
    __tablename__ = "quantum_runs"
    __table_args__ = (Index("ix_quantum_runs_experiment_created", "experiment_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    experiment_id: Mapped[int] = mapped_column(
        ForeignKey("quantum_experiments.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(48), index=True)
    provider_kind: Mapped[str] = mapped_column(String(16))
    is_hardware: Mapped[bool] = mapped_column(Boolean, default=False)
    simulator_status: Mapped[str] = mapped_column(String(16))
    hardware_status: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), index=True)
    metrics: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    artifacts: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    experiment: Mapped[QuantumExperiment] = relationship(back_populates="runs")


class ResearchHypothesis(Base):
    __tablename__ = "research_hypotheses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    division: Mapped[str] = mapped_column(String(16), index=True)
    symbol: Mapped[str] = mapped_column(String(48), index=True)
    statement: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="proposed", index=True)
    experiment_id: Mapped[int | None] = mapped_column(
        ForeignKey("quantum_experiments.id", ondelete="SET NULL"), nullable=True
    )
    validation: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class QuantumBenchmark(Base):
    __tablename__ = "quantum_benchmarks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    problem: Mapped[str] = mapped_column(String(48), index=True)
    size: Mapped[int] = mapped_column(Integer)
    classical_objective: Mapped[float] = mapped_column(Float)
    quantum_objective: Mapped[float] = mapped_column(Float)
    classical_seconds: Mapped[float] = mapped_column(Float)
    quantum_seconds: Mapped[float] = mapped_column(Float)
    winner: Mapped[str] = mapped_column(String(16))
    provider: Mapped[str] = mapped_column(String(48))
    is_hardware: Mapped[bool] = mapped_column(Boolean, default=False)
    spec_hash: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class PatternDiscovery(Base):
    __tablename__ = "pattern_discoveries"
    __table_args__ = (Index("ix_pattern_discoveries_symbol_created", "symbol", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    division: Mapped[str] = mapped_column(String(16), index=True)
    symbol: Mapped[str] = mapped_column(String(48), index=True)
    source: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(32))
    position: Mapped[int] = mapped_column(Integer)
    score: Mapped[float] = mapped_column(Float)
    classical_score: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16), default="experimental")
    spec_hash: Mapped[str] = mapped_column(String(128), index=True)
    detail: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


# ---------------------------------------------------------------------------
# Phase 4C: job execution history, worker heartbeat, datasets and validation.
# Append-only records. Nothing here is on an order path.
# ---------------------------------------------------------------------------


class JobRun(Base):
    __tablename__ = "job_runs"
    __table_args__ = (
        Index("ix_job_runs_job_started", "job_id", "started_at"),
        Index("ix_job_runs_status_started", "status", "started_at"),
        UniqueConstraint("idempotency_key", name="uq_job_runs_idempotency"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("automation_jobs.id", ondelete="CASCADE"), index=True)
    job_name: Mapped[str] = mapped_column(String(96))
    kind: Mapped[str] = mapped_column(String(48), index=True)
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(16), default="running")
    idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    worker_id: Mapped[str] = mapped_column(String(64))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    detail: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)


class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeats"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    worker_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(16), default="idle")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    jobs_completed: Mapped[int] = mapped_column(Integer, default=0)
    jobs_failed: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    detail: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)


class Dataset(Base):
    __tablename__ = "datasets"
    __table_args__ = (UniqueConstraint("division", "symbol", "timeframe", name="uq_dataset_identity"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    division: Mapped[str] = mapped_column(String(16), index=True)
    symbol: Mapped[str] = mapped_column(String(48), index=True)
    timeframe: Mapped[str] = mapped_column(String(16), default="ticks")
    provider: Mapped[str] = mapped_column(String(32))
    description: Mapped[str] = mapped_column(String(256), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class DatasetVersion(Base):
    __tablename__ = "dataset_versions"
    __table_args__ = (
        UniqueConstraint("dataset_id", "version", name="uq_dataset_version"),
        UniqueConstraint("dataset_id", "content_hash", name="uq_dataset_version_hash"),
        Index("ix_dataset_versions_dataset_retrieved", "dataset_id", "retrieved_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    content_hash: Mapped[str] = mapped_column(String(64))
    bar_count: Mapped[int] = mapped_column(Integer, default=0)
    first_timestamp: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_timestamp: Mapped[float | None] = mapped_column(Float, nullable=True)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    status: Mapped[str] = mapped_column(String(16), default="verified")
    quality: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    lineage: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)


class ValidationRun(Base):
    __tablename__ = "validation_runs"
    __table_args__ = (Index("ix_validation_runs_kind_started", "kind", "started_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(16))
    total: Mapped[int] = mapped_column(Integer, default=0)
    passed: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    results: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    evidence: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    triggered_by: Mapped[str | None] = mapped_column(String(96), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ---------------------------------------------------------------------------
# Phase 5: autonomous operations, research intelligence and governance.
# ---------------------------------------------------------------------------


class ResearchTask(Base):
    """A unit of work the director decided the platform needs.

    The key is deterministic so a repeated survey re-arms the same task instead
    of multiplying it.
    """

    __tablename__ = "research_tasks"
    __table_args__ = (
        UniqueConstraint("key", name="uq_research_tasks_key"),
        Index("ix_research_tasks_status_created", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(48), index=True)
    division: Mapped[str] = mapped_column(String(16), index=True)
    symbol: Mapped[str] = mapped_column(String(48), default="")
    strategy: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(16), default="proposed")
    priority: Mapped[int] = mapped_column(Integer, default=100)
    reason: Mapped[str] = mapped_column(String(256), default="")
    job_name: Mapped[str | None] = mapped_column(String(96), nullable=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class StrategyEvaluation(Base):
    """Recorded evidence for one strategy on one dataset version."""

    __tablename__ = "strategy_evaluations"
    __table_args__ = (
        Index("ix_strategy_evaluations_key_created", "strategy_key", "created_at"),
        Index("ix_strategy_evaluations_division_symbol", "division", "symbol"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    strategy_key: Mapped[str] = mapped_column(String(64), index=True)
    fingerprint: Mapped[str] = mapped_column(String(32))
    division: Mapped[str] = mapped_column(String(16))
    symbol: Mapped[str] = mapped_column(String(48))
    dataset_version: Mapped[int] = mapped_column(Integer, default=0)
    dataset_hash: Mapped[str] = mapped_column(String(64), default="")
    sample_size: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16), default="rejected")
    in_sample_return: Mapped[float | None] = mapped_column(Float, nullable=True)
    out_of_sample_return: Mapped[float | None] = mapped_column(Float, nullable=True)
    walk_forward_positive: Mapped[float | None] = mapped_column(Float, nullable=True)
    trades: Mapped[int] = mapped_column(Integer, default=0)
    gates: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    reasons: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    evidence: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class StrategyChampion(Base):
    """The strategy currently trusted for a division/symbol pair.

    A champion is a research designation. It is not a live authorization.
    """

    __tablename__ = "strategy_champions"
    __table_args__ = (
        UniqueConstraint("division", "symbol", name="uq_strategy_champions_scope"),
        Index("ix_strategy_champions_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    division: Mapped[str] = mapped_column(String(16))
    symbol: Mapped[str] = mapped_column(String(48))
    strategy_key: Mapped[str] = mapped_column(String(64))
    fingerprint: Mapped[str] = mapped_column(String(32))
    evaluation_id: Mapped[int] = mapped_column(ForeignKey("strategy_evaluations.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(16), default="champion")
    out_of_sample_return: Mapped[float | None] = mapped_column(Float, nullable=True)
    promoted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    promoted_by: Mapped[str] = mapped_column(String(64), default="intelligence.champion")
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class StrategyChampionEvent(Base):
    """Append-only history of every champion decision.

    A promotion, a replacement and a demotion all write here with the actor, the
    reason and the evidence that was available at the time, so a later reader can
    reconstruct why the title moved without relying on memory or logs.
    """

    __tablename__ = "strategy_champion_events"
    __table_args__ = (Index("ix_strategy_champion_events_scope_created", "division", "symbol", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    champion_id: Mapped[int] = mapped_column(ForeignKey("strategy_champions.id", ondelete="CASCADE"))
    division: Mapped[str] = mapped_column(String(16))
    symbol: Mapped[str] = mapped_column(String(48))
    strategy_key: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(16))
    actor: Mapped[str] = mapped_column(String(96))
    reason: Mapped[str] = mapped_column(Text, default="")
    evidence: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class DriftObservation(Base):
    """Champion performance versus its own validated baseline."""

    __tablename__ = "drift_observations"
    __table_args__ = (Index("ix_drift_observations_scope_created", "division", "symbol", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    division: Mapped[str] = mapped_column(String(16))
    symbol: Mapped[str] = mapped_column(String(48))
    strategy_key: Mapped[str] = mapped_column(String(64))
    metric: Mapped[str] = mapped_column(String(32), default="return")
    baseline: Mapped[float | None] = mapped_column(Float, nullable=True)
    observed: Mapped[float | None] = mapped_column(Float, nullable=True)
    delta: Mapped[float | None] = mapped_column(Float, nullable=True)
    threshold: Mapped[float] = mapped_column(Float, default=0.5)
    verdict: Mapped[str] = mapped_column(String(16), default="insufficient")
    detail: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class Incident(Base):
    __tablename__ = "incidents"
    __table_args__ = (
        UniqueConstraint("key", name="uq_incidents_key"),
        Index("ix_incidents_status_opened", "status", "opened_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(160))
    source: Mapped[str] = mapped_column(String(48))
    severity: Mapped[str] = mapped_column(String(16), default="warning")
    status: Mapped[str] = mapped_column(String(16), default="open")
    title: Mapped[str] = mapped_column(String(200))
    detail: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(96), nullable=True)


class ExecutionAuthorization(Base):
    """An explicit, expiring grant for an execution mode."""

    __tablename__ = "execution_authorizations"
    __table_args__ = (Index("ix_execution_authorizations_mode_expires", "mode", "expires_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mode: Mapped[str] = mapped_column(String(16))
    scope: Mapped[str] = mapped_column(String(96), default="global")
    granted_by: Mapped[str] = mapped_column(String(96))
    reason: Mapped[str] = mapped_column(String(256), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ExecutionModeEvent(Base):
    __tablename__ = "execution_mode_events"
    __table_args__ = (Index("ix_execution_mode_events_created", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mode: Mapped[str] = mapped_column(String(16))
    previous_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    actor: Mapped[str] = mapped_column(String(96))
    allowed: Mapped[bool] = mapped_column(Boolean, default=False)
    reason: Mapped[str] = mapped_column(String(256), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class SystemFlag(Base):
    """Small keyed switches (emergency stop, maintenance) with an audit trail."""

    __tablename__ = "system_flags"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    value: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_by: Mapped[str] = mapped_column(String(96), default="system")


# ---------------------------------------------------------------------------
# Super Agent: entitlements and objectives.
# ---------------------------------------------------------------------------


class SuperAgentEntitlement(Base):
    """What one account may use Super Agent for.

    A token level buys intelligence work only. It carries no financial
    permission: ``trade.write`` and ``trade.live`` are granted by roles and the
    execution authorization table, never here.
    """

    __tablename__ = "super_agent_entitlements"
    __table_args__ = (Index("ix_super_agent_entitlements_user", "user_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_level: Mapped[int] = mapped_column(Integer, default=1)
    opt_in_modes: Mapped[list[str]] = mapped_column(JSON, default=list)
    bot_ids: Mapped[list[int]] = mapped_column(JSON, default=list)
    max_objectives_per_day: Mapped[int] = mapped_column(Integer, default=5)
    max_bot_reviews_per_hour: Mapped[int] = mapped_column(Integer, default=20)
    reason: Mapped[str] = mapped_column(Text, default="")
    granted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_reason: Mapped[str] = mapped_column(Text, default="")


class SuperAgentObjective(Base):
    """One objective, its plan, its feasibility record and its approval state.

    ``status`` records authorisation, not execution: there is no autonomous
    executor, so ``approved`` means the work may be started by a human or a
    future worker, not that anything ran.
    """

    __tablename__ = "super_agent_objectives"
    __table_args__ = (
        Index("ix_super_agent_objectives_user_created", "user_id", "created_at"),
        Index("ix_super_agent_objectives_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    mode: Mapped[str] = mapped_column(String(24))
    kind: Mapped[str] = mapped_column(String(32))
    goal: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="planned")
    financial_target: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    plan: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    feasibility: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    evidence: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    approval_required: Mapped[bool] = mapped_column(Boolean, default=True)
    approved_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class MarketEvent(Base):
    """One news or event record, as the pipeline interpreted it.

    The unique ``event_id`` is the fingerprint-derived identity, so a syndicated
    copy updates the existing row instead of adding a second one. ``materiality``
    and ``surprise`` are stored as floats because they are scores, not money.
    Everything the engine inferred is kept, including the notes that say what it
    could not establish.
    """

    __tablename__ = "market_events"
    __table_args__ = (
        Index("ix_market_events_fingerprint", "fingerprint"),
        Index("ix_market_events_retrieved", "retrieved_at"),
        Index("ix_market_events_category_event", "category", "event_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[str] = mapped_column(String(32), unique=True)
    fingerprint: Mapped[str] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(64))
    tier: Mapped[str] = mapped_column(String(16))
    confirmation: Mapped[str] = mapped_column(String(16))
    category: Mapped[str] = mapped_column(String(32), index=True)
    headline: Mapped[str] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    entities: Mapped[list[str]] = mapped_column(JSON, default=list)
    symbols: Mapped[list[str]] = mapped_column(JSON, default=list)
    divisions: Mapped[list[str]] = mapped_column(JSON, default=list)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    notes: Mapped[list[str]] = mapped_column(JSON, default=list)
    scenarios: Mapped[list[dict[str, object]]] = mapped_column(JSON, default=list)
    materiality: Mapped[float] = mapped_column(Float, default=0.0)
    surprise: Mapped[float | None] = mapped_column(Float, nullable=True)
    duplicate_of: Mapped[str | None] = mapped_column(String(32), nullable=True)
    correction_of: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class AlertDelivery(Base):
    """One delivery record per (dedupe_key, channel).

    The row is the audit trail of notification: how many attempts were made, the
    last error, and when the condition was last delivered. ``status`` is the
    observed outcome, so an unconfigured channel shows as ``unavailable`` instead
    of a delivery that never happened.
    """

    __tablename__ = "alert_deliveries"
    __table_args__ = (
        UniqueConstraint("dedupe_key", "channel", name="uq_alert_deliveries_key_channel"),
        Index("ix_alert_deliveries_status_updated", "status", "updated_at"),
        Index("ix_alert_deliveries_severity_created", "severity", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dedupe_key: Mapped[str] = mapped_column(String(160))
    channel: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(32), default="system")
    severity: Mapped[str] = mapped_column(String(16), default="warning")
    subject: Mapped[str] = mapped_column(String(255))
    body: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(96), default="")
    status: Mapped[str] = mapped_column(String(16), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(255), nullable=True)
    detail: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class DataObservation(Base):
    """One externally sourced measurement, with its evidence.

    ``value`` is nullable on purpose: a missing print is stored as null so the
    gap stays visible. ``data_id`` is unique, which makes duplicate delivery a
    database fact rather than a convention.
    """

    __tablename__ = "data_observations"
    __table_args__ = (
        Index("ix_data_observations_series", "provider", "data_category", "instrument", "event_time"),
        Index("ix_data_observations_category_status", "data_category", "quality_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    data_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    source_id: Mapped[str] = mapped_column(String(96))
    provider: Mapped[str] = mapped_column(String(64), index=True)
    source_type: Mapped[str] = mapped_column(String(32))
    instrument: Mapped[str | None] = mapped_column(String(48), nullable=True)
    market: Mapped[str | None] = mapped_column(String(32), nullable=True)
    data_category: Mapped[str] = mapped_column(String(32), index=True)
    value: Mapped[Decimal | None] = mapped_column(Numeric(28, 10), nullable=True)
    unit: Mapped[str] = mapped_column(String(24))
    currency: Mapped[str | None] = mapped_column(String(8), nullable=True)
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    provider_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    freshness_status: Mapped[str] = mapped_column(String(16), index=True)
    quality_status: Mapped[str] = mapped_column(String(16), index=True)
    verification_status: Mapped[str] = mapped_column(String(16))
    transformation_version: Mapped[str] = mapped_column(String(16))
    dataset_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    raw_reference: Mapped[str | None] = mapped_column(String(512), nullable=True)
    error_reason: Mapped[str | None] = mapped_column(String(512), nullable=True)
    issues: Mapped[list[str]] = mapped_column(JSON, default=list)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class AppearancePreference(Base):
    """One row per user: the appearance they chose, and nothing about trading.

    Stored server-side so a browser change, a new device or a cleared cache does
    not silently reset how the operator sees the terminal.
    """

    __tablename__ = "appearance_preferences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True)
    style: Mapped[str] = mapped_column(String(24))
    mode: Mapped[str] = mapped_column(String(8))
    density: Mapped[str] = mapped_column(String(16))
    contrast: Mapped[str] = mapped_column(String(8))
    motion_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    motion_intensity: Mapped[str] = mapped_column(String(8))
    reduced_motion: Mapped[bool] = mapped_column(Boolean, default=False)
    colors: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class AgentTaskRun(Base):
    """One bounded agent task, with every step outcome that happened.

    A task is a record of proposals and verdicts, not of trades: nothing here can
    carry an execution. The row is written before the first step runs, so a crash
    mid-task still leaves evidence that the task started.
    """

    __tablename__ = "agent_task_runs"
    __table_args__ = (
        Index("ix_agent_task_runs_agent_started", "agent_id", "started_at"),
        Index("ix_agent_task_runs_correlation_started", "correlation_id", "started_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    agent_id: Mapped[str] = mapped_column(String(64), index=True)
    objective: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), index=True)
    step_count: Mapped[int] = mapped_column(Integer, default=0)
    steps: Mapped[list[dict[str, object]]] = mapped_column(JSON, default=list)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CapabilityActivation(Base):
    """One grant of one skill, for one market, at one scope.

    This row is the only thing that makes a skill ACTIVE. It names who granted it
    and when, and a revoke writes ``revoked_at`` instead of deleting the row, so
    the history of who activated what survives.
    """

    __tablename__ = "capability_activations"
    __table_args__ = (Index("ix_capability_activations_skill_market", "skill_id", "market"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    skill_id: Mapped[str] = mapped_column(String(96), index=True)
    skill_version: Mapped[str] = mapped_column(String(32))
    market: Mapped[str] = mapped_column(String(16))
    scope: Mapped[str] = mapped_column(String(16))
    approver_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    note: Mapped[str] = mapped_column(Text, default="")
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class StockTransaction(Base):
    """A dated entry in a user's holdings ledger. The ledger, not a number, is the holding."""

    __tablename__ = "stock_transactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    exchange: Mapped[str] = mapped_column(String(12), index=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    kind: Mapped[str] = mapped_column(String(12))
    quantity: Mapped[Decimal] = mapped_column(Numeric(24, 8), default=Decimal("0"))
    price: Mapped[Decimal] = mapped_column(Numeric(24, 8), default=Decimal("0"))
    currency: Mapped[str] = mapped_column(String(3))
    fees: Mapped[Decimal] = mapped_column(Numeric(24, 8), default=Decimal("0"))
    taxes: Mapped[Decimal] = mapped_column(Numeric(24, 8), default=Decimal("0"))
    traded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    source: Mapped[str] = mapped_column(String(24), default="manual")
    note: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class StockQuote(Base):
    """The latest price a named source reported, with its delay. Never a guessed price."""

    __tablename__ = "stock_quotes"
    __table_args__ = (UniqueConstraint("exchange", "symbol", name="uq_stock_quote_instrument"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    exchange: Mapped[str] = mapped_column(String(12), index=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    price: Mapped[Decimal] = mapped_column(Numeric(24, 8))
    currency: Mapped[str] = mapped_column(String(3))
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(String(48))
    delay_minutes: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class ExchangeRateRecord(Base):
    __tablename__ = "exchange_rates"
    __table_args__ = (UniqueConstraint("base", "quote", "as_of", name="uq_fx_rate_instant"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    base: Mapped[str] = mapped_column(String(3), index=True)
    quote: Mapped[str] = mapped_column(String(3), index=True)
    rate: Mapped[Decimal] = mapped_column(Numeric(24, 8))
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(String(48), default="manual")


class ExecutionSlot(Base):
    """A reserved unit of the per-user hourly execution cap.

    The cap is enforced by a unique constraint rather than by a read-then-write check: two concurrent
    requests for the last slot both attempt to insert the same ``(user, hour, slot)`` row and only one
    can commit. That holds across processes and workers, which an in-process lock would not.
    """

    __tablename__ = "execution_slots"
    __table_args__ = (UniqueConstraint("user_id", "window_start", "slot_no", name="uq_execution_slots_slot"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    slot_no: Mapped[int] = mapped_column(Integer)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
