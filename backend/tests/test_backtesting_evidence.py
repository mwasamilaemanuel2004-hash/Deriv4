"""Evidence the department now produces itself.

Four questions used to be answered by whoever was asking: can this record be
reproduced, did it beat doing nothing, what did the demo actually earn, and do two
strategies carry the same risk. Each test here runs the code that answers one of
them, against a series or a set of fills whose arithmetic can be checked by hand.
"""

import random
import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)
from fastapi.testclient import TestClient

from app.backtesting import benchmark, campaign, demo, portfolio, provenance
from app.data import datasets
from app.database import SessionLocal
from app.main import app
from app.models import Execution, Order, Role, User, UserRole
from app.research import backtest, strategies
from app.research.backtest import CostModel
from app.research.series import PriceSeries
from app.security import assign_role

PASSWORD = "password1234"


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def series(prices: tuple[float, ...], symbol: str = "R_100", division: str = "deriv") -> PriceSeries:
    return PriceSeries(
        symbol=symbol,
        division=division,
        source="synthetic series (test, not market data)",
        prices=prices,
    )


def walk(bars: int = 400, seed: int = 5, symbol: str = "R_100", division: str = "deriv") -> PriceSeries:
    generator = random.Random(seed)
    price = 100.0
    prices: list[float] = []
    for _ in range(bars):
        price *= 1.0 + generator.gauss(0.0, 0.004)
        prices.append(round(price, 5))
    return series(tuple(prices), symbol=symbol, division=division)


class ProvenanceTests(unittest.TestCase):
    def test_the_same_series_stamps_the_same_way(self) -> None:
        one = provenance.stamp(walk())
        two = provenance.stamp(walk())
        self.assertEqual(one.series_fingerprint, two.series_fingerprint)
        self.assertEqual(one.bars, 400)

    def test_a_record_reproduces_against_its_own_series(self) -> None:
        value = walk()
        result = provenance.verify(provenance.stamp(value).as_dict(), value)
        self.assertEqual(result.status, "MATCH")
        self.assertTrue(result.reproducible)

    def test_a_changed_price_is_a_mismatch(self) -> None:
        original = walk()
        altered = series(tuple(price * 1.001 for price in original.prices))
        result = provenance.verify(provenance.stamp(original).as_dict(), altered)
        self.assertEqual(result.status, "MISMATCH")
        self.assertTrue(any("not the one the record was made from" in reason for reason in result.reasons))

    def test_a_changed_engine_is_a_mismatch(self) -> None:
        value = walk()
        stored = {**provenance.stamp(value).as_dict(), "engine_version": "backtest/0"}
        result = provenance.verify(stored, value)
        self.assertEqual(result.status, "MISMATCH")
        self.assertTrue(any("the engine changed" in reason for reason in result.reasons))

    def test_an_unstamped_record_is_unavailable_not_a_match(self) -> None:
        result = provenance.verify(None, walk())
        self.assertEqual(result.status, "UNAVAILABLE")
        self.assertFalse(result.reproducible)
        self.assertTrue(any("before stamping" in reason for reason in result.reasons))

    def test_malformed_provenance_is_unavailable(self) -> None:
        result = provenance.verify({"engine_version": 1}, walk())
        self.assertEqual(result.status, "UNAVAILABLE")

    def test_a_different_seed_is_a_mismatch(self) -> None:
        value = walk()
        stored = provenance.stamp(value, seed=7).as_dict()
        result = provenance.verify(stored, value, seed=8)
        self.assertEqual(result.status, "MISMATCH")
        self.assertTrue(any("seed differs" in reason for reason in result.reasons))


