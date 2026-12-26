"""Universal stock tracking: exchange registry, ledger maths, FX, valuation, sources, HTTP.

Each test names the claim it defends. The two that matter most: a tracking-only exchange can
never route an order, and a price is never presented as live when it is delayed or stale.
"""

from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)
from fastapi.testclient import TestClient

from app.main import app
from app.stocks import exchanges as registry
from app.stocks import holdings as ledger
from app.stocks.sources import (
    DataSource,
    DataUnavailable,
    SourceKind,
    SourceQuote,
    SourceRegistry,
    SourceStatus,
    default_registry,
)

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
PASSWORD = "password1234"


def tx(
    kind: str,
    quantity: str,
    price: str,
    *,
    at: datetime = NOW,
    symbol: str = "CRDB",
    exchange: str = "DSE",
    ccy: str = "TZS",
    fees: str = "0",
    taxes: str = "0",
) -> ledger.Transaction:
    return ledger.Transaction(
        exchange=exchange,
        symbol=symbol,
        kind=ledger.TxKind(kind),
        quantity=Decimal(quantity),
        price=Decimal(price),
        currency=ccy,
        at=at,
        fees=Decimal(fees),
        taxes=Decimal(taxes),
    )


class ExchangeRegistryTests(unittest.TestCase):
    def test_the_required_exchanges_are_registered(self) -> None:
        for code in (
            "DSE",
            "NSE",
            "NGX",
            "TSE",
            "TSX",
            "LSE",
            "NYSE",
            "NASDAQ",
            "JSE",
            "EURONEXT",
            "SIX",
            "XETRA",
            "HKEX",
            "SSE",
            "SZSE",
            "TWSE",
            "ASX",
            "SGX",
            "KRX",
            "B3",
            "BSE",
            "IDX",
            "MYX",
            "SET",
            "TADAWUL",
            "ADX",
            "QSE",
            "EGX",
        ):
            with self.subTest(code=code):
                self.assertIn(code, registry.EXCHANGES)

    def test_no_exchange_claims_execution_without_an_active_route(self) -> None:
        self.assertEqual(registry.coverage()["executable"], 0)
        for exchange in registry.EXCHANGES.values():
            with self.subTest(code=exchange.code):
                self.assertFalse(exchange.execution_capable)

    def test_a_declared_route_is_not_an_active_route(self) -> None:
        lse = registry.get("LSE")
        self.assertIn("ibkr", lse.declared_routes)
        self.assertEqual(lse.active_routes, ())
        self.assertFalse(lse.execution_capable)

    def test_execution_on_a_tracking_only_exchange_is_refused(self) -> None:
        for code in ("DSE", "LSE", "NSE", "TSE", "NYSE"):
            with self.subTest(code=code), self.assertRaises(registry.TrackingOnlyError):
                registry.assert_executable(code)

    def test_an_unknown_exchange_is_not_silently_created(self) -> None:
        with self.assertRaises(registry.ExchangeError):
            registry.get("MOON")

    def test_search_filters_by_region_and_name(self) -> None:
        africa = registry.search(region="Africa")
        self.assertIn("DSE", [exchange.code for exchange in africa])
        self.assertTrue(all(exchange.region == "Africa" for exchange in africa))
        self.assertIn("LSE", [exchange.code for exchange in registry.search("london")])

    def test_every_exchange_reports_its_listing_currency(self) -> None:
        for exchange in registry.EXCHANGES.values():
            with self.subTest(code=exchange.code):
                self.assertEqual(len(exchange.currency), 3)
                self.assertTrue(exchange.tracking_capable)


