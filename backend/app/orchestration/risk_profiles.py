"""Persisted, versioned risk profiles with deterministic precedence.

Precedence, most authoritative first:

    GLOBAL HARD LIMITS -> USER DEFAULT -> ACCOUNT PROFILE -> STRATEGY PROFILE -> ACCOUNT+STRATEGY PROFILE

A lower layer can only tighten a limit, never loosen it. Every parameter is a Decimal; JSON stores strings so no value
ever passes through a float.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import RiskProfile
from app.orchestration.risk_guardian import RiskConfigurationError, RiskLimits

GLOBAL, USER, ACCOUNT, STRATEGY, ACCOUNT_STRATEGY = (
    "GLOBAL",
    "USER",
    "ACCOUNT",
    "STRATEGY",
    "ACCOUNT_STRATEGY",
)
SCOPE_ORDER = (GLOBAL, USER, ACCOUNT, STRATEGY, ACCOUNT_STRATEGY)

#: numeric limit -> True when smaller is more restrictive
NUMERIC_FIELDS = (
    "max_drawdown_pct",
    "daily_loss_limit",
    "weekly_loss_limit",
    "max_exposure_pct",
    "max_position_size_pct",
    "max_correlated_exposure_pct",
    "max_notional",
    "max_var_pct",
    "max_concentration_hhi",
)
COUNT_FIELDS = ("max_consecutive_losses", "max_open_positions", "max_daily_trades")
RATE_FIELDS = ("max_execution_failure_rate",)
FLAG_FIELDS = ("allow_new_positions",)


class RiskProfileError(ValueError):
    pass


def owner_key(
    scope: str,
    *,
    user_id: int | None = None,
    account_id: int | None = None,
    strategy_key: str | None = None,
    venue: str | None = None,
    environment: str | None = None,
) -> str:
    """Stable identity of a profile owner. Environment is part of the key so live and demo never share a profile."""
    parts = [scope, f"u={user_id or 0}"]
    if account_id:
        parts.append(f"a={account_id}")
    if strategy_key:
        parts.append(f"s={strategy_key}")
    if venue:
        parts.append(f"v={venue}")
    if environment:
        parts.append(f"e={environment}")
    return "|".join(parts)


@dataclass(frozen=True)
class EffectiveProfile:
    parameters: dict[str, Any]
    versions: dict[str, int]
    sources: tuple[str, ...] = field(default_factory=tuple)

    @property
    def state(self) -> str:
        return "active"

    def decimal(self, name: str) -> Decimal | None:
        value = self.parameters.get(name)
        if value is None or isinstance(value, bool):
            return None
        return Decimal(str(value))

    def integer(self, name: str) -> int | None:
        value = self.parameters.get(name)
        return None if value is None else int(value)

    def flag(self, name: str, default: bool = True) -> bool:
        value = self.parameters.get(name)
        return default if value is None else bool(value)


def _as_decimal(name: str, value: object) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise RiskProfileError(f"{name} must be a decimal, got {value!r}") from error


def normalise(parameters: dict[str, object]) -> dict[str, object]:
    """Validate and stringify a profile payload. Unknown keys are refused rather than ignored."""
    known = set(NUMERIC_FIELDS) | set(COUNT_FIELDS) | set(RATE_FIELDS) | set(FLAG_FIELDS)
    unknown = set(parameters) - known
    if unknown:
        raise RiskProfileError(f"unknown risk parameters: {', '.join(sorted(unknown))}")
    out: dict[str, object] = {}
    for name, value in parameters.items():
        if value is None:
            continue
        if name in FLAG_FIELDS:
            out[name] = bool(value)
        elif name in NUMERIC_FIELDS or name in RATE_FIELDS:
            decimal = _as_decimal(name, value)
            if decimal < 0:
                raise RiskProfileError(f"{name} cannot be negative")
            out[name] = str(decimal)
        else:
            count = int(str(value))
            if count < 1:
                raise RiskProfileError(f"{name} must be at least 1")
            out[name] = count
    return out


def tighter(base: dict[str, object], overlay: dict[str, object]) -> dict[str, object]:
    """Merge so that only stricter values survive. A missing overlay value never loosens the base."""
    merged = dict(base)
    for name, value in overlay.items():
        current = merged.get(name)
        if name in FLAG_FIELDS:
            merged[name] = bool(value) and (current is not False)
        elif current is None:
            merged[name] = value
        else:
            merged[name] = str(min(Decimal(str(current)), Decimal(str(value))))
    return merged


def active_profile(session: Session, key: str, *, now: datetime | None = None) -> RiskProfile | None:
    """Newest enabled, approved, in-window version for an owner. History itself is never rewritten."""
    moment = now or datetime.now(UTC)
    row = (
        session.execute(
            select(RiskProfile)
            .where(RiskProfile.owner_key == key, RiskProfile.enabled.is_(True))
            .order_by(RiskProfile.version.desc())
        )
        .scalars()
        .first()
    )
    if row is None:
        return None
    if row.approval_state != "approved":
        return None
    if row.effective_from is not None and _aware(row.effective_from) > moment:
        return None
    if row.effective_until is not None and _aware(row.effective_until) < moment:
        return None
    return row


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def effective_profile(
    session: Session,
    *,
    user_id: int,
    account_id: int | None,
    strategy_key: str,
    venue: str,
    environment: str,
    now: datetime | None = None,
) -> EffectiveProfile:
    """Fold every applicable profile together, most authoritative last."""
    parameters: dict[str, object] = {}
    versions: dict[str, int] = {}
    sources: list[str] = []
    keys = [owner_key(USER, user_id=user_id, environment=environment)]
    if account_id:
        keys.append(owner_key(ACCOUNT, user_id=user_id, account_id=account_id, environment=environment))
    keys.append(owner_key(STRATEGY, user_id=user_id, strategy_key=strategy_key, environment=environment))
    if account_id:
        keys.append(
            owner_key(
                ACCOUNT_STRATEGY,
                user_id=user_id,
                account_id=account_id,
                strategy_key=strategy_key,
                environment=environment,
            )
        )
    for key in keys:
        row = active_profile(session, key, now=now)
        if row is None:
            continue
        parameters = tighter(parameters, normalise(dict(row.parameters or {})))
        versions[row.scope] = row.version
        sources.append(f"{row.scope}:v{row.version}")
    return EffectiveProfile(parameters=parameters, versions=versions, sources=tuple(sources))


def write_profile(
    session: Session,
    *,
    scope: str,
    parameters: dict[str, object],
    actor: str,
    reason: str = "",
    user_id: int | None = None,
    account_id: int | None = None,
    connection_id: int | None = None,
    strategy_key: str | None = None,
    venue: str | None = None,
    environment: str | None = None,
    enabled: bool = True,
    approval_state: str = "approved",
    effective_from: datetime | None = None,
    effective_until: datetime | None = None,
) -> RiskProfile:
    """Append a new version. The previous version stays in the table, so past decisions keep their evidence."""
    if scope not in SCOPE_ORDER:
        raise RiskProfileError(f"unknown scope {scope}")
    key = owner_key(
        scope,
        user_id=user_id,
        account_id=account_id,
        strategy_key=strategy_key,
        venue=venue,
        environment=environment,
    )
    latest = (
        session.execute(
            select(RiskProfile).where(RiskProfile.owner_key == key).order_by(RiskProfile.version.desc())
        )
        .scalars()
        .first()
    )
    row = RiskProfile(
        scope=scope,
        owner_key=key,
        user_id=user_id,
        account_id=account_id,
        connection_id=connection_id,
        strategy_key=strategy_key,
        venue=venue,
        environment=environment,
        version=(latest.version + 1) if latest else 1,
        enabled=enabled,
        parameters=normalise(parameters),
        approval_state=approval_state,
        effective_from=effective_from,
        effective_until=effective_until,
        change_reason=reason[:256],
        created_by=actor,
        updated_by=actor,
    )
    session.add(row)
    session.commit()
    return row


def history(session: Session, key: str) -> list[RiskProfile]:
    return list(
        session.execute(
            select(RiskProfile).where(RiskProfile.owner_key == key).order_by(RiskProfile.version)
        ).scalars()
    )


def limits_from(profile: EffectiveProfile, hard: RiskLimits) -> RiskLimits:
    """Fold the profile into the hard limits, keeping whichever value is stricter on every field."""

    def numeric(name: str, current: Decimal | None) -> Decimal | None:
        value = profile.decimal(name)
        if value is None:
            return current
        return value if current is None else min(current, value)

    def count(name: str, current: int | None) -> int | None:
        value = profile.integer(name)
        if value is None:
            return current
        return value if current is None else min(current, value)

    try:
        return RiskLimits(
            max_drawdown_pct=numeric("max_drawdown_pct", hard.max_drawdown_pct),
            daily_loss_limit=numeric("daily_loss_limit", hard.daily_loss_limit),
            weekly_loss_limit=numeric("weekly_loss_limit", hard.weekly_loss_limit),
            max_consecutive_losses=count("max_consecutive_losses", hard.max_consecutive_losses),
            max_exposure_pct=numeric("max_exposure_pct", hard.max_exposure_pct),
            max_position_size_pct=numeric("max_position_size_pct", hard.max_position_size_pct),
            max_correlated_exposure_pct=numeric(
                "max_correlated_exposure_pct", hard.max_correlated_exposure_pct
            ),
            max_var_pct=numeric("max_var_pct", hard.max_var_pct),
            max_concentration_hhi=numeric("max_concentration_hhi", hard.max_concentration_hhi),
            max_execution_failure_rate=numeric("max_execution_failure_rate", hard.max_execution_failure_rate),
            max_notional=numeric("max_notional", hard.max_notional),
            max_open_positions=count("max_open_positions", hard.max_open_positions),
            max_daily_trades=count("max_daily_trades", hard.max_daily_trades),
            allow_new_positions=hard.allow_new_positions and profile.flag("allow_new_positions"),
        )
    except (
        RiskConfigurationError
    ) as error:  # a profile that cannot form valid limits is a refusal, not a default
        raise RiskProfileError(str(error)) from error
