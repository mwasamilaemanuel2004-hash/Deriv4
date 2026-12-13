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
    DEAD_LETTER = "dead_letter"
    DISABLED = "disabled"


class WorkerState(StrEnum):
    IDLE = "idle"
    BUSY = "busy"
    STALE = "stale"
    ABSENT = "absent"


class DatasetStatus(StrEnum):
    VERIFIED = "verified"
    PARTIAL = "partial"
    STALE = "stale"
    REJECTED = "rejected"


class DivisionReadiness(StrEnum):
    """How usable a division actually is, combining adapter and data evidence."""

    IMPLEMENTED = "implemented"
    VERIFIED = "verified"
    PARTIALLY_IMPLEMENTED = "partially_implemented"
    NO_DATA_SOURCE = "no_data_source"
    NO_ADAPTER = "no_adapter"
    UNAVAILABLE = "unavailable"
    DISCONNECTED = "disconnected"
    STALE = "stale"
    UNKNOWN = "unknown"


class ValidationStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    PARTIAL = "partial"
    BLOCKED = "blocked"
    UNVERIFIED = "unverified"


class ExecutionMode(StrEnum):
    """How far an intent is allowed to travel towards a broker.

    Only ``LIVE`` can reach a provider, and it stays locked unless the operator
    flag, an unexpired authorization and a risk approval all agree.
    """

    RESEARCH = "research"
    BACKTEST = "backtest"
    PAPER = "paper"
    SANDBOX = "sandbox"
    LIVE = "live"


class ResearchTaskStatus(StrEnum):
    PROPOSED = "proposed"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"
    BLOCKED = "blocked"


class IncidentSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class IncidentStatus(StrEnum):
    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"


class DriftVerdict(StrEnum):
    STABLE = "stable"
    DEGRADING = "degrading"
    IMPROVING = "improving"
    INSUFFICIENT = "insufficient"


class PromotionStatus(StrEnum):
    """A champion is never live-eligible by promotion alone."""

    CANDIDATE = "candidate"
    CHAMPION = "champion"
    REJECTED = "rejected"
