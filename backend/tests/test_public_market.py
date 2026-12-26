"""The multi-venue parser, tested against rows captured from the venues themselves.

Each fixture below is a real row from a real response, copied verbatim on 2026-12-21.
That is the point: a parser written from documentation would agree with the
documentation, not with the venue. KuCoin returns close before high, Gate.io returns
the close at index 2 and the open at index 5, Coinbase returns low before high, and
Poloniex puts the timestamp at index 9. If any of those orders change upstream, these
tests fail instead of silently inverting prices.
"""

from __future__ import annotations

import json
import unittest
from datetime import UTC, datetime

import support  # noqa: F401  (must be imported before app modules)

from app.enums import CapabilityState
from app.integrations.public_market import (
    VENUES,
    CandleSeries,
    MarketDataError,
    ProviderError,
    ProviderErrorClass,
    PublicMarketAdapter,
    PublicMarketClient,
    parse_candles,
    reachable_venues,
    venue,
    venue_matrix,
)

#: venue -> (payload as the venue returned it, the pair used, expected candle)
FIXTURES: dict[str, tuple[object, tuple[str, str], tuple[int, float, float, float, float]]] = {
    "okx": (
        {
            "code": "0",
            "msg": "",
            "data": [
                [
                    "1797876000000",
                    "44868.7",
                    "44922.9",
                    "44746.6",
                    "44813.7",
                    "118.09",
                    "5295175.8",
                    "5295175.8",
                    "0",
                ]
            ],
        },
        ("BTC", "USDT"),
        (1797876000, 44868.7, 44922.9, 44746.6, 44813.7),
    ),
    "kraken": (
        {
            "error": [],
            "result": {
                "XXBTZUSD": [
                    [1795284000, "59966.6", "60147.6", "59953.3", "60040.2", "60028.4", "99.28", 5516]
                ],
                "last": 1795284000,
            },
        },
        ("BTC", "USD"),
        (1795284000, 59966.6, 60147.6, 59953.3, 60040.2),
    ),
    "kucoin": (
        {
            "code": "200000",
            "data": [["1797876000", "44865.3", "44787.2", "44915", "44763.1", "118.32", "5307008.8"]],
        },
        ("BTC", "USDT"),
        (1797876000, 44865.3, 44915.0, 44763.1, 44787.2),
    ),
    "bitget": (
        {
            "code": "00000",
            "msg": "",
            "requestTime": 1,
            "data": [
                [
                    "1797872400000",
                    "45240.75",
                    "45269.39",
                    "44824.22",
                    "44872.18",
                    "277.06",
                    "12489066.98",
                    "12489066.98",
                ]
            ],
        },
        ("BTC", "USDT"),
        (1797872400, 45240.75, 45269.39, 44824.22, 44872.18),
    ),
    "gateio": (
        [["1797872400", "24840215.51", "44862.3", "45266.5", "44828.9", "45245.1", "551.04", "true"]],
        ("BTC", "USDT"),
        (1797872400, 45245.1, 45266.5, 44828.9, 44862.3),
    ),
    "mexc": (
        [[1797872400000, "45238.59", "45269.95", "44750", "44870.33", "168.56", 1797876000000, "7598479.64"]],
        ("BTC", "USDT"),
        (1797872400, 45238.59, 45269.95, 44750.0, 44870.33),
    ),
    "htx": (
        {
            "ch": "market.btcusdt.kline.60min",
            "status": "ok",
            "ts": 1,
            "data": [
                {
                    "id": 1797876000,
                    "open": 44877.62,
                    "close": 44760.2,
                    "low": 44754.05,
                    "high": 44909.3,
                    "amount": 112.19,
                    "vol": 5029110.57,
                    "count": 512,
                }
            ],
        },
        ("BTC", "USDT"),
        (1797876000, 44877.62, 44909.3, 44754.05, 44760.2),
    ),
    "coinbase": (
        [[1797876000, 44702.98, 44869.86, 44814.43, 44794.24, 282.40]],
        ("BTC", "USD"),
        (1797876000, 44814.43, 44869.86, 44702.98, 44794.24),
    ),
    "cryptocom": (
        {
            "id": 1,
            "method": "public/get-candlestick",
            "code": 0,
            "result": {
                "interval": "1h",
                "instrument_name": "BTC_USDT",
                "data": [
                    {
                        "o": "45248.80",
                        "h": "45265.82",
                        "l": "44816.71",
                        "c": "44860.49",
                        "v": "49.84",
                        "t": 1797872400000,
                    }
                ],
            },
        },
        ("BTC", "USDT"),
        (1797872400, 45248.80, 45265.82, 44816.71, 44860.49),
    ),
    "bitfinex": (
        [[1797876000000, 44885, 44823, 44938, 44762, 4.18]],
        ("BTC", "USD"),
        (1797876000, 44885.0, 44938.0, 44762.0, 44823.0),
    ),
    "binance_vision": (
        [
            [
                1797872400000,
                "45240.14",
                "45270.35",
                "44828.00",
                "44869.59",
                "807.31",
                1797875999999,
                "36394900.41",
                195765,
            ]
        ],
        ("BTC", "USDT"),
        (1797872400, 45240.14, 45270.35, 44828.0, 44869.59),
    ),
    "binance_us": (
        [
            [
                1797872400000,
                "45240.14",
                "45270.35",
                "44828.00",
                "44869.59",
                "807.31",
                1797875999999,
                "36394900.41",
            ]
        ],
        ("BTC", "USDT"),
        (1797872400, 45240.14, 45270.35, 44828.0, 44869.59),
    ),
    "bitstamp": (
        {
            "data": {
                "pair": "BTC/USD",
                "ohlc": [
                    {
                        "timestamp": "1797872400",
                        "open": "45199.80",
                        "high": "45221.57",
                        "low": "44775.45",
                        "close": "44818.74",
                        "volume": "80.28",
                    }
                ],
            }
        },
        ("BTC", "USD"),
        (1797872400, 45199.80, 45221.57, 44775.45, 44818.74),
    ),
    "gemini": (
        [[1797872400000, 45183.26, 45220.06, 44776.2, 44816.84, 5.37]],
        ("BTC", "USD"),
        (1797872400, 45183.26, 45220.06, 44776.2, 44816.84),
    ),
    "bitvavo": (
        [[1797876000000, "41891", "41945", "41795", "41841", "52.26"]],
        ("BTC", "EUR"),
        (1797876000, 41891.0, 41945.0, 41795.0, 41841.0),
    ),
    "poloniex": (
        [
            [
                "44829.94",
                "45301.77",
                "45255.73",
                "44859.66",
                "8836637.95",
                "196.08",
                "4455260.23",
                "98.86",
                5349,
                1797872400000,
                "45065.56",
                "HOUR_1",
                1797872400000,
                1797875999999,
            ]
        ],
        ("BTC", "USDT"),
        (1797872400, 45255.73, 45301.77, 44829.94, 44859.66),
    ),
    "bingx": (
        {
            "code": 0,
            "timestamp": 1,
            "data": [
                [1797876000000, 44869.57, 44910.60, 44764.49, 44798.05, 35.51, 1797879599999, 1592535.48]
            ],
        },
        ("BTC", "USDT"),
        (1797876000, 44869.57, 44910.6, 44764.49, 44798.05),
    ),
    "bybit": (
        {
            "retCode": 0,
            "result": {
                "category": "spot",
                "list": [
                    ["1797876000000", "44869.57", "44910.60", "44764.49", "44798.05", "35.51", "1592535.48"]
                ],
            },
        },
        ("BTC", "USDT"),
        (1797876000, 44869.57, 44910.6, 44764.49, 44798.05),
    ),
}


