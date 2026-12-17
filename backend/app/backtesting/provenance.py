"""What produced a stored result, and whether it can still be produced.

A backtest record keeps its parameters, its report and its seed, so the result is
reproducible in principle. In practice the engine can change under it: a bug fix
in the cost model silently changes every number in the record, and nothing in the
record says so. Provenance closes that hole with two facts — which engine version
produced the report, and a fingerprint of the exact series it was run on.

A record written before this module existed carries no provenance. ``verify``
reports that as ``UNAVAILABLE`` rather than assuming a match.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from app.research.series import PriceSeries

#: Bump when a change to the engine can change a stored number.
ENGINE_VERSION = "backtest/1"

ReproductionStatus = Literal["MATCH", "MISMATCH", "UNAVAILABLE"]


def fingerprint(series: PriceSeries) -> str:
    """A hash of the series identity and its bars, to sixteen hex characters.

    Prices are formatted to twelve significant digits so a value that survives a
    round trip through JSON hashes the same on both sides.
    """

    digest = hashlib.sha256()
    digest.update(f"{series.symbol}|{series.division}|{series.source}|{len(series.prices)}".encode())
    for price in series.prices:
        digest.update(f"{price:.12g}".encode())
    for stamp in series.timestamps:
        digest.update(f"{stamp:.6f}".encode())
    return digest.hexdigest()[:16]


@dataclass(frozen=True)
class Provenance:
    engine_version: str
    series_fingerprint: str
    bars: int
    first_at: float | None
    last_at: float | None
    seed: int

    def as_dict(self) -> dict[str, object]:
        return {
            "engine_version": self.engine_version,
            "series_fingerprint": self.series_fingerprint,
            "bars": self.bars,
            "first_at": self.first_at,
            "last_at": self.last_at,
            "seed": self.seed,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Provenance | None:
        version = data.get("engine_version")
        fingerprint_value = data.get("series_fingerprint")
        if not isinstance(version, str) or not isinstance(fingerprint_value, str):
            return None
        bars = data.get("bars")
        seed = data.get("seed")
        return cls(
            engine_version=version,
            series_fingerprint=fingerprint_value,
            bars=bars if isinstance(bars, int) else 0,
            first_at=_float(data.get("first_at")),
            last_at=_float(data.get("last_at")),
            seed=seed if isinstance(seed, int) else 0,
        )


@dataclass(frozen=True)
class Reproduction:
    status: ReproductionStatus
    reasons: tuple[str, ...]
    stored: dict[str, object] | None = None
    current: dict[str, object] | None = None

    @property
    def reproducible(self) -> bool:
        return self.status == "MATCH"

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "reproducible": self.reproducible,
            "reasons": list(self.reasons),
            "stored": self.stored,
            "current": self.current,
        }


def _float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def stamp(series: PriceSeries, *, seed: int = 0) -> Provenance:
    return Provenance(
        engine_version=ENGINE_VERSION,
        series_fingerprint=fingerprint(series),
        bars=len(series.prices),
        first_at=series.timestamps[0] if series.timestamps else None,
        last_at=series.timestamps[-1] if series.timestamps else None,
        seed=seed,
    )


def verify(
    stored: Mapping[str, Any] | None,
    series: PriceSeries,
    *,
    seed: int = 0,
) -> Reproduction:
    """Re-stamp the series and compare it with what the record claims."""

    current = stamp(series, seed=seed)
    if not stored:
        return Reproduction(
            status="UNAVAILABLE",
            reasons=(
                "this record carries no provenance: it was written before stamping, "
                "so the engine version and the series it used cannot be checked",
            ),
            current=current.as_dict(),
        )
    parsed = Provenance.from_dict(stored)
    if parsed is None:
        return Reproduction(
            status="UNAVAILABLE",
            reasons=("the stored provenance is malformed and cannot be compared",),
            stored=dict(stored),
            current=current.as_dict(),
        )
    reasons: list[str] = []
    if parsed.engine_version != current.engine_version:
        reasons.append(
            f"the engine changed: the record was produced by {parsed.engine_version}, "
            f"this build is {current.engine_version}"
        )
    if parsed.series_fingerprint != current.series_fingerprint:
        reasons.append(
            f"the series is not the one the record was made from: stored "
            f"{parsed.series_fingerprint}, supplied {current.series_fingerprint}"
        )
    if parsed.bars != current.bars:
        reasons.append(f"bar count differs: stored {parsed.bars}, supplied {current.bars}")
    if parsed.seed != current.seed:
        reasons.append(f"seed differs: stored {parsed.seed}, supplied {current.seed}")
    return Reproduction(
        status="MATCH" if not reasons else "MISMATCH",
        reasons=tuple(reasons),
        stored=parsed.as_dict(),
        current=current.as_dict(),
    )
