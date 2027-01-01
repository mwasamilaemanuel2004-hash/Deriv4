"""Authorized news sources and their real availability.

A source is listed because it is legitimate, not because we can reach it. Until
an adapter holds credentials, the source reports ``credentials_missing`` or
``unavailable``, and the API repeats that verbatim.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.news.contracts import SourceState, SourceTier


@dataclass(frozen=True)
class NewsSource:
    key: str
    display_name: str
    tier: SourceTier
    state: SourceState
    kind: str
    docs_url: str
    credentials: tuple[str, ...] = ()
    notes: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "display_name": self.display_name,
            "tier": self.tier.value,
            "state": self.state.value,
            "kind": self.kind,
            "docs_url": self.docs_url,
            "credentials": list(self.credentials),
            "notes": self.notes,
            "connected": self.state is SourceState.CONNECTED,
        }


#: Registry state is conservative: an implemented adapter is not a connected
#: source until a deployment has demonstrated a successful fetch.
_SOURCES: tuple[NewsSource, ...] = (
    NewsSource(
        key="official_calendars",
        display_name="Central bank and statistics calendars",
        tier=SourceTier.OFFICIAL,
        state=SourceState.CREDENTIALS_MISSING,
        kind="calendar",
        docs_url="https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
        credentials=("NEWS_CALENDAR_API_KEY",),
        notes="No calendar adapter is registered; scheduled events cannot be ingested yet.",
    ),
    NewsSource(
        key="exchange_announcements",
        display_name="Exchange and venue announcements",
        tier=SourceTier.OFFICIAL,
        state=SourceState.UNAVAILABLE,
        kind="announcements",
        docs_url="https://www.deriv.com/",
        notes="No announcement feed is registered.",
    ),
    NewsSource(
        key="company_disclosures",
        display_name="Company regulatory disclosures",
        tier=SourceTier.OFFICIAL,
        state=SourceState.CREDENTIALS_MISSING,
        kind="filings",
        docs_url="https://www.sec.gov/edgar/sec-api-documentation",
        credentials=("SEC_USER_AGENT", "SEC_COMPANY_CIK"),
        notes="Read-only SEC EDGAR adapter is implemented; operator User-Agent and company CIK are required.",
    ),
    NewsSource(
        key="macro_official",
        display_name="European Central Bank official press releases",
        tier=SourceTier.OFFICIAL,
        state=SourceState.UNAVAILABLE,
        kind="macro",
        docs_url="https://www.ecb.europa.eu/home/html/rss.en.html",
        notes="Official ECB RSS adapter is implemented; source remains unavailable until a recent successful deployment fetch is recorded.",
    ),
    NewsSource(
        key="market_news",
        display_name="Financial news wire",
        tier=SourceTier.PRIMARY_NEWS,
        state=SourceState.CREDENTIALS_MISSING,
        kind="wire",
        docs_url="https://www.reuters.com/",
        credentials=("NEWS_WIRE_API_KEY",),
        notes="No wire subscription is configured.",
    ),
    NewsSource(
        key="crypto_announcements",
        display_name="Crypto exchange and protocol announcements",
        tier=SourceTier.OFFICIAL,
        state=SourceState.UNAVAILABLE,
        kind="announcements",
        docs_url="https://www.binance.com/en/support/announcement",
        notes="No crypto announcement adapter is registered.",
    ),
)


class SourceRegistry:
    def __init__(self, sources: tuple[NewsSource, ...] = _SOURCES) -> None:
        self._sources = {source.key: source for source in sources}

    def all(self) -> list[NewsSource]:
        return list(self._sources.values())

    def get(self, key: str) -> NewsSource | None:
        return self._sources.get(key)

    def connected(self) -> list[NewsSource]:
        return [source for source in self._sources.values() if source.state is SourceState.CONNECTED]

    def describe(self) -> list[dict[str, object]]:
        return [source.as_dict() for source in self._sources.values()]


news_sources = SourceRegistry()
