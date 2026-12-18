"""Coinbase public adapter: parsing, transport, stream, storage.

The HTTP and WebSocket tests run against local servers rather than mocks, so the
real urllib/websockets code paths execute. Live-provider evidence is recorded
separately in docs/integrations/COINBASE.md; these tests must pass offline.
"""

import asyncio
import json
import threading
import time
import unittest
import urllib.parse
from collections.abc import Callable
from datetime import UTC, datetime
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import support  # noqa: F401  (must be imported before app modules)
from websockets.asyncio.server import serve

from app.data import datasets
from app.enums import ConnectionState
from app.integrations.coinbase import (
    CoinbaseAPIError,
    CoinbaseAdapter,
    CoinbaseDataError,
    CoinbasePublicClient,
    CoinbaseStreamError,
    CoinbaseTickerStream,
    parse_candles,
    normalise_product_id,
    normalise_timestamp,
)
from app.markets.crypto_division import CoinbaseMarketDataAdapter
from app.markets.registry import build_default_registry
from app.enums import MarketDivision
from app.research.datafeed import CoinbaseSeriesSource, DataUnavailable, SeriesRequest, source_for
from app.research.series import Candle, CandleSeries, PriceSeries, SeriesError

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

Responder = Callable[[str, dict[str, list[str]]], tuple[int, dict[str, str], bytes]]


class LocalServer:
    """A threaded HTTP server that serves a route table supplied by a test."""

    def __init__(self, responder: Responder) -> None:
        self.calls: list[tuple[str, dict[str, list[str]]]] = []
        self._responder = responder
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                query = urllib.parse.parse_qs(parsed.query)
                outer.calls.append((parsed.path, query))
                status, headers, body = outer._responder(parsed.path, query)
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_: object) -> None:
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> "LocalServer":
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    @property
    def base_url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"


def json_responder(routes: dict[str, Any], *, fail_first: int = 0, status: int = 500) -> Responder:
    """Serve ``routes``; optionally fail the first N requests with ``status``."""

    state = {"failures": fail_first}

    def respond(path: str, query: dict[str, list[str]]) -> tuple[int, dict[str, str], bytes]:
        if state["failures"] > 0:
            state["failures"] -= 1
            return status, {"Content-Type": "application/json"}, b'{"message":"try later"}'
        if path not in routes:
            return 404, {"Content-Type": "application/json"}, b'{"message":"not found"}'
        payload = routes[path]
        if callable(payload):
            payload = payload(query)
        return 200, {"Content-Type": "application/json"}, json.dumps(payload).encode()

    return respond


def candle_rows(start: float, end: float, granularity: int) -> list[list[float]]:
    """Deterministic candles for a window, newest first like Coinbase."""

    rows: list[list[float]] = []
    stamp = int(start)
    index = 0
    while stamp < int(end):
        open_ = 100.0 + index
        rows.append([stamp, open_ - 1.0, open_ + 1.0, open_, open_ + 0.5, 10.0 + index])
        stamp += granularity
        index += 1
    rows.reverse()
    return rows


def candles_responder(granularity: int = 60, provider_now: int = 1797315960) -> Responder:
    def respond(path: str, query: dict[str, list[str]]) -> tuple[int, dict[str, str], bytes]:
        if path == "/time":
            payload = {"iso": datetime.fromtimestamp(provider_now, tz=UTC).isoformat(), "epoch": provider_now}
            return 200, {"Content-Type": "application/json"}, json.dumps(payload).encode()
        start = datetime.fromisoformat(query["start"][0]).timestamp()
        end = datetime.fromisoformat(query["end"][0]).timestamp()
        rows = candle_rows(start, end, granularity)[:300]
        return 200, {"Content-Type": "application/json"}, json.dumps(rows).encode()

    return respond


