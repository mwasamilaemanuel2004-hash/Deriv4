"""Contract and failure tests for the official ECB RSS adapter."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime
from urllib.error import HTTPError

from app.news.ecb_rss import EcbFeedError, FEED_URL, fetch_press_releases


class FakeResponse:
    def __init__(self, body: bytes, content_type: str = "application/rss+xml") -> None:
        self.body = body
        self.headers = {"Content-Type": content_type}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def read(self, size: int = -1) -> bytes:
        return self.body[:size]


def rss() -> bytes:
    return b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>ECB</title>
      <item><title>Monetary policy decisions</title>
        <link>https://www.ecb.europa.eu/press/pr/date/2026/html/index.en.html</link>
        <pubDate>Thu, 31 Dec 2026 13:45:00 +0000</pubDate>
        <description>Policy statement &amp; rates.</description>
      </item>
      <item><title>Unsafe link</title><link>https://example.com/story</link></item>
      <item><title>Future item</title><link>https://www.ecb.europa.eu/press/future</link>
        <pubDate>Tue, 12 Jan 2027 00:00:00 +0000</pubDate>
      </item>
    </channel></rss>"""


class EcbRssAdapterTests(unittest.TestCase):
    def test_maps_only_official_ecb_items_to_raw_item_contract(self) -> None:
        captured = {}

        def opener(request, timeout):
            captured["url"] = request.full_url
            captured["timeout"] = timeout
            return FakeResponse(rss())

        items = fetch_press_releases(
            opener=opener,
            now=datetime(2027, 1, 1, tzinfo=UTC),
        )
        self.assertEqual(captured["url"], FEED_URL)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].source, "ecb_press")
        self.assertEqual(items[0].tier.value, "official")
        self.assertEqual(items[0].confirmation.value, "official")
        self.assertEqual(items[0].divisions, ("forex", "stocks"))
        self.assertIn("rates", items[0].body)

    def test_rejects_invalid_xml_and_content_type(self) -> None:
        with self.assertRaisesRegex(EcbFeedError, "ECB_INVALID_XML"):
            fetch_press_releases(opener=lambda *_a, **_k: FakeResponse(b"<rss>"))
        with self.assertRaisesRegex(EcbFeedError, "ECB_UNEXPECTED_CONTENT_TYPE"):
            fetch_press_releases(opener=lambda *_a, **_k: FakeResponse(rss(), "text/html"))

    def test_rejects_document_type_and_external_entity_declarations(self) -> None:
        hostile = (
            b'<!DOCTYPE rss [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
            b'<rss version="2.0"><channel><item><title>&xxe;</title></item></channel></rss>'
        )
        with self.assertRaisesRegex(EcbFeedError, "ECB_INVALID_XML"):
            fetch_press_releases(opener=lambda *_a, **_k: FakeResponse(hostile))

    def test_classifies_rate_limit_without_retrying(self) -> None:
        calls = 0

        def limited(_request, timeout):
            nonlocal calls
            calls += 1
            raise HTTPError(FEED_URL, 429, "Too Many Requests", {}, None)

        with self.assertRaisesRegex(EcbFeedError, "ECB_HTTP_429"):
            fetch_press_releases(opener=limited)
        self.assertEqual(calls, 1)

    def test_rejects_oversized_feed(self) -> None:
        with self.assertRaisesRegex(EcbFeedError, "ECB_RESPONSE_TOO_LARGE"):
            fetch_press_releases(opener=lambda *_a, **_k: FakeResponse(b" " * 2_000_001))


if __name__ == "__main__":
    unittest.main()
