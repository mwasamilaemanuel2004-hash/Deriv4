"""Venue probes against recorded payloads, plus the statuses that are easy to get wrong.

The fixtures are the actual bodies these venues returned on 2026-12-22, so a parser that
passes here parses the real shape. The fake fetcher makes no network call, which keeps
the tests deterministic and lets them cover the cases a live run rarely produces on
demand: a geo-block, a rate limit, a truncated body and no answer at all.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

import support  # noqa: F401  (must be imported before app modules)

from app.integrations.venue_probe import (
    ProbeResult,
    classify,
    probe,
    probe_all,
    probes,
    summary,
)

FIXTURES = Path(__file__).parent / "fixtures" / "venue_probes"


def _fixture(venue: str) -> bytes:
    return (FIXTURES / f"{venue}.json").read_bytes()


HOSTS = {
    "mexc": "api.mexc.com",
    "okx": "okx.com",
    "kraken": "kraken.com",
    "bitget": "bitget.com",
    "kucoin": "kucoin.com",
    "gateio": "gateio.ws",
    "coinbase": "exchange.coinbase.com",
    "cryptocom": "crypto.com",
}


def _fetch_by_venue(url: str) -> tuple[int, bytes]:
    for venue, host in HOSTS.items():
        if host in url:
            return 200, (FIXTURES / f"{venue}.json").read_bytes()
    return 200, b"{}"


def _fetch_for(venue: str, status: int = 200):
    body = _fixture(venue)

    def fetch(url: str) -> tuple[int, bytes]:
        return status, body

    return fetch


class RecordedPayloadTests(unittest.TestCase):
    """Every captured body must yield the price it contains."""

    def test_each_recorded_payload_yields_a_positive_price(self) -> None:
        expected = {
            "mexc": 45381.78,
            "okx": 45383.0,
            "kraken": 45327.6,
            "bitget": 45379.42,
            "kucoin": 45371.0,
            "gateio": 45378.5,
            "coinbase": 45334.64,
            "cryptocom": 45378.51,
        }
        by_venue = {spec.venue: spec for spec in probes()}
        for venue, price in expected.items():
            with self.subTest(venue=venue):
                result = probe(by_venue[venue], fetch=_fetch_for(venue))
                self.assertEqual(result.status, "VERIFIED_PUBLIC")
                self.assertAlmostEqual(result.last_price or 0, price, places=2)
                self.assertTrue(result.usable)

    def test_every_venue_in_the_table_is_probed_exactly_once(self) -> None:
        names = [spec.venue for spec in probes()]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(
            set(names),
            {
                "binance",
                "mexc",
                "bybit",
                "okx",
                "kraken",
                "bitget",
                "kucoin",
                "gateio",
                "coinbase",
                "deribit",
                "cryptocom",
            },
        )

    def test_the_urls_are_https_and_carry_no_credentials(self) -> None:
        for spec in probes():
            with self.subTest(venue=spec.venue):
                self.assertTrue(spec.url.startswith("https://"))
                for marker in ("key=", "secret", "token", "signature"):
                    self.assertNotIn(marker, spec.url.lower())


class StatusTests(unittest.TestCase):
    def test_a_geo_block_is_restricted_not_unavailable(self) -> None:
        body = json.dumps({"code": 0, "msg": "Service unavailable from a restricted location"}).encode()
        status, price, detail = classify("binance", 451, body, lambda payload: None)
        self.assertEqual(status, "RESTRICTED")
        self.assertIsNone(price)
        self.assertIn("restricted location", detail)

    def test_a_403_is_restricted(self) -> None:
        status, _, detail = classify("bybit", 403, b"blocked", lambda payload: None)
        self.assertEqual(status, "RESTRICTED")
        self.assertIn("403", detail)

    def test_a_rate_limit_is_named(self) -> None:
        status, _, _ = classify("kucoin", 429, b"", lambda payload: None)
        self.assertEqual(status, "RATE_LIMITED")

    def test_an_unknown_symbol_is_not_a_connection_failure(self) -> None:
        status, _, _ = classify("okx", 404, b'{"msg":"Instrument ID does not exist"}', lambda payload: None)
        self.assertEqual(status, "SYMBOL_NOT_FOUND")

    def test_a_server_error_is_unavailable(self) -> None:
        status, _, _ = classify("gateio", 503, b"", lambda payload: None)
        self.assertEqual(status, "UNAVAILABLE")

    def test_no_answer_is_unreachable(self) -> None:
        status, _, detail = classify("deribit", 0, b"", lambda payload: None)
        self.assertEqual(status, "UNREACHABLE")
        self.assertIn("no HTTP answer", detail)

    def test_a_200_without_a_price_is_malformed_not_verified(self) -> None:
        status, price, detail = classify("mexc", 200, b'{"symbol":"BTCUSDT"}', lambda payload: None)
        self.assertEqual(status, "MALFORMED_RESPONSE")
        self.assertIsNone(price)
        self.assertIn("no positive price", detail)

    def test_a_non_json_200_is_malformed(self) -> None:
        status, _, detail = classify("mexc", 200, b"<html>", lambda payload: None)
        self.assertEqual(status, "MALFORMED_RESPONSE")
        self.assertIn("not JSON", detail)

    def test_a_zero_price_is_rejected_rather_than_reported(self) -> None:
        status, _, _ = classify("mexc", 200, b'{"price":"0"}', lambda payload: 0.0 if payload else None)
        self.assertEqual(status, "MALFORMED_RESPONSE")


class SummaryTests(unittest.TestCase):
    def test_the_summary_counts_each_status_and_keeps_the_caveat(self) -> None:
        results = probe_all(fetch=_fetch_by_venue)
        payload = summary(results)
        self.assertEqual(payload["probed"], len(results))
        # Eight venues have a recorded payload; binance, bybit and deribit do not.
        self.assertEqual(payload["verified_public"], len(HOSTS))
        self.assertIn("not an account connection", str(payload["note"]))

    def test_a_mixed_run_counts_only_the_verified_ones(self) -> None:
        def fetch(url: str) -> tuple[int, bytes]:
            if "mexc" in url:
                return 200, _fixture("mexc")
            return 451, b'{"msg":"restricted"}'

        payload = summary(probe_all(fetch=fetch))
        self.assertEqual(payload["verified_public"], 1)
        self.assertEqual(payload["by_status"], {"RESTRICTED": 10, "VERIFIED_PUBLIC": 1})

    def test_an_all_failed_run_reports_no_median_latency(self) -> None:
        payload = summary(probe_all(fetch=lambda url: (0, b"")))
        self.assertEqual(payload["verified_public"], 0)
        self.assertIsNone(payload["median_latency_ms"])

    def test_a_result_serialises_with_its_timestamp_and_latency(self) -> None:
        result = probe(probes()[1], fetch=_fetch_for("mexc"))
        payload = result.as_dict()
        self.assertIsInstance(result, ProbeResult)
        self.assertIn("checked_at", payload)
        self.assertIn("latency_ms", payload)
        self.assertEqual(payload["status"], "VERIFIED_PUBLIC")


if __name__ == "__main__":
    unittest.main()
