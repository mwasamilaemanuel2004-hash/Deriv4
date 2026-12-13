import unittest

import support  # noqa: F401  (must be imported before app modules)
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import QuantumRun, User
from app.security import assign_role

PASSWORD = "password1234"
XOR = [[0.0, 0.0], [0.0, 1.0], [1.0, 0.0], [1.0, 1.0]]
XOR_LABELS = [-1.0, 1.0, 1.0, -1.0]


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def prices(count: int = 96) -> list[float]:
    """Deterministic fixture series, explicitly labelled as a fixture."""

    values = [1000.0 + 5.0 * ((index * 37) % 11) / 11.0 + index * 0.1 for index in range(count)]
    return values


class QuantumApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()
        cls.client = TestClient(app)

    def tearDown(self) -> None:
        support.fresh_database()

    def register(self, email: str, role: str | None = None) -> str:
        response = self.client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
        self.assertEqual(response.status_code, 201, response.text)
        payload = response.json()
        if role:
            with SessionLocal() as db:
                user = db.query(User).filter(User.email == email).one()
                assign_role(db, user.id, role)
                db.commit()
        return str(payload["access_token"])

    def experiment_payload(self) -> dict[str, object]:
        return {
            "key": "xor-vqc",
            "kind": "vqc",
            "division": "deriv",
            "symbol": "R_100",
            "seed": 3,
            "payload": {"samples": XOR, "labels": XOR_LABELS, "n_qubits": 2, "layers": 2, "epochs": 20},
        }

    def test_reads_require_authentication(self) -> None:
        self.assertEqual(self.client.get("/api/quantum/providers").status_code, 401)
        self.assertEqual(self.client.get("/api/quantum/health").status_code, 401)

    def test_trader_can_read_but_not_run(self) -> None:
        token = self.register("quantum-trader@example.com")

        self.assertEqual(self.client.get("/api/quantum/providers", headers=auth(token)).status_code, 200)
        response = self.client.post(
            "/api/quantum/experiments", headers=auth(token), json=self.experiment_payload()
        )

        self.assertEqual(response.status_code, 403)

    def test_researcher_can_register_and_run_an_experiment(self) -> None:
        token = self.register("researcher@example.com", role="researcher")
        created = self.client.post(
            "/api/quantum/experiments", headers=auth(token), json=self.experiment_payload()
        )
        self.assertEqual(created.status_code, 201, created.text)
        experiment_id = created.json()["id"]

        run = self.client.post(f"/api/quantum/experiments/{experiment_id}/run", headers=auth(token))
        self.assertEqual(run.status_code, 200, run.text)
        body = run.json()["run"]

        self.assertEqual(body["provider"], "deriv4.statevector")
        self.assertFalse(body["is_hardware"])
        self.assertEqual(body["simulator"], "verified")
        self.assertEqual(body["hardware"], "unknown")
        self.assertGreater(body["metrics"]["train_accuracy"], 0.5)

    def test_creating_the_same_spec_twice_is_idempotent(self) -> None:
        token = self.register("idempotent@example.com", role="researcher")
        first = self.client.post(
            "/api/quantum/experiments", headers=auth(token), json=self.experiment_payload()
        )
        second = self.client.post(
            "/api/quantum/experiments", headers=auth(token), json=self.experiment_payload()
        )

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        self.assertEqual(first.json()["id"], second.json()["id"])
        self.assertEqual(first.json()["spec_hash"], second.json()["spec_hash"])

    def test_runs_are_persisted_with_provenance(self) -> None:
        token = self.register("persist@example.com", role="researcher")
        experiment_id = self.client.post(
            "/api/quantum/experiments", headers=auth(token), json=self.experiment_payload()
        ).json()["id"]
        self.client.post(f"/api/quantum/experiments/{experiment_id}/run", headers=auth(token))

        with SessionLocal() as db:
            runs = db.query(QuantumRun).filter(QuantumRun.experiment_id == experiment_id).all()

        self.assertEqual(len(runs), 1)
        self.assertFalse(runs[0].is_hardware)
        self.assertEqual(runs[0].provider_kind, "simulator")

    def test_validation_endpoint_reports_held_out_evidence(self) -> None:
        token = self.register("validate@example.com", role="researcher")
        experiment_id = self.client.post(
            "/api/quantum/experiments", headers=auth(token), json=self.experiment_payload()
        ).json()["id"]

        response = self.client.post(f"/api/quantum/experiments/{experiment_id}/validate", headers=auth(token))

        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["validated"])

    def test_verification_status_follows_recorded_runs(self) -> None:
        token = self.register("verify@example.com", role="researcher")
        before = self.client.get("/api/quantum/verification", headers=auth(token)).json()
        self.assertEqual(before["qml_models"], "unverified")
        self.assertEqual(before["hardware"], "unknown")

        experiment_id = self.client.post(
            "/api/quantum/experiments", headers=auth(token), json=self.experiment_payload()
        ).json()["id"]
        self.client.post(f"/api/quantum/experiments/{experiment_id}/run", headers=auth(token))

        after = self.client.get("/api/quantum/verification", headers=auth(token)).json()
        self.assertEqual(after["qml_models"], "tested")
        self.assertEqual(after["hardware"], "unknown")
        self.assertEqual(after["simulator"], "verified")

    def test_benchmark_endpoint_persists_and_reports_the_winner(self) -> None:
        token = self.register("benchmark@example.com", role="researcher")
        response = self.client.post(
            "/api/quantum/benchmarks",
            headers=auth(token),
            json={
                "problem": "maxcut",
                "n_nodes": 4,
                "edges": [[0, 1, 1.0], [1, 2, 1.0], [2, 3, 1.0], [3, 0, 1.0]],
                "shots": 2048,
                "seed": 2,
            },
        )

        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertEqual(body["classical_objective"], 4.0)
        self.assertFalse(body["is_hardware"])
        self.assertIn(body["winner"], {"quantum", "classical", "tie"})
        self.assertEqual(self.client.get("/api/quantum/benchmarks", headers=auth(token)).status_code, 200)

    def test_pattern_discovery_requires_a_long_enough_series(self) -> None:
        token = self.register("patterns@example.com", role="researcher")
        short = self.client.post(
            "/api/quantum/patterns/discover",
            headers=auth(token),
            json={"symbol": "R_100", "prices": prices(8)},
        )
        self.assertEqual(short.status_code, 422)

        response = self.client.post(
            "/api/quantum/patterns/discover",
            headers=auth(token),
            json={"symbol": "R_100", "prices": prices(96), "source": "test-fixture", "top_k": 2},
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(len(body["discoveries"]), 4)
        self.assertTrue(all(item["status"] == "experimental" for item in body["discoveries"]))
        self.assertFalse(body["is_hardware"])

    def test_hypothesis_validation_updates_status(self) -> None:
        token = self.register("hypothesis@example.com", role="researcher")
        experiment_id = self.client.post(
            "/api/quantum/experiments", headers=auth(token), json=self.experiment_payload()
        ).json()["id"]
        created = self.client.post(
            "/api/quantum/hypotheses",
            headers=auth(token),
            json={
                "statement": "A two-qubit VQC separates the XOR dataset.",
                "symbol": "R_100",
                "experiment_id": experiment_id,
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        hypothesis_id = created.json()["id"]
        self.assertEqual(created.json()["status"], "proposed")

        validated = self.client.post(f"/api/quantum/hypotheses/{hypothesis_id}/validate", headers=auth(token))

        self.assertEqual(validated.status_code, 200, validated.text)
        self.assertEqual(validated.json()["status"], "validated")
        self.assertTrue(validated.json()["validation"]["validated"])

    def test_probing_an_unknown_provider_returns_404(self) -> None:
        token = self.register("probe-404@example.com", role="researcher")

        response = self.client.post("/api/quantum/providers/nope/probe", headers=auth(token))

        self.assertEqual(response.status_code, 404)

    def test_probing_hardware_returns_409_and_no_claim(self) -> None:
        token = self.register("probe-409@example.com", role="researcher")

        response = self.client.post("/api/quantum/providers/ibm.quantum/probe", headers=auth(token))

        self.assertEqual(response.status_code, 409)
        self.assertIn("credentials not configured", response.json()["detail"])

    def test_providers_endpoint_never_claims_connected_hardware(self) -> None:
        token = self.register("providers@example.com", role="researcher")
        providers = self.client.get("/api/quantum/providers", headers=auth(token)).json()

        hardware = [item for item in providers if item["kind"] == "hardware"]
        self.assertTrue(hardware)
        for item in hardware:
            self.assertEqual(item["state"], "unavailable")
            self.assertEqual(item["hardware"], "unknown")
            self.assertTrue(item["requires_credentials"])

    def test_quantum_router_cannot_submit_orders(self) -> None:
        paths = {path for path in app.openapi()["paths"] if path.startswith("/api/quantum")}

        self.assertTrue(paths)
        for path in paths:
            self.assertNotIn("trade", path)
            self.assertNotIn("order", path)
            self.assertNotIn("execute", path)

    def test_research_center_lists_the_labs(self) -> None:
        token = self.register("labs@example.com", role="researcher")
        body = self.client.get("/api/quantum/research-center", headers=auth(token)).json()

        labs = {entry["division"] for entry in body["labs"]}
        self.assertIn("deriv", labs)
        self.assertEqual(len(labs), 7)
        deriv = next(entry for entry in body["labs"] if entry["division"] == "deriv")
        self.assertFalse(deriv["data_available"])
        self.assertIn("volatility_indices", deriv["families"])


if __name__ == "__main__":
    unittest.main()