class NormalisationTests(unittest.TestCase):
    def test_product_ids_are_normalised(self) -> None:
        self.assertEqual(normalise_product_id("btc/usd"), "BTC-USD")
        self.assertEqual(normalise_product_id("btcusd"), "BTC-USD")
        self.assertEqual(normalise_product_id(" btc_usd "), "BTC-USD")
        self.assertEqual(normalise_product_id("ETH-BTC"), "ETH-BTC")
        self.assertEqual(normalise_product_id("solusdt"), "SOL-USDT")

    def test_unrecognised_symbol_is_upper_cased_not_invented(self) -> None:
        self.assertEqual(normalise_product_id("weird"), "WEIRD")

    def test_timestamps_accept_epoch_and_iso(self) -> None:
        self.assertEqual(normalise_timestamp(1797315960), 1797315960.0)
        self.assertEqual(normalise_timestamp("1797315960"), 1797315960.0)
        iso = normalise_timestamp("2026-12-15T06:26:56.909885Z")
        self.assertAlmostEqual(iso, 1797316016.909885, places=6)
        offset = normalise_timestamp("2026-12-15T09:26:56.909885+03:00")
        self.assertAlmostEqual(offset, iso, places=6)

    def test_unrecognised_timestamp_raises_instead_of_using_now(self) -> None:
        with self.assertRaises(CoinbaseDataError):
            normalise_timestamp("yesterday")
        with self.assertRaises(CoinbaseDataError):
            normalise_timestamp(None)


class ParsingTests(unittest.TestCase):
    def test_candles_are_ordered_oldest_first(self) -> None:
        page = parse_candles("BTC-USD", candle_rows(0, 600, 60), 60)

        self.assertEqual(len(page.candles), 10)
        self.assertEqual([candle.start for candle in page.candles], sorted(c.start for c in page.candles))
        self.assertEqual(page.candles[0].provider_timestamp, 0)
        self.assertTrue(page.quality()["passed"])

    def test_exact_duplicates_are_counted_and_collapsed(self) -> None:
        rows = candle_rows(0, 120, 60)
        page = parse_candles("BTC-USD", rows + [rows[0]], 60)

        self.assertEqual(page.duplicates, 1)
        self.assertEqual(len(page.candles), 2)
        self.assertFalse(page.quality()["passed"])

    def test_conflicting_duplicate_is_rejected_not_resolved(self) -> None:
        rows = candle_rows(0, 120, 60)
        conflicting = [rows[0][0], 1.0, 2.0, 1.5, 1.9, 3.0]
        page = parse_candles("BTC-USD", rows + [conflicting], 60)

        self.assertEqual(len(page.rejected), 1)
        self.assertIn("conflicting duplicate", page.rejected[0])

    def test_malformed_rows_are_rejected(self) -> None:
        rows = [
            [0, 1.0, 2.0],
            [60, "x", 2.0, 1.5, 1.9, 3.0],
            [120, 0.0, 2.0, 1.5, 1.9, 3.0],
            [180, 3.0, 2.0, 1.5, 1.9, 3.0],
        ]
        page = parse_candles("BTC-USD", rows, 60)

        self.assertEqual(len(page.candles), 0)
        self.assertEqual(len(page.rejected), 4)
        self.assertTrue(any("6 fields" in issue for issue in page.rejected))
        self.assertTrue(any("non-positive" in issue for issue in page.rejected))
        self.assertTrue(any("OHLC ordering" in issue for issue in page.rejected))

    def test_gaps_are_reported_and_never_filled(self) -> None:
        rows = candle_rows(0, 180, 60) + candle_rows(600, 720, 60)
        page = parse_candles("BTC-USD", rows, 60)

        gaps = page.gaps()
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0].missing, 7)
        self.assertEqual(page.quality()["missing_bars"], 7)
        self.assertEqual(len(page.candles), 5)


class CandleSeriesTests(unittest.TestCase):
    def _series(self, candles: list[Candle]) -> CandleSeries:
        return CandleSeries(
            symbol="BTC-USD",
            division="crypto",
            source="coinbase.candles",
            timeframe="1m",
            interval_seconds=60.0,
            candles=tuple(candles),
        )

    def _candles(self, count: int = 40, step: float = 60.0) -> list[Candle]:
        return [
            Candle(start=index * step, open=100.0, high=101.0, low=99.0, close=100.5, volume=1.0)
            for index in range(count)
        ]

    def test_valid_series_exposes_closes_and_timestamps(self) -> None:
        series = self._series(self._candles())

        self.assertEqual(len(series), 40)
        self.assertEqual(series.closes[0], 100.5)
        self.assertEqual(series.timestamps[1], 60.0)
        self.assertEqual(series.as_price_series().prices, series.closes)

    def test_ohlc_invariants_are_enforced(self) -> None:
        bad_high = [Candle(start=0.0, open=100.0, high=99.0, low=98.0, close=99.5, volume=1.0)]
        with self.assertRaises(SeriesError):
            self._series(bad_high + self._candles()[1:])

    def test_ordering_is_enforced(self) -> None:
        candles = self._candles()
        swapped = [candles[1], candles[0]] + candles[2:]
        with self.assertRaises(SeriesError):
            self._series(swapped)

    def test_missing_windows_are_detected(self) -> None:
        candles = self._candles(40)
        del candles[5]
        series = self._series(candles)

        self.assertEqual(series.gaps(), (5,))