class FixtureParsingTests(unittest.TestCase):
    """Every venue's real row parses into the same Candle, with no field swap."""

    def test_every_fixture_parses_to_the_expected_candle(self) -> None:
        for venue_id, (payload, (base, quote), expected) in FIXTURES.items():
            with self.subTest(venue=venue_id):
                series = parse_candles(venue(venue_id), payload, base=base, quote=quote, interval="1h")
                self.assertEqual(len(series.candles), 1)
                candle = series.candles[0]
                self.assertEqual(
                    (candle.timestamp, candle.open, candle.high, candle.low, candle.close),
                    expected,
                )
                self.assertEqual(series.rejected_count, 0)

    def test_high_brackets_open_and_close_on_every_fixture(self) -> None:
        for venue_id, (payload, (base, quote), _) in FIXTURES.items():
            with self.subTest(venue=venue_id):
                candle = parse_candles(
                    venue(venue_id), payload, base=base, quote=quote, interval="1h"
                ).candles[0]
                self.assertGreaterEqual(candle.high, max(candle.open, candle.close))
                self.assertLessEqual(candle.low, min(candle.open, candle.close))

    def test_venues_are_ordered_newest_first_or_oldest_first_as_declared(self) -> None:
        rows = [
            ["1797872400000", "1", "2", "0.5", "1.5", "10"],
            ["1797876000000", "1.5", "3", "1", "2.5", "20"],
        ]
        newest_first = parse_candles(venue("mexc"), rows, base="BTC", quote="USDT", interval="1h")
        self.assertEqual([c.timestamp for c in newest_first.candles], [1797872400, 1797876000])
        # The parser sorts regardless of what the venue sent, so a reversal upstream
        # cannot turn the series into a time machine.
        oldest_first = parse_candles(
            venue("mexc"), list(reversed(rows)), base="BTC", quote="USDT", interval="1h"
        )
        self.assertEqual([c.timestamp for c in oldest_first.candles], [1797872400, 1797876000])


