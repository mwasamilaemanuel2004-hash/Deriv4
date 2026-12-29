"""Fake-server tests for the Bybit adapter: what it sends, and what it concludes from an answer."""

from __future__ import annotations

import support  # noqa: F401  (must be imported before app modules)

import pytest

from app import bybit
from app.execution.bybit_adapter import BybitAdapter
from app.venue_http import SubmissionState, VenueHttpError

DEMO = "https://api-demo.bybit.com"


class FakeVenue:
    """Records the requests the client would have sent and answers with canned JSON."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[dict] = []

    def __call__(self, method, url, *, headers=None, payload=None, body_text=None, **kwargs):
        self.requests.append({"method": method, "url": url, "body": body_text})
        answer = self.responses.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    @property
    def last_body(self) -> dict:
        import json

        return json.loads(self.requests[-1]["body"])


@pytest.fixture()
def keys(monkeypatch):
    monkeypatch.setattr(bybit, "_keys", lambda mode: ("key", "secret"))


def ok(result: dict) -> dict:
    return {"retCode": 0, "retMsg": "OK", "result": result}


class TestSubmission:
    def test_a_market_order_carries_its_client_id_and_base_quantity(self, monkeypatch, keys):
        venue = FakeVenue(ok({"orderId": "ord-1", "orderLinkId": "cid-1"}))
        monkeypatch.setattr(bybit, "request_json", venue)

        placed = BybitAdapter("demo").submit(
            {"client_order_id": "cid-1", "symbol": "btcusdt", "side": "buy", "quantity": "0.01"}
        )

        assert placed["order_id"] == "ord-1"
        assert venue.requests[0]["url"].startswith(DEMO)
        body = venue.last_body
        assert body["symbol"] == "BTCUSDT"
        assert body["side"] == "Buy"
        assert body["orderType"] == "Market"
        assert body["qty"] == "0.01"
        assert body["orderLinkId"] == "cid-1"

    def test_an_api_rejection_is_a_rejection_not_an_unknown(self, monkeypatch, keys):
        venue = FakeVenue({"retCode": 10001, "retMsg": "qty invalid", "result": {}})
        monkeypatch.setattr(bybit, "request_json", venue)

        with pytest.raises(VenueHttpError) as caught:
            BybitAdapter("demo").submit(
                {"client_order_id": "c", "symbol": "BTCUSDT", "side": "buy", "quantity": "1"}
            )
        assert caught.value.submission_state is SubmissionState.REJECTED
        assert "qty invalid" in str(caught.value)

    def test_a_timeout_after_sending_stays_unknown(self, monkeypatch, keys):
        venue = FakeVenue(
            VenueHttpError("read timed out", submission_state=SubmissionState.SUBMISSION_UNKNOWN)
        )
        monkeypatch.setattr(bybit, "request_json", venue)

        with pytest.raises(VenueHttpError) as caught:
            BybitAdapter("demo").submit(
                {"client_order_id": "c", "symbol": "BTCUSDT", "side": "buy", "quantity": "1"}
            )
        assert caught.value.submission_state is SubmissionState.SUBMISSION_UNKNOWN

    def test_a_connection_refused_before_sending_is_not_sent(self, monkeypatch, keys):
        venue = FakeVenue(VenueHttpError("connection refused", submission_state=SubmissionState.NOT_SENT))
        monkeypatch.setattr(bybit, "request_json", venue)

        with pytest.raises(VenueHttpError) as caught:
            BybitAdapter("demo").submit(
                {"client_order_id": "c", "symbol": "BTCUSDT", "side": "buy", "quantity": "1"}
            )
        assert caught.value.submission_state is SubmissionState.NOT_SENT

    def test_missing_credentials_never_reach_the_network(self, monkeypatch):
        monkeypatch.setattr(bybit, "_keys", lambda mode: ("", ""))
        with pytest.raises(VenueHttpError) as caught:
            BybitAdapter("demo").submit(
                {"client_order_id": "c", "symbol": "BTCUSDT", "side": "buy", "quantity": "1"}
            )
        assert caught.value.submission_state is SubmissionState.NOT_SENT

    def test_a_response_without_an_order_id_is_not_success(self, monkeypatch, keys):
        venue = FakeVenue(ok({"orderLinkId": "c"}))
        monkeypatch.setattr(bybit, "request_json", venue)
        with pytest.raises(VenueHttpError):
            BybitAdapter("demo").submit(
                {"client_order_id": "c", "symbol": "BTCUSDT", "side": "buy", "quantity": "1"}
            )


class TestLookup:
    def test_a_filled_order_returns_its_actual_execution(self, monkeypatch, keys):
        venue = FakeVenue(
            ok(
                {
                    "list": [
                        {
                            "orderId": "ord-1",
                            "orderLinkId": "cid-1",
                            "symbol": "BTCUSDT",
                            "orderStatus": "Filled",
                            "qty": "0.01",
                            "cumExecQty": "0.01",
                            "avgPrice": "65000.5",
                            "updatedTime": "1700000000000",
                        }
                    ]
                }
            )
        )
        monkeypatch.setattr(bybit, "request_json", venue)

        found = BybitAdapter("demo").get_order("cid-1")

        assert found is not None
        assert found["status"] == "Filled"
        assert found["filled_quantity"] == "0.01"
        assert found["average_price"] == "65000.5"

    def test_an_order_the_venue_does_not_have_is_none(self, monkeypatch, keys):
        monkeypatch.setattr(bybit, "request_json", FakeVenue(ok({"list": []})))
        assert BybitAdapter("demo").get_order("cid-1") is None

    def test_another_orders_row_is_not_mistaken_for_ours(self, monkeypatch, keys):
        monkeypatch.setattr(
            bybit,
            "request_json",
            FakeVenue(ok({"list": [{"orderId": "x", "orderLinkId": "other"}]})),
        )
        assert BybitAdapter("demo").get_order("cid-1") is None

    def test_a_lookup_failure_is_not_reported_as_absent(self, monkeypatch, keys):
        monkeypatch.setattr(
            bybit,
            "request_json",
            FakeVenue(VenueHttpError("boom", submission_state=SubmissionState.SUBMISSION_UNKNOWN)),
        )
        with pytest.raises(VenueHttpError):
            BybitAdapter("demo").get_order("cid-1")

    def test_an_unknown_mode_is_refused_at_construction(self):
        with pytest.raises(ValueError):
            BybitAdapter("testnet")

    def test_demo_and_live_use_different_hosts(self, monkeypatch, keys):
        demo, live = FakeVenue(ok({"list": []})), FakeVenue(ok({"list": []}))
        monkeypatch.setattr(bybit, "request_json", demo)
        BybitAdapter("demo").get_order("c")
        monkeypatch.setattr(bybit, "request_json", live)
        BybitAdapter("live").get_order("c")
        assert demo.requests[0]["url"].startswith("https://api-demo.bybit.com")
        assert live.requests[0]["url"].startswith("https://api.bybit.com")


class TestThroughTheGateway:
    """The adapter is only useful if the gateway can drive it end to end."""

    def test_a_demo_order_is_acknowledged_then_reconciled_to_its_fill(self, monkeypatch, keys):
        from decimal import Decimal
        from app.database import SessionLocal

        from app.execution.live_gateway import reconcile, submit
        from app.models import Order
        from test_live_gateway import make_user, request as gw_request

        filled = ok(
            {
                "list": [
                    {
                        "orderId": "ord-1",
                        "orderLinkId": "key-1",
                        "symbol": "BTCUSDT",
                        "orderStatus": "Filled",
                        "qty": "0.01",
                        "cumExecQty": "0.01",
                        "avgPrice": "65000.5",
                    }
                ]
            }
        )
        venue = FakeVenue(ok({"orderId": "ord-1", "orderLinkId": "key-1"}), filled)
        monkeypatch.setattr(bybit, "request_json", venue)

        support.fresh_database()
        db = SessionLocal()
        user = make_user(db, "e2e@example.com")
        adapter = BybitAdapter("demo")

        placed = submit(
            db, user=user, request=gw_request(db, user, quantity=Decimal("0.01")), adapter=adapter
        )
        assert placed.state is SubmissionState.SUBMITTED
        assert db.get(Order, placed.order_id).provider_order_id == "ord-1"

        reconciled = reconcile(db, user=user, order_id=placed.order_id, adapter=adapter)
        assert reconciled.state is SubmissionState.SUBMITTED
        assert reconciled.detail["filled_quantity"] == "0.01"
        assert "/v5/order/history?" in venue.requests[1]["url"]
        assert "key-1" in venue.requests[1]["url"]
        assert f"u{user.id}" not in venue.requests[1]["url"], "the venue never saw the namespaced key"
