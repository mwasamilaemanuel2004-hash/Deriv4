"""The gate: what a skill can reach from its evidence, and who may activate it.

Five rules, each of which is a refusal rather than a warning:

1. A skill whose module or tests have gone is ``DEGRADED``. Evidence that cannot
   be found is not evidence.
2. A skill that needs market data is ``DATA_REQUIRED`` in a market with no
   decision-grade source. The maths may be perfect; without lawful input it has
   nothing to say about that market.
3. ``ACTIVE`` exists only as a row in ``capability_activations``. There is no code
   path that returns ACTIVE from a declaration alone.
4. The owner of a capability cannot approve it, and no capability can be approved
   for ``live`` scope: live trading is disabled in this build and a backtest
   never authorizes a trade.
5. Approval is per market. A skill verified for forex is not approved for metals
   by the same act, and revoking one market leaves the others alone.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.capabilities.contracts import (
    ActivationRefused,
    MarketState,
    OperationalState,
    Scope,
    Skill,
    SkillReport,
)
from app.capabilities.registry import SKILLS
from app.capabilities.registry import skill as find_skill
from app.data.sources import Usage, usable_sources
from app.enums import AuditOutcome, MarketDivision
from app.models import CapabilityActivation
from app.security.audit import record_audit

BACKEND = Path(__file__).resolve().parents[2]

#: States a skill can never be approved out of, whatever an approver wants.
_TERMINAL = {
    OperationalState.UNAVAILABLE,
    OperationalState.REJECTED,
    OperationalState.BLOCKED,
    OperationalState.DATA_REQUIRED,
}


@dataclass(frozen=True)
class ActivationReport:
    skills: tuple[SkillReport, ...]
    counts: dict[str, int]
    generated_at: str
    note: str = (
        "ACTIVE is a recorded approval for one market, never a property of the code. "
        "A skill with no activation row is APPROVAL_REQUIRED at best."
    )

    def as_dict(self) -> dict[str, object]:
        return {
            "generated_at": self.generated_at,
            "counts": self.counts,
            "skills": [report.as_dict() for report in self.skills],
            "note": self.note,
        }


def evidence_missing(skill: Skill) -> tuple[str, ...]:
    """Files the skill names that are not on disk. Empty means the evidence is there."""

    missing: list[str] = []
    if skill.module and not (BACKEND / skill.module).exists():
        missing.append(skill.module)
    for test in skill.tests:
        if not (BACKEND / test).exists():
            missing.append(test)
    return tuple(missing)


def decision_grade(market: MarketDivision) -> bool:
    return bool(usable_sources(market, Usage.DECISION))


def _active_rows(session: Session, skill_id: str) -> list[CapabilityActivation]:
    return list(
        session.scalars(
            select(CapabilityActivation).where(
                CapabilityActivation.skill_id == skill_id,
                CapabilityActivation.revoked_at.is_(None),
            )
        ).all()
    )


def _market_state(skill: Skill, market: MarketDivision, scopes: tuple[str, ...]) -> MarketState:
    missing = evidence_missing(skill)
    if missing:
        return MarketState(
            market=market.value,
            state=OperationalState.DEGRADED,
            reason=f"evidence is missing: {', '.join(missing)}",
        )
    if skill.requires_decision_data and not decision_grade(market):
        return MarketState(
            market=market.value,
            state=OperationalState.DATA_REQUIRED,
            reason=f"no decision-grade {market.value} source is registered",
        )
    if skill.declared_state in _TERMINAL:
        return MarketState(
            market=market.value,
            state=skill.declared_state,
            reason=f"declared {skill.declared_state.value} by its owner",
        )
    if scopes:
        return MarketState(
            market=market.value,
            state=OperationalState.ACTIVE,
            reason=f"activated for {', '.join(sorted(scopes))}",
            scopes=scopes,
        )
    return MarketState(
        market=market.value,
        state=OperationalState.APPROVAL_REQUIRED,
        reason="verified, but nobody has approved it for this market",
    )


def report(session: Session) -> ActivationReport:
    """Every skill, per market, with the state the evidence supports."""

    reports: list[SkillReport] = []
    counts: dict[str, int] = {}
    for entry in SKILLS:
        active = _active_rows(session, entry.skill_id)
        by_market: dict[str, list[str]] = {}
        for row in active:
            by_market.setdefault(row.market, []).append(row.scope)
        states = tuple(
            _market_state(entry, market, tuple(sorted(by_market.get(market.value, []))))
            for market in sorted(entry.markets, key=lambda item: item.value)
        )
        missing = evidence_missing(entry)
        for state in states:
            counts[state.state.value] = counts.get(state.state.value, 0) + 1
        reports.append(
            SkillReport(
                skill=entry,
                evidence_present=not missing,
                markets=states,
                missing_evidence=missing,
            )
        )
    return ActivationReport(
        skills=tuple(reports),
        counts=dict(sorted(counts.items())),
        generated_at=datetime.now(UTC).isoformat(),
    )


def approve(
    session: Session,
    *,
    skill_id: str,
    market: str,
    scope: str,
    approver_user_id: int | None,
    approver_team: str | None = None,
    note: str = "",
    now: datetime | None = None,
) -> CapabilityActivation:
    """Grant one skill, for one market, at one scope. Refuses everything else."""

    entry = find_skill(skill_id)
    if entry is None:
        raise ActivationRefused(f"unknown skill {skill_id!r}")
    try:
        granted = Scope(scope)
    except ValueError:
        raise ActivationRefused(
            f"unknown scope {scope!r}; the scopes are {', '.join(item.value for item in Scope)}"
        ) from None
    if granted is Scope.LIVE:
        raise ActivationRefused(
            "live scope is never granted: live trading is disabled and no research result authorizes it"
        )
    try:
        division = MarketDivision(market)
    except ValueError:
        raise ActivationRefused(f"unknown market {market!r}") from None
    if division not in entry.markets:
        raise ActivationRefused(
            f"{skill_id} is not declared compatible with {market}; a capability verified for one "
            f"market is not thereby verified for another"
        )
    if approver_team is not None and approver_team == entry.owner_team:
        raise ActivationRefused(f"{entry.owner_team} owns {skill_id} and cannot approve its own capability")
    missing = evidence_missing(entry)
    if missing:
        raise ActivationRefused(f"{skill_id} is DEGRADED: its evidence is missing ({', '.join(missing)})")
    if entry.declared_state in _TERMINAL:
        raise ActivationRefused(f"{skill_id} is {entry.declared_state.value} and cannot be activated")
    if granted is Scope.EXECUTION and not entry.execution_allowed:
        raise ActivationRefused(
            f"{skill_id} is declared research-only; an execution activation is not available"
        )
    if (
        granted in {Scope.RESEARCH, Scope.EXECUTION}
        and entry.requires_decision_data
        and not decision_grade(division)
    ):
        raise ActivationRefused(
            f"{skill_id} needs market data and no decision-grade {market} source is "
            f"registered, so it is DATA_REQUIRED"
        )
    for row in _active_rows(session, skill_id):
        if row.market == market and row.scope == scope:
            raise ActivationRefused(f"{skill_id} is already active for {market} at {scope}")
    moment = now or datetime.now(UTC)
    activation = CapabilityActivation(
        skill_id=skill_id,
        skill_version=entry.version,
        market=market,
        scope=scope,
        approver_user_id=approver_user_id,
        note=note,
        approved_at=moment,
    )
    session.add(activation)
    session.commit()
    session.refresh(activation)
    record_audit(
        action="capability.activated",
        actor_user_id=approver_user_id,
        resource_type="capability",
        resource_id=skill_id,
        outcome=AuditOutcome.SUCCESS,
        detail={"market": market, "scope": scope, "note": note},
        db=session,
    )
    return activation


def revoke(
    session: Session,
    *,
    skill_id: str,
    market: str,
    scope: str,
    actor_user_id: int | None,
    now: datetime | None = None,
) -> CapabilityActivation:
    """Withdraw one grant. The row stays, with ``revoked_at`` set."""

    if find_skill(skill_id) is None:
        raise ActivationRefused(f"unknown skill {skill_id!r}")
    rows = [row for row in _active_rows(session, skill_id) if row.market == market and row.scope == scope]
    if not rows:
        raise ActivationRefused(f"{skill_id} is not active for {market} at {scope}")
    moment = now or datetime.now(UTC)
    row = rows[0]
    row.revoked_at = moment
    row.revoked_by_user_id = actor_user_id
    session.commit()
    session.refresh(row)
    record_audit(
        action="capability.revoked",
        actor_user_id=actor_user_id,
        resource_type="capability",
        resource_id=skill_id,
        outcome=AuditOutcome.SUCCESS,
        detail={"market": market, "scope": scope},
        db=session,
    )
    return row


def state_of(session: Session, skill_id: str, market: str) -> MarketState | None:
    entry = find_skill(skill_id)
    if entry is None:
        return None
    try:
        division = MarketDivision(market)
    except ValueError:
        return None
    scopes = tuple(sorted(row.scope for row in _active_rows(session, skill_id) if row.market == market))
    return _market_state(entry, division, scopes)
