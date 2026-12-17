"""The backtesting department: the ladder, the corrections, the matrix.

The pure tests use stored report shapes, which is what the gate actually reads.
The API tests persist a real report through the existing engine and then ask the
department what it is worth, so nothing here is a fixture that only exists in the
test.
"""

import random
import unittest

import support  # noqa: F401  (must be imported before app modules)
from fastapi.testclient import TestClient

from app.backtesting import coverage, department, gates, improvements, multiple_testing, regimes, weaknesses
from app.backtesting.contracts import LADDER, GateEvidence
from app.database import SessionLocal
from app.main import app
from app.models import Role, User, UserRole
from app.research import backtest, strategies
from app.research.series import PriceSeries
from app.security import assign_role

PASSWORD = "password1234"


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def synthetic_series(bars: int = 480, seed: int = 11, division: str = "deriv") -> PriceSeries:
    generator = random.Random(seed)
    price = 100.0
    prices: list[float] = []
    for _ in range(bars):
        price *= 1.0 + generator.gauss(0.0, 0.004)
        prices.append(round(price, 5))
    return PriceSeries(
        symbol="R_100",
        division=division,
        source="synthetic random walk (test, not market data)",
        prices=tuple(prices),
    )


def report(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "status": "tested",
        "in_sample": {"total_trades": 40, "net_profit": 900.0, "profit_factor": 1.6},
        "out_of_sample": {
            "total_trades": 30,
            "net_profit": 420.0,
            "profit_factor": 1.4,
            "consistency": 0.7,
            "max_drawdown_pct": 9.0,
            "win_rate": 0.45,
            "expectancy": 14.0,
        },
        "walk_forward": [
            {"net_profit": 120.0},
            {"net_profit": 90.0},
            {"net_profit": -20.0},
            {"net_profit": 80.0},
        ],
        "monte_carlo": {"ruin_probability": 0.02},
        "stress": {"costs_x2": {"net_profit": 120.0}},
        "sensitivity": {"fast@8": {"net_profit": 300.0}, "fast@12": {"net_profit": 420.0}},
        "reasons": [],
    }
    base.update(overrides)
    return base


PASSING_TESTING = {
    "deflated_sharpe": {"deflated_sharpe": 0.99, "trials": 12, "observed_sharpe": 0.09},
    "overfitting": {"probability": 0.2},
}