class ClientTransportTests(unittest.TestCase):
    def test_successful_get_returns_json(self) -> None:
        with LocalServer(json_responder({"/products": [{"id": "BTC-USD"}]})) as server:
            client = CoinbasePublicClient(server.base_url, min_interval=0)
            products = asyncio.run(client.products())

        self.assertEqual(products, [{"id": "BTC-USD"}])

    def test_404_is_not_retried(self) -> None:
        with LocalServer(json_responder({})) as server:
            client = CoinbasePublicClient(server.base_url, min_interval=0)
            with self.assertRaises(CoinbaseAPIError) as caught:
                asyncio.run(client.product("NOPE-USD"))

        self.assertEqual(caught.exception.status, 404)
        self.assertFalse(caught.exception.retryable)
        self.assertEqual(len(server.calls), 1)

    def test_transient_failure_is_retried_then_succeeds(self) -> None:
        responder = json_responder({"/time": {"iso": "x", "epoch": 1797315960}}, fail_first=2)
        with LocalServer(responder) as server:
            client = CoinbasePublicClient(server.base_url, attempts=3, backoff=0, min_interval=0)
            payload = asyncio.run(client.server_time())

        self.assertEqual(payload["epoch"], 1797315960)
        self.assertEqual(len(server.calls), 3)

    def test_retries_are_bounded(self) -> None:
        responder = json_responder({"/time": {"epoch": 1}}, fail_first=10)
        with LocalServer(responder) as server:
            client = CoinbasePublicClient(server.base_url, attempts=2, backoff=0, min_interval=0)
            with self.assertRaises(CoinbaseAPIError) as caught:
                asyncio.run(client.server_time())

        self.assertEqual(caught.exception.status, 500)
        self.assertTrue(caught.exception.retryable)
        self.assertEqual(len(server.calls), 2)

    def test_timeout_is_reported_as_retryable(self) -> None:
        def slow(path: str, query: dict[str, list[str]]) -> tuple[int, dict[str, str], bytes]:
            time.sleep(0.4)
            return 200, {}, b"{}"

        with LocalServer(slow) as server:
            client = CoinbasePublicClient(server.base_url, timeout=0.1, attempts=2, backoff=0, min_interval=0)
            with self.assertRaises(CoinbaseAPIError) as caught:
                asyncio.run(client.server_time())

        self.assertTrue(caught.exception.retryable)
        self.assertIn("could not reach", str(caught.exception))

    def test_non_http_base_url_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            CoinbasePublicClient("file:///etc/passwd")
        with self.assertRaises(ValueError):
            CoinbasePublicClient("ftp://example.com")

    def test_unreachable_host_is_reported(self) -> None:
        client = CoinbasePublicClient("http://127.0.0.1:9", timeout=0.2, attempts=1, min_interval=0)
        with self.assertRaises(CoinbaseAPIError):
            asyncio.run(client.server_time())

    def test_candle_window_is_clamped_to_provider_clock(self) -> None:
        provider_now = 1797315960
        with LocalServer(candles_responder()) as server:
            client = CoinbasePublicClient(server.base_url, min_interval=0)
            page = asyncio.run(client.candles_window("BTC-USD", timeframe="1m", count=10))

        self.assertEqual(len(page.candles), 10)
        self.assertLessEqual(page.candles[-1].start, provider_now)
        path, query = next(call for call in server.calls if call[0].endswith("/candles"))
        self.assertEqual(path, "/products/BTC-USD/candles")
        self.assertEqual(query["granularity"], ["60"])
        self.assertEqual(datetime.fromisoformat(query["end"][0]).timestamp(), provider_now)

    def test_window_larger_than_the_page_limit_is_paged(self) -> None:
        with LocalServer(candles_responder()) as server:
            client = CoinbasePublicClient(server.base_url, min_interval=0)
            page = asyncio.run(client.candles_window("BTC-USD", timeframe="1m", count=400))

        self.assertEqual(len(page.candles), 400)
        candle_calls = [call for call in server.calls if call[0].endswith("/candles")]
        self.assertEqual(len(candle_calls), 2)
        starts = [candle.start for candle in page.candles]
        self.assertEqual(starts, sorted(set(starts)))
        self.assertEqual(page.gaps(), ())

    def test_unsupported_granularity_is_refused_before_a_request(self) -> None:
        client = CoinbasePublicClient("http://127.0.0.1:9", min_interval=0)
        with self.assertRaises(CoinbaseDataError):
            asyncio.run(client.candles("BTC-USD", granularity=45))


