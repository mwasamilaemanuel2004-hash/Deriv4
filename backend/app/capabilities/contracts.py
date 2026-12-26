"""The skill contract and the operational states a capability can hold.

Two ideas are separated on purpose:

* **Availability** — the code exists and its tests pass. That is what a probe can
  show, and it is never more than ``VERIFIED``.
* **Activation** — a named person granted this skill, for this market, at this
  scope. Activation is a row in the database, not a claim in a document.

A skill is readable by any authorized component the moment it is ``VERIFIED``;
using it to inform an order requires an activation that names the market. The two
are different questions and the registry answers them separately.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from app.enums import MarketDivision


class OperationalState(StrEnum):
    """The directive's vocabulary, in the order a capability moves through it."""

    DISCOVERED = "DISCOVERED"
    PLANNED = "PLANNED"
    IMPLEMENTED = "IMPLEMENTED"
    TESTED = "TESTED"
    TRAINING = "TRAINING"
    VALIDATING = "VALIDATING"
    VERIFIED = "VERIFIED"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    ACTIVE = "ACTIVE"
    DEGRADED = "DEGRADED"
    DATA_REQUIRED = "DATA_REQUIRED"
    BLOCKED = "BLOCKED"
    UNAVAILABLE = "UNAVAILABLE"
    REJECTED = "REJECTED"
    #: Added for platforms and instruments: a platform with no verified
    #: connection, an instrument with no asserted contract specification.
    CONFIGURATION_REQUIRED = "CONFIGURATION_REQUIRED"
    DATA_VALIDATED = "DATA_VALIDATED"
    DISCONNECTED = "DISCONNECTED"
    CONNECTED = "CONNECTED"
    UNVERIFIED = "UNVERIFIED"


class Scope(StrEnum):
    """What an activation permits. Ordered from weakest to strongest."""

    READ = "read"
    RESEARCH = "research"
    EXECUTION = "execution"
    #: Never granted by this platform. Named so the refusal is explicit.
    LIVE = "live"


class ActivationRefused(RuntimeError):
    """A skill cannot be activated, or deactivated, for the stated reason."""


@dataclass(frozen=True)
class Skill:
    """One reusable capability, with the evidence that backs it.

    ``tests`` and ``module`` are checked when the registry is built: a skill that
    names a file which does not exist is reported as ``DEGRADED``, because its
    evidence has gone.
    """

    skill_id: str
    version: str
    purpose: str
    owner_team: str
    module: str
    declared_state: OperationalState
    markets: frozenset[MarketDivision]
    tests: tuple[str, ...] = ()
    #: What the caller must supply (a series, contract terms). Descriptive only.
    required_data: str = "none"
    #: True when the skill consumes a registered market dataset rather than a
    #: series the caller hands it. Such a skill is DATA_REQUIRED in a market with
    #: no decision-grade source; pure mathematics is not.
    requires_decision_data: bool = False
    required_models: tuple[str, ...] = ()
    required_tools: tuple[str, ...] = ()
    input_contract: str = ""
    output_contract: str = ""
    permissions: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    #: Whether an EXECUTION-scope activation may ever be granted. False means the
    #: skill informs research and reporting only.
    execution_allowed: bool = False
    notes: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "skill_id": self.skill_id,
            "version": self.version,
            "purpose": self.purpose,
            "owner_team": self.owner_team,
            "module": self.module,
            "declared_state": self.declared_state.value,
            "markets": sorted(market.value for market in self.markets),
            "tests": list(self.tests),
            "required_data": self.required_data,
            "requires_decision_data": self.requires_decision_data,
            "required_models": list(self.required_models),
            "required_tools": list(self.required_tools),
            "input_contract": self.input_contract,
            "output_contract": self.output_contract,
            "permissions": list(self.permissions),
            "limitations": list(self.limitations),
            "execution_allowed": self.execution_allowed,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class MarketState:
    """The state of one skill in one market, and the reason for it."""

    market: str
    state: OperationalState
    reason: str
    scopes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "market": self.market,
            "state": self.state.value,
            "reason": self.reason,
            "scopes": list(self.scopes),
        }


@dataclass(frozen=True)
class SkillReport:
    skill: Skill
    evidence_present: bool
    markets: tuple[MarketState, ...]
    missing_evidence: tuple[str, ...] = field(default_factory=tuple)

    @property
    def state_counts(self) -> dict[str, int]:
        """How many markets sit in each state.

        There is deliberately no single headline state: a skill that is ACTIVE in
        forex and DATA_REQUIRED in metals is neither, and collapsing the two would
        be the exact claim this package exists to prevent.
        """

        counts: dict[str, int] = {}
        for item in self.markets:
            counts[item.state.value] = counts.get(item.state.value, 0) + 1
        return dict(sorted(counts.items()))

    def as_dict(self) -> dict[str, object]:
        return {
            **self.skill.as_dict(),
            "states": self.state_counts,
            "evidence_present": self.evidence_present,
            "missing_evidence": list(self.missing_evidence),
            "markets_detail": [item.as_dict() for item in self.markets],
        }