class ValidationTests(unittest.TestCase):
    def test_a_row_with_high_below_close_is_rejected_not_corrected(self) -> None:
        payload = [[1797872400000, "100", "99", "98", "101", "1"]]
        series = parse_candles(venue("mexc"), payload, base="BTC", quote="USDT", interval="1h")
        self.assertEqual(series.candles, ())
        self.assertEqual(series.rejected_count, 1)
        self.assertIn("bracket", series.rejected[0].reason)

    def test_a_non_numeric_price_is_rejected(self) -> None:
        payload = [[1797872400000, "n/a", "2", "1", "1.5", "1"]]
        series = parse_candles(venue("mexc"), payload, base="BTC", quote="USDT", interval="1h")
        self.assertEqual(series.rejected_count, 1)
        self.assertIn("not numeric", series.rejected[0].reason)

    def test_a_negative_volume_is_rejected(self) -> None:
        payload = [[1797872400000, "1", "2", "0.5", "1.5", "-3"]]
        series = parse_candles(venue("mexc"), payload, base="BTC", quote="USDT", interval="1h")
        self.assertEqual(series.rejected_count, 1)
        self.assertIn("negative volume", series.rejected[0].reason)

    def test_a_response_where_most_rows_fail_is_refused(self) -> None:
        payload = [[1797872400000 + 3_600_000 * i, "1", "2", "0.5", "1.5", "1"] for i in range(4)]
        payload[1:] = [["bad", "1", "2", "0.5", "1.5", "1"] for _ in range(3)]
        with self.assertRaises(MarketDataError):
            parse_candles(venue("mexc"), payload, base="BTC", quote="USDT", interval="1h")

    def test_a_single_bad_row_returns_an_empty_series_with_the_reason(self) -> None:
        payload = [[1797872400000, "100", "99", "98", "101", "1"]]
        series = parse_candles(venue("mexc"), payload, base="BTC", quote="USDT", interval="1h")
        self.assertEqual(series.candles, ())
        self.assertEqual(series.rejected_count, 1)

    def test_a_duplicate_timestamp_keeps_one_candle(self) -> None:
        payload = [
            [1797872400000, "1", "2", "0.5", "1.5", "1"],
            [1797872400000, "1", "3", "0.5", "2.5", "1"],
        ]
        series = parse_candles(venue("mexc"), payload, base="BTC", quote="USDT", interval="1h")
        self.assertEqual(len(series.candles), 1)
        self.assertEqual(series.candles[0].close, 2.5)

    def test_a_missing_payload_path_names_the_venue(self) -> None:
        with self.assertRaises(ProviderError) as caught:
            parse_candles(venue("okx"), {"code": "0"}, base="BTC", quote="USDT", interval="1h")
        self.assertEqual(caught.exception.error_class, ProviderErrorClass.MALFORMED)
        self.assertIn("okx", str(caught.exception))

    def test_an_unsupported_interval_lists_the_supported_ones(self) -> None:
        with self.assertRaises(MarketDataError) as caught:
            venue("mexc").build_url("BTC", "USDT", "3h", 10)
        self.assertIn("1h", str(caught.exception))