class GateTests(unittest.TestCase):
    def test_the_ladder_stops_at_the_first_unmet_rung(self) -> None:
        decision = gates.decide(
            GateEvidence(
                report=report(in_sample={"total_trades": 3, "net_profit": 50.0, "profit_factor": 1.9})
            )
        )
        self.assertEqual(decision.status, "RESEARCH_ONLY")
        self.assertIn("in_sample_trades", [item.key for item in decision.missing])

    def test_a_profitable_in_sample_advances_one_rung_only(self) -> None:
        decision = gates.decide(GateEvidence(report=report(), oos_independent=False))
        self.assertEqual(decision.status, "IN_SAMPLE_PASSED")
        self.assertIn("chronological_separation", [item.key for item in decision.missing])

    def test_a_losing_holdout_is_rejected_outright(self) -> None:
        decision = gates.decide(
            GateEvidence(
                report=report(
                    out_of_sample={
                        "total_trades": 30,
                        "net_profit": -80.0,
                        "profit_factor": 0.8,
                        "consistency": 0.4,
                        "max_drawdown_pct": 20.0,
                    }
                ),
                oos_independent=True,
            )
        )
        self.assertEqual(decision.status, "REJECTED")
        self.assertFalse(decision.execution_permitted)

    def test_ruin_beyond_twice_the_limit_is_rejected(self) -> None:
        decision = gates.decide(
            GateEvidence(report=report(monte_carlo={"ruin_probability": 0.5}), oos_independent=True)
        )
        self.assertEqual(decision.status, "REJECTED")

    def test_missing_multiple_testing_blocks_robustness(self) -> None:
        decision = gates.decide(GateEvidence(report=report(), oos_independent=True))
        self.assertEqual(decision.status, "WALK_FORWARD_PASSED")
        self.assertIn("multiple_testing", [item.key for item in decision.missing])

    def test_robustness_needs_costs_ruin_and_stability(self) -> None:
        decision = gates.decide(
            GateEvidence(report=report(), oos_independent=True, multiple_testing=PASSING_TESTING)
        )
        self.assertEqual(decision.status, "ROBUSTNESS_PASSED")
        self.assertEqual([item.key for item in decision.missing], ["demo_trades"])

    def test_demo_evidence_is_required_before_paper(self) -> None:
        decision = gates.decide(
            GateEvidence(
                report=report(),
                oos_independent=True,
                multiple_testing=PASSING_TESTING,
                demo={"trades": 4, "consistency_vs_backtest": 0.9},
            )
        )
        self.assertEqual(decision.status, "DEMO_RUNNING")
        self.assertIn("demo_sample", [item.key for item in decision.missing])

    def test_risk_clearance_is_required_after_demo(self) -> None:
        decision = gates.decide(
            GateEvidence(
                report=report(),
                oos_independent=True,
                multiple_testing=PASSING_TESTING,
                demo={"trades": 40, "consistency_vs_backtest": 0.8},
            )
        )
        self.assertEqual(decision.status, "DEMO_VALIDATED")
        self.assertIn("risk_clearance", [item.key for item in decision.missing])

    def test_the_top_rung_still_does_not_permit_execution(self) -> None:
        decision = gates.decide(
            GateEvidence(
                report=report(),
                oos_independent=True,
                multiple_testing=PASSING_TESTING,
                demo={"trades": 40, "consistency_vs_backtest": 0.8},
                risk_clear=True,
                owner_approved=True,
            )
        )
        self.assertEqual(decision.status, LADDER[-1])
        self.assertFalse(decision.execution_permitted)

    def test_insufficient_data_is_inconclusive_not_rejected(self) -> None:
        decision = gates.decide(GateEvidence(report={"status": "insufficient_data", "reasons": []}))
        self.assertEqual(decision.status, "INCONCLUSIVE")

    def test_an_unreadable_status_is_a_failed_backtest(self) -> None:
        decision = gates.decide(GateEvidence(report={"status": "half_finished"}))
        self.assertEqual(decision.status, "BACKTEST_FAILED")


class MultipleTestingTests(unittest.TestCase):
    def test_the_same_result_is_worth_less_after_more_trials(self) -> None:
        generator = random.Random(7)
        returns = [generator.gauss(0.0004, 0.01) for _ in range(400)]
        few = multiple_testing.deflated_sharpe(returns, [0.02, 0.03])
        many = multiple_testing.deflated_sharpe(returns, [0.02 + 0.001 * index for index in range(80)])
        self.assertLess(many.deflated_sharpe, few.deflated_sharpe)
        self.assertLess(many.expected_max_sharpe, few.expected_max_sharpe + 1.0)

    def test_one_trial_is_not_a_search(self) -> None:
        with self.assertRaises(multiple_testing.MultipleTestingError):
            multiple_testing.deflated_sharpe([0.01] * 40, [0.02])

    def test_identical_trial_sharpes_cannot_estimate_the_search(self) -> None:
        with self.assertRaises(multiple_testing.MultipleTestingError):
            multiple_testing.deflated_sharpe([0.01, -0.01] * 20, [0.02, 0.02, 0.02])

    def test_pbo_is_about_one_half_for_pure_noise(self) -> None:
        generator = random.Random(3)
        matrix = [[generator.gauss(0.0, 0.01) for _ in range(8)] for _ in range(400)]
        result = multiple_testing.probability_of_backtest_overfitting(matrix, blocks=10)
        self.assertGreater(result.probability, 0.3)
        self.assertLess(result.probability, 0.7)

    def test_pbo_is_low_when_one_trial_has_a_persistent_edge(self) -> None:
        generator = random.Random(3)
        matrix = [[generator.gauss(0.0, 0.01) for _ in range(8)] for _ in range(400)]
        with_edge = [[row[0] + 0.002, *row[1:]] for row in matrix]
        result = multiple_testing.probability_of_backtest_overfitting(with_edge, blocks=10)
        self.assertLess(result.probability, 0.2)

    def test_blocks_must_be_even_and_at_least_four(self) -> None:
        matrix = [[0.01, 0.02] for _ in range(100)]
        with self.assertRaises(multiple_testing.MultipleTestingError):
            multiple_testing.probability_of_backtest_overfitting(matrix, blocks=5)

    def test_equity_curves_must_align(self) -> None:
        with self.assertRaises(multiple_testing.MultipleTestingError):
            multiple_testing.equity_curve_matrix([[100.0, 101.0, 102.0], [100.0, 99.0]])

    def test_the_report_marks_itself_unpassed_without_evidence(self) -> None:
        self.assertFalse(multiple_testing.report().passed)


