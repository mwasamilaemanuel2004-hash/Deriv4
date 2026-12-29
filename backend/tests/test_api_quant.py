import unittest

import support  # noqa: F401  (must be imported before app modules)
from fastapi.testclient import TestClient

from app.main import app
from app.quant import registry
from app.quant.registry import Status

PASSWORD = "password1234"


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class QuantCapabilityApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()
        cls.client = TestClient(app)
        response = cls.client.post(
            "/api/auth/register", json={"email": "quant-reader@example.com", "password": PASSWORD}
        )
        assert response.status_code == 201, response.text
        cls.token = response.json()["access_token"]

    def test_capabilities_require_authentication(self) -> None:
        response = self.client.get("/api/quant/capabilities")
        self.assertEqual(response.status_code, 401)

    def test_capabilities_report_the_registry_verbatim(self) -> None:
        response = self.client.get("/api/quant/capabilities", headers=auth(self.token))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["summary"]["total"], len(registry.CAPABILITIES))
        self.assertEqual(len(body["capabilities"]), len(registry.CAPABILITIES))
        keys = {entry["key"] for entry in body["capabilities"]}
        self.assertEqual(keys, {entry.key for entry in registry.CAPABILITIES})

    def test_summary_counts_add_up(self) -> None:
        response = self.client.get("/api/quant/capabilities", headers=auth(self.token))
        summary = response.json()["summary"]
        self.assertEqual(sum(summary["by_status"].values()), summary["total"])

    def test_live_orders_are_never_reported_as_available(self) -> None:
        """The gateway exists, so the row moved off UNAVAILABLE; it may never claim IMPLEMENTED."""
        response = self.client.get("/api/quant/capabilities/execution.live_orders", headers=auth(self.token))
        self.assertEqual(response.status_code, 200)
        status = response.json()["status"]
        self.assertNotEqual(status, Status.IMPLEMENTED.value)
        self.assertEqual(status, Status.PARTIAL.value)

    def test_single_capability_matches_the_registry_entry(self) -> None:
        expected = registry.by_key("math.black_scholes")
        response = self.client.get("/api/quant/capabilities/math.black_scholes", headers=auth(self.token))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), expected.as_dict())

    def test_unknown_capability_is_404(self) -> None:
        response = self.client.get("/api/quant/capabilities/does.not.exist", headers=auth(self.token))
        self.assertEqual(response.status_code, 404)

    def test_no_compute_endpoint_accepts_a_series(self) -> None:
        # The surface is read-only by design: accepting a series here would be a
        # data pipeline with no provenance.
        response = self.client.post(
            "/api/quant/capabilities", json={"prices": [1.0, 2.0]}, headers=auth(self.token)
        )
        self.assertEqual(response.status_code, 405)


if __name__ == "__main__":
    unittest.main()