class AdapterHealthTests(unittest.TestCase):
    def test_connected_probe_reports_products_and_clock_offset(self) -> None:
        routes = {
            "/time": {"iso": "2026-12-15T06:26:49.356Z", "epoch": 1797316009.356},
            "/products": [
                {"id": "BTC-USD", "status": "online", "trading_disabled": False},
                {"id": "OLD-USD", "status": "delisted", "trading_disabled": True},
            ],
        }
        with LocalServer(json_responder(routes)) as server:
            health = asyncio.run(
                CoinbaseAdapter(CoinbasePublicClient(server.base_url, min_interval=0)).health()
            )

        self.assertEqual(health.state, ConnectionState.CONNECTED)
        self.assertFalse(health.authenticated)
        self.assertEqual(health.permissions, ("public_market_data",))
        self.assertEqual(health.detail["products"], 2)
        self.assertEqual(health.detail["online_products"], 1)
        self.assertIn("clock_offset_seconds", health.detail)

    def test_failed_probe_reports_disconnected_with_the_provider_error(self) -> None:
        with LocalServer(json_responder({})) as server:
            health = asyncio.run(
                CoinbaseAdapter(CoinbasePublicClient(server.base_url, min_interval=0)).health()
            )

        self.assertEqual(health.state, ConnectionState.DISCONNECTED)
        self.assertIsNotNone(health.last_error)
        self.assertIn("404", health.last_error or "")

    def test_descriptor_never_claims_execution(self) -> None:
        descriptor = CoinbaseAdapter().descriptor()

        self.assertEqual(descriptor.kind, "market_data")
        self.assertEqual(descriptor.capabilities["order_execution"].value, "unavailable")
        self.assertEqual(descriptor.capabilities["private_account"].value, "unavailable")
        self.assertEqual(descriptor.credential_requirements, ())
        self.assertTrue(descriptor.probe_supported)