class RegimeTests(unittest.TestCase):
    def test_windows_cover_every_bar(self) -> None:
        series = synthetic_series(480)
        spec = strategies.build_spec("trend.sma_cross", {"fast": 8, "slow": 30})
        result = regimes.analyse(series, spec, windows=6)
        self.assertEqual(sum(window.bars for window in result.windows), len(series))
        self.assertTrue(result.summaries)
        self.assertEqual(sum(summary.windows for summary in result.summaries), len(result.windows))

    def test_a_short_series_is_refused(self) -> None:
        series = synthetic_series(100)
        spec = strategies.build_spec("trend.sma_cross", {"fast": 8, "slow": 30})
        with self.assertRaises(regimes.RegimeError):
            regimes.analyse(series, spec, windows=6)

    def test_one_window_is_not_a_split(self) -> None:
        series = synthetic_series(480)
        spec = strategies.build_spec("trend.sma_cross", {"fast": 8, "slow": 30})
        with self.assertRaises(regimes.RegimeError):
            regimes.analyse(series, spec, windows=1)


class WeaknessTests(unittest.TestCase):
    def test_a_clean_report_produces_no_severe_finding(self) -> None:
        findings = weaknesses.detect(report=report(), demo={"trades": 40, "consistency_vs_backtest": 0.9})
        self.assertEqual([item for item in findings if item.severity in {"HIGH", "MEDIUM"}], [])

    def test_drawdown_and_costs_are_reported_with_their_numbers(self) -> None:
        findings = weaknesses.detect(
            report=report(
                out_of_sample={
                    "total_trades": 30,
                    "net_profit": 420.0,
                    "profit_factor": 1.4,
                    "consistency": 0.7,
                    "max_drawdown_pct": 60.0,
                    "win_rate": 0.45,
                    "expectancy": 14.0,
                },
                stress={"costs_x2": {"net_profit": -5.0}},
            )
        )
        codes = {item.code: item for item in findings}
        self.assertEqual(codes["excessive_drawdown"].severity, "HIGH")
        self.assertEqual(codes["excessive_drawdown"].evidence["max_drawdown_pct"], 60.0)
        self.assertEqual(codes["cost_sensitivity"].severity, "HIGH")

    def test_a_parameter_sign_flip_is_unstable(self) -> None:
        findings = weaknesses.detect(
            report=report(sensitivity={"fast@8": {"net_profit": 300.0}, "fast@12": {"net_profit": -40.0}})
        )
        self.assertIn("unstable_parameters", {item.code for item in findings})

    def test_missing_demo_evidence_is_stated_as_info(self) -> None:
        findings = weaknesses.detect(report=report())
        self.assertIn("no_demo_evidence", {item.code for item in findings})

    def test_a_search_without_significance_is_flagged(self) -> None:
        findings = weaknesses.detect(
            report=report(),
            multiple_testing={
                "deflated_sharpe": {"deflated_sharpe": 0.4, "trials": 90},
                "overfitting": {"probability": 0.8},
            },
        )
        codes = {item.code for item in findings}
        self.assertIn("not_distinguishable_from_search", codes)
        self.assertIn("selection_overfit", codes)


