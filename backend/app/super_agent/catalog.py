"""Modes, capabilities and the state of each capability.

A mode is a named bundle of capabilities. Selecting a mode changes which
capabilities the platform will act on; it never changes a financial permission.
The two domains are kept apart on purpose:

* ``Capability`` is intelligence work: planning, research, supervision, review.
* ``FINANCIAL_PERMISSIONS`` (``trade.write``, ``trade.live``) is money movement,
  granted only through roles and the execution authorization table.

Every capability declares an implementation status and a probe. The probe is a
cheap import-and-look check against the module that provides the capability, so
a refactor that deletes a service cannot leave the catalogue claiming it works.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum

#: Permissions a mode may never hand out, whatever the subscription says.
FINANCIAL_PERMISSIONS: frozenset[str] = frozenset({"trade.write", "trade.live"})


class AgentMode(StrEnum):
    STANDARD = "standard"
    MARKET_X100 = "market_x100"
    SUPER_AGENT = "super_agent"
    SUPER_AGENT_TRADER = "super_agent_trader"


class Capability(StrEnum):
    MARKET_INTELLIGENCE = "market_intelligence"
    STRATEGY_RESEARCH = "strategy_research"
    BOT_SUPERVISION = "bot_supervision"
    OBJECTIVE_PLANNING = "objective_planning"
    TASK_ORCHESTRATION = "task_orchestration"
    PORTFOLIO_INTELLIGENCE = "portfolio_intelligence"
    RISK_INTELLIGENCE = "risk_intelligence"
    EXECUTION_REVIEW = "execution_review"
    QUANTUM_RESEARCH = "quantum_research"
    QUANTUM_FINANCE = "quantum_finance"
    SECURITY_COMPLIANCE = "security_compliance"
    BUDDY_ASSIST = "buddy_assist"


class CapabilityStatus(StrEnum):
    """How much of a capability exists, as opposed to whether it is allowed."""

    TESTED = "tested"
    IMPLEMENTED = "implemented"
    PARTIAL = "partial"
    NOT_IMPLEMENTED = "not_implemented"


class CapabilityState(StrEnum):
    """What the caller sees for one capability, right now."""

    ACTIVE = "active"
    AVAILABLE = "available"
    DEGRADED = "degraded"
    BLOCKED = "blocked"
    UNAVAILABLE = "unavailable"
    NOT_IMPLEMENTED = "not_implemented"


def _has(module_path: str, *names: str) -> bool:
    try:
        module = importlib.import_module(module_path)
    except Exception:  # pragma: no cover - a missing optional dependency
        return False
    return all(hasattr(module, name) for name in names)


@dataclass(frozen=True)
class CapabilitySpec:
    key: Capability
    label: str
    status: CapabilityStatus
    detail: str
    #: The capability reviews execution; it never submits an order.
    touches_execution: bool = False
    probe: Callable[[], bool] = lambda: True

    @property
    def implemented(self) -> bool:
        return self.status is not CapabilityStatus.NOT_IMPLEMENTED and self.probe()


SPECS: tuple[CapabilitySpec, ...] = (
    CapabilitySpec(
        key=Capability.MARKET_INTELLIGENCE,
        label="Market intelligence",
        status=CapabilityStatus.IMPLEMENTED,
        detail="Behaviour profiles, regime detection and the market contracts in app.markets.",
        probe=lambda: _has("app.markets.contracts", "MarketIntelligence"),
    ),
    CapabilitySpec(
        key=Capability.STRATEGY_RESEARCH,
        label="Strategy research and proof",
        status=CapabilityStatus.TESTED,
        detail="Candidate evaluation, the proof gate and champion/challenger history.",
        probe=lambda: _has("app.intelligence.champion", "evaluate_candidate", "promote_if_eligible"),
    ),
    CapabilitySpec(
        key=Capability.BOT_SUPERVISION,
        label="Bot supervision",
        status=CapabilityStatus.IMPLEMENTED,
        detail="Reads a bot's recorded history and proposes changes. Proposals are never applied automatically.",
        probe=lambda: _has("app.super_agent.bots", "review_bot"),
    ),
    CapabilitySpec(
        key=Capability.OBJECTIVE_PLANNING,
        label="Objective planning",
        status=CapabilityStatus.TESTED,
        detail="Decomposes an objective into dependent tasks with approval gates and stop conditions.",
        probe=lambda: _has("app.super_agent.planning", "build_plan"),
    ),
    CapabilitySpec(
        key=Capability.TASK_ORCHESTRATION,
        label="Task orchestration",
        status=CapabilityStatus.PARTIAL,
        detail=(
            "Objectives and tasks are planned, stored and audited. No autonomous executor "
            "runs them yet: a task is a record of agreed work, not a queued job."
        ),
        probe=lambda: _has("app.super_agent.objectives", "create_objective"),
    ),
    CapabilitySpec(
        key=Capability.PORTFOLIO_INTELLIGENCE,
        label="Portfolio intelligence",
        status=CapabilityStatus.PARTIAL,
        detail=(
            "Exposure, correlation and drawdown are read from portfolio snapshots and the risk "
            "engine. No cross-market optimiser runs yet."
        ),
        probe=lambda: _has("app.orchestration.risk_metrics", "max_drawdown_pct", "max_pairwise_correlation"),
    ),
    CapabilitySpec(
        key=Capability.RISK_INTELLIGENCE,
        label="Risk intelligence",
        status=CapabilityStatus.TESTED,
        detail="Risk Guardian evaluation and breach explanation. Its veto is final for every agent.",
        probe=lambda: _has("app.orchestration.risk_guardian", "RiskGuardian"),
    ),
    CapabilitySpec(
        key=Capability.EXECUTION_REVIEW,
        label="Execution review",
        status=CapabilityStatus.TESTED,
        detail=(
            "Reads the B4 gateway: venue capability, sizing, evidence and order state. "
            "It cannot submit, amend or cancel an order."
        ),
        touches_execution=True,
        probe=lambda: _has("app.execution.gateway", "ExecutionGateway"),
    ),
    CapabilitySpec(
        key=Capability.QUANTUM_RESEARCH,
        label="Quantum research",
        status=CapabilityStatus.IMPLEMENTED,
        detail="Experiment registry, statevector simulator and provider health, reported per provider.",
        probe=lambda: _has("app.quantum.research", "run_experiment", "validate_experiment"),
    ),
    CapabilitySpec(
        key=Capability.QUANTUM_FINANCE,
        label="Quantum finance",
        status=CapabilityStatus.PARTIAL,
        detail=(
            "Portfolio and optimisation experiments with a classical baseline. No hardware run has "
            "been demonstrated, so no quantum advantage may be claimed."
        ),
        probe=lambda: _has("app.quantum.optimization"),
    ),
    CapabilitySpec(
        key=Capability.SECURITY_COMPLIANCE,
        label="Security compliance",
        status=CapabilityStatus.PARTIAL,
        detail=(
            "Cryptographic inventory and post-quantum readiness are reported from the code. "
            "No post-quantum algorithm is deployed."
        ),
        probe=lambda: _has("app.security.crypto_inventory", "inventory"),
    ),
    CapabilitySpec(
        key=Capability.BUDDY_ASSIST,
        label="Buddy assistance",
        status=CapabilityStatus.IMPLEMENTED,
        detail="Routes a request to the smallest capability that can answer it, and says why.",
        probe=lambda: _has("app.super_agent.buddy", "route_request"),
    ),
)

SPECS_BY_KEY: dict[Capability, CapabilitySpec] = {spec.key: spec for spec in SPECS}

MODE_CAPABILITIES: dict[AgentMode, frozenset[Capability]] = {
    AgentMode.STANDARD: frozenset(
        {
            Capability.MARKET_INTELLIGENCE,
            Capability.BOT_SUPERVISION,
            Capability.BUDDY_ASSIST,
        }
    ),
    AgentMode.MARKET_X100: frozenset(
        {
            Capability.MARKET_INTELLIGENCE,
            Capability.STRATEGY_RESEARCH,
            Capability.BOT_SUPERVISION,
            Capability.PORTFOLIO_INTELLIGENCE,
            Capability.BUDDY_ASSIST,
        }
    ),
    AgentMode.SUPER_AGENT: frozenset(
        {
            Capability.MARKET_INTELLIGENCE,
            Capability.STRATEGY_RESEARCH,
            Capability.BOT_SUPERVISION,
            Capability.PORTFOLIO_INTELLIGENCE,
            Capability.RISK_INTELLIGENCE,
            Capability.OBJECTIVE_PLANNING,
            Capability.TASK_ORCHESTRATION,
            Capability.QUANTUM_RESEARCH,
            Capability.SECURITY_COMPLIANCE,
            Capability.BUDDY_ASSIST,
        }
    ),
    AgentMode.SUPER_AGENT_TRADER: frozenset(
        {
            Capability.MARKET_INTELLIGENCE,
            Capability.STRATEGY_RESEARCH,
            Capability.BOT_SUPERVISION,
            Capability.PORTFOLIO_INTELLIGENCE,
            Capability.RISK_INTELLIGENCE,
            Capability.OBJECTIVE_PLANNING,
            Capability.TASK_ORCHESTRATION,
            Capability.QUANTUM_RESEARCH,
            Capability.QUANTUM_FINANCE,
            Capability.SECURITY_COMPLIANCE,
            Capability.EXECUTION_REVIEW,
            Capability.BUDDY_ASSIST,
        }
    ),
}

MODE_LABELS: dict[AgentMode, str] = {
    AgentMode.STANDARD: "Standard agent",
    AgentMode.MARKET_X100: "Market agent (x100)",
    AgentMode.SUPER_AGENT: "Super Agent",
    AgentMode.SUPER_AGENT_TRADER: "Super Agent Trader",
}

MODE_DESCRIPTIONS: dict[AgentMode, str] = {
    AgentMode.STANDARD: "Analysis, bot assistance and simple research.",
    AgentMode.MARKET_X100: (
        "Market-specific intelligence across instruments and timeframes, with strategy research "
        "and portfolio exposure review."
    ),
    AgentMode.SUPER_AGENT: (
        "Objective planning, task decomposition, quantum research coordination and security "
        "compliance review. No order path."
    ),
    AgentMode.SUPER_AGENT_TRADER: (
        "The Super Agent bundle plus execution review and quantum finance research. Still no "
        "order submission: every order leaves through the B4 gateway and Hard Risk."
    ),
}

#: Modes that require an explicit opt-in on the entitlement row, not just a level.
OPT_IN_MODES: frozenset[AgentMode] = frozenset({AgentMode.SUPER_AGENT_TRADER})


@dataclass(frozen=True)
class CapabilityReport:
    key: Capability
    label: str
    status: CapabilityStatus
    state: CapabilityState
    detail: str
    touches_execution: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "key": self.key.value,
            "label": self.label,
            "status": self.status.value,
            "state": self.state.value,
            "detail": self.detail,
            "touches_execution": self.touches_execution,
        }


def capabilities_for(mode: AgentMode) -> frozenset[Capability]:
    return MODE_CAPABILITIES[mode]


def _state(spec: CapabilitySpec, granted: bool) -> CapabilityState:
    if not spec.implemented:
        return CapabilityState.NOT_IMPLEMENTED
    if not granted:
        return CapabilityState.BLOCKED
    if spec.status is CapabilityStatus.PARTIAL:
        return CapabilityState.DEGRADED
    return CapabilityState.ACTIVE


def report(mode: AgentMode, *, granted: Iterable[Capability] = ()) -> list[CapabilityReport]:
    """Per-capability state for one mode, for a caller holding ``granted``."""

    granted_set = frozenset(granted)
    reports: list[CapabilityReport] = []
    for key in sorted(MODE_CAPABILITIES[mode], key=lambda capability: capability.value):
        spec = SPECS_BY_KEY[key]
        reports.append(
            CapabilityReport(
                key=key,
                label=spec.label,
                status=spec.status,
                state=_state(spec, key in granted_set),
                detail=spec.detail,
                touches_execution=spec.touches_execution,
            )
        )
    return reports


def mode_state(mode: AgentMode, *, entitled: bool, granted: Iterable[Capability] = ()) -> CapabilityState:
    """The state of a whole mode, derived from its weakest capability.

    A mode is never reported as active because its label exists: it is active only
    when the caller is entitled and every capability it bundles is implemented.
    """

    if not entitled:
        return CapabilityState.BLOCKED
    reports = report(mode, granted=granted)
    states = {item.state for item in reports}
    if not reports or CapabilityState.NOT_IMPLEMENTED in states:
        return CapabilityState.NOT_IMPLEMENTED
    if states == {CapabilityState.ACTIVE}:
        return CapabilityState.ACTIVE
    if CapabilityState.BLOCKED in states:
        return CapabilityState.BLOCKED
    return CapabilityState.DEGRADED


def modes_granting(capability: Capability) -> tuple[AgentMode, ...]:
    return tuple(mode for mode in AgentMode if capability in MODE_CAPABILITIES[mode])


@dataclass(frozen=True)
class DomainSkillSpec:
    """A domain skill entry in the existing capability catalogue.

    route_enabled is deliberately separate from substrate status: a module
    may exist without a safe, user-facing action being implemented.
    """

    domain: str
    label: str
    status: CapabilityStatus
    detail: str
    route_enabled: bool = False
    requires_approval: bool = False
    permissions: tuple[str, ...] = ()
    probe: Callable[[], bool] = lambda: True

    def as_dict(self) -> dict[str, object]:
        present = self.probe()
        enabled = self.route_enabled and present
        return {
            "domain": self.domain,
            "label": self.label,
            "status": self.status.value,
            "state": "blocked" if self.domain == "betting" else "available" if enabled else "unavailable",
            "route_enabled": enabled,
            "requires_approval": self.requires_approval,
            "permissions": list(self.permissions),
            "detail": self.detail,
        }


# Extend the existing catalogue; this is not a second runtime or provider registry.
DOMAIN_SKILLS: tuple[DomainSkillSpec, ...] = (
    DomainSkillSpec(
        "general",
        "General assistance",
        CapabilityStatus.IMPLEMENTED,
        "Buddy can answer and explain; no external action is implied.",
        True,
        probe=lambda: _has("app.super_agent.buddy", "route_request"),
    ),
    DomainSkillSpec(
        "trading",
        "Trading intelligence",
        CapabilityStatus.IMPLEMENTED,
        "Uses the existing market, strategy, risk and execution-review services. Orders remain behind Hard Risk and the B4 gateway.",
        True,
        probe=lambda: _has("app.intelligence.champion", "evaluate_candidate"),
    ),
    DomainSkillSpec(
        "research",
        "Research",
        CapabilityStatus.PARTIAL,
        "Research director and dataset services exist; a general Buddy research execution workflow is not wired.",
        probe=lambda: _has("app.intelligence.director", "ResearchDirector"),
    ),
    DomainSkillSpec(
        "coding",
        "Coding",
        CapabilityStatus.NOT_IMPLEMENTED,
        "No isolated repository-edit/build skill is registered.",
    ),
    DomainSkillSpec(
        "documents",
        "Documents",
        CapabilityStatus.NOT_IMPLEMENTED,
        "No bounded document-generation skill is registered.",
    ),
    DomainSkillSpec(
        "automation",
        "Automation",
        CapabilityStatus.PARTIAL,
        "The existing worker scheduler runs registered jobs; Buddy task-to-job delegation is not wired.",
        probe=lambda: _has("app.workers.runtime", "HandlerRegistry"),
    ),
    DomainSkillSpec(
        "education",
        "Education",
        CapabilityStatus.NOT_IMPLEMENTED,
        "No course or learning-progress skill is registered.",
    ),
    DomainSkillSpec(
        "ecommerce",
        "E-commerce and dropshipping",
        CapabilityStatus.NOT_IMPLEMENTED,
        "No product, store or fulfilment connector workflow is registered.",
        requires_approval=True,
    ),
    DomainSkillSpec(
        "media",
        "Media creation",
        CapabilityStatus.NOT_IMPLEMENTED,
        "No media-generation provider is configured.",
    ),
    DomainSkillSpec(
        "gaming",
        "Gaming and game development",
        CapabilityStatus.NOT_IMPLEMENTED,
        "No sandboxed game project build/test skill is registered.",
    ),
    DomainSkillSpec(
        "betting",
        "Betting",
        CapabilityStatus.NOT_IMPLEMENTED,
        "Blocked pending jurisdiction/legal review and separate bankroll/data boundaries; random outcomes are not predictable.",
    ),
)

DOMAIN_SKILLS_BY_KEY: dict[str, DomainSkillSpec] = {item.domain: item for item in DOMAIN_SKILLS}


def domain_skill_catalog() -> list[dict[str, object]]:
    """Return honest, probe-backed domain skill states for Buddy and its UI."""
    return [item.as_dict() for item in DOMAIN_SKILLS]


def domain_skill_status(domain: str) -> str:
    """Return implemented only when the domain has an enabled, present route."""
    spec = DOMAIN_SKILLS_BY_KEY.get(domain)
    if spec is None or not spec.route_enabled or not spec.probe():
        return "not_implemented"
    return spec.status.value
