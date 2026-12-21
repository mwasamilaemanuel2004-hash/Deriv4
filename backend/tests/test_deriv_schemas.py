"""Every Deriv payload we can build is checked against Deriv's own JSON Schema.

The schema files in ``tests/fixtures/deriv_schemas`` were served by Deriv
(``ticks_history_request.schema.json``, ``ws_public_request.schema.json``,
``ws_real_request.schema.json`` and the partner/agent ones). Validating our requests
against them is the difference between "the payload looks right" and "the provider's
own contract accepts it".

This does not prove an account exists or that an order will fill. It proves the
request cannot be rejected for its shape, which is the part we control.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import Any

import jsonschema

import support  # noqa: F401  (must be imported before app modules)

from app.deriv_requests import (
    GRANULARITIES,
    DerivRequestError,
    active_symbols_request,
    authorize_request,
    buy_request,
    proposal_request,
    ticks_history_candles,
    ticks_history_ticks,
)

SCHEMAS = Path(__file__).parent / "fixtures" / "deriv_schemas"


def _schema(name: str) -> dict[str, Any]:
    return json.loads((SCHEMAS / name).read_text())


def _validate(payload: dict[str, Any], schema_name: str) -> None:
    jsonschema.validate(instance=payload, schema=_schema(schema_name))


class TicksHistorySchemaTests(unittest.TestCase):
    def test_the_shipped_schema_is_the_one_deriv_serves(self) -> None:
        schema = _schema("ticks_history_request.schema.json")
        self.assertEqual(schema["title"], "Ticks History (request)")
        self.assertIn("ticks_history", schema["required"])
        self.assertIn("end", schema["required"])

    def test_a_tick_request_conforms(self) -> None:
        _validate(ticks_history_ticks("R_100", count=500), "ticks_history_request.schema.json")

    def test_a_candle_request_conforms(self) -> None:
        _validate(
            ticks_history_candles("R_100", granularity=60, count=500),
            "ticks_history_request.schema.json",
        )

    def test_every_granularity_we_accept_conforms(self) -> None:
        for granularity in GRANULARITIES:
            with self.subTest(granularity=granularity):
                payload = ticks_history_candles("R_100", granularity=granularity)
                _validate(payload, "ticks_history_request.schema.json")
                self.assertEqual(payload["granularity"], granularity)

    def test_a_granularity_deriv_does_not_accept_is_refused_before_the_socket(self) -> None:
        for granularity in (30, 45, 6000, 172800):
            with self.subTest(granularity=granularity), self.assertRaises(DerivRequestError):
                ticks_history_candles("R_100", granularity=granularity)

    def test_a_bad_symbol_shape_is_caught_by_the_schema(self) -> None:
        # The schema pattern is ^\w{2,30}$; a hyphen is not a word character.
        with self.assertRaises(jsonschema.ValidationError):
            _validate(ticks_history_ticks("R-100"), "ticks_history_request.schema.json")

    def test_end_must_be_latest_or_an_epoch(self) -> None:
        payload = ticks_history_ticks("R_100")
        payload["end"] = "tomorrow"
        with self.assertRaises(jsonschema.ValidationError):
            _validate(payload, "ticks_history_request.schema.json")

    def test_an_unknown_field_is_rejected(self) -> None:
        payload = ticks_history_ticks("R_100")
        payload["style"] = "heikin_ashi"
        with self.assertRaises(jsonschema.ValidationError):
            _validate(payload, "ticks_history_request.schema.json")

    def test_a_zero_count_is_refused(self) -> None:
        with self.assertRaises(DerivRequestError):
            ticks_history_ticks("R_100", count=0)
        with self.assertRaises(DerivRequestError):
            ticks_history_candles("R_100", count=0)


class OtherSchemaTests(unittest.TestCase):
    def test_authorize_payload_has_a_token(self) -> None:
        self.assertEqual(authorize_request("abc"), {"authorize": "abc"})
        with self.assertRaises(DerivRequestError):
            authorize_request("")

    def test_active_symbols_payload_names_a_landing_company(self) -> None:
        self.assertEqual(active_symbols_request()["landing_company"], "svg")

    def test_proposal_payload_is_a_quote_not_a_purchase(self) -> None:
        payload = proposal_request(symbol="R_100", contract_type="CALL", stake="10.00", duration=5)
        self.assertEqual(payload["proposal"], 1)
        self.assertNotIn("buy", payload)

    def test_buy_payload_names_the_contract(self) -> None:
        self.assertEqual(buy_request("123", price="10.00"), {"buy": "123", "price": "10.00"})
        with self.assertRaises(DerivRequestError):
            buy_request("", price="10.00")

    def test_the_real_upgrade_schema_requires_an_otp(self) -> None:
        schema = _schema("ws_real_request.schema.json")
        self.assertEqual(schema["required"], ["query"])
        with self.assertRaises(jsonschema.ValidationError):
            _validate({"query": {}}, "ws_real_request.schema.json")
        _validate({"query": {"otp": "abc123"}}, "ws_real_request.schema.json")

    def test_every_shipped_schema_parses_and_declares_a_title(self) -> None:
        files = sorted(SCHEMAS.glob("*.schema.json"))
        self.assertEqual(len(files), 7)
        for path in files:
            with self.subTest(schema=path.name):
                schema = json.loads(path.read_text())
                self.assertTrue(schema.get("title"))


if __name__ == "__main__":
    unittest.main()
