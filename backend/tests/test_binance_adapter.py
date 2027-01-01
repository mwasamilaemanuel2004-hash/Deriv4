"""Fake-server tests for the Binance adapter: signing, endpoints, and what each failure proves."""

from __future__ import annotations

import support  # noqa: F401  (must be imported before app modules)

import pytest

from app import binance
from app.execution.binance_adapter import BinanceAdapter
from app.execution.providers import binance as account_binance
from app.venue_http import SubmissionState, VenueHttpError


class FakeVenue:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[dict] = []

    def __call__(self, method, url, *, headers=None, payload=None, body_text=None, **kwargs):
        self.requests.append({"method": method, "url": url, "headers": headers or {}})
        answer = self.responses.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture()
def keys(monkeypatch):
    monkeypatch.setattr(binance, "_keys", lambda mode: ("key", "secret"))


def order(**overrides):
    values = {"client_order_id": "cid-1", "symbol": "btcusdt", "side": "buy", "quantity": "0.001"}
    values.update(overrides)
    return values


class TestAccountReads:
    def test_open_orders_uses_signed_account_endpoint(self, monkeypatch):
        venue = FakeVenue([{"symbol": "BTCUSDT", "status": "NEW", "origQty": "0.01"}])
        monkeypatch.setattr(account_binance, "request_json", venue)
        client = account_binance.BinanceAccountClient(api_key="key", api_secret="secret")

        rows = client.open_orders()

        assert rows[0]["symbol"] == "BTCUSDT"
        request = venue.requests[0]
        assert request["method"] == "GET"
        assert "/api/v3/openOrders?" in request["url"]
        assert "signature=" in request["url"]
        assert request["headers"]["X-MBX-APIKEY"] == "key"


class TestSubmission:
    def test_a_testnet_market_order_is_signed_and_tagged(self, monkeypatch, keys):
        venue = FakeVenue(
            {"orderId": 42, "clientOrderId": "cid-1", "status": "FILLED", "executedQty": "0.001"}
        )
        monkeypatch.setattr(binance, "request_json", venue)

        placed = BinanceAdapter("demo").submit(order())

        assert placed["order_id"] == "42"
        url = venue.requests[0]["url"]
        assert url.startswith("https://testnet.binance.vision/api/v3/order?")
        assert "newClientOrderId=cid-1" in url
        assert "signature=" in url
        assert venue.requests[0]["headers"]["X-MBX-APIKEY"] == "key"

    def test_an_api_error_code_is_a_rejection(self, monkeypatch, keys):
        monkeypatch.setattr(
            binance,
            "request_json",
            FakeVenue(VenueHttpError("bad", status=400, payload={"code": -1013, "msg": "MIN_NOTIONAL"})),
        )
        with pytest.raises(VenueHttpError) as caught:
            BinanceAdapter("demo").submit(order())
        assert caught.value.submission_state is SubmissionState.REJECTED
        assert "MIN_NOTIONAL" in str(caught.value)

    def test_a_timeout_stays_unknown(self, monkeypatch, keys):
        monkeypatch.setattr(
            binance,
            "request_json",
            FakeVenue(VenueHttpError("timeout", submission_state=SubmissionState.SUBMISSION_UNKNOWN)),
        )
        with pytest.raises(VenueHttpError) as caught:
            BinanceAdapter("demo").submit(order())
        assert caught.value.submission_state is SubmissionState.SUBMISSION_UNKNOWN

    def test_missing_keys_never_reach_the_network(self, monkeypatch):
        monkeypatch.setattr(binance, "_keys", lambda mode: ("", ""))
        with pytest.raises(VenueHttpError) as caught:
            BinanceAdapter("demo").submit(order())
        assert caught.value.submission_state is SubmissionState.NOT_SENT

    def test_a_5xx_without_a_code_is_not_a_rejection(self, monkeypatch, keys):
        monkeypatch.setattr(
            binance,
            "request_json",
            FakeVenue(
                VenueHttpError("gateway", status=502, submission_state=SubmissionState.SUBMISSION_UNKNOWN)
            ),
        )
        with pytest.raises(VenueHttpError) as caught:
            BinanceAdapter("demo").submit(order())
        assert caught.value.submission_state is SubmissionState.SUBMISSION_UNKNOWN


class TestLookup:
    def test_the_submitted_symbol_is_used_for_lookup(self, monkeypatch, keys):
        venue = FakeVenue(
            {"orderId": 42, "clientOrderId": "cid-1", "status": "FILLED", "executedQty": "0.001"},
            {
                "orderId": 42,
                "clientOrderId": "cid-1",
                "symbol": "BTCUSDT",
                "status": "FILLED",
                "origQty": "0.001",
                "executedQty": "0.001",
                "price": "0",
                "cummulativeQuoteQty": "65",
            },
        )
        monkeypatch.setattr(binance, "request_json", venue)
        adapter = BinanceAdapter("demo")
        adapter.submit(order())

        found = adapter.get_order("cid-1")

        assert found is not None and found["status"] == "FILLED"
        assert "origClientOrderId=cid-1" in venue.requests[1]["url"]
        assert "symbol=BTCUSDT" in venue.requests[1]["url"]

    def test_an_unknown_order_is_none(self, monkeypatch, keys):
        monkeypatch.setattr(
            binance,
            "request_json",
            FakeVenue(
                VenueHttpError("gone", status=400, payload={"code": -2013, "msg": "Order does not exist."})
            ),
        )
        adapter = BinanceAdapter("demo")
        adapter._symbols["cid-1"] = "BTCUSDT"
        assert adapter.get_order("cid-1") is None

    def test_a_lookup_without_a_known_symbol_is_not_absent(self, keys):
        with pytest.raises(VenueHttpError) as caught:
            BinanceAdapter("demo").get_order("never-submitted")
        assert caught.value.submission_state is SubmissionState.SUBMISSION_UNKNOWN

    def test_demo_and_live_use_different_hosts(self, monkeypatch, keys):
        demo, live = FakeVenue({"orderId": 1}), FakeVenue({"orderId": 2})
        monkeypatch.setattr(binance, "request_json", demo)
        BinanceAdapter("demo").submit(order())
        monkeypatch.setattr(binance, "request_json", live)
        BinanceAdapter("live").submit(order())
        assert demo.requests[0]["url"].startswith("https://testnet.binance.vision")
        assert live.requests[0]["url"].startswith("https://api.binance.com")

    def test_an_unknown_mode_is_refused(self):
        with pytest.raises(ValueError):
            BinanceAdapter("paper")