class DivisionAdapterTests(unittest.TestCase):
    def test_discovery_maps_products_onto_the_crypto_division(self) -> None:
        routes = {
            "/products": [
                {"id": "BTC-USD", "status": "online", "display_name": "BTC/USD", "quote_currency": "USD"},
                {"id": "OLD-USD", "status": "delisted", "display_name": "OLD/USD", "quote_currency": "USD"},
            ]
        }
        with LocalServer(json_responder(routes)) as server:
            adapter = CoinbaseMarketDataAdapter(CoinbasePublicClient(server.base_url, min_interval=0))
            instruments = asyncio.run(adapter.discover())

        self.assertEqual([item.symbol for item in instruments], ["BTC-USD", "OLD-USD"])
        self.assertTrue(all(item.division is MarketDivision.CRYPTO for item in instruments))
        self.assertTrue(instruments[0].exchange_is_open)
        self.assertFalse(instruments[1].exchange_is_open)

    def test_ticks_come_from_trades_oldest_first(self) -> None:
        routes = {
            "/products/BTC-USD/trades": [
                {"trade_id": 2, "price": "101.5", "time": "2026-12-15T06:26:57Z", "side": "buy"},
                {"trade_id": 1, "price": "101.0", "time": "2026-12-15T06:26:56Z", "side": "sell"},
            ]
        }
        with LocalServer(json_responder(routes)) as server:
            adapter = CoinbaseMarketDataAdapter(CoinbasePublicClient(server.base_url, min_interval=0))
            frame = asyncio.run(adapter.fetch_ticks("btc-usd", 2))

        self.assertEqual(frame.quality.usable, True)
        self.assertEqual([float(tick.price) for tick in frame.ticks], [101.0, 101.5])
        self.assertLess(frame.ticks[0].timestamp, frame.ticks[1].timestamp)

    def test_no_trades_reports_unusable_data(self) -> None:
        with LocalServer(json_responder({"/products/BTC-USD/trades": []})) as server:
            adapter = CoinbaseMarketDataAdapter(CoinbasePublicClient(server.base_url, min_interval=0))
            frame = asyncio.run(adapter.fetch_ticks("BTC-USD", 10))

        self.assertFalse(frame.quality.usable)
        self.assertEqual(frame.ticks, ())
        self.assertIn("no trades", frame.quality.reason)

    def test_registry_reports_crypto_without_execution(self) -> None:
        bundle = build_default_registry().get(MarketDivision.CRYPTO)

        assert bundle is not None
        report = bundle.capability_report()
        self.assertEqual(report["components"]["market_data"], "coinbase")
        self.assertIsNone(report["components"]["execution"])
        self.assertFalse(report["execution_available"])


class StreamTests(unittest.TestCase):
    """The stream is driven against a local WebSocket server."""

    def _run(self, coroutine_fn: Callable[[], Any]) -> Any:
        return asyncio.run(coroutine_fn())

    def test_ticker_messages_are_normalised_and_heartbeats_counted(self) -> None:
        async def scenario() -> dict[str, object]:
            async def handler(websocket: Any) -> None:
                await websocket.recv()
                await websocket.send(json.dumps({"type": "subscriptions", "channels": [{"name": "ticker"}]}))
                await websocket.send(json.dumps({"type": "heartbeat", "product_id": "BTC-USD"}))
                await websocket.send(
                    json.dumps(
                        {
                            "type": "ticker",
                            "product_id": "BTC-USD",
                            "price": "44073.57",
                            "best_bid": "44073.56",
                            "best_ask": "44073.58",
                            "time": "2026-12-15T06:26:56.909885Z",
                            "sequence": 141932269833,
                        }
                    )
                )
                await websocket.send(
                    json.dumps(
                        {
                            "type": "ticker",
                            "product_id": "ETH-USD",
                            "price": "1200.00",
                            "time": "2026-12-15T06:26:57Z",
                        }
                    )
                )
                await websocket.wait_closed()

            async with serve(handler, "127.0.0.1", 0) as server:
                port = server.sockets[0].getsockname()[1]
                stream = CoinbaseTickerStream(["btc-usd"], url=f"ws://127.0.0.1:{port}", stale_after=5)
                updates = []
                async for update in stream.stream():
                    updates.append(update)
                    break
                return {"updates": updates, "stats": stream.stats.as_dict()}

        result = self._run(scenario)
        updates = result["updates"]
        stats = result["stats"]
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0].product_id, "BTC-USD")
        self.assertEqual(updates[0].price, 44073.57)
        self.assertEqual(updates[0].sequence, 141932269833)
        self.assertAlmostEqual(updates[0].time, 1797316016.909885, places=5)
        self.assertEqual(stats["heartbeats"], 1)
        self.assertEqual(stats["reconnects"], 0)

    def test_closed_connection_reconnects_and_keeps_streaming(self) -> None:
        async def scenario() -> dict[str, object]:
            connections = {"count": 0}

            async def handler(websocket: Any) -> None:
                connections["count"] += 1
                await websocket.recv()
                await websocket.send(json.dumps({"type": "subscriptions"}))
                await websocket.send(
                    json.dumps(
                        {
                            "type": "ticker",
                            "product_id": "BTC-USD",
                            "price": str(100 + connections["count"]),
                            "time": "2026-12-15T06:26:56Z",
                        }
                    )
                )
                await websocket.close()

            async with serve(handler, "127.0.0.1", 0) as server:
                port = server.sockets[0].getsockname()[1]
                stream = CoinbaseTickerStream(
                    ["BTC-USD"], url=f"ws://127.0.0.1:{port}", backoff=0, max_reconnects=5, stale_after=5
                )
                prices = []
                async for update in stream.stream():
                    prices.append(update.price)
                    if len(prices) == 2:
                        break
                return {"prices": prices, "stats": stream.stats.as_dict()}

        result = self._run(scenario)
        self.assertEqual(result["prices"], [101.0, 102.0])
        self.assertGreaterEqual(result["stats"]["reconnects"], 1)

    def test_silent_feed_triggers_a_stale_reconnect(self) -> None:
        async def scenario() -> dict[str, object]:
            async def handler(websocket: Any) -> None:
                await websocket.recv()
                await websocket.send(json.dumps({"type": "subscriptions"}))
                await asyncio.sleep(1.5)

            async with serve(handler, "127.0.0.1", 0) as server:
                port = server.sockets[0].getsockname()[1]
                stream = CoinbaseTickerStream(
                    ["BTC-USD"], url=f"ws://127.0.0.1:{port}", stale_after=0.2, backoff=0, max_reconnects=1
                )
                with self.assertRaises(CoinbaseStreamError):
                    async for _ in stream.stream():
                        pass
                return stream.stats.as_dict()

        stats = self._run(scenario)
        self.assertGreaterEqual(stats["stale_reconnects"], 1)

    def test_repeated_failures_raise_instead_of_spinning(self) -> None:
        async def scenario() -> CoinbaseTickerStream:
            async def handler(websocket: Any) -> None:
                await websocket.recv()
                await websocket.close()

            async with serve(handler, "127.0.0.1", 0) as server:
                port = server.sockets[0].getsockname()[1]
                stream = CoinbaseTickerStream(
                    ["BTC-USD"], url=f"ws://127.0.0.1:{port}", backoff=0, max_reconnects=1, stale_after=0.2
                )
                with self.assertRaises(CoinbaseStreamError):
                    async for _ in stream.stream():
                        pass
                return stream

        stream = self._run(scenario)
        self.assertGreater(stream.stats.reconnects, 1)

    def test_empty_product_list_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            CoinbaseTickerStream([])


