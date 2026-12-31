"""What a user has authorized an agent to do, and what no authorization can unlock.

``agent_policy`` answers "what may this agent propose". This module answers the next
question the directive asks: "what has *this user* authorized *this agent* to do, on which
account, for how long, and under which profile" - and it refuses the things no profile can
grant.

Two invariants shape every function here:

* **Withdrawal and fund transfer are not delegable.** They are not a permission with a
  stricter default; they are absent from the grantable set, and a delegation that names
  one cannot be constructed.
* **A delegation never touches Hard Risk.** Every decision it makes carries
  ``risk_gate_required = True`` and ``execution_permitted = False``: an agent may propose
  more freely under an elevated grant, but the order still walks the same gate.

The only thing an authorization can waive is *workflow approval* - and only when the
profile is temporary and elevated, the waiver is stated explicitly, the notional is
capped, and the grant expires.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

MAX_ELEVATION = timedelta(hours=24)


class AutonomyProfile(StrEnum):
    """How much of the workflow a grant removes. None of them removes the risk gate."""

    RESEARCH_ONLY = "RESEARCH_ONLY"
    ASSISTED = "ASSISTED"
    SEMI_AUTONOMOUS = "SEMI_AUTONOMOUS"
    AUTONOMOUS_WITHIN_APPROVED_SCOPE = "AUTONOMOUS_WITHIN_APPROVED_SCOPE"
    TEMPORARY_ELEVATED_AUTHORIZATION = "TEMPORARY_ELEVATED_AUTHORIZATION"


class Operation(StrEnum):
    READ_MARKET_DATA = "read_market_data"
    READ_RESEARCH = "read_research"
    PROPOSE_STRATEGY = "propose_strategy"
    PROPOSE_ORDER = "propose_order"
    CANCEL_ORDER = "cancel_order"
    CLOSE_POSITION = "close_position"
    ADJUST_STRATEGY = "adjust_strategy"
    WITHDRAW = "withdraw"
    TRANSFER_FUNDS = "transfer_funds"


#: Money leaving the platform. Never grantable, to anyone, under any profile.
PROHIBITED_OPERATIONS: frozenset[Operation] = frozenset({Operation.WITHDRAW})

#: Moving funds between the owner's own accounts at one supported provider is legitimate, but it is consequential:
#: it needs a separate, explicit authorization and a provider that declares the support. It is never implied by
#: trading permissions.
SEPARATELY_AUTHORIZED_OPERATIONS: frozenset[Operation] = frozenset({Operation.TRANSFER_FUNDS})

TRADING_OPERATIONS: frozenset[Operation] = frozenset(
    {Operation.PROPOSE_ORDER, Operation.CANCEL_ORDER, Operation.CLOSE_POSITION}
)

#: Profiles that may propose without a human check, and only with an explicit waiver.
APPROVAL_WAIVING_PROFILES: frozenset[AutonomyProfile] = frozenset(
    {
        AutonomyProfile.AUTONOMOUS_WITHIN_APPROVED_SCOPE,
        AutonomyProfile.TEMPORARY_ELEVATED_AUTHORIZATION,
    }
)

#: A wildcard market scope, because "every symbol on this exchange" is a real grant.
ANY_MARKET = "*"


class Refusal(StrEnum):
    REVOKED = "revoked"
    EXPIRED = "expired"
    NOT_YET_VALID = "not_yet_valid"
    OPERATION_NOT_GRANTED = "operation_not_granted"
    PROHIBITED_OPERATION = "prohibited_operation"
    SEPARATELY_AUTHORIZED = "separate_authorization_required"
    VENUE_NOT_GRANTED = "venue_not_granted"
    MARKET_NOT_GRANTED = "market_not_granted"
    NOTIONAL_ABOVE_LIMIT = "notional_above_limit"
    AGENT_MISMATCH = "agent_mismatch"
    PROFILE_FORBIDS_TRADING = "profile_forbids_trading"
    WAIVER_NOT_PERMITTED = "waiver_not_permitted"
    MISSING_REASON = "missing_reason"


@dataclass(frozen=True)
class Delegation:
    """A time-bounded grant from one user to one agent."""

    delegation_id: str
    user_id: int
    agent_id: str
    profile: AutonomyProfile
    operations: frozenset[Operation]
    venues: frozenset[str]
    markets: frozenset[str]
    max_notional: Decimal
    issued_at: datetime
    expires_at: datetime | None
    reason: str
    revoked_at: datetime | None = None
    waive_human_approval: bool = False

    def __post_init__(self) -> None:
        if not self.delegation_id or not self.agent_id:
            raise ValueError("a delegation needs an id and an agent id")
        if self.agent_id != self.agent_id.strip() or any(c.isspace() for c in self.agent_id):
            raise ValueError("agent_id cannot contain whitespace")
        prohibited = self.operations & PROHIBITED_OPERATIONS
        if prohibited:
            names = ", ".join(sorted(operation.value for operation in prohibited))
            raise ValueError(f"{names} can never be delegated")
        if not self.operations:
            raise ValueError("a delegation that grants nothing is not a delegation")
        if not self.venues:
            raise ValueError("a delegation must name at least one venue")
        if not self.markets:
            raise ValueError("a delegation must name at least one market, or '*'")
        if self.max_notional < 0:
            raise ValueError("max_notional cannot be negative")
        if self.profile is AutonomyProfile.RESEARCH_ONLY and self.operations & TRADING_OPERATIONS:
            raise ValueError("RESEARCH_ONLY cannot grant a trading operation")
        if self.waive_human_approval:
            if self.profile not in APPROVAL_WAIVING_PROFILES:
                raise ValueError(f"{self.profile.value} cannot waive human approval")
            if not self.operations & TRADING_OPERATIONS:
                raise ValueError("waiving approval is only meaningful for a trading operation")
            if self.max_notional <= 0:
                raise ValueError("a waiver needs a positive notional cap")
            if self.expires_at is None:
                raise ValueError("a waiver must expire")
        if self.expires_at is not None:
            if self.expires_at <= self.issued_at:
                raise ValueError("expires_at must be after issued_at")
            if (
                self.profile is AutonomyProfile.TEMPORARY_ELEVATED_AUTHORIZATION
                and self.expires_at - self.issued_at > MAX_ELEVATION
            ):
                raise ValueError(f"a temporary elevation lasts at most {MAX_ELEVATION}")
        if not self.reason.strip():
            raise ValueError("a delegation must state why it was granted")

    @property
    def is_revoked(self) -> bool:
        return self.revoked_at is not None

    def active(self, now: datetime | None = None) -> bool:
        moment = now or datetime.now(UTC)
        if self.is_revoked:
            return False
        if moment < self.issued_at:
            return False
        return self.expires_at is None or moment < self.expires_at

    def as_dict(self) -> dict[str, object]:
        return {
            "delegation_id": self.delegation_id,
            "user_id": self.user_id,
            "agent_id": self.agent_id,
            "profile": self.profile.value,
            "operations": sorted(operation.value for operation in self.operations),
            "venues": sorted(self.venues),
            "markets": sorted(self.markets),
            "max_notional": str(self.max_notional),
            "issued_at": self.issued_at.isoformat(),
            "expires_at": None if self.expires_at is None else self.expires_at.isoformat(),
            "revoked_at": None if self.revoked_at is None else self.revoked_at.isoformat(),
            "waive_human_approval": self.waive_human_approval,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class Request:
    agent_id: str
    operation: Operation
    venue: str
    market: str
    notional: Decimal = Decimal("0")
    #: Only internal transfers read this, and only when the owner granted it separately. It never unlocks withdrawal.
    separately_authorized: bool = False


@dataclass(frozen=True)
class Decision:
    allowed: bool
    code: Refusal | None
    reason: str
    requires_human_approval: bool
    approval_waived_by_user: bool
    #: Always True. A delegation cannot make an order skip the gate.
    risk_gate_required: bool = True
    #: Always False. Permission to propose is not permission to execute.
    execution_permitted: bool = False

    def as_dict(self) -> dict[str, object]:
        return {
            "allowed": self.allowed,
            "code": None if self.code is None else self.code.value,
            "reason": self.reason,
            "requires_human_approval": self.requires_human_approval,
            "approval_waived_by_user": self.approval_waived_by_user,
            "risk_gate_required": self.risk_gate_required,
            "execution_permitted": self.execution_permitted,
        }


def _refuse(code: Refusal, reason: str) -> Decision:
    return Decision(
        allowed=False,
        code=code,
        reason=reason,
        requires_human_approval=True,
        approval_waived_by_user=False,
    )


def authorize(delegation: Delegation, request: Request, now: datetime | None = None) -> Decision:
    """Decide whether this grant covers this request. Never grants execution."""
    moment = now or datetime.now(UTC)
    if delegation.is_revoked:
        return _refuse(Refusal.REVOKED, "the grant was revoked by the user")
    if moment < delegation.issued_at:
        return _refuse(Refusal.NOT_YET_VALID, "the grant has not started yet")
    if delegation.expires_at is not None and moment >= delegation.expires_at:
        return _refuse(Refusal.EXPIRED, "the grant expired")
    if request.operation in SEPARATELY_AUTHORIZED_OPERATIONS and not request.separately_authorized:
        return _refuse(
            Refusal.SEPARATELY_AUTHORIZED,
            f"{request.operation.value} needs a separate, explicit authorization",
        )
    if request.operation in PROHIBITED_OPERATIONS:
        return _refuse(
            Refusal.PROHIBITED_OPERATION,
            f"{request.operation.value} is controlled separately and cannot be delegated",
        )
    if request.agent_id != delegation.agent_id:
        return _refuse(Refusal.AGENT_MISMATCH, "this grant belongs to another agent")
    if delegation.profile is AutonomyProfile.RESEARCH_ONLY and request.operation in TRADING_OPERATIONS:
        return _refuse(Refusal.PROFILE_FORBIDS_TRADING, "RESEARCH_ONLY cannot trade")
    if request.operation not in delegation.operations:
        return _refuse(
            Refusal.OPERATION_NOT_GRANTED,
            f"{request.operation.value} is not in this grant",
        )
    if request.venue not in delegation.venues:
        return _refuse(Refusal.VENUE_NOT_GRANTED, f"{request.venue} is not in this grant")
    if ANY_MARKET not in delegation.markets and request.market not in delegation.markets:
        return _refuse(Refusal.MARKET_NOT_GRANTED, f"{request.market} is not in this grant")
    if request.operation in TRADING_OPERATIONS and request.notional > delegation.max_notional:
        return _refuse(
            Refusal.NOTIONAL_ABOVE_LIMIT,
            f"{request.notional} is above the {delegation.max_notional} cap",
        )

    if request.operation in TRADING_OPERATIONS:
        waived = delegation.waive_human_approval and delegation.profile in APPROVAL_WAIVING_PROFILES
        return Decision(
            allowed=True,
            code=None,
            reason=(
                "covered by the grant; approval waived by the user, the risk gate still applies"
                if waived
                else "covered by the grant; a human still approves the order"
            ),
            requires_human_approval=not waived,
            approval_waived_by_user=waived,
        )

    return Decision(
        allowed=True,
        code=None,
        reason="covered by the grant",
        requires_human_approval=False,
        approval_waived_by_user=False,
    )


def revoke(delegation: Delegation, now: datetime | None = None) -> Delegation:
    """Return the same grant, revoked. Revocation is immediate and final."""
    return replace(delegation, revoked_at=now or datetime.now(UTC))


def profile_catalogue() -> tuple[dict[str, object], ...]:
    """Describe each profile, including what it still cannot do."""
    return (
        {
            "profile": AutonomyProfile.RESEARCH_ONLY.value,
            "trade": False,
            "waives_approval": False,
        },
        {
            "profile": AutonomyProfile.ASSISTED.value,
            "trade": False,
            "waives_approval": False,
        },
        {
            "profile": AutonomyProfile.SEMI_AUTONOMOUS.value,
            "trade": True,
            "waives_approval": False,
        },
        {
            "profile": AutonomyProfile.AUTONOMOUS_WITHIN_APPROVED_SCOPE.value,
            "trade": True,
            "waives_approval": True,
        },
        {
            "profile": AutonomyProfile.TEMPORARY_ELEVATED_AUTHORIZATION.value,
            "trade": True,
            "waives_approval": True,
            "max_duration_hours": MAX_ELEVATION.total_seconds() / 3600,
        },
    )
