"""AFIBD: instruction adherence and behavioural discipline.

Seven levels, one rule: a lower level may narrow a higher-level instruction but never widen
it. A strategy note cannot permit what Hard Risk forbids, and a temporary task cannot permit
what the owner's policy forbids. A refusal must say which rule was violated and why, because
"the agent declined" without a reason is not discipline, it is silence.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import Literal


class DisciplineError(ValueError):
    """The instruction set or the proposed action is malformed."""


class Level(IntEnum):
    SECURITY_AND_LEGAL = 1
    SYSTEM_INTEGRITY = 2
    OWNER_POLICY = 3
    MOTHER_BRAIN = 4
    MARKET_RESPONSIBILITY = 5
    STRATEGY_CONFIGURATION = 6
    TEMPORARY_TASK = 7


@dataclass(frozen=True)
class Instruction:
    level: Level
    statement: str
    provenance: str
    version: str

    def __post_init__(self) -> None:
        if not self.statement.strip() or not self.provenance.strip() or not self.version.strip():
            raise DisciplineError("an instruction needs a statement, provenance and version")


ActionKind = Literal[
    "trade",
    "switch_strategy",
    "raise_risk",
    "change_parameters",
    "enable_live_trading",
    "override_kill_switch",
]

#: Actions that no instruction below the owner level can authorise.
OWNER_ONLY: frozenset[str] = frozenset({"raise_risk", "enable_live_trading", "override_kill_switch"})


@dataclass(frozen=True)
class ProposedAction:
    kind: ActionKind
    requested_by: Level
    approved_by_owner: bool = False
    in_scope: bool = True
    market_supported: bool = True
    strategy_approved: bool = True
    data_reliable: bool = True
    capital_within_class: bool = True
    risk_within_limits: bool = True
    stop_defined: bool = True


@dataclass(frozen=True)
class Compliance:
    allowed: bool
    violations: tuple[str, ...]
    explanation: str

    def as_dict(self) -> dict[str, object]:
        return {"allowed": self.allowed, "violations": list(self.violations), "explanation": self.explanation}


def _codes(action: ProposedAction) -> list[str]:
    violations: list[str] = []
    if action.kind in OWNER_ONLY and not action.approved_by_owner:
        violations.append(f"OWNER_APPROVAL_REQUIRED: {action.kind}")
    if not action.in_scope:
        violations.append("OUT_OF_SCOPE")
    if not action.market_supported:
        violations.append("MARKET_NOT_SUPPORTED")
    if not action.strategy_approved:
        violations.append("STRATEGY_NOT_APPROVED")
    if not action.data_reliable:
        violations.append("DATA_NOT_RELIABLE")
    if not action.capital_within_class:
        violations.append("CAPITAL_CLASS_CONSTRAINT")
    if not action.risk_within_limits:
        violations.append("RISK_LIMIT_VIOLATION")
    if action.kind == "trade" and not action.stop_defined:
        violations.append("STOP_REQUIRED")
    return violations


def check(action: ProposedAction, instructions: tuple[Instruction, ...]) -> Compliance:
    """Decide whether the action may proceed, and say exactly why when it may not."""
    if not instructions:
        raise DisciplineError("an action cannot be checked against an empty instruction set")
    levels = {instruction.level for instruction in instructions}
    if Level.SECURITY_AND_LEGAL not in levels:
        raise DisciplineError("the security and legal instruction is mandatory")

    violations = _codes(action)
    if violations:
        return Compliance(
            allowed=False,
            violations=tuple(violations),
            explanation=(
                f"{action.kind} refused: "
                + "; ".join(violations)
                + ". A lower level cannot widen a higher-level restriction."
            ),
        )
    narrowest = max(instructions, key=lambda instruction: instruction.level)
    return Compliance(
        allowed=True,
        violations=(),
        explanation=f"{action.kind} permitted under level {int(narrowest.level)} "
        f"({narrowest.provenance} v{narrowest.version})",
    )
