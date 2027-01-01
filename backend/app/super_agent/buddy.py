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

from app.super_agent.catalog import AgentMode, Capability, domain_skill_contract, domain_skill_status


class BuddyDomain(StrEnum):
    GENERAL = "general"
    TRADING = "trading"
    RESEARCH = "research"
    CODING = "coding"
    DOCUMENTS = "documents"
    AUTOMATION = "automation"
    EDUCATION = "education"
    ECOMMERCE = "ecommerce"
    MEDIA = "media"
    GAMING = "gaming"
    BETTING = "betting"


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
    domain: BuddyDomain = BuddyDomain.TRADING
    skill_status: str = "implemented"

    def as_dict(self) -> dict[str, object]:
        return {
            "intent": self.intent.value,
            "mode": self.mode.value,
            "capability": self.capability.value,
            "requires_approval": self.requires_approval,
            "explanation": self.explanation,
            "limitations": list(self.limitations),
            "domain": self.domain.value,
            "skill_status": self.skill_status,
            "skill_contract": domain_skill_contract(self.domain.value),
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


def classify_domain(text: str) -> BuddyDomain:
    lowered = text.lower()
    domain_patterns = (
        (BuddyDomain.BETTING, r"\b(aviator|betting|sportsbook|crash game|gambling)\b"),
        (BuddyDomain.ECOMMERCE, r"\b(dropship|e[- ]commerce|shopify|product listing|online store)\b"),
        (
            BuddyDomain.MEDIA,
            r"\b(video generation|create .*video|make .*video|video editing|image generation|media creation|podcast|music production)\b",
        ),
        (BuddyDomain.GAMING, r"\b(game development|game design|gaming|unity|godot)\b"),
        (BuddyDomain.CODING, r"\b(code|coding|programming|debug|software|repository|github)\b"),
        (BuddyDomain.DOCUMENTS, r"\b(document|pdf|docx|spreadsheet|presentation|report writing)\b"),
        (BuddyDomain.AUTOMATION, r"\b(automation|automate|workflow|schedule|reminder)\b"),
        (BuddyDomain.EDUCATION, r"\b(teach|learn|lesson|study|course|explain)\b"),
        (BuddyDomain.RESEARCH, r"\b(research|investigate|sources|literature review)\b"),
    )
    for domain, pattern in domain_patterns:
        if re.search(pattern, lowered):
            return domain
    if re.search(r"\b(market|trading|trade|forex|crypto|stock|portfolio|strategy|bot)\b", lowered):
        return BuddyDomain.TRADING
    return BuddyDomain.GENERAL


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
    domain = classify_domain(text)
    skill_status = domain_skill_status(domain.value)
    if skill_status == "not_implemented":
        limitations.append(
            f"The {domain.value} skill is not implemented in this release; this route does not execute domain actions."
        )
    return Route(
        intent=intent,
        mode=mode,
        capability=capability,
        requires_approval=approval,
        explanation=explanation,
        limitations=tuple(limitations),
        domain=domain,
        skill_status=skill_status,
    )
