"""MEXC and Kraken clients, against HTTP servers that recompute the signature.

The fake venues below are not mocks of our own functions: each one rebuilds the signature
the client claims to have sent, from the secret, and rejects the call when it does not
match. A passing test therefore proves the signing is right, not that one function called
another.

The permission question is covered too. Kraken's balance endpoint cannot report trade
permission, so the client must not claim it can trade - a connection that says "read only"
when it might be able to trade is safe; the reverse is not.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import threading
import unittest
from decimal import Decimal
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

import support  # noqa: F401  (must be imported before app modules)

from app.accounts import venues

MEXC_SECRET = "mexc-secret-value"
MEXC_KEY = "mexc-api-key-1234"
KRAKEN_SECRET_B64 = base64.b64encode(b"kraken-private-secret").decode()
KRAKEN_KEY = "kraken-api-key-abcd"


class BinanceOpenOrderReadTests(unittest.TestCase):
    def test_open_orders_are_signed_and_not_treated_as_empty_on_transport_failure(self) -> None:
        rows = [{"symbol": "BTCUSDT", "status": "NEW", "origQty": "0.01"}]
        with (
            patch("app.accounts.venues.time.time", return_value=1.0),
            patch("app.accounts.venues._request", return_value=(200, rows)) as request,
        ):
            result = venues.BinanceClient(base_url="https://api.binance.test").fetch_orders(
                {"api_key": "binance-key", "api_secret": "binance-secret"}
            )
        self.assertEqual(result[0]["symbol"], "BTCUSDT")
        args, kwargs = request.call_args
        self.assertEqual(args[0], "https://api.binance.test")
        self.assertIn("/api/v3/openOrders?", args[1])
        self.assertEqual(kwargs["headers"]["X-MBX-APIKEY"], "binance-key")
        query = dict(parse_qsl(urlsplit(args[1]).query))
        signature = query.pop("signature")
        canonical = "&".join(f"{key}={value}" for key, value in sorted(query.items()))
        expected = hmac.new(b"binance-secret", canonical.encode(), hashlib.sha256).hexdigest()
        self.assertEqual(signature, expected)

    def test_open_orders_server_failure_is_not_an_empty_list(self) -> None:
        with patch("app.accounts.venues._request", return_value=(503, {"msg": "offline"})):  # noqa: SIM117 - preserve explicit context lifetime
            with self.assertRaises(venues.VenueUnavailable):
                venues.BinanceClient().fetch_orders({"api_key": "key", "api_secret": "secret"})


class _MexcHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    mode = "ok"

    def do_GET(self) -> None:  # noqa: N802 - http.server naming
        if self.headers.get("X-MEXC-APIKEY") != MEXC_KEY:
            self._send(401, {"code": 700002, "msg": "Signature for this request is not valid."})
            return
        if _MexcHandler.mode == "unauthorized":
            self._send(401, {"code": 700002, "msg": "Signature for this request is not valid."})
            return
        parts = urlsplit(self.path)
        query = dict(parse_qsl(parts.query))
        signature = query.pop("signature", "")
        rebuilt = "&".join(f"{key}={value}" for key, value in query.items())
        expected = hmac.new(MEXC_SECRET.encode(), rebuilt.encode(), hashlib.sha256).hexdigest()
        if signature != expected:
            self._send(401, {"code": 700002, "msg": "Signature for this request is not valid."})
            return
        self._send(
            200,
            {
                "canTrade": True,
                "canWithdraw": False,
                "accountType": "SPOT",
                "balances": [
                    {"asset": "BTC", "free": "0.25000000", "locked": "0.00000000"},
                    {"asset": "USDT", "free": "900.00000000", "locked": "10.00000000"},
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


class _KrakenHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    mode = "ok"

    def do_GET(self) -> None:  # noqa: N802 - http.server naming
        if self.headers.get("API-Key") != KRAKEN_KEY:
            self._send(200, {"error": ["EAPI:Invalid key"], "result": {}})
            return
        parts = urlsplit(self.path)
        nonce = dict(parse_qsl(parts.query)).get("nonce", "")
        postdata = f"nonce={nonce}"
        digest = hashlib.sha256((nonce + postdata).encode()).digest()
        expected = base64.b64encode(
            hmac.new(
                base64.b64decode(KRAKEN_SECRET_B64), parts.path.encode() + digest, hashlib.sha512
            ).digest()
        ).decode()
        if self.headers.get("API-Sign") != expected:
            self._send(200, {"error": ["EAPI:Invalid signature"], "result": {}})
            return
        if _KrakenHandler.mode == "denied":
            self._send(200, {"error": ["EGeneral:Permission denied"], "result": {}})
            return
        self._send(200, {"error": [], "result": {"XXBT": "0.4000000000", "ZUSD": "250.0000"}})

    def _send(self, status: int, payload: dict[str, object]) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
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


class VenueClientCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mexc_server, cls.mexc_url = _serve(_MexcHandler)
        cls.kraken_server, cls.kraken_url = _serve(_KrakenHandler)

    @classmethod
    def tearDownClass(cls) -> None:
        for server in (cls.mexc_server, cls.kraken_server):
            server.shutdown()
            server.server_close()

    def setUp(self) -> None:
        _MexcHandler.mode = "ok"
        _KrakenHandler.mode = "ok"


class MexcTests(VenueClientCase):
    def test_a_correctly_signed_call_returns_the_balances_the_venue_reported(self) -> None:
        client = venues.MexcClient(self.mexc_url)
        account = client.fetch_account({"api_key": MEXC_KEY, "api_secret": MEXC_SECRET})
        self.assertEqual(account.venue, "mexc")
        self.assertTrue(account.can_trade)
        self.assertFalse(account.can_withdraw)
        self.assertEqual(
            {balance.asset: balance.total for balance in account.balances},
            {
                "BTC": Decimal("0.25"),
                "USDT": Decimal("910"),
            },
        )

    def test_a_bad_signature_is_an_auth_error_not_an_empty_account(self) -> None:
        client = venues.MexcClient(self.mexc_url)
        with self.assertRaises(venues.VenueAuthError):
            client.fetch_account({"api_key": MEXC_KEY, "api_secret": "wrong-secret"})

    def test_missing_credentials_are_refused_before_any_call(self) -> None:
        client = venues.MexcClient(self.mexc_url)
        with self.assertRaises(venues.CredentialIncomplete):
            client.fetch_account({"api_key": MEXC_KEY})

    def test_an_unreachable_host_is_unavailable_not_authenticated(self) -> None:
        client = venues.MexcClient("http://127.0.0.1:9")
        with self.assertRaises(venues.VenueUnavailable):
            client.fetch_account({"api_key": MEXC_KEY, "api_secret": MEXC_SECRET})

    def test_the_secret_never_appears_in_the_account_view(self) -> None:
        client = venues.MexcClient(self.mexc_url)
        account = client.fetch_account({"api_key": MEXC_KEY, "api_secret": MEXC_SECRET})
        self.assertNotIn(MEXC_SECRET, json.dumps(account.as_dict()))


class KrakenTests(VenueClientCase):
    def test_a_correctly_signed_call_returns_the_balances(self) -> None:
        client = venues.KrakenClient(self.kraken_url)
        account = client.fetch_account({"api_key": KRAKEN_KEY, "api_secret": KRAKEN_SECRET_B64})
        self.assertEqual(account.venue, "kraken")
        self.assertEqual(
            {balance.asset: balance.total for balance in account.balances},
            {"XXBT": Decimal("0.4"), "ZUSD": Decimal("250")},
        )

    def test_the_balance_endpoint_never_claims_trade_permission(self) -> None:
        client = venues.KrakenClient(self.kraken_url)
        account = client.fetch_account({"api_key": KRAKEN_KEY, "api_secret": KRAKEN_SECRET_B64})
        self.assertFalse(account.can_trade)
        self.assertFalse(account.can_withdraw)
        self.assertEqual(account.raw_status, "balance_read_only")

    def test_an_invalid_signature_is_an_auth_error(self) -> None:
        client = venues.KrakenClient(self.kraken_url)
        with self.assertRaises(venues.VenueAuthError):
            client.fetch_account(
                {"api_key": KRAKEN_KEY, "api_secret": base64.b64encode(b"not-the-secret").decode()}
            )

    def test_a_permission_denied_error_is_named(self) -> None:
        _KrakenHandler.mode = "denied"
        client = venues.KrakenClient(self.kraken_url)
        with self.assertRaises(venues.VenuePermissionError):
            client.fetch_account({"api_key": KRAKEN_KEY, "api_secret": KRAKEN_SECRET_B64})

    def test_an_unknown_key_is_an_auth_error(self) -> None:
        client = venues.KrakenClient(self.kraken_url)
        with self.assertRaises(venues.VenueAuthError):
            client.fetch_account({"api_key": "some-other-key", "api_secret": KRAKEN_SECRET_B64})


class RegistryTests(unittest.TestCase):
    def test_both_venues_are_in_the_catalogue_and_connectable(self) -> None:
        catalogue = {entry["venue"]: entry for entry in venues.catalogue()}
        for venue in ("mexc", "kraken"):
            with self.subTest(venue=venue):
                entry = catalogue[venue]
                self.assertTrue(entry["implemented"])
                self.assertEqual(entry["category"], "crypto")
                self.assertEqual(entry["credential_mode"], "key_and_secret")
                self.assertEqual(
                    [field["name"] for field in entry["credential_fields"]], ["api_key", "api_secret"]
                )

    def test_a_client_can_be_built_for_each(self) -> None:
        self.assertIsInstance(venues.client_for("mexc", "http://127.0.0.1:1"), venues.MexcClient)
        self.assertIsInstance(venues.client_for("kraken", "http://127.0.0.1:1"), venues.KrakenClient)

    def test_a_catalogue_only_venue_has_no_client(self) -> None:
        with self.assertRaises(venues.UnknownVenue):
            venues.client_for("mt5", "http://127.0.0.1:1")

    def test_only_deriv_and_binance_declare_an_order_path(self) -> None:
        declared = {entry["venue"] for entry in venues.catalogue() if entry["supports_orders"]}
        self.assertEqual(declared, {"deriv", "binance"})


if __name__ == "__main__":
    unittest.main()