class ImprovementTests(unittest.TestCase):
    def test_a_worse_candidate_is_a_regression(self) -> None:
        candidate = report(
            out_of_sample={
                "total_trades": 30,
                "net_profit": 200.0,
                "profit_factor": 1.3,
                "consistency": 0.6,
                "max_drawdown_pct": 9.0,
            }
        )
        comparison = improvements.compare(report(), candidate)
        self.assertFalse(comparison.accepted)
        self.assertEqual(comparison.verdict, "REGRESSION")

    def test_an_identical_candidate_is_not_an_improvement(self) -> None:
        comparison = improvements.compare(report(), report())
        self.assertFalse(comparison.accepted)
        self.assertEqual(comparison.verdict, "NO_MATERIAL_IMPROVEMENT")

    def test_a_better_candidate_is_accepted(self) -> None:
        candidate = report(
            out_of_sample={
                "total_trades": 30,
                "net_profit": 600.0,
                "profit_factor": 1.5,
                "consistency": 0.7,
                "max_drawdown_pct": 8.0,
            }
        )
        comparison = improvements.compare(report(), candidate)
        self.assertTrue(comparison.accepted)
        self.assertEqual(comparison.verdict, "IMPROVEMENT")


class RosterTests(unittest.TestCase):
    def test_every_named_role_is_declared_with_a_capability(self) -> None:
        roster = department.roster()
        self.assertEqual(len(roster.roles), 18)
        counts = roster.counts
        self.assertEqual(counts["IMPLEMENTED"] + counts["PARTIAL"] + counts["ABSENT"], 18)
        self.assertEqual(counts["ABSENT"], 0)
        self.assertEqual(counts["PARTIAL"], 5)

    def test_an_absent_role_names_no_implementation(self) -> None:
        absent = [item for item in department.ROLES if item.capability == "ABSENT"]
        self.assertTrue(all(item.implementation == "(none)" for item in absent))

    def test_every_present_role_points_at_a_module_that_exists(self) -> None:
        import importlib

        for item in department.ROLES:
            if item.capability == "ABSENT":
                continue
            token = item.implementation.split("::")[0].split(" ")[0]
            module = token.removesuffix(".py").replace("/", ".")
            self.assertTrue(module.startswith("app."), item.role_id)
            importlib.import_module(module)


class CoverageTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def test_an_empty_database_requires_data_everywhere(self) -> None:
        with SessionLocal() as db:
            payload = coverage.build(db).as_dict()
        by_division = {item["division"]: item for item in payload["divisions"]}
        self.assertEqual(len(by_division), 7)
        self.assertEqual(by_division["deriv"]["data_status"], "DATA_REQUIRED")
        self.assertEqual(by_division["commodities"]["data_status"], "DATA_REQUIRED")
        self.assertEqual(by_division["forex"]["data_status"], "DATA_AVAILABLE_UNTESTED")
        self.assertTrue(any("no historical dataset" in reason for reason in by_division["deriv"]["reasons"]))

    def test_a_recorded_backtest_moves_a_cell_to_tested(self) -> None:
        series = synthetic_series(700, division="deriv")
        spec = strategies.build_spec("trend.sma_cross", {"fast": 8, "slow": 30})
        proof = backtest.evaluate(series, spec, seed=3)
        with SessionLocal() as db:
            backtest.persist_report(db, proof, timeframe="1h")
            db.commit()
            payload = coverage.build(db).as_dict()
        deriv = next(item for item in payload["divisions"] if item["division"] == "deriv")
        cells = [cell for cell in deriv["cells"] if cell["instrument"] == "R_100"]
        self.assertTrue(cells)
        self.assertTrue(all(cell["status"].startswith("TESTED") for cell in cells))
        self.assertEqual(deriv["data_status"], "TESTED")

    def test_no_cell_claims_tested_without_a_record(self) -> None:
        with SessionLocal() as db:
            payload = coverage.build(db).as_dict()
        for division in payload["divisions"]:
            for cell in division["cells"]:
                self.assertNotEqual(cell["status"], "TESTED", cell)


