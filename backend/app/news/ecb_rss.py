"""Read-only adapter for the European Central Bank's official press RSS feed.

The feed URL is fixed to the ECB's published RSS endpoint. XML is bounded,
items are validated, and only official ECB-hosted article links are accepted.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from html import unescape
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from app.news.contracts import ConfirmationStatus, RawItem, SourceTier

FEED_URL = "https://www.ecb.europa.eu/rss/press.html"
MAX_RESPONSE_BYTES = 2_000_000
MAX_ITEMS = 100


class EcbFeedError(RuntimeError):
    """A safe, classified ECB feed failure."""


def _text(parent: ElementTree.Element, name: str, limit: int) -> str:
    node = parent.find(name)
    if node is None or node.text is None:
        return ""
    value = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", node.text))).strip()
    return value[:limit]


def _published(value: str) -> datetime | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def fetch_press_releases(
    *,
    timeout_seconds: float = 8.0,
    opener=urlopen,
    now: datetime | None = None,
) -> list[RawItem]:
    """Fetch and validate recent official ECB press releases."""
    if not 0.5 <= timeout_seconds <= 20:
        raise ValueError("ECB timeout must be between 0.5 and 20 seconds")
    request = Request(
        FEED_URL,
        headers={
            "User-Agent": "MWASA-AI-News/1.0 (+https://www.ecb.europa.eu/home/html/rss.en.html)",
            "Accept": "application/rss+xml, application/xml, text/xml",
        },
    )
    try:
        with opener(request, timeout=timeout_seconds) as response:
            final_url = getattr(response, "geturl", lambda: FEED_URL)()
            final_host = urlsplit(final_url).hostname
            if final_host not in {"www.ecb.europa.eu", "ecb.europa.eu"}:
                raise EcbFeedError("ECB_UNSAFE_REDIRECT")
            headers = getattr(response, "headers", None)
            if headers is not None:
                content_type = str(headers.get("Content-Type", "")).split(";", 1)[0].strip().lower()
                if content_type not in {"application/rss+xml", "application/xml", "text/xml"}:
                    raise EcbFeedError("ECB_UNEXPECTED_CONTENT_TYPE")
            payload = response.read(MAX_RESPONSE_BYTES + 1)
    except HTTPError as exc:
        raise EcbFeedError(f"ECB_HTTP_{exc.code}") from exc
    except (TimeoutError, URLError, OSError) as exc:
        raise EcbFeedError("ECB_NETWORK_ERROR") from exc

    if len(payload) > MAX_RESPONSE_BYTES:
        raise EcbFeedError("ECB_RESPONSE_TOO_LARGE")
    try:
        root = ElementTree.fromstring(payload)
    except (ElementTree.ParseError, DefusedXmlException) as exc:
        raise EcbFeedError("ECB_INVALID_XML") from exc
    if root.tag.rsplit("}", 1)[-1].lower() != "rss":
        raise EcbFeedError("ECB_INVALID_SCHEMA")
    channel = root.find("channel")
    if channel is None:
        raise EcbFeedError("ECB_CHANNEL_MISSING")

    retrieved = now or datetime.now(UTC)
    retrieved = retrieved.replace(tzinfo=UTC) if retrieved.tzinfo is None else retrieved.astimezone(UTC)
    items: list[RawItem] = []
    for node in channel.findall("item")[:MAX_ITEMS]:
        headline = _text(node, "title", 512)
        link = _text(node, "link", 1024)
        if not headline or not link:
            continue
        parsed_url = urlsplit(link)
        try:
            safe_port = parsed_url.port in {None, 443}
        except ValueError:
            safe_port = False
        if (
            parsed_url.scheme != "https"
            or parsed_url.hostname not in {"www.ecb.europa.eu", "ecb.europa.eu"}
            or parsed_url.username
            or parsed_url.password
            or not safe_port
        ):
            continue
        published = _published(_text(node, "pubDate", 128))
        if published is not None and published > retrieved + timedelta(days=1):
            continue
        body = _text(node, "description", 4000)
        items.append(
            RawItem(
                source="ecb_press",
                headline=headline,
                body=body,
                url=link,
                published_at=published,
                retrieved_at=retrieved,
                tier=SourceTier.OFFICIAL,
                confirmation=ConfirmationStatus.OFFICIAL,
                divisions=("forex", "stocks"),
            )
        )
    return items
