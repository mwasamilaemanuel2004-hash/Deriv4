"""Registry of external historical-data sources, with the licence enforced here.

Every entry records what was observed at the provider on ``verified_at``: the
licence text that governs the files, how many files exist, when they last
changed, and which markets and timeframes they cover. A source is not trusted
because it was recommended; it is trusted because the check was made and the
result is written down.

``require_usable`` is the enforcement point. Ingestion calls it before reading a
byte, so a dataset that may only be studied cannot silently become the basis of
a paper or live decision.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from app.enums import MarketDivision


class Usage(StrEnum):
    """What a licence permits this platform to do with the data."""

    RESEARCH = "research"
    DECISION = "decision"
    REDISTRIBUTION = "redistribution"


class SourceStatus(StrEnum):
    VERIFIED = "VERIFIED"
    PARTIAL = "PARTIAL"
    LICENSE_RESTRICTED = "LICENSE_RESTRICTED"
    DATA_REQUIRED = "DATA_REQUIRED"
    UNAVAILABLE = "UNAVAILABLE"


class SourceNotPermitted(RuntimeError):
    """The licence does not allow this use, or the source was never verified."""


@dataclass(frozen=True)
class DataSource:
    id: str
    provider: str
    url: str
    licence: str
    licence_url: str
    status: SourceStatus
    usage: frozenset[Usage]
    divisions: frozenset[MarketDivision]
    timeframes: tuple[str, ...]
    instruments: str
    verified_at: str
    notes: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)

    def allows(self, purpose: Usage) -> bool:
        return purpose in self.usage

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "provider": self.provider,
            "url": self.url,
            "licence": self.licence,
            "licence_url": self.licence_url,
            "status": self.status.value,
            "usage": sorted(item.value for item in self.usage),
            "divisions": sorted(item.value for item in self.divisions),
            "timeframes": list(self.timeframes),
            "instruments": self.instruments,
            "verified_at": self.verified_at,
            "notes": self.notes,
            "evidence": dict(self.evidence),
        }


_RESEARCH_ONLY = frozenset({Usage.RESEARCH})
_RESEARCH_AND_ATTRIBUTION = frozenset({Usage.RESEARCH, Usage.DECISION, Usage.REDISTRIBUTION})

VERIFIED_AT = "2026-12-17"

REGISTRY: dict[str, DataSource] = {
    "hf_twelvedata_fwm": DataSource(
        id="hf_twelvedata_fwm",
        provider="Twelve Data",
        url="https://huggingface.co/datasets/twelvedata/financial-world-model",
        licence="MIT",
        licence_url="https://huggingface.co/datasets/twelvedata/financial-world-model#licence",
        status=SourceStatus.VERIFIED,
        usage=_RESEARCH_AND_ATTRIBUTION,
        divisions=frozenset({MarketDivision.STOCKS}),
        timeframes=("1min", "1h", "1day"),
        instruments="US equity bars with causal indicators and macro context",
        verified_at=VERIFIED_AT,
        notes=(
            "Ships timestamp-based train, validation and test splits, which is what makes it usable "
            "for the leakage-free protocol; the split must be honoured rather than re-sliced. "
            "Bars carry an indicator block, so only OHLCV columns are read and the rest is ignored."
        ),
        evidence={"files": 29, "last_modified": "2026-12-16T17:42:01Z", "gated": False},
    ),
    "hf_yllvar_fx": DataSource(
        id="hf_yllvar_fx",
        provider="Yllvar (HistData-derived)",
        url="https://huggingface.co/datasets/Yllvar/fx-historical-data",
        licence="CC-BY-4.0",
        licence_url="https://creativecommons.org/licenses/by/4.0/",
        status=SourceStatus.VERIFIED,
        usage=_RESEARCH_AND_ATTRIBUTION,
        divisions=frozenset({MarketDivision.FOREX}),
        timeframes=("M1", "M5", "M15", "M30", "H1", "H4", "D1"),
        instruments="30 FX pairs, one parquet per pair and timeframe",
        verified_at=VERIFIED_AT,
        notes=(
            "Timestamps are timezone-aware UTC and volume is a tick count, not traded volume, so it "
            "must be labelled as such and never read as liquidity. Coverage starts in 2009-2010 "
            "depending on the pair. Attribution to the dataset is required by CC-BY."
        ),
        evidence={"files": 212, "last_modified": "2026-05-28T11:28:45Z", "gated": False},
    ),
    "hf_crypto_3ltrashpanda": DataSource(
        id="hf_crypto_3ltrashpanda",
        provider="3ltrashpanda (Binance-derived)",
        url="https://huggingface.co/datasets/3ltrashpanda/crypto-market-datasets",
        licence="CC-BY-4.0",
        licence_url="https://creativecommons.org/licenses/by/4.0/",
        status=SourceStatus.VERIFIED,
        usage=_RESEARCH_AND_ATTRIBUTION,
        divisions=frozenset({MarketDivision.CRYPTO}),
        timeframes=("1m", "agg_trades", "funding", "premium_index", "open_interest"),
        instruments="BTCUSDT perpetual futures: klines, aggregate trades, funding rates",
        verified_at=VERIFIED_AT,
        notes=(
            "Futures only: spot is not present, so a spot strategy has no data here. Funding and "
            "premium-index files exist, which is what a perpetual swap backtest needs to charge "
            "carry honestly."
        ),
        evidence={"files": 1135, "last_modified": "2026-07-02T18:41:34Z", "gated": False},
    ),
    "hf_garyliuwen_syncster": DataSource(
        id="hf_garyliuwen_syncster",
        provider="Syncster (via Garyliuwen mirror)",
        url="https://huggingface.co/datasets/Garyliuwen/historical-market-data",
        licence="other: research and education only, no grant of commercial rights",
        licence_url="https://huggingface.co/datasets/Garyliuwen/historical-market-data",
        status=SourceStatus.LICENSE_RESTRICTED,
        usage=_RESEARCH_ONLY,
        divisions=frozenset(
            {
                MarketDivision.STOCKS,
                MarketDivision.COMMODITIES,
                MarketDivision.INDICES,
                MarketDivision.CRYPTO,
            }
        ),
        timeframes=("1m", "daily", "tick"),
        instruments="12,050 US stocks and ETFs, options, futures, indices, VIX, rates, macro",
        verified_at=VERIFIED_AT,
        notes=(
            "The card says research and education only and grants no commercial rights, so it may "
            "inform study and never a decision. Index membership is recorded as of 2026-10-25, which "
            "is survivorship-biased: backtesting a group config assumes today's constituents existed "
            "throughout the history."
        ),
        evidence={"files": 37586, "last_modified": "2026-11-21T09:58:44Z", "rows": 6_083_105_065},
    ),
    "hf_ddzi43_tradelab": DataSource(
        id="hf_ddzi43_tradelab",
        provider="HF Data Library / IEX (stocks), HistData (forex)",
        url="https://huggingface.co/datasets/DDZI43/tradelab-data",
        licence="other: academic and educational research only, not for trading",
        licence_url="https://github.com/mhansi0/tradelab/blob/main/docs/data-sources.md",
        status=SourceStatus.LICENSE_RESTRICTED,
        usage=_RESEARCH_ONLY,
        divisions=frozenset({MarketDivision.STOCKS, MarketDivision.FOREX}),
        timeframes=("1min",),
        instruments="1,253 US stocks (2022-03 to 2026-11) and 60 FX/CFD pairs (2022-01 to 2026-11)",
        verified_at=VERIFIED_AT,
        notes=(
            "The card states 'not for trading', so this cannot back a paper or live decision. Stock "
            "times carry no timezone and are New York time; FX is UTC with volume always zero. Stock "
            "prices are split-adjusted but not dividend-adjusted, so mixing them with adjusted series "
            "would distort returns."
        ),
        evidence={"files": 1317, "last_modified": "2026-11-18T14:21:18Z"},
    ),
    "gh_sepaulresearch": DataSource(
        id="gh_sepaulresearch",
        provider="Sepaul Research",
        url="https://github.com/sepaulresearch/market-datasets",
        licence="CC-BY-NC-4.0",
        licence_url="https://github.com/sepaulresearch/market-datasets/blob/main/LICENSE",
        status=SourceStatus.LICENSE_RESTRICTED,
        usage=_RESEARCH_ONLY,
        divisions=frozenset({MarketDivision.METALS, MarketDivision.CRYPTO}),
        timeframes=("M1", "H1"),
        instruments="XAUUSD H1 and multi-timeframe, BTCUSD M1, raw-spread ECN feed",
        verified_at=VERIFIED_AT,
        notes=(
            "NonCommercial, so it cannot support a commercial decision path. It is the only candidate "
            "with a published checksum file (CHECKSUMS.sha256), which makes it the best source to "
            "practise integrity verification against."
        ),
        evidence={"files": 6, "pushed": "2026-12-15T17:34:22Z", "checksums": True},
    ),
    "gh_yllvar_fx": DataSource(
        id="gh_yllvar_fx",
        provider="Yllvar",
        url="https://github.com/yllvar/fx-historical-data",
        licence="none declared",
        licence_url="https://github.com/yllvar/fx-historical-data",
        status=SourceStatus.LICENSE_RESTRICTED,
        usage=_RESEARCH_ONLY,
        divisions=frozenset({MarketDivision.FOREX}),
        timeframes=(),
        instruments="downloader and documentation for the FX dataset above",
        verified_at=VERIFIED_AT,
        notes=(
            "No licence file, so no rights are granted beyond viewing. It is a downloader, not a data "
            "store: the data it fetches is governed by the Hugging Face entry, which is CC-BY-4.0."
        ),
        evidence={"size_kb": 11, "pushed": "2026-05-28T12:13:24Z"},
    ),
    "gh_revred_tradesmart": DataSource(
        id="gh_revred_tradesmart",
        provider="TradeSmart.Tracker",
        url="https://github.com/revred/TradeSmart.Tracker",
        licence="none declared",
        licence_url="https://github.com/revred/TradeSmart.Tracker",
        status=SourceStatus.LICENSE_RESTRICTED,
        usage=_RESEARCH_ONLY,
        divisions=frozenset({MarketDivision.STOCKS}),
        timeframes=(),
        instruments="research notebooks and data samples, schema not yet audited",
        verified_at=VERIFIED_AT,
        notes=(
            "No licence file and no dataset card, so the provenance of the prices is unknown. It "
            "cannot be ingested until the upstream provider is identified."
        ),
        evidence={"size_kb": 100447, "pushed": "2026-01-07T12:48:09Z"},
    ),
    "deriv_synthetic_history": DataSource(
        id="deriv_synthetic_history",
        provider="Deriv",
        url="https://api.deriv.com",
        licence="Deriv API terms, per-account",
        licence_url="https://deriv.com/terms-and-conditions",
        status=SourceStatus.DATA_REQUIRED,
        usage=frozenset(),
        divisions=frozenset({MarketDivision.DERIV}),
        timeframes=(),
        instruments="synthetic indices (Volatility 10/25/50/75/100, Boom/Crash, Step, Range Break)",
        verified_at=VERIFIED_AT,
        notes=(
            "No genuine instrument-specific history has been captured or verified for the synthetics. "
            "They must not be backtested on borrowed data or on a generated series. Capture ticks "
            "through the existing WebSocket adapter and ingest them before any synthetic backtest is "
            "claimed."
        ),
        evidence={"captured_bars": 0},
    ),
}


def source(source_id: str) -> DataSource:
    try:
        return REGISTRY[source_id]
    except KeyError:
        raise SourceNotPermitted(f"unknown data source {source_id!r}") from None


def require_usable(source_id: str, purpose: Usage) -> DataSource:
    """Return the source, or refuse with the reason the licence forbids the use."""

    entry = source(source_id)
    if entry.status is SourceStatus.DATA_REQUIRED:
        raise SourceNotPermitted(f"{source_id} has no verified history yet; capture it before using it")
    if entry.status is SourceStatus.UNAVAILABLE:
        raise SourceNotPermitted(f"{source_id} is unavailable")
    if not entry.allows(purpose):
        raise SourceNotPermitted(
            f"{source_id} is licensed as {entry.licence!r}, which does not permit {purpose.value} use"
        )
    return entry


def usable_sources(division: MarketDivision, purpose: Usage = Usage.DECISION) -> list[DataSource]:
    return [entry for entry in REGISTRY.values() if division in entry.divisions and entry.allows(purpose)]


def registry_rows() -> list[dict[str, Any]]:
    return [entry.as_dict() for entry in REGISTRY.values()]


def _http_json(url: str, timeout: float = 30.0) -> dict[str, Any]:
    if urllib.parse.urlparse(url).scheme != "https":
        raise SourceNotPermitted(f"refusing a non-https provider URL: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "deriv4-source-audit"})
    # The scheme is checked above, so only https reaches urlopen.
    with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310
        return json.load(response)


def verify_live(
    source_id: str,
    fetch: Callable[[str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Re-read the provider metadata and compare it with what the registry records.

    ``fetch`` takes a URL and returns decoded JSON, so the check can be exercised
    without a network. A changed file count or last-modified date means the
    registry is stale and the source must be re-audited before the next ingest.
    """

    entry = source(source_id)
    reader = fetch or _http_json
    if "huggingface.co/datasets/" in entry.url:
        repo = entry.url.split("/datasets/", 1)[1]
        payload = reader(f"https://huggingface.co/api/datasets/{repo}")
        observed = {
            "files": len(payload.get("siblings") or []),
            "last_modified": payload.get("lastModified"),
            "gated": payload.get("gated"),
        }
    elif "github.com/" in entry.url:
        slug = entry.url.split("github.com/", 1)[1]
        payload = reader(f"https://api.github.com/repos/{slug}")
        observed = {
            "pushed": payload.get("pushed_at"),
            "size_kb": payload.get("size"),
        }
    else:
        return {"id": source_id, "checked": False, "reason": "no live check for this provider"}

    expected = entry.evidence
    changes = {
        key: {"recorded": expected.get(key), "observed": value}
        for key, value in observed.items()
        if key in expected and expected[key] != value
    }
    return {
        "id": source_id,
        "checked": True,
        "matches": not changes,
        "changes": changes,
        "observed": observed,
        "verified_at": entry.verified_at,
    }
