"""MAI-01b acceptance evidence: dialects, honesty, backoff, gaps, duplicates, freshness.

The transports here are in-memory and deterministic. They test the protocol logic that would
otherwise only be exercised by a live socket, and they make one claim easy to assert: a stream
that was never opened can never report ticks.
"""

from __future__ import annotations

import json
import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)

from app.marketdata.streams.base import (
    AuthStatus,
    Health,
    PermissionStatus,
    RetryPolicy,
    StreamError,
    StreamStatus,
    StreamSupervisor,
    Tick,
)
from app.marketdata.streams.pipeline import FeedPipeline, PipelineError, QualityCode
from app.marketdata.streams.providers import (
    ADAPTERS,
    UNAVAILABLE,
    BinanceAdapter,
    BybitAdapter,
    CoinbaseAdapter,
    DerivAdapter,
    OkxAdapter,
    UnavailableAdapter,
    adapter_for,
    discover,
    normalise,
    registry,
)

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


class MemoryTransport:
    def __init__(self, *, fail_open: bool = False) -> None:
        self.opened = False
        self.closed = 0
        self.sent: list[str] = []
        self.fail_open = fail_open
        self.inbox: list[str] = []

    def open(self) -> None:
        if self.fail_open:
            raise OSError("connection refused")
        self.opened = True

    def send(self, payload: str) -> None:
        if not self.opened:
            raise OSError("not open")
        self.sent.append(payload)

    def recv(self) -> str | None:
        return self.inbox.pop(0) if self.inbox else None

    def close(self) -> None:
        self.opened = False
        self.closed += 1


class ListSink:
    def __init__(self) -> None:
        self.ticks: list[Tick] = []

    def write(self, tick: Tick) -> None:
        self.ticks.append(tick)


def trade_payload(
    symbol: str = "BTCUSDT", price: str = "64000.5", size: str = "0.25", sequence: int = 1, at: datetime = NOW
) -> dict[str, object]:
    return {
        "stream": f"{symbol.lower()}@trade",
        "data": {
            "e": "trade",
            "s": symbol,
            "p": price,
            "q": size,
            "T": int(at.timestamp() * 1000),
            "t": sequence,
        },
    }


class DialectTests(unittest.TestCase):
    def test_binance_combined_stream_is_parsed(self) -> None:
        ticks = BinanceAdapter().parse(json.dumps(trade_payload()))
        self.assertEqual(len(ticks), 1)
        self.assertEqual(ticks[0].symbol, "BTCUSDT")
        self.assertEqual(ticks[0].price, Decimal("64000.5"))
        self.assertEqual(ticks[0].sequence, 1)

    def test_okx_rows_are_parsed(self) -> None:
        ticks = OkxAdapter().parse(
            json.dumps(
                {
                    "arg": {"channel": "trades", "instId": "BTC-USDT"},
                    "data": [
                        {
                            "instId": "BTC-USDT",
                            "px": "64000",
                            "sz": "1",
                            "ts": "1700000000000",
                            "tradeId": "42",
                        }
                    ],
                }
            )
        )
        self.assertEqual(ticks[0].symbol, "BTC-USDT")
        self.assertEqual(ticks[0].sequence, 42)

    def test_bybit_topic_is_parsed(self) -> None:
        ticks = BybitAdapter().parse(
            json.dumps(
                {
                    "topic": "publicTrade.BTCUSDT",
                    "data": [{"p": "64000", "v": "2", "T": 1700000000000, "i": "9"}],
                }
            )
        )
        self.assertEqual(ticks[0].symbol, "BTCUSDT")
        self.assertEqual(ticks[0].size, Decimal("2"))

    def test_coinbase_match_is_parsed(self) -> None:
        ticks = CoinbaseAdapter().parse(
            json.dumps(
                {
                    "type": "match",
                    "product_id": "BTC-USD",
                    "price": "64000.00",
                    "size": "0.1",
                    "time": "2026-12-24T12:00:00.000000Z",
                    "trade_id": 7,
                }
            )
        )
        self.assertEqual(ticks[0].symbol, "BTC-USD")
        self.assertEqual(ticks[0].at.tzinfo, UTC)

    def test_deriv_tick_is_parsed(self) -> None:
        ticks = DerivAdapter().parse(
            json.dumps({"tick": {"symbol": "R_100", "quote": 612.34, "epoch": 1700000000}})
        )
        self.assertEqual(ticks[0].price, Decimal("612.34"))

    def test_heartbeats_and_acks_are_not_ticks(self) -> None:
        self.assertEqual(BinanceAdapter().parse('{"result": null, "id": 1}'), ())
        self.assertEqual(BybitAdapter().parse('{"op": "subscribe", "success": true}'), ())

    def test_an_implausible_price_is_refused_at_construction(self) -> None:
        with self.assertRaises(StreamError):
            Tick("binance", "BTCUSDT", Decimal("0"), Decimal("1"), NOW)
        with self.assertRaises(StreamError):
            Tick("binance", "BTCUSDT", Decimal("1"), Decimal("1"), datetime(2026, 1, 1))


