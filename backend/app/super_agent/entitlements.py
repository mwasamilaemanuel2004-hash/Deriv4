"""Token-level entitlements for Super Agent.

A token level buys intelligence, never money movement. Level 2 and level 3 users
may drive advanced analysis of bots they already own; they do not thereby gain
``trade.write``, ``trade.live``, broker credentials or sight of another client's
workspace. Those are separate domains, checked elsewhere and unchanged here.

Every denial carries a reason code so a caller is told why, and every check that
succeeds is recorded in the audit trail by the caller.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AuditEvent, Bot, SuperAgentEntitlement, SuperAgentObjective
from app.super_agent.catalog import OPT_IN_MODES, AgentMode

#: What a token level buys, before any opt-in. Level 1 is the default account.
LEVEL_MODES: dict[int, frozenset[AgentMode]] = {
    1: frozenset({AgentMode.STANDARD}),
    2: frozenset({AgentMode.STANDARD, AgentMode.MARKET_X100}),
    3: frozenset({AgentMode.STANDARD, AgentMode.MARKET_X100, AgentMode.SUPER_AGENT}),
}

#: Only level 3 may opt into the trading configuration, and only explicitly.
OPT_IN_LEVEL = 3

MAX_TOKEN_LEVEL = 3


class SuperAgentDenied(PermissionError):
    """A request that the entitlement does not permit. ``code`` is stable."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Limits:
    objectives_per_day: int = 5
    bot_reviews_per_hour: int = 20


DEFAULT_LIMITS = Limits()


@dataclass(frozen=True)
class Access:
    """The effective rights of one user at one moment."""

    entitlement: SuperAgentEntitlement
    modes: frozenset[AgentMode]
    limits: Limits

    @property
    def token_level(self) -> int:
        return self.entitlement.token_level

    def permits(self, mode: AgentMode) -> bool:
        return mode in self.modes

    def owns(self, bot: Bot) -> bool:
        if bot.user_id != self.entitlement.user_id:
            return False
        listed = self.entitlement.bot_ids or []
        return not listed or bot.id in listed


def _now() -> datetime:
    return datetime.now(UTC)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def permitted_modes(entitlement: SuperAgentEntitlement) -> frozenset[AgentMode]:
    """Modes a row actually grants, ignoring revocation and expiry."""

    modes = set(LEVEL_MODES.get(entitlement.token_level, frozenset({AgentMode.STANDARD})))
    if entitlement.token_level >= OPT_IN_LEVEL:
        for raw in entitlement.opt_in_modes or []:
            try:
                mode = AgentMode(str(raw))
            except ValueError:
                continue
            if mode in OPT_IN_MODES:
                modes.add(mode)
    return frozenset(modes)


def active_entitlement(
    session: Session, user_id: int, *, now: datetime | None = None
) -> SuperAgentEntitlement | None:
    moment = now or _now()
    row = session.scalar(
        select(SuperAgentEntitlement)
        .where(SuperAgentEntitlement.user_id == user_id)
        .order_by(SuperAgentEntitlement.id.desc())
    )
    if row is None or row.revoked_at is not None:
        return None
    expires_at = _as_utc(row.expires_at)
    if expires_at is not None and expires_at <= moment:
        return None
    return row


def access_for(session: Session, user_id: int, *, now: datetime | None = None) -> Access | None:
    row = active_entitlement(session, user_id, now=now)
    if row is None:
        return None
    return Access(
        entitlement=row,
        modes=permitted_modes(row),
        limits=Limits(
            objectives_per_day=row.max_objectives_per_day or DEFAULT_LIMITS.objectives_per_day,
            bot_reviews_per_hour=row.max_bot_reviews_per_hour or DEFAULT_LIMITS.bot_reviews_per_hour,
        ),
    )


def require_access(session: Session, user_id: int, *, now: datetime | None = None) -> Access:
    access = access_for(session, user_id, now=now)
    if access is not None:
        return access
    # Distinguish "never granted" from "expired" and "revoked": the caller needs
    # to know whether to ask for a grant or a renewal.
    latest = session.scalar(
        select(SuperAgentEntitlement)
        .where(SuperAgentEntitlement.user_id == user_id)
        .order_by(SuperAgentEntitlement.id.desc())
    )
    if latest is None:
        raise SuperAgentDenied("no_entitlement", "No Super Agent entitlement exists for this account.")
    if latest.revoked_at is not None:
        raise SuperAgentDenied("entitlement_revoked", "The Super Agent entitlement has been revoked.")
    raise SuperAgentDenied("entitlement_expired", "The Super Agent entitlement has expired.")


def require_mode(access: Access, mode: AgentMode) -> None:
    if not access.permits(mode):
        raise SuperAgentDenied(
            "mode_not_permitted",
            f"Token level {access.token_level} does not include the {mode.value} mode.",
        )


def require_bot(access: Access, session: Session, bot_id: int) -> Bot:
    bot = session.get(Bot, bot_id)
    # Another client's bot is reported as missing, never as forbidden: the API
    # must not confirm that someone else's bot exists.
    if bot is None or bot.user_id != access.entitlement.user_id:
        raise SuperAgentDenied("bot_not_found", "No such bot in this workspace.")
    if not access.owns(bot):
        raise SuperAgentDenied("bot_not_delegated", "This bot is not delegated to Super Agent.")
    return bot


def objectives_used_today(session: Session, user_id: int, *, now: datetime | None = None) -> int:
    moment = now or _now()
    start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    return int(
        session.scalar(
            select(func.count(SuperAgentObjective.id)).where(
                SuperAgentObjective.user_id == user_id,
                SuperAgentObjective.created_at >= start,
            )
        )
        or 0
    )


def enforce_objective_budget(session: Session, access: Access, *, now: datetime | None = None) -> None:
    used = objectives_used_today(session, access.entitlement.user_id, now=now)
    if used >= access.limits.objectives_per_day:
        raise SuperAgentDenied(
            "objective_limit_reached",
            f"This token allows {access.limits.objectives_per_day} objectives per day; {used} used.",
        )


def bot_reviews_last_hour(session: Session, user_id: int, *, now: datetime | None = None) -> int:
    moment = now or _now()
    since = moment - timedelta(hours=1)
    return int(
        session.scalar(
            select(func.count(AuditEvent.id)).where(
                AuditEvent.actor_user_id == user_id,
                AuditEvent.action == "super_agent.bot_review",
                AuditEvent.created_at >= since,
            )
        )
        or 0
    )


def enforce_review_budget(session: Session, access: Access, *, now: datetime | None = None) -> None:
    used = bot_reviews_last_hour(session, access.entitlement.user_id, now=now)
    if used >= access.limits.bot_reviews_per_hour:
        raise SuperAgentDenied(
            "review_limit_reached",
            f"This token allows {access.limits.bot_reviews_per_hour} bot reviews per hour; {used} used.",
        )