class SeriesSourceTests(unittest.TestCase):
    def test_fetch_candles_returns_a_validated_series(self) -> None:
        with LocalServer(candles_responder()) as server:
            source = CoinbaseSeriesSource(CoinbasePublicClient(server.base_url, min_interval=0))
            series = asyncio.run(
                source.fetch_candles(SeriesRequest(division="crypto", symbol="btcusd", count=40))
            )

        self.assertEqual(series.symbol, "BTC-USD")
        self.assertEqual(series.timeframe, "1m")
        self.assertEqual(series.interval_seconds, 60.0)
        self.assertEqual(len(series), 40)
        self.assertEqual(series.gaps(), ())

    def test_fetch_returns_the_close_only_view(self) -> None:
        with LocalServer(candles_responder()) as server:
            source = CoinbaseSeriesSource(CoinbasePublicClient(server.base_url, min_interval=0))
            series = asyncio.run(source.fetch(SeriesRequest(division="crypto", symbol="BTC-USD", count=40)))

        self.assertIsInstance(series, PriceSeries)
        self.assertEqual(len(series), 40)

    def test_wrong_division_is_refused(self) -> None:
        source = CoinbaseSeriesSource(CoinbasePublicClient("http://127.0.0.1:9", min_interval=0))
        with self.assertRaises(DataUnavailable):
            asyncio.run(source.fetch(SeriesRequest(division="forex", symbol="EURUSD", count=40)))

    def test_unsupported_timeframe_is_refused(self) -> None:
        source = CoinbaseSeriesSource(CoinbasePublicClient("http://127.0.0.1:9", min_interval=0))
        with self.assertRaises(DataUnavailable) as caught:
            asyncio.run(
                source.fetch(SeriesRequest(division="crypto", symbol="BTC-USD", count=40, timeframe="7m"))
            )

        self.assertIn("1m", str(caught.exception))

    def test_provider_failure_becomes_data_unavailable(self) -> None:
        with LocalServer(json_responder({})) as server:
            source = CoinbaseSeriesSource(CoinbasePublicClient(server.base_url, min_interval=0, attempts=1))
            with self.assertRaises(DataUnavailable) as caught:
                asyncio.run(source.fetch(SeriesRequest(division="crypto", symbol="BTC-USD", count=40)))

        self.assertIn("Coinbase rejected", str(caught.exception))

    def test_source_for_wires_crypto_and_leaves_forex_unavailable(self) -> None:
        self.assertIsInstance(source_for("crypto"), CoinbaseSeriesSource)
        with self.assertRaises(DataUnavailable):
            source_for("forex")


class DatasetStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def _candle_series(self, count: int = 40, bump_high: float = 0.0) -> CandleSeries:
        candles = tuple(
            Candle(
                start=1_700_000_000.0 + index * 60,
                open=100.0 + index,
                high=101.0 + index + (bump_high if index == 0 else 0.0),
                low=99.0 + index,
                close=100.5 + index,
                volume=1.0 + index,
                provider_timestamp=1_700_000_000 + index * 60,
            )
            for index in range(count)
        )
        return CandleSeries(
            symbol="BTC-USD",
            division="crypto",
            source="coinbase.candles",
            timeframe="1m",
            interval_seconds=60.0,
            candles=candles,
        )

    def test_ohlcv_is_stored_and_round_trips(self) -> None:
        candles = self._candle_series()
        with support.SessionLocal() as session:
            row, created = datasets.ingest(
                session,
                candles.as_price_series(),
                candles=candles,
                description="unit",
            )

            self.assertTrue(created)
            self.assertEqual(row.status, "verified")
            stored = datasets.version_candles(row)
            assert stored is not None
            self.assertEqual(stored.timeframe, "1m")
            self.assertEqual(len(stored), 40)
            self.assertEqual(stored.candles[0].high, candles.candles[0].high)
            self.assertEqual(stored.candles[0].provider_timestamp, candles.candles[0].provider_timestamp)
            self.assertEqual(row.payload["timeframe"], "1m")

    def test_identical_content_is_deduplicated(self) -> None:
        candles = self._candle_series()
        with support.SessionLocal() as session:
            first, created = datasets.ingest(session, candles.as_price_series(), candles=candles)
            second, created_again = datasets.ingest(session, candles.as_price_series(), candles=candles)

        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(first.content_hash, second.content_hash)

    def test_a_changed_high_changes_the_hash(self) -> None:
        base = self._candle_series()
        altered = self._candle_series(bump_high=5.0)
        with support.SessionLocal() as session:
            first, _ = datasets.ingest(session, base.as_price_series(), candles=base)
            second, created = datasets.ingest(session, altered.as_price_series(), candles=altered)

        self.assertTrue(created)
        self.assertNotEqual(first.content_hash, second.content_hash)
        self.assertEqual(second.version, 2)

    def test_mismatched_candles_are_rejected(self) -> None:
        candles = self._candle_series()
        other = PriceSeries(
            symbol="BTC-USD",
            division="crypto",
            source="coinbase.candles",
            prices=tuple(price + 1 for price in candles.closes),
            timestamps=candles.timestamps,
        )
        with support.SessionLocal() as session, self.assertRaises(datasets.DatasetRejected):
            datasets.ingest(session, other, candles=candles)

    def test_close_only_ingest_still_works(self) -> None:
        candles = self._candle_series()
        with support.SessionLocal() as session:
            row, created = datasets.ingest(session, candles.as_price_series(), timeframe="1m")

        self.assertTrue(created)
        self.assertIsNone(datasets.version_candles(row))


if __name__ == "__main__":
    unittest.main()