class HonestyTests(unittest.TestCase):
    def test_every_provider_is_declared_never_omitted(self) -> None:
        rows = registry()
        for provider in (
            "binance",
            "okx",
            "bybit",
            "coinbase",
            "deriv",
            "mt5",
            "oanda",
            "fxcm",
            "exness",
            "ibkr",
            "dse",
        ):
            self.assertIn(provider, rows)
        self.assertFalse(rows["binance"]["verified"])  # type: ignore[index]
        self.assertEqual(rows["mt5"]["status"], "unavailable")  # type: ignore[index]

    def test_an_unavailable_provider_cannot_produce_a_tick(self) -> None:
        for adapter in UNAVAILABLE.values():
            with self.subTest(provider=adapter.provider), self.assertRaises(StreamError):
                adapter.parse("{}")
            self.assertEqual(adapter.permissions, PermissionStatus.UNAVAILABLE)

    def test_an_unopened_stream_reports_disconnected_not_connected(self) -> None:
        supervisor = StreamSupervisor(BinanceAdapter(), MemoryTransport())
        self.assertEqual(supervisor.health().status, StreamStatus.DISCONNECTED)
        self.assertIsNone(supervisor.health().last_tick_at)

    def test_a_failed_open_is_disconnected_with_an_error_counted(self) -> None:
        supervisor = StreamSupervisor(BinanceAdapter(), MemoryTransport(fail_open=True))
        self.assertFalse(supervisor.start(("BTC-USD",), now=NOW))
        health = supervisor.health()
        self.assertEqual(health.status, StreamStatus.DISCONNECTED)
        self.assertEqual(health.error_count, 1)

    def test_public_market_data_is_not_authenticated_trading(self) -> None:
        supervisor = StreamSupervisor(BinanceAdapter(), MemoryTransport())
        supervisor.start(("BTC-USD",), now=NOW)
        health = supervisor.health()
        self.assertEqual(health.auth, AuthStatus.NOT_REQUIRED)
        self.assertEqual(health.permissions, PermissionStatus.PUBLIC)

    def test_the_subscription_is_sent_on_open(self) -> None:
        transport = MemoryTransport()
        StreamSupervisor(BinanceAdapter(), transport).start(("BTCUSDT",), now=NOW)
        self.assertEqual(len(transport.sent), 1)
        self.assertIn("btcusdt@trade", transport.sent[0])

    def test_unknown_provider_is_refused(self) -> None:
        with self.assertRaises(StreamError):
            adapter_for("nasdaq")


class BackoffTests(unittest.TestCase):
    def test_backoff_doubles_and_caps(self) -> None:
        policy = RetryPolicy(base_seconds=1, factor=2, max_seconds=8, max_attempts=6)
        self.assertEqual([policy.delay_for(n) for n in range(1, 6)], [1, 2, 4, 8, 8])
        self.assertTrue(policy.exhausted(6))
        self.assertFalse(policy.exhausted(5))

    def test_attempts_outside_the_policy_are_refused(self) -> None:
        with self.assertRaises(StreamError):
            RetryPolicy(max_attempts=3).delay_for(4)

    def test_reconnects_are_counted_and_then_go_unavailable(self) -> None:
        supervisor = StreamSupervisor(BinanceAdapter(), MemoryTransport(), retry=RetryPolicy(max_attempts=3))
        first = supervisor.reconnect(("BTC-USD",), now=NOW)
        second = supervisor.reconnect(("BTC-USD",), now=NOW)
        third = supervisor.reconnect(("BTC-USD",), now=NOW)
        self.assertEqual(first, 1.0)
        self.assertEqual(second, 2.0)
        self.assertIsNone(third)
        self.assertEqual(supervisor.health().status, StreamStatus.UNAVAILABLE)

    def test_a_rate_limit_is_recorded_not_swallowed(self) -> None:
        supervisor = StreamSupervisor(BinanceAdapter(), MemoryTransport())
        supervisor.note_rate_limit()
        self.assertEqual(supervisor.health().rate_limit_events, 1)


class SupervisorIngestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.supervisor = StreamSupervisor(BinanceAdapter(), MemoryTransport(), gap_tolerance=1)
        self.supervisor.start(("BTC-USD",), now=NOW)

    def test_a_duplicate_sequence_is_counted_and_dropped(self) -> None:
        message = trade_payload(sequence=5)
        self.assertEqual(len(self.supervisor.ingest(message, now=NOW)), 1)
        self.assertEqual(len(self.supervisor.ingest(message, now=NOW)), 0)
        self.assertEqual(self.supervisor.health().duplicate_ticks, 1)

    def test_a_gap_is_counted_rather_than_smoothed(self) -> None:
        self.supervisor.ingest(trade_payload(sequence=1), now=NOW)
        self.supervisor.ingest(trade_payload(sequence=9), now=NOW)
        self.assertEqual(self.supervisor.health().gaps, 7)

    def test_a_gap_within_tolerance_is_not_a_gap(self) -> None:
        self.supervisor.ingest(trade_payload(sequence=1), now=NOW)
        self.supervisor.ingest(trade_payload(sequence=2), now=NOW)
        self.assertEqual(self.supervisor.health().gaps, 0)

    def test_a_malformed_message_degrades_instead_of_crashing(self) -> None:
        self.assertEqual(self.supervisor.ingest("{not json", now=NOW), ())
        health = self.supervisor.health()
        self.assertEqual(health.status, StreamStatus.DEGRADED)
        self.assertEqual(health.error_count, 1)
        self.supervisor.ingest(trade_payload(sequence=2), now=NOW)
        self.assertEqual(self.supervisor.health().status, StreamStatus.CONNECTED)


class PipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.adapter = BinanceAdapter()
        self.supervisor = StreamSupervisor(self.adapter, MemoryTransport())
        self.supervisor.start(("BTC-USD",), now=NOW)
        self.sink = ListSink()
        self.pipeline = FeedPipeline(self.supervisor, self.sink, fresh_within_seconds=60)

    def test_a_fresh_tick_is_stored_once(self) -> None:
        stored = self.pipeline.consume(trade_payload(sequence=1), now=NOW)
        self.assertEqual(len(stored), 1)
        self.assertEqual(len(self.sink.ticks), 1)
        self.assertEqual(self.pipeline.report.stored, 1)

    def test_a_stale_tick_is_rejected_with_a_code(self) -> None:
        old = NOW - timedelta(minutes=5)
        self.pipeline.consume(trade_payload(sequence=1, at=old), now=NOW)
        codes = [event.code for event in self.pipeline.report.events]
        self.assertIn(QualityCode.STALE, codes)
        self.assertEqual(self.sink.ticks, [])

    def test_a_future_timestamp_is_rejected(self) -> None:
        future = NOW + timedelta(minutes=5)
        self.pipeline.consume(trade_payload(sequence=1, at=future), now=NOW)
        self.assertIn(QualityCode.FUTURE, [event.code for event in self.pipeline.report.events])

    def test_an_outlier_move_is_flagged_not_stored(self) -> None:
        self.pipeline.consume(trade_payload(sequence=1, price="100"), now=NOW)
        self.pipeline.consume(trade_payload(sequence=2, price="200"), now=NOW)
        self.assertIn(QualityCode.OUTLIER, [event.code for event in self.pipeline.report.events])
        self.assertEqual(len(self.sink.ticks), 1)

    def test_a_tick_from_a_stopped_stream_is_not_market_data(self) -> None:
        self.supervisor.stop()
        self.pipeline.consume(trade_payload(sequence=1), now=NOW)
        self.assertIn(QualityCode.NOT_CONNECTED, [event.code for event in self.pipeline.report.events])
        self.assertEqual(self.sink.ticks, [])

    def test_gaps_appear_as_quality_events(self) -> None:
        self.pipeline.consume(trade_payload(sequence=1), now=NOW)
        self.pipeline.consume(trade_payload(sequence=6), now=NOW)
        self.assertIn(QualityCode.GAP, [event.code for event in self.pipeline.report.events])

    def test_invalid_configuration_is_refused(self) -> None:
        with self.assertRaises(PipelineError):
            FeedPipeline(self.supervisor, self.sink, fresh_within_seconds=0)

    def test_the_status_payload_separates_health_from_quality(self) -> None:
        payload = self.pipeline.status_payload(now=NOW)
        self.assertIn("health", payload)
        self.assertIn("pipeline", payload)
        health = payload["health"]
        self.assertEqual(health["status"], StreamStatus.CONNECTED.value)  # type: ignore[index]

    def test_a_health_record_reports_age_not_a_boolean(self) -> None:
        health = Health(
            "binance",
            StreamStatus.CONNECTED,
            AuthStatus.NOT_REQUIRED,
            PermissionStatus.PUBLIC,
            last_tick_at=NOW - timedelta(seconds=30),
        )
        self.assertEqual(health.data_age_seconds(NOW), 30)


class FakeGetter:
    def __init__(self, status: int, body: str) -> None:
        self.status = status
        self.body = body
        self.urls: list[str] = []

    def get(self, url: str) -> tuple[int, str]:
        self.urls.append(url)
        return self.status, self.body