class BacktestingApiTests(unittest.TestCase):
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

    def _store_record(self) -> int:
        series = synthetic_series(700, division="deriv")
        spec = strategies.build_spec("trend.sma_cross", {"fast": 8, "slow": 30})
        proof = backtest.evaluate(series, spec, seed=3)
        with SessionLocal() as db:
            row = backtest.persist_report(db, proof, timeframe="1h")
            db.commit()
            return int(row.id)

    def test_the_department_needs_authentication(self) -> None:
        self.assertEqual(self.client.get("/api/backtesting/department").status_code, 401)

    def test_the_roster_states_what_is_absent(self) -> None:
        token = self.register("bt-read@example.com", "viewer")
        response = self.client.get("/api/backtesting/department", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["counts"]["ABSENT"], 0)
        self.assertEqual(body["counts"]["IMPLEMENTED"], 13)
        self.assertEqual(body["ladder"][0], "RESEARCH_ONLY")
        self.assertEqual(body["ladder"][-1], "OWNER_APPROVAL_REQUIRED")

    def test_coverage_reports_data_required_not_tested(self) -> None:
        token = self.register("bt-cov@example.com", "viewer")
        response = self.client.get("/api/backtesting/coverage", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        divisions = {item["division"]: item for item in response.json()["divisions"]}
        self.assertEqual(divisions["commodities"]["data_status"], "DATA_REQUIRED")

    def test_a_stored_record_is_gated_and_its_weaknesses_listed(self) -> None:
        token = self.register("bt-gate@example.com", "researcher")
        record_id = self._store_record()
        response = self.client.post(
            f"/api/backtesting/records/{record_id}/gate",
            headers=auth(token),
            json={"oos_independent": True, "multiple_testing": PASSING_TESTING},
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertIn(body["decision"]["status"], LADDER)
        self.assertFalse(body["decision"]["execution_permitted"])
        self.assertTrue(body["weaknesses"])

    def test_the_api_cannot_assert_owner_approval(self) -> None:
        token = self.register("bt-owner@example.com", "researcher")
        record_id = self._store_record()
        response = self.client.post(
            f"/api/backtesting/records/{record_id}/gate",
            headers=auth(token),
            json={
                "oos_independent": True,
                "multiple_testing": PASSING_TESTING,
                "demo": {"trades": 60, "consistency_vs_backtest": 0.95},
                "risk_clear": True,
                "owner_approved": True,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertNotIn(body["decision"]["status"], {"PAPER_ELIGIBLE", "OWNER_APPROVAL_REQUIRED"})
        self.assertFalse(body["evidence"]["risk_clear"])
        self.assertFalse(body["evidence"]["owner_approved"])
        self.assertIn("not accepted from this endpoint", body["note"])

    def test_a_viewer_cannot_run_a_gate(self) -> None:
        token = self.register("bt-viewer@example.com", "viewer")
        record_id = self._store_record()
        response = self.client.post(
            f"/api/backtesting/records/{record_id}/gate",
            headers=auth(token),
            json={"oos_independent": True},
        )
        self.assertEqual(response.status_code, 403)

    def test_an_unknown_record_is_404(self) -> None:
        token = self.register("bt-missing@example.com", "researcher")
        response = self.client.post("/api/backtesting/records/9999/gate", headers=auth(token), json={})
        self.assertEqual(response.status_code, 404)

    def test_two_records_can_be_compared(self) -> None:
        token = self.register("bt-compare@example.com", "researcher")
        first = self._store_record()
        second = self._store_record()
        response = self.client.post(
            "/api/backtesting/compare",
            headers=auth(token),
            json={"champion_record_id": first, "candidate_record_id": second},
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertIn(body["comparison"]["verdict"], {"IMPROVEMENT", "REGRESSION", "NO_MATERIAL_IMPROVEMENT"})
        self.assertIn("not modified", body["note"])
