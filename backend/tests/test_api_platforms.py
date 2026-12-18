"""The platform endpoints: Weltrade is selectable, and nothing claims to be connected."""

import unittest

import support  # noqa: F401  (must be imported before app modules)
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import Role, User, UserRole
from app.security import assign_role

PASSWORD = "password1234"


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class PlatformApiTests(unittest.TestCase):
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
        with SessionLocal() as db:
            user = db.query(User).filter(User.email == email).one()
            if role is None:
                return token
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

    def test_the_platform_list_requires_authentication(self) -> None:
        self.assertEqual(self.client.get("/api/platforms").status_code, 401)

    def test_weltrade_appears_beside_deriv(self) -> None:
        token = self.register("plat-list@example.com", "viewer")
        response = self.client.get("/api/platforms", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        by_id = {row["platform_id"]: row for row in response.json()}
        self.assertIn("deriv", by_id)
        self.assertIn("weltrade", by_id)
        self.assertEqual(by_id["weltrade"]["state"], "CONFIGURATION_REQUIRED")
        self.assertEqual(by_id["weltrade"]["instrument_count"], 0)
        self.assertEqual(by_id["deriv"]["state"], "TESTED")

    def test_weltrade_detail_is_a_category_list_with_no_symbols(self) -> None:
        token = self.register("plat-wt@example.com", "viewer")
        response = self.client.get("/api/platforms/weltrade", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["state"], "CONFIGURATION_REQUIRED")
        inventory = body["instruments"]
        self.assertEqual(inventory["symbols_known"], 0)
        self.assertEqual(inventory["specs_asserted"], 0)
        categories = {row["category_id"] for row in inventory["categories"]}
        self.assertIn("weltrade.syntx", categories)
        self.assertIn("weltrade.indices", categories)
        self.assertEqual(len(inventory["syntx_families"]), 7)

    def test_an_unknown_platform_is_404(self) -> None:
        token = self.register("plat-404@example.com", "viewer")
        self.assertEqual(self.client.get("/api/platforms/nope", headers=auth(token)).status_code, 404)

    def test_crypto_instruments_are_listed_with_their_data_state(self) -> None:
        token = self.register("plat-crypto@example.com", "viewer")
        response = self.client.get("/api/platforms/binance", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        instruments = response.json()["instruments"]["instruments"]
        self.assertTrue(instruments)
        for instrument in instruments:
            self.assertIn(instrument["data_state"], {"APPROVAL_REQUIRED", "DATA_REQUIRED"})
            self.assertIn("volume_semantics", instrument)
            self.assertFalse(instrument["asserted"])

    def test_eligibility_reports_no_execution_permission(self) -> None:
        token = self.register("plat-elig@example.com", "viewer")
        response = self.client.get(
            "/api/platforms/binance/eligibility",
            params={"division": "crypto", "symbol": "BTC/USDT"},
            headers=auth(token),
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertFalse(body["execution_permitted"])
        self.assertEqual(body["data_state"], "DATA_VALIDATED")
        self.assertEqual(body["evaluated_backtests"], 0)

    def test_an_unknown_division_is_a_validation_error(self) -> None:
        token = self.register("plat-div@example.com", "viewer")
        response = self.client.get(
            "/api/platforms/binance/eligibility",
            params={"division": "mars", "symbol": "BTC/USDT"},
            headers=auth(token),
        )
        self.assertEqual(response.status_code, 422, response.text)


if __name__ == "__main__":
    unittest.main()
