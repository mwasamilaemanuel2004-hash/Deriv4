"""The Deriv REST client: states it reports, and the calls it refuses to invent."""

from __future__ import annotations

import json
import unittest

import support  # noqa: F401  (must be imported before app modules)

from app.integrations.deriv_rest import (
    ACCOUNTS_PATH,
    MISSING_PATHS,
    DerivAuthRequired,
    DerivRestClient,
    DerivRestError,
    parse_accounts,
    probe_rest,
)


def _transport(status: int, body: bytes = b"{}"):
    def call(url: str, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
        call.last_url = url  # type: ignore[attr-defined]
        call.last_headers = headers  # type: ignore[attr-defined]
        return status, body

    return call


class ProbeTests(unittest.TestCase):
    def test_a_401_means_the_endpoint_exists_and_needs_a_token(self) -> None:
        probe = probe_rest(transport=_transport(401, b'{"error":"Missing authorization header"}'))
        self.assertEqual(probe.status, 401)
        self.assertEqual(probe.state, "CONFIGURATION_REQUIRED")
        self.assertIn("requires an account token", probe.detail)

    def test_a_403_is_treated_as_configuration_not_as_a_connection(self) -> None:
        self.assertEqual(probe_rest(transport=_transport(403)).state, "CONFIGURATION_REQUIRED")

    def test_a_200_without_a_token_is_read_only_at_best(self) -> None:
        self.assertEqual(probe_rest(transport=_transport(200)).state, "CONNECTED_READ_ONLY")

    def test_a_530_is_unavailable_not_connected(self) -> None:
        probe = probe_rest(transport=_transport(530))
        self.assertEqual(probe.state, "UNAVAILABLE")
        self.assertIn("provider-side failure", probe.detail)

    def test_a_429_is_restricted(self) -> None:
        self.assertEqual(probe_rest(transport=_transport(429)).state, "RESTRICTED")

    def test_a_transport_failure_is_disconnected(self) -> None:
        def broken(url: str, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
            raise DerivRestError("dns failure")

        probe = probe_rest(transport=broken)
        self.assertIsNone(probe.status)
        self.assertEqual(probe.state, "DISCONNECTED")

    def test_the_probe_hits_the_accounts_path(self) -> None:
        call = _transport(401)
        probe_rest(transport=call)
        self.assertTrue(call.last_url.endswith(ACCOUNTS_PATH))  # type: ignore[attr-defined]

    def test_no_token_is_sent_when_none_is_given(self) -> None:
        call = _transport(401)
        probe_rest(transport=call)
        self.assertNotIn("Authorization", call.last_headers)  # type: ignore[attr-defined]


class ClientTests(unittest.TestCase):
    def test_an_unauthenticated_client_refuses_before_sending_anything(self) -> None:
        called = {"count": 0}

        def transport(url: str, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
            called["count"] += 1
            return 200, b"[]"

        client = DerivRestClient(transport=transport)
        self.assertFalse(client.authenticated)
        with self.assertRaises(DerivAuthRequired):
            client.accounts()
        self.assertEqual(called["count"], 0)

    def test_an_authenticated_client_sends_a_bearer_token(self) -> None:
        call = _transport(200, json.dumps([{"account_id": "CR123", "currency": "USD"}]).encode())
        accounts = DerivRestClient("secret-token", transport=call).accounts()
        self.assertEqual(call.last_headers["Authorization"], "Bearer secret-token")  # type: ignore[attr-defined]
        self.assertEqual(accounts[0].account_id, "CR123")
        self.assertEqual(accounts[0].currency, "USD")

    def test_a_non_200_answer_is_an_error_not_an_empty_account_list(self) -> None:
        client = DerivRestClient("token", transport=_transport(401))
        with self.assertRaises(DerivRestError):
            client.accounts()

    def test_a_body_that_is_not_json_is_an_error(self) -> None:
        client = DerivRestClient("token", transport=_transport(200, b"<html>"))
        with self.assertRaises(DerivRestError):
            client.accounts()

    def test_the_order_path_is_declared_missing_rather_than_guessed(self) -> None:
        path = DerivRestClient().order_path()
        self.assertFalse(path["implemented"])
        self.assertIn("no documented order path", str(path["reason"]))
        self.assertEqual(path["documented_endpoints"]["accounts"], ACCOUNTS_PATH)
        self.assertTrue(MISSING_PATHS)


class ParserTests(unittest.TestCase):
    def test_a_bare_list_is_read(self) -> None:
        accounts = parse_accounts([{"account_id": "A1"}, {"account_id": "A2"}])
        self.assertEqual([a.account_id for a in accounts], ["A1", "A2"])

    def test_a_data_wrapper_is_read(self) -> None:
        self.assertEqual(parse_accounts({"data": [{"id": "X"}]})[0].account_id, "X")

    def test_an_accounts_wrapper_is_read(self) -> None:
        self.assertEqual(parse_accounts({"accounts": [{"loginid": "Y"}]})[0].account_id, "Y")

    def test_missing_fields_stay_none_rather_than_being_filled_in(self) -> None:
        account = parse_accounts([{"account_id": "A1"}])[0]
        self.assertIsNone(account.currency)
        self.assertIsNone(account.account_type)

    def test_rows_without_an_identifier_are_skipped(self) -> None:
        self.assertEqual(parse_accounts([{"currency": "USD"}]), [])

    def test_an_unexpected_payload_is_an_error(self) -> None:
        with self.assertRaises(DerivRestError):
            parse_accounts("not a payload")


if __name__ == "__main__":
    unittest.main()
