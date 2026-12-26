"""What each agent may do, checked before its output reaches a decision.

An agent proposes. It never executes, and no field in this module can be set to
let one. The three rules that matter:

* A policy grants tools and datasets. It cannot grant execution.
* An agent may not size an order. Sizing belongs to Hard Risk and the sizer, so
  ``max_proposal_notional`` is zero for every policy that can propose an order:
  a proposal that carries a notional is refused.
* Every accepted proposal still needs a human. ``requires_human_approval`` is
  forced on for anything that proposes an order, and the verdict says so.

The refusal codes exist so an operator can tell *why* an agent was stopped, and
every verdict, accepted or refused, is written to the audit log.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from sqlalchemy.orm import Session

from app.enums import AuditOutcome
from app.provenance.contracts import DataCategory
from app.security.audit import record_audit


class AgentRole(StrEnum):
    """The six-level hierarchy, from the agent's point of view.

    L0 is the Mother Brain, which is not an agent and has no policy here.
    """

    EXECUTIVE = "executive"
    SUPERVISOR = "supervisor"
    EXPERT = "expert"
    WORKER = "worker"
    #: User-facing assistant. Reads and explains; never proposes a trade.
    ASSISTANT = "assistant"


class Tool(StrEnum):
    READ_MARKET_DATA = "read_market_data"
    READ_RESEARCH = "read_research"
    READ_NEWS = "read_news"
    PROPOSE_STRATEGY = "propose_strategy"
    PROPOSE_ORDER = "propose_order"
    WRITE_NOTES = "write_notes"


PROPOSAL_TOOLS = frozenset({Tool.PROPOSE_STRATEGY, Tool.PROPOSE_ORDER})


class RefusalCode(StrEnum):
    TOOL_NOT_GRANTED = "tool_not_granted"
    DATASET_NOT_GRANTED = "dataset_not_granted"
    ASSISTANT_CANNOT_PROPOSE = "assistant_cannot_propose"
    SIZE_NOT_ALLOWED = "size_not_allowed"
    MISSING_RATIONALE = "missing_rationale"


@dataclass(frozen=True)
class AgentPolicy:
    agent_id: str
    role: AgentRole
    supervisor: str | None
    allowed_tools: frozenset[Tool]
    allowed_datasets: frozenset[DataCategory]
    token_budget: int
    timeout_seconds: int
    retry_limit: int
    max_proposal_notional: Decimal = Decimal("0")
    requires_human_approval: bool = True

    def __post_init__(self) -> None:
        if not self.agent_id or any(character.isspace() for character in self.agent_id):
            raise ValueError("agent_id must be a non-empty identifier without spaces")
        if self.role in {AgentRole.EXPERT, AgentRole.WORKER} and not self.supervisor:
            raise ValueError(f"{self.role.value} {self.agent_id} needs a supervisor")
        if self.role is AgentRole.EXECUTIVE and self.supervisor:
            raise ValueError("an executive reports to nobody inside the hierarchy")
        if self.role is AgentRole.ASSISTANT and self.allowed_tools & PROPOSAL_TOOLS:
            raise ValueError("the assistant may read and explain, never propose")
        if Tool.PROPOSE_ORDER in self.allowed_tools and not self.requires_human_approval:
            raise ValueError("proposing an order always requires human approval")
        if self.token_budget <= 0 or self.timeout_seconds <= 0:
            raise ValueError("an agent needs a positive token budget and timeout")
        if self.retry_limit < 0:
            raise ValueError("retry_limit cannot be negative")
        if self.max_proposal_notional < 0:
            raise ValueError("max_proposal_notional cannot be negative")

    @property
    def execution_allowed(self) -> bool:
        """Always false. Kept explicit so no reader has to infer it."""

        return False

    def as_dict(self) -> dict[str, object]:
        return {
            "agent_id": self.agent_id,
            "role": self.role.value,
            "supervisor": self.supervisor,
            "allowed_tools": sorted(tool.value for tool in self.allowed_tools),
            "allowed_datasets": sorted(dataset.value for dataset in self.allowed_datasets),
            "token_budget": self.token_budget,
            "timeout_seconds": self.timeout_seconds,
            "retry_limit": self.retry_limit,
            "max_proposal_notional": str(self.max_proposal_notional),
            "requires_human_approval": self.requires_human_approval,
            "execution_allowed": self.execution_allowed,
        }


@dataclass(frozen=True)
class Proposal:
    agent_id: str
    tool: Tool
    symbol: str
    rationale: str
    dataset: DataCategory | None = None
    notional: Decimal | None = None


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    reason: str
    code: RefusalCode | None
    requires_human_approval: bool

    @property
    def execution_permitted(self) -> bool:
        return False

    def as_dict(self) -> dict[str, object]:
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "code": None if self.code is None else self.code.value,
            "requires_human_approval": self.requires_human_approval,
            "execution_permitted": self.execution_permitted,
        }


def check(policy: AgentPolicy, proposal: Proposal) -> Verdict:
    """Judge one proposal against one policy. Pure: no I/O, no clock."""

    def refuse(code: RefusalCode, reason: str) -> Verdict:
        return Verdict(allowed=False, reason=reason, code=code, requires_human_approval=True)

    if policy.agent_id != proposal.agent_id:
        raise ValueError(f"proposal is from {proposal.agent_id}, policy is for {policy.agent_id}")
    if proposal.tool not in policy.allowed_tools:
        return refuse(
            RefusalCode.TOOL_NOT_GRANTED, f"{proposal.tool.value} is not granted to {policy.agent_id}"
        )
    if policy.role is AgentRole.ASSISTANT and proposal.tool in PROPOSAL_TOOLS:
        return refuse(
            RefusalCode.ASSISTANT_CANNOT_PROPOSE, "the assistant explains; it does not propose trades"
        )
    if proposal.dataset is not None and proposal.dataset not in policy.allowed_datasets:
        return refuse(
            RefusalCode.DATASET_NOT_GRANTED,
            f"{proposal.dataset.value} is not granted to {policy.agent_id}",
        )
    if proposal.notional is not None:
        if proposal.notional < 0:
            return refuse(RefusalCode.SIZE_NOT_ALLOWED, "a proposal cannot carry a negative size")
        if proposal.notional > policy.max_proposal_notional:
            return refuse(
                RefusalCode.SIZE_NOT_ALLOWED,
                f"sizing belongs to Hard Risk; {policy.agent_id} may propose at most "
                f"{policy.max_proposal_notional}",
            )
    if not proposal.rationale.strip():
        return refuse(RefusalCode.MISSING_RATIONALE, "a proposal without a rationale cannot be audited")
    return Verdict(
        allowed=True,
        reason=f"{proposal.tool.value} is within {policy.agent_id}'s grant",
        code=None,
        requires_human_approval=policy.requires_human_approval,
    )


def enforce(
    policy: AgentPolicy,
    proposal: Proposal,
    *,
    db: Session | None = None,
    actor_user_id: int | None = None,
) -> Verdict:
    """Judge a proposal and record the verdict, accepted or refused."""

    verdict = check(policy, proposal)
    record_audit(
        action="agent.proposal.accepted" if verdict.allowed else "agent.proposal.refused",
        actor_user_id=actor_user_id,
        resource_type="agent",
        resource_id=policy.agent_id,
        outcome=AuditOutcome.SUCCESS if verdict.allowed else AuditOutcome.DENIED,
        detail={
            "tool": proposal.tool.value,
            "symbol": proposal.symbol,
            "dataset": None if proposal.dataset is None else proposal.dataset.value,
            "code": None if verdict.code is None else verdict.code.value,
            "reason": verdict.reason,
            "execution_permitted": verdict.execution_permitted,
        },
        db=db,
    )
    return verdict


_QUOTE = DataCategory.QUOTE
_OHLCV = DataCategory.OHLCV

#: The policies this release ships. Adding an agent means adding an entry here;
#: there is no code path that creates one implicitly.
POLICIES: dict[str, AgentPolicy] = {
    "buddy": AgentPolicy(
        agent_id="buddy",
        role=AgentRole.ASSISTANT,
        supervisor=None,
        allowed_tools=frozenset(
            {Tool.READ_MARKET_DATA, Tool.READ_NEWS, Tool.READ_RESEARCH, Tool.WRITE_NOTES}
        ),
        allowed_datasets=frozenset({DataCategory.QUOTE, DataCategory.NEWS}),
        token_budget=20_000,
        timeout_seconds=60,
        retry_limit=1,
    ),
    "market_expert": AgentPolicy(
        agent_id="market_expert",
        role=AgentRole.EXPERT,
        supervisor="market_supervisor",
        allowed_tools=frozenset(
            {Tool.READ_MARKET_DATA, Tool.READ_NEWS, Tool.PROPOSE_STRATEGY, Tool.WRITE_NOTES}
        ),
        allowed_datasets=frozenset({_QUOTE, _OHLCV, DataCategory.NEWS}),
        token_budget=60_000,
        timeout_seconds=120,
        retry_limit=2,
    ),
    "quant_expert": AgentPolicy(
        agent_id="quant_expert",
        role=AgentRole.EXPERT,
        supervisor="quant_supervisor",
        allowed_tools=frozenset({Tool.READ_MARKET_DATA, Tool.READ_RESEARCH, Tool.PROPOSE_STRATEGY}),
        allowed_datasets=frozenset({_OHLCV, DataCategory.VOLATILITY}),
        token_budget=80_000,
        timeout_seconds=180,
        retry_limit=2,
    ),
    "risk_analyst": AgentPolicy(
        agent_id="risk_analyst",
        role=AgentRole.EXPERT,
        supervisor="risk_supervisor",
        allowed_tools=frozenset({Tool.READ_MARKET_DATA, Tool.READ_RESEARCH, Tool.PROPOSE_STRATEGY}),
        allowed_datasets=frozenset({_QUOTE, _OHLCV}),
        token_budget=60_000,
        timeout_seconds=120,
        retry_limit=2,
    ),
    "market_supervisor": AgentPolicy(
        agent_id="market_supervisor",
        role=AgentRole.SUPERVISOR,
        supervisor="mother_brain",
        allowed_tools=frozenset(
            {Tool.READ_MARKET_DATA, Tool.READ_NEWS, Tool.READ_RESEARCH, Tool.WRITE_NOTES}
        ),
        allowed_datasets=frozenset({_QUOTE, _OHLCV, DataCategory.NEWS}),
        token_budget=50_000,
        timeout_seconds=120,
        retry_limit=1,
    ),
    "quant_supervisor": AgentPolicy(
        agent_id="quant_supervisor",
        role=AgentRole.SUPERVISOR,
        supervisor="mother_brain",
        allowed_tools=frozenset({Tool.READ_MARKET_DATA, Tool.READ_RESEARCH, Tool.WRITE_NOTES}),
        allowed_datasets=frozenset({_OHLCV, DataCategory.VOLATILITY}),
        token_budget=50_000,
        timeout_seconds=120,
        retry_limit=1,
    ),
    "risk_supervisor": AgentPolicy(
        agent_id="risk_supervisor",
        role=AgentRole.SUPERVISOR,
        supervisor="mother_brain",
        allowed_tools=frozenset({Tool.READ_MARKET_DATA, Tool.READ_RESEARCH, Tool.WRITE_NOTES}),
        allowed_datasets=frozenset({_QUOTE, _OHLCV}),
        token_budget=50_000,
        timeout_seconds=120,
        retry_limit=1,
    ),
    "execution_supervisor": AgentPolicy(
        agent_id="execution_supervisor",
        role=AgentRole.SUPERVISOR,
        supervisor="mother_brain",
        allowed_tools=frozenset(
            {Tool.READ_MARKET_DATA, Tool.READ_RESEARCH, Tool.PROPOSE_STRATEGY, Tool.PROPOSE_ORDER}
        ),
        allowed_datasets=frozenset({_QUOTE}),
        token_budget=40_000,
        timeout_seconds=90,
        retry_limit=1,
    ),
    "backtesting_supervisor": AgentPolicy(
        agent_id="backtesting_supervisor",
        role=AgentRole.SUPERVISOR,
        supervisor="mother_brain",
        allowed_tools=frozenset({Tool.READ_MARKET_DATA, Tool.READ_RESEARCH, Tool.WRITE_NOTES}),
        allowed_datasets=frozenset({_OHLCV, DataCategory.VOLATILITY}),
        token_budget=50_000,
        timeout_seconds=120,
        retry_limit=1,
    ),
    "backtest_analyst": AgentPolicy(
        agent_id="backtest_analyst",
        role=AgentRole.EXPERT,
        supervisor="backtesting_supervisor",
        allowed_tools=frozenset(
            {Tool.READ_MARKET_DATA, Tool.READ_RESEARCH, Tool.PROPOSE_STRATEGY, Tool.WRITE_NOTES}
        ),
        allowed_datasets=frozenset({_OHLCV, DataCategory.VOLATILITY}),
        token_budget=80_000,
        timeout_seconds=180,
        retry_limit=2,
    ),
}


def catalog() -> tuple[dict[str, object], ...]:
    return tuple(policy.as_dict() for policy in POLICIES.values())


def policy_for(agent_id: str) -> AgentPolicy | None:
    return POLICIES.get(agent_id)
