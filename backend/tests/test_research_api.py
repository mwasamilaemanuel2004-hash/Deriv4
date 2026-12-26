import unittest
from unittest.mock import patch

import support  # noqa: F401  (must be imported before app modules)
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import AuditEvent, AutomationJob, BacktestRecord, User
from app.research.datafeed import DataUnavailable
from app.research.series import PriceSeries
from app.security import assign_role

PASSWORD = "password1234"


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def fixture_series(count: int = 400) -> PriceSeries:
    """Deterministic fixture series, labelled as a fixture in ``source``."""

    prices = [1000.0]
    for index in range(1, count):
        prices.append(prices[-1] * (1.0 + 0.0012 + 0.003 * (1.0 if index % 3 else -1.0)))
    return PriceSeries(
        symbol="R_100",
        division="deriv",
        source="test.fixture",
        prices=tuple(prices),
    )


async def load_fixture(division: str, symbol: str, count: int) -> PriceSeries:
    return fixture_series()


async def load_unavailable(division: str, symbol: str, count: int) -> PriceSeries:
    raise DataUnavailable("no adapter is configured for this test")


class ResearchApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()
        cls.client = TestClient(app)

    def tearDown(self) -> None:
        support.fresh_database()

    def register(self, email: str, role: str | None = None) -> str:
        response = self.client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
        self.assertEqual(response.status_code, 201, response.text)
        token = str(response.json()["access_token"])
        if role:
            with SessionLocal() as db:
                user = db.query(User).filter(User.email == email).one()
                assign_role(db, user.id, role)
                db.commit()
        return token

    def test_reads_require_authentication(self) -> None:
        self.assertEqual(self.client.get("/api/research/strategies").status_code, 401)
        self.assertEqual(self.client.get("/api/research/backtests").status_code, 401)
        self.assertEqual(self.client.get("/api/research/profiles").status_code, 401)
        self.assertEqual(self.client.get("/api/research/jobs").status_code, 401)

    def test_trader_can_read_but_not_operate(self) -> None:
        token = self.register("trader@example.com")
        self.assertEqual(self.client.get("/api/research/strategies", headers=auth(token)).status_code, 200)
        response = self.client.post(
            "/api/research/backtests",
            headers=auth(token),
            json={"symbol": "R_100", "strategy": {"key": "trend.sma_cross"}},
        )
        self.assertEqual(response.status_code, 403)

    def test_strategy_catalogue_is_exposed(self) -> None:
        token = self.register("researcher@example.com", "researcher")
        response = self.client.get("/api/research/strategies", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        keys = {item["key"] for item in response.json()}
        self.assertIn("trend.sma_cross", keys)
        self.assertEqual(len(keys), 4)

    def test_backtest_requires_real_data(self) -> None:
        token = self.register("researcher@example.com", "researcher")
        with patch("app.api.research._load_series", new=load_unavailable):
            response = self.client.post(
                "/api/research/backtests",
                headers=auth(token),
                json={"symbol": "R_100", "strategy": {"key": "trend.sma_cross"}},
            )
        self.assertEqual(response.status_code, 409)
        self.assertIn("no adapter", response.json()["detail"])
        with SessionLocal() as db:
            self.assertEqual(db.query(BacktestRecord).count(), 0)

    def test_unknown_strategy_is_rejected(self) -> None:
        token = self.register("researcher@example.com", "researcher")
        response = self.client.post(
            "/api/research/backtests",
            headers=auth(token),
            json={"symbol": "R_100", "strategy": {"key": "nope"}},
        )
        self.assertEqual(response.status_code, 400)

    def test_backtest_is_evaluated_recorded_and_audited(self) -> None:
        token = self.register("researcher@example.com", "researcher")
        with patch("app.api.research._load_series", new=load_fixture):
            response = self.client.post(
                "/api/research/backtests",
                headers=auth(token),
                json={
                    "symbol": "R_100",
                    "count": 400,
                    "strategy": {"key": "trend.sma_cross"},
                    "timeframe": "ticks",
                },
            )
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertIn(body["status"], {"insufficient_data", "rejected", "tested", "validated"})
        for section in ("in_sample", "out_of_sample", "walk_forward", "monte_carlo", "stress"):
            self.assertIn(section, body["report"])
        self.assertEqual(body["report"]["symbol"], "R_100")
        self.assertEqual(body["report"]["source"], "test.fixture")

        listing = self.client.get("/api/research/backtests", headers=auth(token))
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(len(listing.json()), 1)
        with SessionLocal() as db:
            actions = {row.action for row in db.query(AuditEvent).all()}
            self.assertIn("research.backtest", actions)

    def test_funding_is_accepted_and_recorded_in_the_report(self) -> None:
        token = self.register("researcher@example.com", "researcher")
        with patch("app.api.research._load_series", new=load_fixture):
            response = self.client.post(
                "/api/research/backtests",
                headers=auth(token),
                json={
                    "symbol": "R_100",
                    "count": 400,
                    "strategy": {"key": "trend.sma_cross"},
                    "costs": {"funding_bps": 1.5, "funding_interval_hours": 8},
                },
            )
        self.assertEqual(response.status_code, 201, response.text)
        costs = response.json()["report"]["costs"]
        self.assertTrue(costs["funding_modelled"])
        self.assertEqual(costs["funding_bps"], 1.5)
        self.assertEqual(costs["funding_interval_hours"], 8)

    def test_funding_is_reported_as_unmodelled_when_omitted(self) -> None:
        token = self.register("researcher@example.com", "researcher")
        with patch("app.api.research._load_series", new=load_fixture):
            response = self.client.post(
                "/api/research/backtests",
                headers=auth(token),
                json={"symbol": "R_100", "count": 400, "strategy": {"key": "trend.sma_cross"}},
            )
        self.assertEqual(response.status_code, 201, response.text)
        self.assertFalse(response.json()["report"]["costs"]["funding_modelled"])

    def test_profile_is_measured_and_listed(self) -> None:
        token = self.register("researcher@example.com", "researcher")
        with patch("app.api.research._load_series", new=load_fixture):
            created = self.client.post(
                "/api/research/profiles",
                headers=auth(token),
                json={"symbol": "R_100", "count": 400},
            )
        self.assertEqual(created.status_code, 201, created.text)
        profile = created.json()
        self.assertEqual(profile["symbol"], "R_100")
        self.assertEqual(profile["version"], 1)
        self.assertEqual(profile["confidence"], "medium")
        self.assertTrue(profile["strategy_compatibility"])
        listed = self.client.get("/api/research/profiles", headers=auth(token))
        self.assertEqual(len(listed.json()), 1)

    def test_labs_are_declared_with_honest_state(self) -> None:
        token = self.register("researcher@example.com", "researcher")
        response = self.client.get("/api/research/labs", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        labs = response.json()
        self.assertTrue(labs)
        for lab in labs:
            self.assertEqual(lab["division"], "deriv")
            self.assertEqual(lab["status"], "pending")
            self.assertIsNone(lab["last_run_at"])
        self.assertEqual(len(self.client.get("/api/research/jobs", headers=auth(token)).json()), len(labs))
        with SessionLocal() as db:
            self.assertEqual(
                db.query(AutomationJob).filter(AutomationJob.kind == "research.lab").count(),
                len(labs),
            )

    def test_unknown_lab_returns_404(self) -> None:
        token = self.register("researcher@example.com", "researcher")
        response = self.client.post("/api/research/labs/nope/run", headers=auth(token))
        self.assertEqual(response.status_code, 404)

    def test_lab_run_without_data_reports_409_and_skips(self) -> None:
        token = self.register("researcher@example.com", "researcher")

        def no_source(division: str) -> None:
            raise DataUnavailable("Deriv feed unreachable in this test")

        with patch("app.research.scheduler.source_for", new=no_source):
            response = self.client.post("/api/research/labs/deriv-lab-R_100/run", headers=auth(token))
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["status"], "skipped_no_data")
        with SessionLocal() as db:
            row = db.query(AutomationJob).filter(AutomationJob.name == "deriv-lab-R_100").one()
            self.assertEqual(row.status, "skipped")

    def test_risk_measurement_requires_data(self) -> None:
        token = self.register("researcher@example.com", "researcher")
        with patch("app.api.research._load_series", new=load_unavailable):
            response = self.client.get("/api/research/risk/R_100", headers=auth(token))
        self.assertEqual(response.status_code, 409)
        with patch("app.api.research._load_series", new=load_fixture):
            measured = self.client.get("/api/research/risk/R_100", headers=auth(token))
        self.assertEqual(measured.status_code, 200, measured.text)
        body = measured.json()
        self.assertGreaterEqual(body["bars"], 400)
        self.assertIn("var_95", body["measurements"])
        self.assertIn("not a forecast", body["measurements"]["note"])


if __name__ == "__main__":
    unittest.main()