class BenchmarkTests(unittest.TestCase):
    def test_a_flat_series_returns_minus_the_costs(self) -> None:
        flat = series(tuple([100.0] * 60))
        measured = benchmark.buy_and_hold(flat, costs=CostModel(fee_bps=0.0, spread_bps=1.0, slippage_bps=0.5))
        self.assertAlmostEqual(measured.net_return_pct, -0.015, places=6)
        self.assertEqual(measured.max_drawdown_pct, 0.0)
        self.assertEqual(measured.bars, 60)

    def test_a_rising_series_is_measured_gross_minus_costs(self) -> None:
        rising = series(tuple(100.0 + index for index in range(50)))
        measured = benchmark.buy_and_hold(rising)
        self.assertAlmostEqual(measured.net_return_pct, 49.0 - 0.015, places=6)

    def test_a_drawdown_is_measured_on_the_way(self) -> None:
        path = tuple([100.0, 120.0, 60.0, 110.0] + [110.0] * 30)
        measured = benchmark.buy_and_hold(series(path))
        self.assertAlmostEqual(measured.max_drawdown_pct, 50.0, places=6)

    def test_the_verdicts_are_ordered_by_the_tolerance(self) -> None:
        measured = benchmark.buy_and_hold(series(tuple(100.0 + index for index in range(40))))
        base = measured.net_return_pct
        self.assertEqual(benchmark.compare(base + 5.0, measured).verdict, "OUTPERFORMED")
        self.assertEqual(benchmark.compare(base + 0.2, measured).verdict, "MATCHED")
        self.assertEqual(benchmark.compare(base - 5.0, measured).verdict, "UNDERPERFORMED")

    def test_a_negative_tolerance_is_refused(self) -> None:
        measured = benchmark.buy_and_hold(series(tuple([100.0] * 40)))
        with self.assertRaises(ValueError):
            benchmark.compare(1.0, measured, tolerance_pct=-1.0)

    def test_return_pct_needs_two_points(self) -> None:
        self.assertIsNone(benchmark.return_pct((100.0,)))
        self.assertAlmostEqual(benchmark.return_pct((100.0, 110.0)) or 0.0, 10.0, places=6)

    def test_an_unmeasured_record_has_no_block(self) -> None:
        self.assertEqual(benchmark.stored({"in_sample": {}}), {})


class PortfolioTests(unittest.TestCase):
    def test_two_identical_legs_are_one_bet(self) -> None:
        path = [100.0 + index for index in range(40)]
        report = portfolio.analyse(portfolio.legs_from_equity({"A": path, "B": list(path)}))
        self.assertEqual(report.verdict, "CONCENTRATED")
        self.assertAlmostEqual(report.average_correlation or 0.0, 1.0, places=6)

    def test_legs_that_move_differently_are_diversified(self) -> None:
        left = [100.0 + index for index in range(40)]
        right = [100.0 + (index % 2) for index in range(40)]
        report = portfolio.analyse(portfolio.legs_from_equity({"A": left, "B": right}))
        self.assertEqual(report.verdict, "DIVERSIFIED")

    def test_one_leg_cannot_be_correlated(self) -> None:
        report = portfolio.analyse(portfolio.legs_from_equity({"A": [100.0, 101.0, 102.0, 103.0]}))
        self.assertEqual(report.verdict, "INSUFFICIENT")
        self.assertIsNone(report.average_correlation)

    def test_legs_of_different_length_are_refused(self) -> None:
        with self.assertRaises(portfolio.PortfolioError):
            portfolio.analyse(
                portfolio.legs_from_equity(
                    {"A": [100.0, 101.0, 102.0], "B": [100.0, 101.0, 102.0, 103.0]}
                )
            )

    def test_a_flat_leg_has_no_variance(self) -> None:
        report = portfolio.analyse(
            portfolio.legs_from_equity(
                {"A": [100.0, 100.0, 100.0, 100.0], "B": [100.0, 101.0, 102.0, 103.0]}
            )
        )
        self.assertEqual(report.verdict, "INSUFFICIENT")
        self.assertTrue(any("no pair had variance" in reason for reason in report.reasons))

    def test_the_combined_curve_reports_its_own_drawdown(self) -> None:
        falling = [100.0, 80.0, 90.0, 70.0]
        report = portfolio.analyse(portfolio.legs_from_equity({"A": falling, "B": list(falling)}))
        self.assertAlmostEqual(report.combined_max_drawdown_pct, 30.0, places=6)

    def test_short_legs_are_refused(self) -> None:
        with self.assertRaises(portfolio.PortfolioError):
            portfolio.legs_from_equity({"A": [100.0, 101.0]})


