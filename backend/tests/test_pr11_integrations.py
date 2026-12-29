"""Defects from PR #11, reproduced first and then fixed.

Every test here would fail against the code that main carried before this port: a POST order retried after
a timeout, a Bybit clock read that turned an API error into a timestamp, open orders that hid failures as an
empty list, a float volume, and an HMAC comparison that raised on non-ASCII input.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import threading
import urllib.error
import urllib.request
from decimal import Decimal
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

import support  # noqa: F401  (must be imported before app modules)

from app import bybit, mt5_bridge, venue_http
from app.venue_http import SubmissionState, VenueHttpError

BRIDGE_PATH = Path(__file__).resolve().parents[2] / "integrations/mt5_bridge/bridge.py"


def run(coro: Any) -> Any:
    return asyncio.run(coro)


class TestVenueHttpSubmissionSafety:
    def test_a_timed_out_order_post_is_not_retried(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[str] = []

        def once(method: str, url: str, headers: dict, body: bytes | None, timeout: float) -> Any:
            calls.append(method)
            raise VenueHttpError(
                "unreachable: timed out", submission_state=SubmissionState.SUBMISSION_UNKNOWN
            )

        monkeypatch.setattr(venue_http, "_once", once)
        with pytest.raises(VenueHttpError) as caught:
            venue_http.request_json("POST", "https://venue/order", payload={"qty": "1"})
        assert calls == ["POST"], "an order POST must never be sent twice"
        assert caught.value.submission_state is SubmissionState.SUBMISSION_UNKNOWN
        assert caught.value.may_have_reached_venue is True

    def test_a_timed_out_read_is_retried_once(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[str] = []

        def once(method: str, url: str, headers: dict, body: bytes | None, timeout: float) -> Any:
            calls.append(method)
            if len(calls) == 1:
                raise VenueHttpError("unreachable: timed out")
            return {"ok": True}

        monkeypatch.setattr(venue_http, "_once", once)
        monkeypatch.setattr(venue_http.time, "sleep", lambda _: None)
        assert venue_http.request_json("GET", "https://venue/time") == {"ok": True}
        assert calls == ["GET", "GET"]

    def test_a_venue_rejection_is_distinct_from_an_unknown_submission(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def reject(method: str, url: str, headers: dict, body: bytes | None, timeout: float) -> Any:
            raise VenueHttpError("HTTP 400", status=400, submission_state=SubmissionState.REJECTED)

        monkeypatch.setattr(venue_http, "_once", reject)
        with pytest.raises(VenueHttpError) as caught:
            venue_http.request_json("POST", "https://venue/order", payload={})
        assert caught.value.submission_state is SubmissionState.REJECTED
        assert caught.value.may_have_reached_venue is False

    def test_an_explicit_idempotent_post_may_be_retried(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[int] = []

        def once(method: str, url: str, headers: dict, body: bytes | None, timeout: float) -> Any:
            calls.append(1)
            if len(calls) == 1:
                raise VenueHttpError("unreachable: timed out")
            return {"ok": True}

        monkeypatch.setattr(venue_http, "_once", once)
        monkeypatch.setattr(venue_http.time, "sleep", lambda _: None)
        assert venue_http.request_json("POST", "https://venue/cancel", payload={}, idempotent=True) == {
            "ok": True
        }
        assert len(calls) == 2


class TestBybitResponses:
    def test_a_good_clock_read_is_returned(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            bybit,
            "request_json",
            lambda *a, **k: {"retCode": 0, "result": {"timeSecond": "1", "timeNano": "2"}},
        )
        assert run(bybit.server_time("demo"))["timeSecond"] == "1"

    def test_an_api_error_is_not_a_timestamp(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            bybit, "request_json", lambda *a, **k: {"retCode": 10001, "retMsg": "params error", "result": {}}
        )
        with pytest.raises(bybit.BybitError):
            run(bybit.server_time("demo"))

    def test_a_null_result_is_refused(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(bybit, "request_json", lambda *a, **k: {"retCode": 0, "result": None})
        with pytest.raises(bybit.BybitResponseError):
            run(bybit.server_time("demo"))

    def test_a_result_without_a_timestamp_is_refused(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(bybit, "request_json", lambda *a, **k: {"retCode": 0, "result": {}})
        with pytest.raises(bybit.BybitResponseError):
            run(bybit.server_time("demo"))

    def test_a_missing_retcode_is_malformed_not_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(bybit, "request_json", lambda *a, **k: {"result": {"timeSecond": "1"}})
        with pytest.raises(bybit.BybitError):
            run(bybit.server_time("demo"))

    def test_a_null_order_list_is_an_empty_account_not_a_crash(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(bybit, "_signed", lambda *a, **k: {"list": None})
        result = run(bybit.open_orders(mode="demo"))
        assert result["orders"] == []
        assert result["complete"] is True

    def test_pagination_follows_the_cursor(self, monkeypatch: pytest.MonkeyPatch) -> None:
        pages = [
            {"list": [{"orderId": "1"}], "nextPageCursor": "c2"},
            {"list": [{"orderId": "2"}], "nextPageCursor": ""},
        ]

        def signed(mode: str, method: str, path: str, params: dict | None = None) -> dict:
            return pages.pop(0)

        monkeypatch.setattr(bybit, "_signed", signed)
        result = run(bybit.open_orders(mode="demo"))
        assert [order["order_id"] for order in result["orders"]] == ["1", "2"]
        assert result["complete"] is True
        assert result["pages"] == 2

    def test_a_repeated_cursor_stops_and_reports_incomplete(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            bybit, "_signed", lambda *a, **k: {"list": [{"orderId": "1"}], "nextPageCursor": "same"}
        )
        result = run(bybit.open_orders(mode="demo"))
        assert result["complete"] is False
        assert "repeated cursor" in result["error"]

    def test_a_later_page_failure_keeps_the_first_page_and_says_so(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        state = {"first": True}

        def signed(mode: str, method: str, path: str, params: dict | None = None) -> dict:
            if state["first"]:
                state["first"] = False
                return {"list": [{"orderId": "1"}], "nextPageCursor": "c2"}
            raise bybit.BybitError("retCode 10006: rate limited")

        monkeypatch.setattr(bybit, "_signed", signed)
        result = run(bybit.open_orders(mode="demo"))
        assert [order["order_id"] for order in result["orders"]] == ["1"]
        assert result["complete"] is False
        assert "rate limited" in result["error"]

    def test_the_page_limit_is_enforced(self, monkeypatch: pytest.MonkeyPatch) -> None:
        counter = {"n": 0}

        def unique_cursor(mode: str, method: str, path: str, params: dict | None = None) -> dict:
            counter["n"] += 1
            return {"list": [{"orderId": str(counter["n"])}], "nextPageCursor": f"c{counter['n']}"}

        monkeypatch.setattr(bybit, "_signed", unique_cursor)
        result = run(bybit.open_orders(mode="demo", max_pages=3))
        assert result["pages"] == 3
        assert result["complete"] is False
        assert "max_pages=3" in result["error"]

    def test_duplicate_ids_across_pages_are_dropped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        pages = [
            {"list": [{"orderId": "1"}], "nextPageCursor": "c2"},
            {"list": [{"orderId": "1"}, {"orderId": "2"}], "nextPageCursor": ""},
        ]
        monkeypatch.setattr(bybit, "_signed", lambda *a, **k: pages.pop(0))
        result = run(bybit.open_orders(mode="demo"))
        assert [order["order_id"] for order in result["orders"]] == ["1", "2"]

    def test_an_order_carries_a_client_order_id(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict = {}

        def signed(mode: str, method: str, path: str, params: dict | None = None) -> dict:
            captured.update(params or {})
            return {"orderId": "abc", "orderLinkId": params["orderLinkId"]}

        monkeypatch.setattr(bybit, "_signed", signed)
        result = run(bybit.place_market_order("BTCUSDT", "BUY", "50", "demo", order_link_id="mwasa-1"))
        assert captured["orderLinkId"] == "mwasa-1"
        assert captured["marketUnit"] == "quoteCoin"
        assert result["submission_state"] == "SUBMITTED"


class TestMt5DecimalSafety:
    @pytest.mark.parametrize(
        "value,expected",
        [
            ("1000.50", Decimal("1000.50")),
            (1000.5, Decimal("1000.5")),
            (0, Decimal("0")),
            (-5, Decimal("-5")),
            (Decimal("1e3"), Decimal("1E+3")),
        ],
    )
    def test_valid_money_parses_exactly(self, value: Any, expected: Decimal) -> None:
        assert mt5_bridge.money(value, "balance") == expected

    @pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity", "abc", "", None, True])
    def test_invalid_money_is_rejected(self, value: Any) -> None:
        with pytest.raises(mt5_bridge.Mt5DataError):
            mt5_bridge.money(value, "balance")

    @pytest.mark.parametrize("value", [0, "-1", "NaN", "Infinity"])
    def test_invalid_volume_is_rejected(self, value: Any) -> None:
        with pytest.raises(mt5_bridge.Mt5DataError):
            mt5_bridge.volume(value)

    def test_volume_crosses_the_wire_as_a_string(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict = {}

        def post(mode: str, action: str, payload: dict) -> dict:
            captured.update({"action": action, "payload": payload})
            return {"ok": True, "ticket": 7, "price": 1.1, "volume": payload["volume"]}

        monkeypatch.setattr(mt5_bridge, "_post", post)
        result = run(mt5_bridge.place_market_order("EURUSD", "buy", Decimal("0.30"), "demo"))
        assert captured["payload"]["volume"] == "0.30"
        assert not isinstance(captured["payload"]["volume"], float)
        assert result["volume"] == Decimal("0.30")

    def test_an_order_with_a_non_finite_volume_never_reaches_the_bridge(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def post(*args: Any, **kwargs: Any) -> dict:  # pragma: no cover - must not be called
            raise AssertionError("the bridge must not be contacted")

        monkeypatch.setattr(mt5_bridge, "_post", post)
        with pytest.raises(mt5_bridge.Mt5DataError):
            run(mt5_bridge.place_market_order("EURUSD", "BUY", Decimal("NaN")))

    def test_account_money_is_decimal(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            mt5_bridge,
            "_post",
            lambda *a, **k: {
                "ok": True,
                "login": 1,
                "server": "X",
                "balance": 1000.5,
                "equity": "1000.55",
                "currency": "USD",
            },
        )
        result = run(mt5_bridge.account("demo"))
        assert result["balance"] == Decimal("1000.5")
        assert isinstance(result["equity"], Decimal)


@pytest.fixture()
def bridge() -> Any:
    spec = importlib.util.spec_from_file_location("mt5_bridge_reference", BRIDGE_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestBridgeSignature:
    def test_a_valid_signature_matches(self, bridge: Any) -> None:
        assert bridge.signature_matches("ab" * 32, "ab" * 32) is True

    def test_an_ascii_mismatch_is_false(self, bridge: Any) -> None:
        assert bridge.signature_matches("ab" * 32, "cd" * 32) is False

    def test_non_ascii_does_not_raise(self, bridge: Any) -> None:
        assert bridge.signature_matches("ab" * 32, "sïgnature") is False

    def test_missing_or_empty_is_false(self, bridge: Any) -> None:
        assert bridge.signature_matches("ab" * 32, None) is False
        assert bridge.signature_matches("ab" * 32, "") is False

    def test_requests_are_rejected_before_the_handler_runs(
        self, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(bridge, "SECRET", "s3cret")
        calls: list[str] = []
        monkeypatch.setattr(bridge, "dispatch", lambda action, payload: calls.append(action) or {"ok": True})
        server = ThreadingHTTPServer(("127.0.0.1", 0), bridge.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        body = json.dumps({"symbol": "EURUSD", "side": "BUY", "volume": "0.01"}).encode()

        def post(signature: str | None) -> int:
            headers = {"Content-Type": "application/json"}
            if signature is not None:
                headers["X-Bridge-Signature"] = signature
            request = urllib.request.Request(f"{base}/order", data=body, method="POST", headers=headers)
            try:
                with urllib.request.urlopen(request, timeout=5) as response:
                    return int(response.status)
            except urllib.error.HTTPError as error:
                return int(error.code)

        try:
            assert post(None) == 401
            assert post("") == 401
            assert post("nön-ascii") == 401
            assert post("deadbeef") == 401
            assert calls == [], "no unsigned request may reach the order handler"
            assert post(bridge.expected_signature(body)) == 200
            assert calls == ["order"]
        finally:
            server.shutdown()
            server.server_close()

    def test_a_missing_secret_refuses_everything(self, bridge: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(bridge, "SECRET", "")
        server = ThreadingHTTPServer(("127.0.0.1", 0), bridge.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        request = urllib.request.Request(f"{base}/account", data=b"{}", method="POST")
        try:
            with pytest.raises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(request, timeout=5)
            assert caught.value.code == 503
        finally:
            server.shutdown()
            server.server_close()
