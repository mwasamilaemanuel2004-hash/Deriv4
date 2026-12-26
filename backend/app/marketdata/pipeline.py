"""Ingestion gate: validate, then store, and refuse rather than repair.

The pipeline is deliberately dull. It checks the series, checks that no bar claims a future
close time, checks that fixtures are not entering an evaluation, then writes. If any check
fails it stores nothing and returns ``REFUSED`` with the codes - a partially ingested series
is worse than none, because the next reader cannot tell where the good data stopped.

What it does **not** do: fill gaps, interpolate, deduplicate silently, or accept a provider's
"adjusted" history without provenance. Those are decisions with consequences, and they belong
to a caller who can record why.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from app.marketdata.contracts import Bar, QualityReport
from app.marketdata.store import BarStore
from app.marketdata.validate import validate_bars


class IngestStatus(StrEnum):
    ACCEPTED = "accepted"
    REFUSED = "refused"


@dataclass(frozen=True)
class IngestResult:
    status: IngestStatus
    report: QualityReport
    inserted: int = 0
    replaced: int = 0
    reasons: tuple[str, ...] = ()
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def accepted(self) -> bool:
        return self.status is IngestStatus.ACCEPTED

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status.value,
            "inserted": self.inserted,
            "replaced": self.replaced,
            "reasons": list(self.reasons),
            "warnings": list(self.warnings),
            "quality": self.report.as_dict(),
        }


class DataPipeline:
    """The only path from a provider payload into the research store."""

    def __init__(self, store: BarStore) -> None:
        self.store = store

    def ingest(
        self,
        bars: list[Bar],
        *,
        now: datetime,
        allow_fixtures: bool = False,
        expected_rows: int | None = None,
    ) -> IngestResult:
        report = validate_bars(bars, expected_rows=expected_rows)
        reasons: list[str] = list(report.codes())

        future = [bar for bar in bars if bar.close_time > now]
        if future:
            reasons.append("FUTURE_DATA")

        fixtures = [bar for bar in bars if bar.provenance.source_kind.value == "fixture"]
        if fixtures and not allow_fixtures:
            reasons.append("FIXTURE_IN_PRODUCTION_PATH")

        if reasons:
            return IngestResult(
                status=IngestStatus.REFUSED,
                report=report,
                reasons=tuple(dict.fromkeys(reasons)),
            )

        inserted, replaced = self.store.upsert(bars)
        warnings: list[str] = []
        if replaced:
            warnings.append(f"{replaced} bars replaced an existing row (re-ingest, not duplicate)")
        return IngestResult(
            status=IngestStatus.ACCEPTED,
            report=report,
            inserted=inserted,
            replaced=replaced,
            warnings=tuple(warnings),
        )