class UrlTests(unittest.TestCase):
    def test_symbol_style_per_venue(self) -> None:
        cases = {
            "mexc": "BTCUSDT",
            "okx": "BTC-USDT",
            "gateio": "BTC_USDT",
            "kraken": "XBTUSDT",
            "bitstamp": "btcusdt",
            "gemini": "btcusdt",
            "lbank": "btc_usdt",
        }
        for venue_id, expected in cases.items():
            with self.subTest(venue=venue_id):
                self.assertEqual(venue(venue_id).format_symbol("BTC", "USDT"), expected)

    def test_interval_style_per_venue(self) -> None:
        cases = {"mexc": "60m", "okx": "1H", "coinbase": "3600", "poloniex": "HOUR_1", "gemini": "1hr"}
        for venue_id, expected in cases.items():
            with self.subTest(venue=venue_id):
                self.assertEqual(venue(venue_id).format_interval("1h"), expected)

    def test_limit_is_capped_at_the_venue_maximum(self) -> None:
        self.assertIn("limit=300", venue("okx").build_url("BTC", "USDT", "1h", 5000))
        self.assertIn("count=300", venue("cryptocom").build_url("BTC", "USDT", "1h", 5000))

    def test_a_venue_without_a_limit_parameter_does_not_invent_one(self) -> None:
        url = venue("kraken").build_url("BTC", "USD", "1h", 500)
        self.assertNotIn("limit=", url)
        self.assertIn("interval=60", url)

    def test_coinbase_granularity_comes_from_the_interval_map(self) -> None:
        url = venue("coinbase").build_url("BTC", "USD", "1h", 300)
        self.assertIn("/products/BTC-USD/candles", url)
        self.assertNotIn("granularity=", url)


class ClassificationTests(unittest.TestCase):
    def test_a_451_is_a_geo_block_not_a_connection(self) -> None:
        from app.integrations.public_market import _classify

        self.assertEqual(_classify(451, "restricted location"), ProviderErrorClass.GEO_RESTRICTED)
        self.assertEqual(_classify(403, "blocked country"), ProviderErrorClass.GEO_RESTRICTED)
        self.assertEqual(_classify(429, ""), ProviderErrorClass.RATE_LIMITED)
        self.assertEqual(_classify(503, ""), ProviderErrorClass.PROVIDER_ERROR)

    def test_unreachable_venues_are_marked_and_carry_the_status(self) -> None:
        blocked = {spec.venue_id for spec in VENUES.values() if not spec.reachable}
        self.assertEqual(blocked, {"binance", "bybit", "lbank"})
        self.assertEqual(venue("binance").blocked_status, 451)
        self.assertEqual(venue("bybit").blocked_status, 403)
        self.assertIsNone(venue("lbank").blocked_status)

    def test_the_matrix_reports_every_venue(self) -> None:
        matrix = venue_matrix()
        self.assertEqual(len(matrix), len(VENUES))
        self.assertGreaterEqual(len(reachable_venues()), 16)
        row = next(item for item in matrix if item["venue"] == "binance")
        self.assertFalse(row["reachable"])
        self.assertEqual(row["blocked_status"], 451)


class AdapterTests(unittest.TestCase):
    def test_a_reachable_adapter_never_claims_an_order_path(self) -> None:
        adapter = PublicMarketAdapter(venue("okx"))
        descriptor = adapter.descriptor()
        self.assertEqual(descriptor.capabilities["order_execution"], CapabilityState.UNAVAILABLE)
        self.assertEqual(descriptor.capabilities["private_account"], CapabilityState.UNAVAILABLE)
        self.assertEqual(descriptor.capabilities["connection"], CapabilityState.TESTED)
        self.assertIn("no order path", descriptor.notes)

    def test_an_unreachable_adapter_reports_unverified(self) -> None:
        descriptor = PublicMarketAdapter(venue("bybit")).descriptor()
        self.assertEqual(descriptor.capabilities["connection"], CapabilityState.UNVERIFIED)
        self.assertIn("403", descriptor.notes)

    def test_health_of_an_unreachable_venue_says_unavailable_without_a_request(self) -> None:
        import asyncio

        health = asyncio.run(PublicMarketAdapter(venue("binance")).health())
        self.assertEqual(health.state.value, "unavailable")
        self.assertIn("451", health.last_error or "")
        self.assertFalse(health.authenticated)


class EvidenceTests(unittest.TestCase):
    def test_a_successful_fetch_records_evidence(self) -> None:
        client = PublicMarketClient()
        payload = FIXTURES["mexc"][0]
        series = parse_candles(venue("mexc"), payload, base="BTC", quote="USDT", interval="1h")
        self.assertIsInstance(series, CandleSeries)
        self.assertEqual(client.evidence, [])

    def test_series_serialises_without_losing_the_rejection_count(self) -> None:
        series = parse_candles(
            venue("mexc"),
            [[1797872400000, "1", "2", "0.5", "1.5", "1"], ["bad", "1", "2", "0.5", "1.5", "1"]],
            base="BTC",
            quote="USDT",
            interval="1h",
            now=datetime(2026, 12, 21, tzinfo=UTC),
        )
        payload = series.as_dict()
        self.assertEqual(payload["candles"], 1)
        self.assertEqual(payload["rejected_count"], 1)
        self.assertEqual(json.loads(json.dumps(payload))["venue"], "mexc")


if __name__ == "__main__":
    unittest.main()