class LedgerTests(unittest.TestCase):
    def test_a_purchase_sets_cost_basis_including_fees(self) -> None:
        portfolio = ledger.build((tx("buy", "100", "1000", fees="5000"),))
        position = portfolio.positions()[0]
        self.assertEqual(position.shares, Decimal("100"))
        self.assertEqual(position.cost_basis, Decimal("105000"))
        self.assertEqual(position.average_cost, Decimal("1050"))

    def test_a_partial_sale_realises_profit_against_fifo_cost(self) -> None:
        portfolio = ledger.build(
            (
                tx("buy", "100", "100", at=NOW - timedelta(days=10)),
                tx("buy", "100", "200", at=NOW - timedelta(days=5)),
                tx("sell", "150", "300", at=NOW),
            )
        )
        position = portfolio.positions()[0]
        self.assertEqual(position.shares, Decimal("50"))
        self.assertEqual(position.realized, Decimal("25000"))
        self.assertEqual(position.average_cost, Decimal("200"))

    def test_a_split_changes_quantity_and_unit_cost_not_value(self) -> None:
        portfolio = ledger.build((tx("buy", "10", "100"), tx("split", "2", "0")))
        position = portfolio.positions()[0]
        self.assertEqual(position.shares, Decimal("20"))
        self.assertEqual(position.average_cost, Decimal("50"))
        self.assertEqual(position.cost_basis, Decimal("1000"))

    def test_a_dividend_is_income_not_a_cost_basis_change(self) -> None:
        portfolio = ledger.build((tx("buy", "100", "10"), tx("dividend", "100", "2", taxes="50")))
        position = portfolio.positions()[0]
        self.assertEqual(position.dividends, Decimal("150"))
        self.assertEqual(position.cost_basis, Decimal("1000"))

    def test_overselling_is_refused(self) -> None:
        with self.assertRaises(ledger.LedgerError):
            ledger.build((tx("buy", "10", "100"), tx("sell", "11", "100")))

    def test_mixing_currencies_without_conversion_is_refused(self) -> None:
        with self.assertRaises(ledger.LedgerError):
            ledger.build((tx("buy", "10", "100", ccy="TZS"), tx("buy", "5", "3", ccy="USD")))

    def test_out_of_order_transactions_are_refused(self) -> None:
        portfolio = ledger.Portfolio()
        portfolio.add(tx("buy", "10", "100", at=NOW))
        with self.assertRaises(ledger.LedgerError):
            portfolio.add(tx("buy", "1", "100", at=NOW - timedelta(days=1)))

    def test_a_negative_quantity_is_refused(self) -> None:
        with self.assertRaises(ledger.LedgerError):
            tx("buy", "-5", "100")


class FxTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fx = ledger.FxTable(max_age_hours=24)
        self.fx.add("USD", "TZS", Decimal("2500"), NOW - timedelta(hours=2))

    def test_a_dated_rate_converts(self) -> None:
        self.assertEqual(self.fx.convert(Decimal("10"), "USD", "TZS", NOW), Decimal("25000.00"))

    def test_the_inverse_rate_is_used_when_only_one_direction_exists(self) -> None:
        result = self.fx.convert(Decimal("2500"), "TZS", "USD", NOW)
        self.assertEqual(result, Decimal("1.00"))

    def test_a_stale_rate_is_refused_rather_than_extrapolated(self) -> None:
        with self.assertRaises(ledger.LedgerError):
            self.fx.convert(Decimal("1"), "USD", "TZS", NOW + timedelta(days=5))

    def test_a_missing_rate_is_refused(self) -> None:
        with self.assertRaises(ledger.LedgerError):
            self.fx.convert(Decimal("1"), "GBP", "TZS", NOW)


class ValuationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.portfolio = ledger.build(
            (
                tx("buy", "100", "1000", at=NOW - timedelta(days=30), ccy="TZS"),
                tx("buy", "10", "20", at=NOW - timedelta(days=10), symbol="VOD", ccy="GBP"),
            )
        )
        self.fx = ledger.FxTable()
        self.fx.add("GBP", "TZS", Decimal("3000"), NOW - timedelta(hours=1))

    def test_a_live_price_values_the_holding(self) -> None:
        quotes = {("DSE", "CRDB"): ledger.Quote(Decimal("1200"), "TZS", NOW, "dse_official")}
        fx_rates = self.fx
        fx_rates.add("GBP", "TZS", Decimal("3000"), NOW)
        result = self.portfolio.valuation(quotes, fx_rates, target="TZS", now=NOW)
        row = next(r for r in result["rows"] if r["symbol"] == "CRDB")
        self.assertEqual(row["price_status"], "live")
        self.assertEqual(row["market_value"], "120000.00")
        self.assertEqual(row["unrealized"], "20000.00")

    def test_a_stale_price_is_labelled_and_the_report_is_partial(self) -> None:
        quotes = {
            ("DSE", "CRDB"): ledger.Quote(Decimal("1200"), "TZS", NOW - timedelta(hours=5), "dse_official")
        }
        result = self.portfolio.valuation(quotes, self.fx, target="TZS", now=NOW)
        row = next(r for r in result["rows"] if r["symbol"] == "CRDB")
        self.assertEqual(row["price_status"], "stale")
        self.assertEqual(result["data_status"], "partial")
        self.assertTrue(any("stale" in note for note in result["data_notes"]))

    def test_a_delayed_price_is_never_called_live(self) -> None:
        quotes = {("DSE", "CRDB"): ledger.Quote(Decimal("1200"), "TZS", NOW, "broker_eod", 15)}
        result = self.portfolio.valuation(quotes, self.fx, target="TZS", now=NOW)
        self.assertEqual(result["rows"][0]["price_status"], "delayed")

    def test_a_missing_price_is_unavailable_not_zero(self) -> None:
        result = self.portfolio.valuation({}, self.fx, target="TZS", now=NOW)
        row = next(r for r in result["rows"] if r["symbol"] == "CRDB")
        self.assertEqual(row["price_status"], "unavailable")
        self.assertIsNone(row["market_value"])
        self.assertEqual(result["data_status"], "partial")

    def test_a_quote_in_the_wrong_currency_is_refused(self) -> None:
        quotes = {("DSE", "CRDB"): ledger.Quote(Decimal("5"), "USD", NOW, "mislabelled")}
        with self.assertRaises(ledger.LedgerError):
            self.portfolio.valuation(quotes, self.fx, target="TZS", now=NOW)

    def test_allocation_is_a_share_of_valued_holdings(self) -> None:
        quotes = {
            ("DSE", "CRDB"): ledger.Quote(Decimal("1200"), "TZS", NOW, "dse_official"),
            ("DSE", "VOD"): ledger.Quote(Decimal("30"), "GBP", NOW, "lse_official"),
        }
        result = self.portfolio.valuation(quotes, self.fx, target="TZS", now=NOW)
        total = sum(Decimal(str(row["allocation_pct"])) for row in result["rows"])
        self.assertAlmostEqual(float(total), 100.0, places=2)


class CsvTests(unittest.TestCase):
    HEADER = "exchange,symbol,kind,quantity,price,currency,traded_at\n"

    def test_a_valid_file_imports_every_row(self) -> None:
        rows = ledger.import_csv(
            self.HEADER + "DSE,CRDB,buy,100,1000,TZS,2026-01-05T00:00:00+03:00\n"
            "LSE,VOD,buy,10,20,GBP,2026-01-06T00:00:00+00:00\n"
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].exchange, "DSE")

    def test_a_bad_header_is_refused(self) -> None:
        with self.assertRaises(ledger.LedgerError):
            ledger.import_csv("symbol,qty\nCRDB,100\n")

    def test_a_bad_row_names_its_line(self) -> None:
        with self.assertRaises(ledger.LedgerError) as caught:
            ledger.import_csv(self.HEADER + "DSE,CRDB,buy,not-a-number,1000,TZS,2026-01-05T00:00:00+00:00\n")
        self.assertIn("line 2", str(caught.exception))

    def test_an_empty_file_is_not_a_zero_holding(self) -> None:
        with self.assertRaises(ledger.LedgerError):
            ledger.import_csv(self.HEADER)


