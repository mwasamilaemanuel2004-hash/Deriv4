"""Per-user connection tests, against a real HTTP venue.

The fake venues here are not mocks of our own code: they are small HTTP servers that
recompute the signature the client claims to have sent. A test therefore proves the
signing is correct, not that our function calls another function.

What is covered: the state machine (unverified → connected → stale / degraded /
revoked → disconnected), that the secret never appears in a view or a log, that one
user cannot touch another user's connection, and that funded capital counts only what a
venue confirmed.
"""

import base64
import hashlib
import hmac
import json
import threading
import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit
from unittest.mock import patch

import support  # noqa: F401  (must be imported before app modules)

from sqlalchemy import select

from app.accounts import connections, venues
from app.accounts.venues import VenueAccount, VenueUnavailable
from app.database import SessionLocal
from app.models import AuditEvent, BrokerConnection, TradingAccount, User

NOW = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)
SECRET = "binance-secret-value-that-must-never-leak"
API_KEY = "binance-api-key-abcd1234"


class _VenueHandler(BaseHTTPRequestHandler):
    """A Binance-shaped account endpoint that checks the HMAC it receives."""

    protocol_version = "HTTP/1.1"
    secret = SECRET
    mode = "ok"
    requests: list[dict[str, object]] = []

    def do_GET(self) -> None:  # noqa: N802 - http.server naming
        _VenueHandler.requests.append(
            {"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}}
        )
        if _VenueHandler.mode == "unauthorized":
            self._send(401, {"code": -2015, "msg": "Invalid API-key, IP, or permissions"})
            return
        if _VenueHandler.mode == "forbidden":
            self._send(403, {"code": -2010, "msg": "This API-key does not have permission"})
            return
        if _VenueHandler.mode == "garbage":
            self._send(200, {"unexpected": True})
            return
        parts = urlsplit(self.path)
        query = dict(parse_qsl(parts.query))
        signature = query.pop("signature", "")
        rebuilt = "&".join(f"{key}={value}" for key, value in query.items())
        expected = hmac.new(_VenueHandler.secret.encode(), rebuilt.encode(), hashlib.sha256).hexdigest()
        if signature != expected:
            self._send(401, {"code": -1022, "msg": "Signature for this request is not valid"})
            return
        self._send(
            200,
            {
                "canTrade": True,
                "canWithdraw": False,
                "accountType": "SPOT",
                "balances": [
                    {"asset": "BTC", "free": "0.50000000", "locked": "0.10000000"},
                    {"asset": "USDT", "free": "1200.00000000", "locked": "0.00000000"},
                    {"asset": "ETH", "free": "0.00000000", "locked": "0.00000000"},
                ],
            },
        )

    def _send(self, status: int, payload: dict[str, object]) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        return


class _OandaHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    mode = "ok"

    def do_GET(self) -> None:  # noqa: N802 - http.server naming
        token = self.headers.get("Authorization", "")
        if _OandaHandler.mode == "unauthorized" or token != "Bearer oanda-practice-token":
            body = json.dumps({"errorMessage": "Insufficient authorization"}).encode()
            self.send_response(401)
        else:
            body = json.dumps(
                {
                    "accounts": [
                        {
                            "id": "101-004-1234567-001",
                            "currency": "USD",
                            "balance": "25000.00",
                            "NAV": "25010.10",
                        }
                    ]
                }
            ).encode()
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        return


def _serve(handler: type[BaseHTTPRequestHandler]) -> tuple[ThreadingHTTPServer, str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


class ConnectionCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.binance_server, cls.binance_url = _serve(_VenueHandler)
        cls.oanda_server, cls.oanda_url = _serve(_OandaHandler)

    @classmethod
    def tearDownClass(cls) -> None:
        for server in (cls.binance_server, cls.oanda_server):
            server.shutdown()
            server.server_close()

    def setUp(self) -> None:
        support.fresh_database()
        _VenueHandler.mode = "ok"
        _VenueHandler.requests = []
        _OandaHandler.mode = "ok"
        self.user_id = self.make_user("trader@example.com")
        self.other_id = self.make_user("other@example.com")

    def make_user(self, email: str) -> int:
        with SessionLocal() as db:
            user = User(email=email, password_hash="x")
            db.add(user)
            db.commit()
            db.refresh(user)
            return user.id

    def connect(self, user_id: int | None = None, environment: str = "live"):
        with SessionLocal() as db:
            return connections.connect(
                db,
                user_id=user_id or self.user_id,
                venue="binance",
                environment=environment,
                credentials={"api_key": API_KEY, "api_secret": SECRET},
                now=NOW,
            )

    def verify(self, user_id: int | None = None, now: datetime = NOW):
        with SessionLocal() as db:
            return connections.verify(
                db,
                user_id=user_id or self.user_id,
                venue="binance",
                environment="live",
                base_url=self.binance_url,
                now=now,
            )


class StoreTests(ConnectionCase):
    def test_a_stored_credential_is_unverified_not_connected(self) -> None:
        view = self.connect()
        self.assertEqual(view.status, connections.STATUS_CONFIGURED)
        self.assertFalse(view.verified)
        self.assertEqual(view.balances, ())

    def test_the_secret_is_encrypted_at_rest(self) -> None:
        self.connect()
        with SessionLocal() as db:
            row = db.scalars(select(BrokerConnection)).one()
        self.assertIsNotNone(row.encrypted_credentials)
        self.assertNotIn(SECRET, row.encrypted_credentials or "")
        self.assertNotIn(API_KEY, row.encrypted_credentials or "")

    def test_the_view_shows_only_a_hint(self) -> None:
        view = self.connect()
        self.assertEqual(view.credential_hint, "…1234")
        self.assertNotIn(SECRET, json.dumps(view.as_dict()))

    def test_a_missing_field_is_refused(self) -> None:
        with SessionLocal() as db, self.assertRaises(connections.ConnectionError) as caught:
            connections.connect(
                db,
                user_id=self.user_id,
                venue="binance",
                credentials={"api_key": API_KEY},
            )
        self.assertEqual(caught.exception.code, "credential_incomplete")

    def test_an_unexpected_field_is_refused(self) -> None:
        with SessionLocal() as db, self.assertRaises(connections.ConnectionError) as caught:
            connections.connect(
                db,
                user_id=self.user_id,
                venue="binance",
                credentials={"api_key": API_KEY, "api_secret": SECRET, "admin": "yes"},
            )
        self.assertEqual(caught.exception.code, "credential_unknown_field")

    def test_an_unknown_venue_is_refused(self) -> None:
        with SessionLocal() as db, self.assertRaises(venues.UnknownVenue):
            connections.connect(db, user_id=self.user_id, venue="not_a_venue", credentials={})

    def test_storing_the_same_venue_twice_updates_the_row(self) -> None:
        self.connect()
        self.connect()
        with SessionLocal() as db:
            rows = list(db.scalars(select(BrokerConnection)))
        self.assertEqual(len(rows), 1)

    def test_verification_cannot_rebind_a_connection_to_another_account(self) -> None:
        class FakeClient:
            def __init__(self, account_id: str):
                self.account_id = account_id

            def fetch_account(self, _credentials):
                return VenueAccount(
                    venue="binance",
                    account_id=self.account_id,
                    currency="USD",
                    balances=(),
                    can_trade=True,
                    is_virtual=False,
                )

        self.connect()
        with SessionLocal() as db, patch(
            "app.accounts.connections.venues.client_for", return_value=FakeClient("account-A")
        ):
            first = connections.verify(
                db,
                user_id=self.user_id,
                venue="binance",
                environment="live",
                base_url=self.binance_url,
                now=NOW,
            )
        self.assertTrue(first.verified)
        with SessionLocal() as db, patch(
            "app.accounts.connections.venues.client_for", return_value=FakeClient("account-B")
        ):
            second = connections.verify(
                db,
                user_id=self.user_id,
                venue="binance",
                environment="live",
                base_url=self.binance_url,
                now=NOW + timedelta(minutes=1),
            )
        self.assertEqual(second.status, connections.STATUS_DEGRADED)
        self.assertIn("account identity changed", second.last_error or "")
        with SessionLocal() as db:
            account = db.scalars(select(TradingAccount)).one()
        self.assertEqual(account.login_id, "account-A")

    def test_connecting_is_audited_without_the_secret(self) -> None:
        self.connect()
        with SessionLocal() as db:
            events = list(db.scalars(select(AuditEvent).where(AuditEvent.action == "connection.configured")))
        self.assertEqual(len(events), 1)
        self.assertNotIn(SECRET, json.dumps(events[0].detail))


class VerifyTests(ConnectionCase):
    def test_structured_provider_account_details_survive_verification_and_view_serialization(self) -> None:
        class FakeClient:
            def fetch_account(self, _credentials):
                return VenueAccount(
                    venue="binance",
                    account_id="binance:1234",
                    currency="USD",
                    balances=(),
                    can_trade=True,
                    is_virtual=False,
                    details={
                        "balance": "1250.25",
                        "equity": "1260.50",
                        "margin": "20",
                        "free_margin": "1240.50",
                    },
                )

        stored = self.connect()
        with SessionLocal() as db, patch(
            "app.accounts.connections.venues.client_for", return_value=FakeClient()
        ):
            view = connections.verify(
                db,
                user_id=self.user_id,
                venue="binance",
                environment="live",
                base_url=self.binance_url,
                now=NOW,
            )
        self.assertEqual(view.connection_id, stored.connection_id)
        self.assertEqual(view.account_details["equity"], "1260.50")
        self.assertEqual(view.account_details["free_margin"], "1240.50")
        serialized_details = view.as_dict()["account_details"]
        assert isinstance(serialized_details, dict)
        self.assertEqual(serialized_details["equity"], "1260.50")
        with SessionLocal() as db:
            row = db.get(BrokerConnection, view.connection_id)
        self.assertIsNotNone(row)
        assert row is not None
        details = row.metadata_json.get("account_details")
        assert isinstance(details, dict)
        self.assertEqual(details["margin"], "20")

    def test_failed_refresh_clears_previous_balances_and_account_details(self) -> None:
        self.connect()
        first = self.verify()
        self.assertEqual(first.status, connections.STATUS_CONNECTED)

        class UnavailableClient:
            def fetch_account(self, _credentials):
                raise VenueUnavailable("provider temporarily unavailable")

        with SessionLocal() as db, patch(
            "app.accounts.connections.venues.client_for", return_value=UnavailableClient()
        ):
            refreshed = connections.verify(
                db,
                user_id=self.user_id,
                venue="binance",
                environment="live",
                base_url=self.binance_url,
                now=NOW,
            )
        self.assertEqual(refreshed.status, connections.STATUS_DEGRADED)
        self.assertEqual(refreshed.balances, ())
        self.assertEqual(refreshed.account_details, {})

    def test_a_valid_key_becomes_connected_with_the_venue_balances(self) -> None:
        self.connect()
        view = self.verify()
        self.assertEqual(view.status, connections.STATUS_CONNECTED)
        self.assertTrue(view.verified)
        assets = {balance["asset"]: balance for balance in view.balances}
        self.assertEqual(set(assets), {"BTC", "USDT"})  # a zero balance is not listed
        self.assertEqual(assets["BTC"]["free"], "0.50000000")
        self.assertEqual(assets["BTC"]["locked"], "0.10000000")
        self.assertEqual(view.account_id, "binance:1234")
        self.assertTrue(view.can_trade)
        self.assertFalse(view.can_withdraw)

    def test_the_signature_the_client_sends_is_the_one_the_venue_expects(self) -> None:
        # The handler recomputes the HMAC and answers 401 if it does not match, so a
        # connected result is proof that the signing is right.
        self.connect()
        view = self.verify()
        self.assertEqual(view.status, connections.STATUS_CONNECTED)
        self.assertEqual(len(_VenueHandler.requests), 1)
        self.assertEqual(_VenueHandler.requests[0]["headers"]["x-mbx-apikey"], API_KEY)

    def test_a_rejected_key_is_revoked_and_says_so(self) -> None:
        self.connect()
        _VenueHandler.mode = "unauthorized"
        view = self.verify()
        self.assertEqual(view.status, connections.STATUS_REVOKED)
        self.assertIsNotNone(view.last_error)
        self.assertEqual(view.balances, ())

    def test_revoked_key_clears_the_previously_verified_account_snapshot(self) -> None:
        self.connect()
        first = self.verify()
        self.assertTrue(first.verified)
        self.assertIsNotNone(first.account_id)
        self.assertTrue(first.balances)

        _VenueHandler.mode = "unauthorized"
        revoked = self.verify()
        self.assertEqual(revoked.status, connections.STATUS_REVOKED)
        self.assertIsNone(revoked.account_id)
        self.assertIsNone(revoked.currency)
        self.assertEqual(revoked.balances, ())
        self.assertEqual(revoked.account_details, {})
        self.assertFalse(revoked.can_trade)
        self.assertFalse(revoked.can_withdraw)

    def test_permission_loss_clears_the_previously_verified_account_snapshot(self) -> None:
        self.connect()
        first = self.verify()
        self.assertTrue(first.verified)
        self.assertIsNotNone(first.account_id)
        self.assertTrue(first.balances)

        _VenueHandler.mode = "forbidden"
        denied = self.verify()
        self.assertEqual(denied.status, connections.STATUS_INSUFFICIENT)
        self.assertIsNone(denied.account_id)
        self.assertIsNone(denied.currency)
        self.assertEqual(denied.balances, ())
        self.assertEqual(denied.account_details, {})
        self.assertFalse(denied.can_trade)
        self.assertFalse(denied.can_withdraw)

    def test_a_key_without_permission_is_not_called_invalid(self) -> None:
        self.connect()
        _VenueHandler.mode = "forbidden"
        view = self.verify()
        self.assertEqual(view.status, connections.STATUS_INSUFFICIENT)
        self.assertIn("permission", (view.last_error or "").lower())

    def test_an_unreachable_venue_degrades_rather_than_revokes(self) -> None:
        self.connect()
        with SessionLocal() as db:
            view = connections.verify(
                db,
                user_id=self.user_id,
                venue="binance",
                environment="live",
                base_url="http://127.0.0.1:9",
                now=NOW,
            )
        self.assertEqual(view.status, connections.STATUS_DEGRADED)
        self.assertIsNotNone(view.last_error)

    def test_an_unreadable_answer_degrades(self) -> None:
        self.connect()
        _VenueHandler.mode = "garbage"
        view = self.verify()
        self.assertEqual(view.status, connections.STATUS_DEGRADED)

    def test_verifying_without_credentials_is_refused(self) -> None:
        with SessionLocal() as db, self.assertRaises(connections.ConnectionError) as caught:
            connections.verify(db, user_id=self.user_id, venue="binance", environment="live")
        self.assertEqual(caught.exception.code, "connection_missing")

    def test_mt5_verification_uses_the_selected_demo_environment(self) -> None:
        with SessionLocal() as db:
            connections.connect(
                db,
                user_id=self.user_id,
                venue="mt5",
                environment="demo",
                credentials={"login": "123456", "password": "secret", "server": "Broker-Demo"},
                now=NOW,
            )
            fake_client = type(
                "FakeMt5Client",
                (),
                {
                    "fetch_account": lambda _self, _credentials: venues.VenueAccount(
                        venue="mt5",
                        account_id="mt5:123456@Broker-Demo",
                        currency="USD",
                        balances=(venues.Balance(asset="USD", free=Decimal("1000")),),
                        can_trade=True,
                        is_virtual=True,
                    )
                },
            )()
            with patch("app.accounts.venues.client_for", return_value=fake_client) as factory:
                view = connections.verify(
                    db,
                    user_id=self.user_id,
                    venue="mt5",
                    environment="demo",
                    now=NOW,
                )
        factory.assert_called_once_with("mt5", None, environment="demo")
        self.assertEqual(view.status, connections.STATUS_CONNECTED)
        self.assertTrue(view.can_trade)
        self.assertTrue(view.is_virtual)

    def test_verification_is_audited(self) -> None:
        self.connect()
        self.verify()
        with SessionLocal() as db:
            actions = {event.action for event in db.scalars(select(AuditEvent))}
        self.assertIn("connection.verified", actions)


class StalenessTests(ConnectionCase):
    def test_a_verified_connection_goes_stale_after_the_window(self) -> None:
        self.connect()
        self.verify()
        later = NOW + connections.FRESHNESS + timedelta(minutes=1)
        with SessionLocal() as db:
            views = connections.list_connections(db, user_id=self.user_id, now=later)
        self.assertEqual(views[0].status, connections.STATUS_STALE)

    def test_a_stale_connection_is_not_counted_as_capital(self) -> None:
        self.connect()
        self.verify()
        later = NOW + connections.FRESHNESS + timedelta(minutes=1)
        with SessionLocal() as db:
            report = connections.funded_capital(db, user_id=self.user_id, now=later)
        self.assertEqual(report.verified_connections, 0)
        self.assertEqual(report.totals, ())


class IsolationTests(ConnectionCase):
    def test_another_user_cannot_see_the_connection(self) -> None:
        self.connect()
        with SessionLocal() as db:
            self.assertEqual(connections.list_connections(db, user_id=self.other_id), [])
            self.assertEqual(connections.list_connections(db, user_id=self.user_id)[0].venue, "binance")

    def test_another_user_cannot_verify_it(self) -> None:
        self.connect()
        with SessionLocal() as db, self.assertRaises(connections.ConnectionError):
            connections.verify(
                db,
                user_id=self.other_id,
                venue="binance",
                environment="live",
                base_url=self.binance_url,
            )

    def test_another_user_cannot_delete_it(self) -> None:
        self.connect()
        with SessionLocal() as db, self.assertRaises(connections.ConnectionError):
            connections.disconnect(db, user_id=self.other_id, venue="binance", environment="live")
        with SessionLocal() as db:
            self.assertEqual(len(connections.list_connections(db, user_id=self.user_id)), 1)


class DisconnectTests(ConnectionCase):
    def test_disconnect_removes_the_ciphertext(self) -> None:
        self.connect()
        self.verify()
        with SessionLocal() as db:
            view = connections.disconnect(db, user_id=self.user_id, venue="binance", environment="live")
        self.assertEqual(view.status, connections.STATUS_DISCONNECTED)
        self.assertEqual(view.balances, ())
        with SessionLocal() as db:
            row = db.scalars(select(BrokerConnection)).one()
        self.assertIsNone(row.encrypted_credentials)


class FundingTests(ConnectionCase):
    def test_funded_capital_counts_only_verified_balances(self) -> None:
        self.connect()
        self.verify()
        with SessionLocal() as db:
            report = connections.funded_capital(db, user_id=self.user_id, now=NOW)
        self.assertEqual(report.verified_connections, 1)
        totals = {total.asset: total.amount for total in report.totals}
        self.assertEqual(totals["BTC"], Decimal("0.60000000"))
        self.assertEqual(totals["USDT"], Decimal("1200.00000000"))
        self.assertEqual(report.totals[0].venues, ("binance",))

    def test_an_unverified_connection_contributes_nothing(self) -> None:
        self.connect()
        with SessionLocal() as db:
            report = connections.funded_capital(db, user_id=self.user_id, now=NOW)
        self.assertEqual(report.verified_connections, 0)
        self.assertEqual(report.unverified_connections, 1)
        self.assertEqual(report.totals, ())

    def test_assets_are_not_summed_across_currencies(self) -> None:
        report = connections.FundingReport(verified_connections=0, unverified_connections=0)
        self.assertIn("exchange rate", report.note)


class SecondVenueTests(ConnectionCase):
    """A second venue proves the abstraction is not Binance-shaped."""

    def test_an_oanda_token_verifies_with_a_bearer_header(self) -> None:
        with SessionLocal() as db:
            connections.connect(
                db,
                user_id=self.user_id,
                venue="oanda",
                environment="demo",
                credentials={"token": "oanda-practice-token"},
                now=NOW,
            )
            view = connections.verify(
                db,
                user_id=self.user_id,
                venue="oanda",
                environment="demo",
                base_url=self.oanda_url,
                now=NOW,
            )
        self.assertEqual(view.status, connections.STATUS_CONNECTED)
        self.assertEqual(view.account_id, "101-004-1234567-001")
        self.assertEqual(view.currency, "USD")
        self.assertEqual(view.balances[0]["free"], "25000.00")

    def test_a_bad_oanda_token_is_revoked(self) -> None:
        with SessionLocal() as db:
            connections.connect(
                db,
                user_id=self.user_id,
                venue="oanda",
                environment="demo",
                credentials={"token": "wrong-token"},
                now=NOW,
            )
            view = connections.verify(
                db,
                user_id=self.user_id,
                venue="oanda",
                environment="demo",
                base_url=self.oanda_url,
                now=NOW,
            )
        self.assertEqual(view.status, connections.STATUS_REVOKED)

    def test_balances_from_two_venues_are_reported_per_asset(self) -> None:
        self.connect()
        self.verify()
        with SessionLocal() as db:
            connections.connect(
                db,
                user_id=self.user_id,
                venue="oanda",
                environment="demo",
                credentials={"token": "oanda-practice-token"},
                now=NOW,
            )
            connections.verify(
                db,
                user_id=self.user_id,
                venue="oanda",
                environment="demo",
                base_url=self.oanda_url,
                now=NOW,
            )
            report = connections.funded_capital(db, user_id=self.user_id, now=NOW)
        self.assertEqual(report.verified_connections, 2)
        assets = {total.asset for total in report.totals}
        self.assertEqual(assets, {"BTC", "USDT", "USD"})


class ProviderReadTests(ConnectionCase):
    def connect_mt5(self) -> int:
        moment = datetime.now(UTC)
        with SessionLocal() as db:
            view = connections.connect(
                db,
                user_id=self.user_id,
                venue="mt5",
                environment="demo",
                credentials={"login": "123456", "password": "terminal-secret", "server": "Broker-Demo"},
                now=moment,
            )
            row = db.get(BrokerConnection, view.connection_id)
            assert row is not None
            row.status = connections.STATUS_CONNECTED
            row.last_verified_at = moment
            db.commit()
            return view.connection_id

    def test_mt5_quote_is_read_from_the_selected_verified_connection(self) -> None:
        connection_id = self.connect_mt5()
        fake = type(
            "FakeMt5Reader",
            (),
            {
                "fetch_quote": lambda _self, _credentials, symbol: {
                    "symbol": symbol,
                    "bid": Decimal("1.1000"),
                    "ask": Decimal("1.1002"),
                }
            },
        )()
        with patch("app.accounts.venues.client_for", return_value=fake) as factory, SessionLocal() as db:
            result = connections.read_quote(
                db,
                user_id=self.user_id,
                venue="mt5",
                environment="demo",
                connection_id=connection_id,
                symbol="EURUSD",
            )
        factory.assert_called_once_with("mt5", environment="demo")
        self.assertEqual(result["quote"]["symbol"], "EURUSD")
        self.assertEqual(result["quote"]["bid"], "1.1000")

    def test_mt5_funding_history_is_read_from_the_selected_verified_connection(self) -> None:
        connection_id = self.connect_mt5()
        fake = type(
            "FakeMt5Reader",
            (),
            {
                "fetch_funding_history": lambda _self, _credentials: (
                    {"ticket": 901, "funding_kind": "balance", "profit": Decimal("500.00")},
                )
            },
        )()
        with patch("app.accounts.venues.client_for", return_value=fake), SessionLocal() as db:
            result = connections.read_funding_history(
                db,
                user_id=self.user_id,
                venue="mt5",
                environment="demo",
                connection_id=connection_id,
            )
        self.assertEqual(result["funding_history"][0]["funding_kind"], "balance")
        self.assertEqual(result["funding_history"][0]["profit"], "500.00")

    def test_mt5_positions_are_read_from_the_selected_verified_connection(self) -> None:
        connection_id = self.connect_mt5()
        fake = type(
            "FakeMt5Reader",
            (),
            {
                "fetch_positions": lambda _self, _credentials: (
                    {"ticket": 456, "symbol": "EURUSD", "volume": Decimal("0.20")},
                )
            },
        )()
        with patch("app.accounts.venues.client_for", return_value=fake) as factory, SessionLocal() as db:
            result = connections.read_positions(
                db,
                user_id=self.user_id,
                venue="mt5",
                environment="demo",
                connection_id=connection_id,
            )
        factory.assert_called_once_with("mt5", environment="demo")
        self.assertEqual(result["connection_id"], connection_id)
        self.assertEqual(result["positions"][0]["volume"], "0.20")

    def test_mt5_pending_orders_are_read_without_mutating_them(self) -> None:
        connection_id = self.connect_mt5()
        fake = type(
            "FakeMt5Reader",
            (),
            {
                "fetch_orders": lambda _self, _credentials: (
                    {"ticket": 789, "symbol": "EURUSD", "volume_current": Decimal("0.10")},
                )
            },
        )()
        with patch("app.accounts.venues.client_for", return_value=fake), SessionLocal() as db:
            result = connections.read_pending_orders(
                db,
                user_id=self.user_id,
                venue="mt5",
                environment="demo",
                connection_id=connection_id,
            )
        self.assertEqual(result["pending_orders"][0]["volume_current"], "0.10")

    def test_positions_cannot_be_read_through_another_users_connection(self) -> None:
        connection_id = self.connect_mt5()
        with SessionLocal() as db:  # noqa: SIM117 - preserve explicit context lifetime
            with self.assertRaises(connections.ConnectionError) as caught:
                connections.read_positions(
                    db,
                    user_id=self.other_id,
                    venue="mt5",
                    environment="demo",
                    connection_id=connection_id,
                )
        self.assertEqual(caught.exception.code, "connection_not_found")

    def test_positions_require_a_fresh_provider_verification(self) -> None:
        connection_id = self.connect_mt5()
        with SessionLocal() as db:
            row = db.get(BrokerConnection, connection_id)
            assert row is not None
            row.last_verified_at = datetime.now(UTC) - timedelta(days=2)
            db.commit()
            with self.assertRaises(connections.ConnectionError) as caught:
                connections.read_positions(
                    db,
                    user_id=self.user_id,
                    venue="mt5",
                    environment="demo",
                    connection_id=connection_id,
                )
        self.assertEqual(caught.exception.code, "connection_stale")
    def test_positions_are_not_claimed_for_a_provider_without_a_reader(self) -> None:
        view = self.connect()
        self.verify(now=datetime.now(UTC))
        with SessionLocal() as db:  # noqa: SIM117 - preserve explicit context lifetime
            with self.assertRaises(connections.ConnectionError) as caught:
                connections.read_positions(
                    db,
                    user_id=self.user_id,
                    venue="binance",
                    environment="live",
                    connection_id=view.connection_id,
                )
        self.assertEqual(caught.exception.code, "capability_not_implemented")


class CatalogueTests(unittest.TestCase):
    def test_every_connectable_venue_declares_its_credentials(self) -> None:
        # A catalogue-only venue has no credential form on purpose: there is no adapter
        # to give the credentials to, so asking for them would be a lie.
        for entry in venues.catalogue():
            if entry["implemented"]:
                self.assertTrue(entry["credential_fields"], entry["venue"])
            else:
                if entry["venue"] == "mt5":
                    self.assertEqual(
                        {field["name"] for field in entry["credential_fields"]},
                        {"login", "password", "server"},
                    )
                else:
                    self.assertEqual(entry["credential_fields"], [], entry["venue"])
                self.assertTrue(entry["blocker"], entry["venue"])
                self.assertTrue(entry["required_method"], entry["venue"])

    def test_a_catalogued_venue_without_an_adapter_cannot_be_connected(self) -> None:
        for venue in ("mt4", "ctrader", "exness", "weltrade", "icmarkets", "pepperstone"):
            with self.subTest(venue=venue), SessionLocal() as db:
                with self.assertRaises(connections.ConnectionError) as caught:
                    connections.connect(db, user_id=1, venue=venue, credentials={"api_key": "x"})
                self.assertEqual(caught.exception.code, "venue_not_available")

    def test_mt5_account_can_be_stored_for_read_only_terminal_verification(self) -> None:
        support.fresh_database()
        with SessionLocal() as db:
            user = User(email="mt5-reader@example.com", password_hash="x")
            db.add(user)
            db.commit()
            db.refresh(user)
            view = connections.connect(
                db,
                user_id=user.id,
                venue="mt5",
                environment="demo",
                permission="READ_ONLY",
                credentials={"login": "123456", "password": "terminal-secret", "server": "Broker-Demo"},
                now=NOW,
            )
        self.assertEqual(view.status, connections.STATUS_CONFIGURED)
        self.assertTrue(view.implemented)
        self.assertTrue(view.supports_orders)
        self.assertEqual(set(view.as_dict()["divisions"]), {"forex", "crypto", "stocks", "commodities", "indices", "metals"})
        self.assertEqual(view.account_id, None)
        self.assertNotIn("terminal-secret", json.dumps(view.as_dict()))

    def test_the_catalogue_groups_providers_by_category(self) -> None:
        groups = {entry["venue"]: entry["category"] for entry in venues.catalogue()}
        self.assertEqual(groups["binance"], "crypto")
        self.assertEqual(groups["oanda"], "forex")
        self.assertEqual(groups["mt5"], "terminal")
        self.assertEqual(groups["exness"], "forex")
        self.assertEqual(groups["deriv"], "derivative")

    def test_deriv_and_the_crypto_venues_have_keyless_data(self) -> None:
        catalogue = {entry["venue"]: entry for entry in venues.catalogue()}
        for venue in ("deriv", "binance", "okx", "bybit", "coinbase"):
            self.assertTrue(catalogue[venue]["keyless_market_data"], venue)

    def test_oanda_declares_that_it_needs_an_account(self) -> None:
        self.assertFalse(venues.spec_for("oanda").keyless_market_data)

    def test_an_unknown_venue_is_not_in_the_catalogue(self) -> None:
        with self.assertRaises(venues.UnknownVenue):
            venues.spec_for("not_a_venue")


class NoSecretLeakTests(ConnectionCase):
    def test_no_response_field_contains_the_secret(self) -> None:
        self.connect()
        view = self.verify()
        serialised = json.dumps(view.as_dict())
        self.assertNotIn(SECRET, serialised)
        self.assertNotIn("api_secret", serialised)

    def test_the_database_metadata_holds_no_secret(self) -> None:
        self.connect()
        self.verify()
        with SessionLocal() as db:
            row = db.scalars(select(BrokerConnection)).one()
        self.assertNotIn(SECRET, json.dumps(row.metadata_json))


class CredentialModeTests(unittest.TestCase):
    """Users ask whether a venue wants one value or a key and a secret. Answer it."""

    def test_each_venue_declares_the_shape_it_really_uses(self) -> None:
        expected = {
            "deriv": (venues.CredentialMode.SINGLE_TOKEN, 1),
            "oanda": (venues.CredentialMode.SINGLE_TOKEN, 1),
            "binance": (venues.CredentialMode.KEY_AND_SECRET, 2),
            "bybit": (venues.CredentialMode.KEY_AND_SECRET, 2),
            "okx": (venues.CredentialMode.KEY_SECRET_PASSPHRASE, 3),
            "coinbase": (venues.CredentialMode.KEY_NAME_AND_PRIVATE_KEY, 2),
        }
        for venue, (mode, count) in expected.items():
            spec = venues.spec_for(venue)
            self.assertEqual(spec.credential_mode, mode, venue)
            self.assertEqual(spec.credential_mode.field_count, count, venue)
            self.assertEqual(len(spec.credential_fields), count, venue)

    def test_a_pair_is_never_required_where_one_token_is_enough(self) -> None:
        for venue in ("deriv", "oanda"):
            names = {field_spec.name for field_spec in venues.spec_for(venue).credential_fields}
            self.assertEqual(names, {"token"}, venue)

    def test_the_catalogue_exposes_the_mode_for_the_settings_page(self) -> None:
        catalogue = {entry["venue"]: entry for entry in venues.catalogue()}
        self.assertEqual(catalogue["binance"]["credential_mode"], "key_and_secret")
        self.assertEqual(catalogue["binance"]["credential_field_count"], 2)
        self.assertIn("key and an API secret", catalogue["binance"]["credential_mode_description"])
        self.assertEqual(catalogue["okx"]["credential_mode"], "key_secret_passphrase")
        self.assertEqual(catalogue["oanda"]["credential_mode"], "single_token")

    def test_sending_a_pair_to_a_single_token_venue_is_refused(self) -> None:
        with SessionLocal() as db, self.assertRaises(connections.ConnectionError) as caught:
            connections.connect(
                db,
                user_id=self.user_id,
                venue="oanda",
                environment="demo",
                credentials={"api_key": API_KEY, "api_secret": SECRET},
            )
        self.assertEqual(caught.exception.code, "credential_incomplete")

    def test_sending_a_single_value_to_a_pair_venue_is_refused(self) -> None:
        with SessionLocal() as db, self.assertRaises(connections.ConnectionError) as caught:
            connections.connect(
                db,
                user_id=self.user_id,
                venue="binance",
                credentials={"api_key": API_KEY},
            )
        self.assertEqual(caught.exception.code, "credential_incomplete")

    def test_a_secret_field_is_marked_secret_for_the_ui(self) -> None:
        catalogue = {entry["venue"]: entry for entry in venues.catalogue()}
        fields = {field["name"]: field for field in catalogue["binance"]["credential_fields"]}
        self.assertFalse(fields["api_key"]["secret"])
        self.assertTrue(fields["api_secret"]["secret"])

    def setUp(self) -> None:
        support.fresh_database()
        with SessionLocal() as db:
            user = User(email="modes@example.com", password_hash="x")
            db.add(user)
            db.commit()
            self.user_id = user.id


class Es256Tests(unittest.TestCase):
    def test_a_coinbase_jwt_is_es256_and_carries_the_uri(self) -> None:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

        key = ec.generate_private_key(ec.SECP256R1())
        pem = key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode()
        token = venues._es256_jwt(
            "organizations/abc/apiKeys/xyz", pem, "GET", "api.coinbase.com", "/api/v3/brokerage/accounts"
        )
        header_b64, claims_b64, signature_b64 = token.split(".")

        def decode(part: str) -> dict[str, object]:
            padded = part + "=" * (-len(part) % 4)
            return json.loads(base64.urlsafe_b64decode(padded))

        self.assertEqual(decode(header_b64)["alg"], "ES256")
        self.assertEqual(decode(claims_b64)["uri"], "GET api.coinbase.com/api/v3/brokerage/accounts")
        raw = base64.urlsafe_b64decode(signature_b64 + "=" * (-len(signature_b64) % 4))
        r = int.from_bytes(raw[:32], "big")
        s = int.from_bytes(raw[32:], "big")
        key.public_key().verify(
            encode_dss_signature(r, s), f"{header_b64}.{claims_b64}".encode(), ec.ECDSA(hashes.SHA256())
        )


if __name__ == "__main__":
    unittest.main()