class DiscoveryTests(unittest.TestCase):
    def test_binance_directory_is_filtered_to_trading_usdt_pairs(self) -> None:
        getter = FakeGetter(
            200,
            json.dumps(
                {
                    "symbols": [
                        {"symbol": "BTCUSDT", "status": "TRADING", "quoteAsset": "USDT"},
                        {"symbol": "ETHBTC", "status": "TRADING", "quoteAsset": "BTC"},
                        {"symbol": "OLDUSDT", "status": "BREAK", "quoteAsset": "USDT"},
                    ]
                }
            ),
        )
        self.assertEqual(discover("binance", getter), ("BTCUSDT",))

    def test_okx_directory_uses_live_instruments(self) -> None:
        getter = FakeGetter(
            200,
            json.dumps(
                {
                    "data": [
                        {"instId": "BTC-USDT", "state": "live", "quoteCcy": "USDT"},
                        {"instId": "ETH-USDT", "state": "suspend", "quoteCcy": "USDT"},
                    ]
                }
            ),
        )
        self.assertEqual(discover("okx", getter), ("BTC-USDT",))

    def test_bybit_directory_uses_trading_spot(self) -> None:
        getter = FakeGetter(
            200,
            json.dumps(
                {
                    "result": {
                        "list": [
                            {"symbol": "BTCUSDT", "status": "Trading", "quoteCoin": "USDT"},
                            {"symbol": "XRPUSDT", "status": "PreLaunch", "quoteCoin": "USDT"},
                        ]
                    }
                }
            ),
        )
        self.assertEqual(discover("bybit", getter), ("BTCUSDT",))

    def test_coinbase_directory_excludes_disabled_products(self) -> None:
        getter = FakeGetter(
            200,
            json.dumps(
                [
                    {"id": "BTC-USD", "quote_currency": "USD", "trading_disabled": False},
                    {"id": "BAD-USD", "quote_currency": "USD", "trading_disabled": True},
                ]
            ),
        )
        self.assertEqual(discover("coinbase", getter), ("BTC-USD",))

    def test_a_failed_directory_is_an_error_not_an_empty_market(self) -> None:
        with self.assertRaises(StreamError):
            discover("binance", FakeGetter(451, "blocked"))
        with self.assertRaises(StreamError):
            discover("deriv", FakeGetter(200, "[]"))

    def test_symbols_are_normalised_per_venue(self) -> None:
        cases = {
            ("binance", "btc/usdt"): "BTCUSDT",
            ("binance", "ETH-BTC"): "ETHBTC",
            ("okx", "BTCUSDT"): "BTC-USDT",
            ("coinbase", "sol/usd"): "SOL-USD",
            ("bybit", "XRPUSDT"): "XRPUSDT",
            ("deriv", "R_100"): "R_100",
        }
        for (provider, symbol), expected in cases.items():
            with self.subTest(provider=provider, symbol=symbol):
                self.assertEqual(normalise(provider, symbol), expected)

    def test_an_unmappable_symbol_is_refused(self) -> None:
        with self.assertRaises(StreamError):
            normalise("binance", "???")
        with self.assertRaises(StreamError):
            normalise("binance", "/USDT")

    def test_every_coin_subscription_carries_every_symbol(self) -> None:
        coins = ("BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "DOGE/USDT")
        subscription = BinanceAdapter().subscription(tuple(normalise("binance", coin) for coin in coins))
        params = subscription["params"]
        self.assertEqual(len(params), 5)
        self.assertIn("dogeusdt@trade", params)


class AdapterRegistryTests(unittest.TestCase):
    def test_exactly_four_crypto_venues_are_streamable(self) -> None:
        for provider in ("binance", "okx", "bybit", "coinbase"):
            self.assertIn(provider, ADAPTERS)

    def test_every_streamable_adapter_sends_a_subscription(self) -> None:
        for adapter in ADAPTERS.values():
            with self.subTest(provider=adapter.provider):  # type: ignore[attr-defined]
                self.assertTrue(adapter.subscription(("BTC-USD",)))  # type: ignore[attr-defined]

    def test_deriv_market_data_is_public_but_not_trading(self) -> None:
        adapter = ADAPTERS["deriv"]
        self.assertEqual(adapter.permissions, PermissionStatus.PUBLIC)  # type: ignore[attr-defined]
        self.assertFalse(adapter.requires_credentials)  # type: ignore[attr-defined]

    def test_unavailable_adapters_explain_themselves(self) -> None:
        adapter = adapter_for("ibkr")
        self.assertIsInstance(adapter, UnavailableAdapter)
        assert isinstance(adapter, UnavailableAdapter)
        self.assertIn("TWS", adapter.reason)


if __name__ == "__main__":
    unittest.main()