class DemoTests(unittest.TestCase):
    def test_a_round_trip_is_matched_first_in_first_out(self) -> None:
        fills = (
            demo.Fill(symbol="X", side="buy", quantity=1.0, price=100.0, fee=0.1),
            demo.Fill(symbol="X", side="buy", quantity=1.0, price=110.0, fee=0.1),
            demo.Fill(symbol="X", side="sell", quantity=2.0, price=120.0, fee=0.1),
        )
        closed, open_quantity, fees = demo.match(fills)
        self.assertEqual(len(closed), 2)
        self.assertAlmostEqual(closed[0].entry_price, 100.0)
        self.assertAlmostEqual(closed[1].entry_price, 110.0)
        self.assertAlmostEqual(sum(trade.pnl for trade in closed), 30.0)
        self.assertEqual(open_quantity, {})
        self.assertAlmostEqual(fees, 0.3)

    def test_a_sell_larger_than_the_book_closes_only_what_was_bought(self) -> None:
        fills = (
            demo.Fill(symbol="X", side="buy", quantity=1.0, price=100.0, fee=0.0),
            demo.Fill(symbol="X", side="sell", quantity=5.0, price=120.0, fee=0.0),
        )
        closed, open_quantity, _fees = demo.match(fills)
        self.assertEqual(len(closed), 1)
        self.assertAlmostEqual(closed[0].pnl, 20.0)
        self.assertEqual(open_quantity, {})

    def test_no_fills_is_not_a_zero_result(self) -> None:
        evidence = demo.measure((), backtest_expectancy=10.0)
        self.assertEqual(evidence.status, "NO_FILLS")
        self.assertIsNone(evidence.consistency_vs_backtest)

    def test_an_open_position_is_reported_not_valued(self) -> None:
        fills = (demo.Fill(symbol="X", side="buy", quantity=1.0, price=100.0, fee=0.0),)
        evidence = demo.measure(fills, backtest_expectancy=10.0)
        self.assertEqual(evidence.status, "INSUFFICIENT")
        self.assertEqual(evidence.open_quantity, {"X": 1.0})
        self.assertEqual(evidence.realized_pnl, 0.0)

    def test_fewer_closed_trades_than_the_minimum_is_insufficient(self) -> None:
        fills = (
            demo.Fill(symbol="X", side="buy", quantity=1.0, price=100.0, fee=0.0),
            demo.Fill(symbol="X", side="sell", quantity=1.0, price=110.0, fee=0.0),
        )
        evidence = demo.measure(fills, backtest_expectancy=10.0, min_trades=20)
        self.assertEqual(evidence.status, "INSUFFICIENT")
        self.assertAlmostEqual(evidence.expectancy or 0.0, 10.0)

    def test_enough_closed_trades_produce_a_consistency_ratio(self) -> None:
        fills = []
        for _ in range(24):
            fills.append(demo.Fill(symbol="X", side="buy", quantity=1.0, price=100.0, fee=0.0))
            fills.append(demo.Fill(symbol="X", side="sell", quantity=1.0, price=110.0, fee=0.0))
        evidence = demo.measure(tuple(fills), backtest_expectancy=20.0, min_trades=20)
        self.assertEqual(evidence.status, "SUFFICIENT")
        self.assertEqual(evidence.trades, 24)
        self.assertAlmostEqual(evidence.consistency_vs_backtest or 0.0, 0.5)
        self.assertEqual(evidence.win_rate, 1.0)

    def test_a_zero_backtest_expectancy_has_no_ratio(self) -> None:
        fills = (
            demo.Fill(symbol="X", side="buy", quantity=1.0, price=100.0, fee=0.0),
            demo.Fill(symbol="X", side="sell", quantity=1.0, price=110.0, fee=0.0),
        )
        evidence = demo.measure(fills, backtest_expectancy=0.0)
        self.assertIsNone(evidence.consistency_vs_backtest)
        self.assertTrue(any("undefined" in reason for reason in evidence.reasons))

    def test_the_gate_payload_names_the_numbers_it_carries(self) -> None:
        evidence = demo.measure((), backtest_expectancy=None)
        payload = evidence.gate_payload
        self.assertEqual(payload["trades"], 0)
        self.assertIsNone(payload["consistency_vs_backtest"])
        self.assertEqual(payload["status"], "NO_FILLS")


class CampaignTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def test_an_empty_database_offers_no_cell(self) -> None:
        with SessionLocal() as db:
            plan = campaign.plan(db)
        self.assertEqual(plan.cells, ())
        self.assertEqual(plan.skipped, ())

    def test_a_short_dataset_is_skipped_with_the_reason(self) -> None:
        with SessionLocal() as db:
            datasets.ingest(db, series(tuple(100.0 + index for index in range(40))))
            db.commit()
            plan = campaign.plan(db)
        self.assertEqual(plan.cells, ())
        self.assertEqual(len(plan.skipped), 1)
        self.assertIn(f"fewer than the {campaign.minimum_bars()}", plan.skipped[0].reason)

    def test_a_usable_dataset_produces_one_cell_per_strategy(self) -> None:
        specs = [strategies.build_spec("trend.sma_cross", {"fast": 8, "slow": 30})]
        with SessionLocal() as db:
            datasets.ingest(db, walk())
            db.commit()
            plan = campaign.plan(db, strategies=specs)
        self.assertEqual(len(plan.cells), 1)
        self.assertEqual(plan.cells[0].strategy_key, "trend.sma_cross")
        self.assertEqual(plan.cells[0].symbol, "R_100")
        self.assertIsNotNone(plan.cells[0].content_hash)

    def test_a_campaign_stores_provenance_and_a_benchmark(self) -> None:
        specs = [strategies.build_spec("trend.sma_cross", {"fast": 8, "slow": 30})]
        with SessionLocal() as db:
            datasets.ingest(db, walk())
            db.commit()
            result = campaign.run(db, campaign.plan(db, strategies=specs))
        self.assertEqual(len(result.stored), 1)
        self.assertEqual(result.failed, ())
        with SessionLocal() as db:
            row = db.get(backtest_record_model(), result.stored[0].record_id)
            assert row is not None
            self.assertIsNotNone(row.provenance)
            self.assertEqual(row.provenance["engine_version"], provenance.ENGINE_VERSION)
            self.assertIn("benchmark", row.metrics)
            self.assertIn(row.metrics["benchmark"]["verdict"], {"OUTPERFORMED", "MATCHED", "UNDERPERFORMED"})
            version = datasets.latest_version(db, "deriv", "R_100", "ticks")
            assert version is not None
            check = provenance.verify(row.provenance, datasets.version_series(version))
        self.assertEqual(check.status, "MATCH")

    def test_the_limit_bounds_the_run(self) -> None:
        specs = [
            strategies.build_spec("trend.sma_cross", {"fast": 8, "slow": 30}),
            strategies.build_spec("momentum.lookback", {}),
        ]
        with SessionLocal() as db:
            datasets.ingest(db, walk())
            db.commit()
            plan = campaign.plan(db, strategies=specs)
            result = campaign.run(db, plan, limit=1)
        self.assertEqual(len(result.outcomes), 1)
        self.assertEqual(len(result.stored), 1)

    def test_a_strategy_missing_from_the_catalogue_fails_without_stopping(self) -> None:
        unknown = strategies.StrategySpec(key="ghost.none", family="trend", params={})
        with SessionLocal() as db:
            datasets.ingest(db, walk())
            db.commit()
            plan = campaign.plan(db, strategies=[unknown])
            result = campaign.run(db, plan)
        self.assertEqual(len(result.failed), 1)
        self.assertIn("no longer in the catalogue", result.failed[0].reasons[0])


