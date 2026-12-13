import unittest

import numpy as np

import support  # noqa: F401  (must be imported before app modules)
from app.quantum.contracts import ExperimentKind, ExperimentSpec, QuantumError, ResultStatus
from app.quantum.providers import quantum_registry
from app.quantum.research import run_experiment, validate_experiment

XOR = [[0.0, 0.0], [0.0, 1.0], [1.0, 0.0], [1.0, 1.0]]
XOR_LABELS = [-1.0, 1.0, 1.0, -1.0]


def xor_spec(seed: int = 3) -> ExperimentSpec:
    return ExperimentSpec(
        key="xor-vqc",
        kind=ExperimentKind.VQC,
        division="deriv",
        symbol="R_100",
        seed=seed,
        payload={"samples": XOR, "labels": XOR_LABELS, "n_qubits": 2, "layers": 2, "epochs": 20},
    )


def synthetic_prices(count: int = 160) -> list[float]:
    """Deterministic fixture. It is labelled as a fixture, never as market data."""

    generator = np.random.default_rng(21)
    path = 1000 * np.exp(np.cumsum(generator.normal(0, 0.001, count)))
    path[70:78] *= np.linspace(1.0, 1.02, 8)
    return [float(price) for price in path]


class ResearchEngineTests(unittest.TestCase):
    def test_an_experiment_is_reproducible(self) -> None:
        first = run_experiment(xor_spec(), quantum_registry)
        second = run_experiment(xor_spec(), quantum_registry)

        self.assertEqual(first.outcome.metrics, second.outcome.metrics)
        self.assertEqual(first.outcome.provenance.spec_hash, second.outcome.provenance.spec_hash)
        self.assertFalse(first.outcome.provenance.is_hardware)

    def test_the_spec_fingerprint_changes_with_seed_and_payload(self) -> None:
        base = xor_spec(seed=1)
        other_seed = xor_spec(seed=2)
        other_payload = ExperimentSpec(
            key="xor-vqc",
            kind=ExperimentKind.VQC,
            division="deriv",
            symbol="R_100",
            seed=1,
            payload={"samples": XOR, "labels": XOR_LABELS, "n_qubits": 2, "layers": 3, "epochs": 20},
        )

        self.assertNotEqual(base.fingerprint(), other_seed.fingerprint())
        self.assertNotEqual(base.fingerprint(), other_payload.fingerprint())

    def test_validation_accepts_a_reproducible_result(self) -> None:
        report = validate_experiment(xor_spec(), quantum_registry)

        self.assertTrue(report.validated)
        self.assertEqual(report.metric, "test_accuracy")
        self.assertGreaterEqual(report.first_value, 0.75)
        self.assertGreaterEqual(report.second_value, 0.75)

    def test_validation_rejects_an_untrained_model(self) -> None:
        spec = ExperimentSpec(
            key="xor-untrained",
            kind=ExperimentKind.VQC,
            division="deriv",
            symbol="R_100",
            seed=1,
            payload={
                "samples": XOR,
                "labels": XOR_LABELS,
                "n_qubits": 2,
                "layers": 1,
                "epochs": 1,
                "learning_rate": 0.0,
            },
        )
        report = validate_experiment(spec, quantum_registry)

        self.assertFalse(report.validated)

    def test_pattern_experiment_returns_experimental_discoveries(self) -> None:
        spec = ExperimentSpec(
            key="r100-pattern",
            kind=ExperimentKind.PATTERN,
            division="deriv",
            symbol="R_100",
            seed=4,
            payload={"prices": synthetic_prices(), "source": "test-fixture", "window": 8, "n_qubits": 4},
        )
        run = run_experiment(spec, quantum_registry)

        self.assertEqual(run.outcome.status, ResultStatus.EXPERIMENTAL)
        pattern = run.outcome.artifacts["pattern"]
        self.assertGreater(len(pattern["discoveries"]), 0)
        self.assertEqual(pattern["source"], "test-fixture")
        self.assertFalse(pattern["is_hardware"])
        self.assertIn("experimental", pattern["notes"])

    def test_qaoa_experiment_records_the_optimum(self) -> None:
        spec = ExperimentSpec(
            key="square-qaoa",
            kind=ExperimentKind.QAOA,
            division="deriv",
            symbol="R_100",
            seed=1,
            payload={
                "n_nodes": 4,
                "edges": [[0, 1, 1.0], [1, 2, 1.0], [2, 3, 1.0], [3, 0, 1.0]],
                "shots": 2048,
            },
        )
        run = run_experiment(spec, quantum_registry)

        self.assertEqual(run.outcome.metrics["best_cut"], 4.0)
        self.assertEqual(run.outcome.metrics["matched_optimum"], 1.0)

    def test_unknown_provider_is_rejected(self) -> None:
        spec = ExperimentSpec(
            key="bad-provider",
            kind=ExperimentKind.VQC,
            division="deriv",
            symbol="R_100",
            payload={"provider": "not-real", "samples": XOR, "labels": XOR_LABELS, "n_qubits": 2},
        )
        with self.assertRaises(KeyError):
            run_experiment(spec, quantum_registry)

    def test_missing_payload_field_is_rejected(self) -> None:
        spec = ExperimentSpec(
            key="missing-samples",
            kind=ExperimentKind.VQC,
            division="deriv",
            symbol="R_100",
            payload={"labels": XOR_LABELS, "n_qubits": 2},
        )
        with self.assertRaises(QuantumError):
            run_experiment(spec, quantum_registry)

    def test_key_format_is_validated(self) -> None:
        with self.assertRaises(QuantumError):
            ExperimentSpec(key="Bad Key!", kind=ExperimentKind.VQC, division="deriv", symbol="R_100")


if __name__ == "__main__":
    unittest.main()
