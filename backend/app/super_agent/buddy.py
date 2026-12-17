"""Buddy routing: which capability should answer a request, and why.

Buddy stays the user-facing assistant. This module is the small piece of
judgement Buddy needs before it spends anything: classify the request, pick the
smallest mode that can serve it, and state the limitations that apply.

The routing is deterministic and rule-based. It is not a model and does not
pretend to be one; it exists so that the decision is testable and explainable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from app.super_agent.catalog import AgentMode, Capability


class Intent(StrEnum):
    SIMPLE_QUESTION = "simple_question"
    MARKET_ANALYSIS = "market_analysis"
    STRATEGY_WORK = "strategy_work"
    BOT_IMPROVEMENT = "bot_improvement"
    FINANCIAL_OBJECTIVE = "financial_objective"
    QUANTUM_RESEARCH = "quantum_research"
    EXECUTION_REVIEW = "execution_review"
    SECURITY_REVIEW = "security_review"


@dataclass(frozen=True)
class Route:
    intent: Intent
    mode: AgentMode
    capability: Capability
    requires_approval: bool
    explanation: str
    limitations: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "intent": self.intent.value,
            "mode": self.mode.value,
            "capability": self.capability.value,
            "requires_approval": self.requires_approval,
            "explanation": self.explanation,
            "limitations": list(self.limitations),
        }


_PATTERNS: tuple[tuple[Intent, str], ...] = (
    (Intent.SECURITY_REVIEW, r"\b(security|pqc|post[- ]quantum|cryptograph|audit trail)\b"),
    (Intent.EXECUTION_REVIEW, r"\b(order|execution|fill|venue|gateway|slippage|reconcil)\w*"),
    (Intent.QUANTUM_RESEARCH, r"\b(quantum|qiskit|anneal|qubit)\b"),
    (Intent.FINANCIAL_OBJECTIVE, r"\b(target|grow|growth|double|capital|returns?|portfolio)\b"),
    (Intent.BOT_IMPROVEMENT, r"\b(bot|agent config|parameter|tune|configuration)\b"),
    (Intent.STRATEGY_WORK, r"\b(strategy|backtest|edge|signal|champion|challenger)\b"),
    (Intent.MARKET_ANALYSIS, r"\b(market|regime|trend|volatility|correlation|symbol|btc|eur)\b"),
)


def classify_request(text: str) -> Intent:
    lowered = text.lower()
    for intent, pattern in _PATTERNS:
        if re.search(pattern, lowered):
            return intent
    return Intent.SIMPLE_QUESTION


_ROUTES: dict[Intent, tuple[AgentMode, Capability, bool, str]] = {
    Intent.SIMPLE_QUESTION: (
        AgentMode.STANDARD,
        Capability.BUDDY_ASSIST,
        False,
        "A direct answer needs no delegation.",
    ),
    Intent.MARKET_ANALYSIS: (
        AgentMode.MARKET_X100,
        Capability.MARKET_INTELLIGENCE,
        False,
        "Market questions use recorded profiles and regimes, not predictions.",
    ),
    Intent.STRATEGY_WORK: (
        AgentMode.MARKET_X100,
        Capability.STRATEGY_RESEARCH,
        True,
        "Strategy work runs through the existing proof gate; promotion needs an operator.",
    ),
    Intent.BOT_IMPROVEMENT: (
        AgentMode.SUPER_AGENT,
        Capability.BOT_SUPERVISION,
        True,
        "Super Agent reads a bot you own and proposes changes; applying them is yours.",
    ),
    Intent.FINANCIAL_OBJECTIVE: (
        AgentMode.SUPER_AGENT,
        Capability.OBJECTIVE_PLANNING,
        True,
        "A financial target is turned into a feasibility figure and a plan before any work.",
    ),
    Intent.QUANTUM_RESEARCH: (
        AgentMode.SUPER_AGENT,
        Capability.QUANTUM_RESEARCH,
        False,
        "Quantum work is research against a classical baseline; no hardware is assumed.",
    ),
    Intent.EXECUTION_REVIEW: (
        AgentMode.SUPER_AGENT_TRADER,
        Capability.EXECUTION_REVIEW,
        False,
        "Execution questions are answered from the B4 record; nothing here submits an order.",
    ),
    Intent.SECURITY_REVIEW: (
        AgentMode.SUPER_AGENT,
        Capability.SECURITY_COMPLIANCE,
        False,
        "Security questions are answered from the inventory and the audit trail.",
    ),
}


def route_request(text: str) -> Route:
    intent = classify_request(text)
    mode, capability, approval, explanation = _ROUTES[intent]
    limitations: list[str] = []
    if approval:
        limitations.append("An operator must approve the change this work would lead to.")
    if intent in {Intent.FINANCIAL_OBJECTIVE, Intent.MARKET_ANALYSIS, Intent.STRATEGY_WORK}:
        limitations.append("No return, profit or success probability is promised.")
    if intent is Intent.EXECUTION_REVIEW:
        limitations.append("Live trading stays disabled; only the simulator is registered.")
    if intent is Intent.QUANTUM_RESEARCH:
        limitations.append("No quantum hardware is connected, so no hardware result may be claimed.")
    if intent is Intent.SECURITY_REVIEW:
        limitations.append(
            "A security answer reflects the recorded inventory, audit trail and test results; it is "
            "not a live penetration test."
        )
    if intent is Intent.SIMPLE_QUESTION:
        limitations.append(
            "No language model is configured in this release, so Buddy routes and explains a "
            "general question instead of answering it from a model."
        )
    return Route(
        intent=intent,
        mode=mode,
        capability=capability,
        requires_approval=approval,
        explanation=explanation,
        limitations=tuple(limitations),
    )
