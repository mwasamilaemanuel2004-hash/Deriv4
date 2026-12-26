"""BT's contract: a finding exists only with its evidence attached.

BT is the terminal-intelligence specialist. A terminal is judged on what it claims, so the
types here make an unsourced claim impossible to construct rather than merely discouraged:

* ``Finding`` requires an ``Evidence``. There is no constructor path that omits it.
* ``Evidence`` requires a source and the moment the source returned the data, in UTC.
* ``BTReport`` refuses to exist without findings, limitations and timestamps, because a
  report that says nothing about what it could not see reads as complete.

The engine that fills these types lives in ``engine.py``. It computes from candles and
reuses the existing chart-reading and market-behaviour code; no number here comes from a
language model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum


class EvidenceKind(StrEnum):
    """Where a number came from, in the terms an auditor would ask for."""

    OHLC_SERIES = "ohlc_series"
    DERIVED_METRIC = "derived_metric"
    BEHAVIOUR_PROFILE = "behaviour_profile"
    CHART_READ = "chart_read"


class RefusalCode(StrEnum):
    STALE_DATA = "stale_data"
    FUTURE_DATA = "future_data"
    INSUFFICIENT_HISTORY = "insufficient_history"
    NO_PROVENANCE = "no_provenance"
    SYNTHETIC_SERIES = "synthetic_series"


class BTRefusal(ValueError):
    """BT will not answer. The code says why, so a caller can act on it."""

    def __init__(self, code: RefusalCode, reason: str) -> None:
        super().__init__(f"{code.value}: {reason}")
        self.code = code
        self.reason = reason


@dataclass(frozen=True)
class Evidence:
    """A reference a reader can check: what, from where, when, over what window."""

    kind: EvidenceKind
    source: str
    retrieved_at: datetime
    bars: int
    timeframe: str
    detail: str = ""

    def __post_init__(self) -> None:
        if not self.source.strip():
            raise ValueError("evidence needs a source")
        if self.retrieved_at.tzinfo is None:
            raise ValueError("retrieved_at must carry a timezone")
        if self.bars < 1:
            raise ValueError("evidence names the window it covers")
        if not self.timeframe.strip():
            raise ValueError("evidence names a timeframe")

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind.value,
            "source": self.source,
            "retrieved_at": self.retrieved_at.astimezone(UTC).isoformat(),
            "bars": self.bars,
            "timeframe": self.timeframe,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class Finding:
    """One claim, its value, and the evidence that produced it."""

    key: str
    label: str
    value: object
    unit: str
    evidence: Evidence
    confidence: float
    invalidated_by: str

    def __post_init__(self) -> None:
        if not self.key or not self.label:
            raise ValueError("a finding needs a key and a label")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence is a fraction between 0 and 1")
        if not self.invalidated_by.strip():
            raise ValueError("every finding states what would invalidate it")

    def as_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "label": self.label,
            "value": self.value,
            "unit": self.unit,
            "confidence": round(self.confidence, 4),
            "invalidated_by": self.invalidated_by,
            "evidence": self.evidence.as_dict(),
        }


@dataclass(frozen=True)
class Conflict:
    """Two measurements of the same market that disagree. Reported, never averaged."""

    left: str
    right: str
    detail: str

    def as_dict(self) -> dict[str, object]:
        return {"left": self.left, "right": self.right, "detail": self.detail}


@dataclass(frozen=True)
class BTReport:
    """The terminal's answer about one instrument on one timeframe."""

    subject: str
    instrument: str
    division: str
    timeframe: str
    generated_at: datetime
    data_as_of: datetime
    findings: tuple[Finding, ...]
    conflicts: tuple[Conflict, ...]
    confidence: float
    limitations: tuple[str, ...]
    sources: tuple[str, ...] = ()
    extras: dict[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.findings:
            raise ValueError("an empty report is not a report")
        if not self.limitations:
            raise ValueError("a report states what it could not see")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence is a fraction between 0 and 1")
        if self.generated_at.tzinfo is None or self.data_as_of.tzinfo is None:
            raise ValueError("report timestamps must carry a timezone")
        if self.data_as_of > self.generated_at:
            raise ValueError("data cannot be newer than the report")

    def finding(self, key: str) -> Finding | None:
        for entry in self.findings:
            if entry.key == key:
                return entry
        return None

    def as_dict(self) -> dict[str, object]:
        return {
            "subject": self.subject,
            "instrument": self.instrument,
            "division": self.division,
            "timeframe": self.timeframe,
            "generated_at": self.generated_at.astimezone(UTC).isoformat(),
            "data_as_of": self.data_as_of.astimezone(UTC).isoformat(),
            "confidence": round(self.confidence, 4),
            "findings": [entry.as_dict() for entry in self.findings],
            "conflicts": [entry.as_dict() for entry in self.conflicts],
            "limitations": list(self.limitations),
            "sources": list(self.sources),
            "extras": self.extras,
        }