class HandlerIntegrationTests(unittest.TestCase):
    """The worker paths: probe a provider, then backfill through it."""

    def setUp(self) -> None:
        support.fresh_database()

    def _job(self, name: str, kind: str, payload: dict[str, object]):
        from app.workers import runtime

        with support.SessionLocal() as session:
            job = runtime.enqueue(session, name=name, kind=kind, payload=payload, now=NOW)
            session.commit()
            session.refresh(job)
            return job

    def test_provider_check_records_coinbase_connected(self) -> None:
        from app.integrations import connectivity
        from app.integrations.registry import IntegrationRegistry
        from app.workers import handlers

        routes = {
            "/time": {"iso": "2026-12-15T06:26:49.356Z", "epoch": 1797316009.356},
            "/products": [{"id": "BTC-USD", "status": "online"}],
        }
        with LocalServer(json_responder(routes)) as server:
            adapter = CoinbaseAdapter(CoinbasePublicClient(server.base_url, min_interval=0))
            job = self._job("provider.check:coinbase", "ops.provider_check", {"provider": "coinbase"})
            registry = IntegrationRegistry({"coinbase": adapter})
            with patch.object(handlers, "integration_registry", registry), support.SessionLocal() as session:
                result = asyncio.run(handlers.ProviderCheckHandler().run(session, job, dict(job.payload)))
                observed = connectivity.latest(session, "coinbase")

        self.assertEqual(result.status, "succeeded")
        assert observed is not None
        self.assertEqual(observed.state, "connected")
        self.assertTrue(observed.as_dict()["retry_allowed"])

    def test_provider_check_records_the_failure_and_opens_one_incident(self) -> None:
        from app.integrations import connectivity
        from app.integrations.registry import IntegrationRegistry
        from app.models import Incident
        from app.workers import handlers

        with LocalServer(json_responder({})) as server:
            adapter = CoinbaseAdapter(CoinbasePublicClient(server.base_url, min_interval=0, attempts=1))
            job = self._job("provider.check:coinbase", "ops.provider_check", {"provider": "coinbase"})
            registry = IntegrationRegistry({"coinbase": adapter})
            with patch.object(handlers, "integration_registry", registry), support.SessionLocal() as session:
                result = asyncio.run(handlers.ProviderCheckHandler().run(session, job, dict(job.payload)))
                observed = connectivity.latest(session, "coinbase")
                incidents = session.query(Incident).filter(Incident.key == "provider:coinbase:unreachable")

                self.assertEqual(result.status, "succeeded")
                assert observed is not None
                self.assertEqual(observed.state, "disconnected")
                self.assertIn("404", observed.error or "")
                self.assertEqual(incidents.count(), 1)

    def test_backfill_stores_ohlcv_with_provenance(self) -> None:
        from app.workers import handlers

        with LocalServer(candles_responder()) as server:
            source = CoinbaseSeriesSource(CoinbasePublicClient(server.base_url, min_interval=0))
            job = self._job(
                "data.backfill:crypto:BTC-USD",
                "data.backfill",
                {"division": "crypto", "symbol": "BTC-USD", "count": 40, "timeframe": "1m"},
            )
            with (
                patch.object(handlers, "source_for", lambda division: source),
                support.SessionLocal() as session,
            ):
                result = asyncio.run(handlers.DataBackfillHandler().run(session, job, dict(job.payload)))
                row = datasets.latest_version(session, "crypto", "BTC-USD", "1m")

        self.assertEqual(result.status, "succeeded", result.detail)
        self.assertEqual(result.detail["bars"], 40)
        self.assertEqual(result.detail["status"], "verified")
        assert row is not None
        self.assertEqual(len(row.content_hash), 64)
        self.assertEqual(row.lineage["source"], "coinbase.candles")
        self.assertEqual(row.lineage["request"]["timeframe"], "1m")
        candles = datasets.version_candles(row)
        assert candles is not None
        self.assertEqual(len(candles), 40)
        self.assertEqual(candles.gaps(), ())

    def test_backfill_failure_records_coinbase_unreachable(self) -> None:
        from app.integrations import connectivity
        from app.workers import handlers

        with LocalServer(json_responder({})) as server:
            source = CoinbaseSeriesSource(CoinbasePublicClient(server.base_url, min_interval=0, attempts=1))
            job = self._job(
                "data.backfill:crypto:ETH-USD",
                "data.backfill",
                {"division": "crypto", "symbol": "ETH-USD", "count": 40},
            )
            with (
                patch.object(handlers, "source_for", lambda division: source),
                support.SessionLocal() as session,
            ):
                result = asyncio.run(handlers.DataBackfillHandler().run(session, job, dict(job.payload)))
                observed = connectivity.latest(session, "coinbase")

        self.assertEqual(result.status, "skipped")
        self.assertIn("Coinbase rejected", str(result.detail["reason"]))
        assert observed is not None
        self.assertEqual(observed.state, "disconnected")