class SourceTests(unittest.TestCase):
    def test_nothing_is_available_until_a_feed_is_provisioned(self) -> None:
        known = default_registry()
        self.assertTrue(known.sources)
        self.assertFalse(any(source.usable for source in known.sources.values()))

    def test_a_missing_feed_produces_a_named_failure_not_a_price(self) -> None:
        with self.assertRaises(DataUnavailable) as caught:
            default_registry().fetch("DSE", "CRDB", now=NOW)
        message = str(caught.exception)
        self.assertIn("dse_official", message)
        self.assertIn("license_required", message)

    def test_failover_moves_to_the_next_usable_source(self) -> None:
        known = SourceRegistry()
        known.add(
            DataSource("a", "DSE", SourceKind.LICENSED_API, "broken", "intraday", 0, SourceStatus.AVAILABLE)
        )
        known.add(
            DataSource("b", "DSE", SourceKind.LICENSED_API, "working", "intraday", 15, SourceStatus.AVAILABLE)
        )

        class Broken:
            def quote(self, symbol: str, *, now: datetime) -> SourceQuote:
                raise OSError("feed down")

        class Working:
            def quote(self, symbol: str, *, now: datetime) -> SourceQuote:
                return SourceQuote(Decimal("1200"), "TZS", now, 15)

        result = known.fetch("DSE", "CRDB", now=NOW, feeds={"a": Broken(), "b": Working()})
        self.assertEqual(result["source"], "b")
        self.assertEqual(result["delay_minutes"], 15)
        self.assertEqual(result["attempts"][0], ("a", "OSError"))

    def test_a_feed_reporting_another_currency_is_rejected(self) -> None:
        known = SourceRegistry()
        known.add(
            DataSource(
                "a", "DSE", SourceKind.LICENSED_API, "mislabelled", "intraday", 0, SourceStatus.AVAILABLE
            )
        )

        class WrongCurrency:
            def quote(self, symbol: str, *, now: datetime) -> SourceQuote:
                return SourceQuote(Decimal("5"), "USD", now)

        with self.assertRaises(DataUnavailable):
            known.fetch("DSE", "CRDB", now=NOW, feeds={"a": WrongCurrency()})

    def test_health_counts_sources_by_status(self) -> None:
        health = default_registry().health(now=NOW)
        self.assertEqual(health["sources"], 3)
        self.assertIn("license_required", health["by_status"])


class StocksApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()
        cls.client = TestClient(app)

    def setUp(self) -> None:
        support.fresh_database()
        response = self.client.post(
            "/api/auth/register", json={"email": "stocks@example.com", "password": PASSWORD}
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.token = str(response.json()["access_token"])
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def add(self, **overrides: object) -> dict[str, object]:
        body = {
            "exchange": "DSE",
            "symbol": "CRDB",
            "kind": "buy",
            "quantity": "100",
            "price": "1000",
            "currency": "TZS",
            "traded_at": "2026-01-05T09:00:00+03:00",
            "fees": "0",
            "taxes": "0",
        }
        body.update(overrides)
        response = self.client.post("/api/stocks/holdings", json=body, headers=self.headers)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_a_dse_holding_can_be_registered_manually(self) -> None:
        self.add()
        rows = self.client.get("/api/stocks/holdings", headers=self.headers).json()
        self.assertEqual(rows["positions"][0]["symbol"], "CRDB")
        self.assertEqual(rows["positions"][0]["shares"], "100")

    def test_an_lse_holding_needs_no_execution_broker(self) -> None:
        self.add(exchange="LSE", symbol="VOD", currency="GBP", price="20")
        rows = self.client.get("/api/stocks/holdings", headers=self.headers).json()
        self.assertEqual(rows["positions"][0]["exchange"], "LSE")

    def test_holdings_survive_a_new_client(self) -> None:
        self.add()
        fresh = TestClient(app)
        rows = fresh.get("/api/stocks/holdings", headers=self.headers).json()
        self.assertEqual(len(rows["positions"]), 1)

    def test_valuation_uses_a_recorded_quote_and_rate(self) -> None:
        self.add()
        self.client.post(
            "/api/stocks/quotes",
            headers=self.headers,
            json={
                "exchange": "DSE",
                "symbol": "CRDB",
                "price": "1200",
                "currency": "TZS",
                "as_of": "2026-12-24T11:59:00+00:00",
                "source": "dse_official",
            },
        )
        response = self.client.get(
            "/api/stocks/portfolio?target=TZS&now=2026-12-24T12:00:00Z", headers=self.headers
        )
        self.assertEqual(response.status_code, 200, response.text)
        valuation = response.json()["valuation"]
        self.assertEqual(valuation["rows"][0]["price_status"], "live")
        self.assertEqual(valuation["rows"][0]["market_value"], "120000.00")

    def test_missing_fx_rate_is_reported_not_guessed(self) -> None:
        self.add(exchange="LSE", symbol="VOD", currency="GBP", price="20")
        response = self.client.get(
            "/api/stocks/portfolio?target=TZS&now=2026-12-24T12:00:00Z", headers=self.headers
        )
        self.assertEqual(response.status_code, 409)
        self.assertIn("rate", response.json()["detail"].lower())

    def test_a_tracking_only_exchange_is_never_executable(self) -> None:
        for code in ("DSE", "LSE", "NSE", "TSE"):
            with self.subTest(code=code):
                body = self.client.get(f"/api/stocks/guard/{code}", headers=self.headers).json()
                self.assertFalse(body["allowed"])

    def test_the_exchange_directory_lists_real_exchanges(self) -> None:
        body = self.client.get("/api/stocks/exchanges", headers=self.headers).json()
        codes = {exchange["code"] for exchange in body["exchanges"]}
        self.assertGreaterEqual(len(codes), 30)
        self.assertIn("DSE", codes)
        self.assertEqual(body["coverage"]["executable"], 0)

    def test_csv_import_is_atomic(self) -> None:
        bad = (
            "exchange,symbol,kind,quantity,price,currency,traded_at\n"
            "DSE,CRDB,buy,100,1000,TZS,2026-01-05T00:00:00+00:00\n"
            "DSE,NMB,buy,oops,1000,TZS,2026-01-06T00:00:00+00:00\n"
        )
        response = self.client.post("/api/stocks/holdings/import", json={"text": bad}, headers=self.headers)
        self.assertEqual(response.status_code, 422)
        rows = self.client.get("/api/stocks/holdings", headers=self.headers).json()
        self.assertEqual(rows["positions"], [])

    def test_data_sources_are_declared_with_their_status(self) -> None:
        body = self.client.get("/api/stocks/sources?exchange=DSE", headers=self.headers).json()
        self.assertTrue(body["sources"])
        self.assertTrue(all(not source["usable"] for source in body["sources"]))
        self.assertIn("dse_official", {source["key"] for source in body["sources"]})

    def test_a_viewer_cannot_write_a_transaction(self) -> None:
        from app.database import SessionLocal
        from app.models import UserRole
        from app.security import assign_role

        response = self.client.post(
            "/api/auth/register", json={"email": "viewer@example.com", "password": PASSWORD}
        )
        user_id = int(response.json()["user"]["id"])
        with SessionLocal() as db:
            db.query(UserRole).filter(UserRole.user_id == user_id).delete()
            db.flush()
            assign_role(db, user_id, "viewer")
            db.commit()
        token = str(response.json()["access_token"])
        denied = self.client.post(
            "/api/stocks/holdings",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "exchange": "DSE",
                "symbol": "CRDB",
                "kind": "buy",
                "quantity": "1",
                "price": "1",
                "currency": "TZS",
                "traded_at": "2026-01-05T09:00:00+03:00",
            },
        )
        self.assertIn(denied.status_code, (401, 403))

    def test_one_user_cannot_read_another_users_holdings(self) -> None:
        self.add()
        other = self.client.post(
            "/api/auth/register", json={"email": "other@example.com", "password": PASSWORD}
        )
        token = str(other.json()["access_token"])
        rows = self.client.get("/api/stocks/holdings", headers={"Authorization": f"Bearer {token}"}).json()
        self.assertEqual(rows["positions"], [])


if __name__ == "__main__":
    unittest.main()
