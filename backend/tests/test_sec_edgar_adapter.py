"""Contract and failure tests for the SEC EDGAR adapter."""

from __future__ import annotations

import json
import unittest
from datetime import UTC, datetime
from urllib.error import HTTPError

import support  # noqa: F401

from app.news.sec_edgar import SecEdgarError, fetch_company_submissions


class FakeResponse:
    def __init__(self, body: bytes, content_type: str = "application/json") -> None:
        self.body = body
        self.headers = {"Content-Type": content_type}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def read(self, size: int = -1) -> bytes:
        return self.body[:size]


def payload() -> bytes:
    return json.dumps(
        {
            "tickers": ["ACME"],
            "filings": {
                "recent": {
                    "accessionNumber": ["0000123456-26-000001"],
                    "primaryDocument": ["form8-k.htm"],
                    "form": ["8-K"],
                    "filingDate": ["2026-12-30"],
                }
            },
        }
    ).encode()


class SecEdgarAdapterTests(unittest.TestCase):
    def test_maps_official_filings_to_existing_raw_item_contract(self) -> None:
        captured = {}

        def opener(request, timeout):
            captured["url"] = request.full_url
            captured["agent"] = request.get_header("User-agent")
            captured["timeout"] = timeout
            return FakeResponse(payload())

        now = datetime(2027, 1, 1, tzinfo=UTC)
        items = fetch_company_submissions(
            cik="123456",
            user_agent="MWASA AI contact ops@example.com",
            opener=opener,
            now=now,
        )
        self.assertEqual(len(items), 1)
        self.assertEqual(captured["url"], "https://data.sec.gov/submissions/CIK0000123456.json")
        self.assertEqual(captured["agent"], "MWASA AI contact ops@example.com")
        self.assertEqual(items[0].source, "sec_edgar")
        self.assertEqual(items[0].symbols, ("ACME",))
        self.assertEqual(items[0].divisions, ("stocks",))
        self.assertEqual(items[0].published_at.isoformat(), "2026-12-30T00:00:00+00:00")

    def test_rejects_invalid_cik_and_user_agent_before_network(self) -> None:
        with self.assertRaises(ValueError):
            fetch_company_submissions(
                cik="abc",
                user_agent="MWASA",
                opener=lambda *_a, **_k: self.fail(),
            )
        with self.assertRaises(ValueError):
            fetch_company_submissions(
                cik="123",
                user_agent="bad\nagent",
                opener=lambda *_a, **_k: self.fail(),
            )

    def test_accepts_amended_sec_filing_form(self) -> None:
        amended = json.loads(payload())
        amended["filings"]["recent"]["form"] = ["8-K/A"]
        items = fetch_company_submissions(
            cik="123",
            user_agent="MWASA contact ops@example.com",
            opener=lambda *_a, **_k: FakeResponse(json.dumps(amended).encode()),
            now=datetime(2027, 1, 1, tzinfo=UTC),
        )
        self.assertEqual(len(items), 1)
        self.assertIn("8-K/A", items[0].headline)

    def test_rejects_invalid_provider_schema(self) -> None:
        with self.assertRaises(SecEdgarError):
            fetch_company_submissions(
                cik="123",
                user_agent="MWASA contact ops@example.com",
                opener=lambda *_a, **_k: FakeResponse(b'{"filings":{}}'),
            )

    def test_classifies_provider_rate_limit_without_retrying(self) -> None:
        calls = 0

        def rate_limited(_request, timeout):
            nonlocal calls
            calls += 1
            raise HTTPError(
                "https://data.sec.gov/submissions/CIK0000000123.json",
                429,
                "Too Many Requests",
                {},
                None,
            )

        with self.assertRaisesRegex(SecEdgarError, "SEC_HTTP_429"):
            fetch_company_submissions(
                cik="123",
                user_agent="MWASA contact ops@example.com",
                opener=rate_limited,
            )
        self.assertEqual(calls, 1)

    def test_rejects_unexpected_content_type(self) -> None:
        with self.assertRaises(SecEdgarError):
            fetch_company_submissions(
                cik="123",
                user_agent="MWASA contact ops@example.com",
                opener=lambda *_a, **_k: FakeResponse(payload(), "text/html"),
            )

    def test_skips_future_filing_dates(self) -> None:
        future = json.loads(payload())
        future["filings"]["recent"]["filingDate"] = ["2027-01-10"]
        items = fetch_company_submissions(
            cik="123",
            user_agent="MWASA contact ops@example.com",
            opener=lambda *_a, **_k: FakeResponse(json.dumps(future).encode()),
            now=datetime(2027, 1, 1, tzinfo=UTC),
        )
        self.assertEqual(items, [])

    def test_rejects_oversized_response(self) -> None:
        with self.assertRaises(SecEdgarError):
            fetch_company_submissions(
                cik="123",
                user_agent="MWASA contact ops@example.com",
                opener=lambda *_a, **_k: FakeResponse(b" " * 2_000_001),
            )


if __name__ == "__main__":
    unittest.main()