def backtest_record_model() -> type:
    from app.models import BacktestRecord

    return BacktestRecord


class EvidenceApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()
        cls.client = TestClient(app)

    def tearDown(self) -> None:
        support.fresh_database()

    def register(self, email: str, role: str) -> str:
        response = self.client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
        self.assertEqual(response.status_code, 201, response.text)
        token = str(response.json()["access_token"])
        with SessionLocal() as db:
            user = db.query(User).filter(User.email == email).one()
            for granted in db.query(UserRole).filter(UserRole.user_id == user.id).all():
                db.delete(granted)
            db.flush()
            assign_role(db, user.id, role)
            db.commit()
            names = {
                row.name
                for row in db.query(Role)
                .join(UserRole, UserRole.role_id == Role.id)
                .filter(UserRole.user_id == user.id)
            }
            self.assertEqual(names, {role})
        return token

    def _user_id(self, email: str) -> int:
        with SessionLocal() as db:
            return int(db.query(User).filter(User.email == email).one().id)

    def _ingest(self, symbol: str = "R_100", seed: int = 5) -> None:
        with SessionLocal() as db:
            datasets.ingest(db, walk(symbol=symbol, seed=seed))
            db.commit()

    def _campaign(self, token: str, strategies_keys: list[str] | None = None) -> dict[str, object]:
        body: dict[str, object] = {"limit": 5}
        if strategies_keys is not None:
            body["strategies"] = strategies_keys
        response = self.client.post("/api/backtesting/campaign", headers=auth(token), json=body)
        self.assertEqual(response.status_code, 200, response.text)
        return dict(response.json())

    def test_the_plan_needs_authentication(self) -> None:
        self.assertEqual(self.client.get("/api/backtesting/plan").status_code, 401)

    def test_the_plan_lists_only_what_has_data(self) -> None:
        token = self.register("ev-plan@example.com", "researcher")
        self._ingest()
        body = self.client.get("/api/backtesting/plan", headers=auth(token)).json()
        self.assertGreater(body["counts"]["runnable"], 0)
        self.assertEqual(body["counts"]["divisions"], 1)

    def test_a_campaign_stores_records_and_is_audited(self) -> None:
        token = self.register("ev-run@example.com", "researcher")
        self._ingest()
        body = self._campaign(token, ["trend.sma_cross"])
        self.assertEqual(body["counts"]["stored"], 1)
        self.assertEqual(body["counts"]["failed"], 0)

    def test_a_stored_record_reproduces(self) -> None:
        token = self.register("ev-repro@example.com", "researcher")
        self._ingest()
        body = self._campaign(token, ["trend.sma_cross"])
        record_id = body["outcomes"][0]["record_id"]
        response = self.client.get(f"/api/backtesting/records/{record_id}/reproduce", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "MATCH")

    def test_an_unstamped_record_reports_unavailable(self) -> None:
        token = self.register("ev-old@example.com", "researcher")
        spec = strategies.build_spec("trend.sma_cross", {"fast": 8, "slow": 30})
        proof = backtest.evaluate(walk(), spec, seed=3)
        with SessionLocal() as db:
            row = backtest.persist_report(db, proof, timeframe="ticks")
            db.commit()
            record_id = int(row.id)
        response = self.client.get(f"/api/backtesting/records/{record_id}/reproduce", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "UNAVAILABLE")

    def test_demo_evidence_is_measured_from_fills(self) -> None:
        token = self.register("ev-demo@example.com", "researcher")
        self._ingest()
        body = self._campaign(token, ["trend.sma_cross"])
        record_id = body["outcomes"][0]["record_id"]
        moment = datetime.now(UTC) - timedelta(days=1)
        user_id = self._user_id("ev-demo@example.com")
        with SessionLocal() as db:
            for index in range(22):
                order = Order(
                    provider="deriv",
                    symbol="R_100",
                    side="buy" if index % 2 == 0 else "sell",
                    quantity=Decimal("1"),
                    idempotency_key=f"demo-{index}",
                    user_id=user_id,
                    status="filled",
                    strategy_key="trend.sma_cross",
                    execution_mode="paper",
                )
                db.add(order)
                db.flush()
                price = Decimal("100") if index % 2 == 0 else Decimal("110")
                db.add(
                    Execution(
                        order_id=order.id,
                        provider="deriv",
                        filled_quantity=Decimal("1"),
                        fill_price=price,
                        fee=Decimal("0"),
                        executed_at=moment + timedelta(minutes=index),
                    )
                )
            db.commit()
        response = self.client.get(
            f"/api/backtesting/records/{record_id}/demo-evidence", headers=auth(token)
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["trades"], 11)
        self.assertAlmostEqual(payload["realized_pnl"], 110.0, places=6)

    def test_the_gate_can_use_recorded_demo_evidence(self) -> None:
        token = self.register("ev-gate@example.com", "researcher")
        self._ingest()
        body = self._campaign(token, ["trend.sma_cross"])
        record_id = body["outcomes"][0]["record_id"]
        moment = datetime.now(UTC) - timedelta(days=1)
        user_id = self._user_id("ev-gate@example.com")
        with SessionLocal() as db:
            for index in range(44):
                order = Order(
                    provider="deriv",
                    symbol="R_100",
                    side="buy" if index % 2 == 0 else "sell",
                    quantity=Decimal("1"),
                    idempotency_key=f"gate-{index}",
                    user_id=user_id,
                    status="filled",
                    strategy_key="trend.sma_cross",
                    execution_mode="paper",
                )
                db.add(order)
                db.flush()
                price = Decimal("100") if index % 2 == 0 else Decimal("101")
                db.add(
                    Execution(
                        order_id=order.id,
                        provider="deriv",
                        filled_quantity=Decimal("1"),
                        fill_price=price,
                        fee=Decimal("0"),
                        executed_at=moment + timedelta(minutes=index),
                    )
                )
            db.commit()
        response = self.client.post(
            f"/api/backtesting/records/{record_id}/gate",
            headers=auth(token),
            json={"use_recorded_demo": True},
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["demo_source"], "recorded")
        self.assertEqual(payload["evidence"]["demo"]["trades"], 22)

    def test_the_portfolio_measures_two_symbols(self) -> None:
        token = self.register("ev-port@example.com", "researcher")
        self._ingest("R_100", seed=5)
        self._ingest("R_200", seed=9)
        response = self.client.post(
            "/api/backtesting/portfolio",
            headers=auth(token),
            json={
                "strategy_key": "trend.sma_cross",
                "symbols": ["R_100", "R_200", "MISSING"],
                "timeframe": "ticks",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["status"], "MEASURED")
        self.assertEqual(len(payload["symbols"]), 2)
        self.assertEqual(payload["skipped"][0]["symbol"], "MISSING")
        self.assertIn(payload["verdict"], {"DIVERSIFIED", "CONCENTRATED", "INSUFFICIENT"})

    def test_the_portfolio_without_data_is_unavailable(self) -> None:
        token = self.register("ev-port2@example.com", "researcher")
        response = self.client.post(
            "/api/backtesting/portfolio",
            headers=auth(token),
            json={"strategy_key": "trend.sma_cross", "symbols": ["NOPE"], "timeframe": "ticks"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "UNAVAILABLE")

    def test_an_unknown_strategy_is_refused(self) -> None:
        token = self.register("ev-port3@example.com", "researcher")
        response = self.client.post(
            "/api/backtesting/portfolio",
            headers=auth(token),
            json={"strategy_key": "ghost.none", "symbols": ["R_100"]},
        )
        self.assertEqual(response.status_code, 422, response.text)


if __name__ == "__main__":
    unittest.main()
