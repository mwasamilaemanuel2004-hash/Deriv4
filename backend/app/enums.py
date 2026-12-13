"""Shared vocabulary for the platform.

These enums are the single source of truth for persisted status strings, API
payloads and documentation. They exist so that a capability can never be
reported in a state it does not actually have.
"""

from enum import StrEnum


class MarketDivision(StrEnum):
    DERIV = "deriv"
    FOREX = "forex"
    CRYPTO = "crypto"
    STOCKS = "stocks"
    COMMODITIES = "commodities"
    INDICES = "indices"
    METALS = "metals"


class CapabilityState(StrEnum):
    """Verification state of a capability, not of a network connection."""

    IMPLEMENTED = "implemented"
    TESTED = "tested"
    VERIFIED = "verified"
    EXPERIMENTAL = "experimental"
    UNVERIFIED = "unverified"
    STALE = "stale"
    DISCONNECTED = "disconnected"
    UNAVAILABLE = "unavailable"


class ConnectionState(StrEnum):
    CONNECTED = "connected"
    DEGRADED = "degraded"
    DISCONNECTED = "disconnected"
    UNVERIFIED = "unverified"
    UNAVAILABLE = "unavailable"


class RiskScope(StrEnum):
    ACCOUNT = "account"
    PORTFOLIO = "portfolio"
    MARKET = "market"
    STRATEGY = "strategy"
    BOT = "bot"
    TRADE = "trade"


class RiskVerdict(StrEnum):
    ALLOW = "allow"
    REDUCE = "reduce"
    BLOCK = "block"
    EMERGENCY_STOP = "emergency_stop"


class DecisionCommand(StrEnum):
    TRADE = "TRADE"
    WAIT = "WAIT"
    REDUCE = "REDUCE"
    EXIT = "EXIT"
    PAUSE = "PAUSE"
    BLOCK = "BLOCK"
    SWITCH_STRATEGY = "SWITCH_STRATEGY"
    EMERGENCY_MODE = "EMERGENCY_MODE"


class PipelineStage(StrEnum):
    DATA = "data"
    INTELLIGENCE = "intelligence"
    STRATEGY = "strategy"
    RESEARCH = "research"
    HARD_RISK = "hard_risk"
    EXECUTION = "execution"


class ResearchEvidenceStatus(StrEnum):
    """Only validated research may influence a decision, and only within bounds."""

    VALIDATED = "validated"
    EXPERIMENTAL = "experimental"


class AuditOutcome(StrEnum):
    SUCCESS = "success"
    FAILURE = "failure"
    DENIED = "denied"


class OrderStatus(StrEnum):
    PENDING = "pending"
    SUBMITTED = "submitted"
    FILLED = "filled"
    PARTIALLY_FILLED = "partially_filled"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    SKIPPED = "skipped"
    FAILED = "failed"
    DISABLED = "disabled"
