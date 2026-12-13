import unittest

import support  # noqa: F401  (must be imported before app modules)

from app.quantum.contracts import (
    ExperimentKind,
    ExperimentSpec,
    QuantumError,
    QuantumProviderKind,
)
from app.quantum.hybrid import HardwareUnavailable, HybridLimits, plan
from app.quantum.providers import quantum_registry
from app.quantum.research import run_experiment


def qaoa(n_nodes: int, **payload: object) -> ExperimentSpec:
    edges = [[index, index + 1, 1.0] for index in range(n_nodes - 1)]
    return ExperimentSpec(
        key=f"maxcut-{n_nodes}",
        kind=ExperimentKind.QAOA,
        division="deriv",
        symbol="R_100",
        seed=7,
        payload={"n_nodes": n_nodes, "edges": edges, "layers": 1, "shots": 512, **payload},
    )


class HybridPlanTests(unittest.TestCase):
    def test_small_problems_use_the_exact_simulator(self) -> None:
        execution = plan(6)
        self.assertEqual(execution.target, "simulator")
        self.assertEqual(execution.provider, "deriv4.statevector")
        self.assertFalse(execution.is_hardware)

    def test_large_problems_fall_back_only_when_allowed(self) -> None:
        with self.assertRaises(QuantumError):
            plan(16)
        execution = plan(16, allow_classical_fallback=True)
        self.assertEqual(execution.target, "classical")
        self.assertIsNone(execution.provider)
        self.assertFalse(execution.is_hardware)

    def test_classical_fallback_has_a_ceiling(self) -> None:
        with self.assertRaises(QuantumError):
            plan(40, allow_classical_fallback=True)

    def test_requiring_hardware_fails_honestly(self) -> None:
        with self.assertRaises(HardwareUnavailable):
            plan(6, require_hardware=True)

    def test_limits_are_validated(self) -> None:
        with self.assertRaises(ValueError):
            HybridLimits(simulator_qubits=0)
        with self.assertRaises(ValueError):
            HybridLimits(simulator_qubits=20, hardware_qubits=10)
        with self.assertRaises(ValueError):
            plan(0)

    def test_no_connected_hardware_is_reported(self) -> None:
        hardware = quantum_registry.hardware()
        self.assertTrue(hardware)
        self.assertFalse(any(provider.health().state.value == "connected" for provider in hardware))


class HybridExecutionTests(unittest.TestCase):
    def test_small_qaoa_still_runs_on_the_simulator(self) -> None:
        run = run_experiment(qaoa(6), quantum_registry)
        self.assertEqual(run.outcome.provenance.provider, "deriv4.statevector")
        self.assertFalse(run.outcome.provenance.is_hardware)
        self.assertNotIn("classical_fallback", run.outcome.metrics)

    def test_oversized_qaoa_without_fallback_raises(self) -> None:
        with self.assertRaises(QuantumError):
            run_experiment(qaoa(16), quantum_registry)

    def test_oversized_qaoa_falls_back_and_says_so(self) -> None:
        run = run_experiment(qaoa(16, allow_classical_fallback=True), quantum_registry)
        provenance = run.outcome.provenance
        self.assertEqual(provenance.provider, "deriv4.classical_fallback")
        self.assertIs(provenance.kind, QuantumProviderKind.CLASSICAL)
        self.assertFalse(provenance.is_hardware)
        self.assertEqual(run.outcome.metrics["classical_fallback"], 1.0)
        self.assertIn("not a quantum one", run.outcome.notes)
        self.assertEqual(run.outcome.status.value, "experimental")

    def test_explicit_provider_is_not_overridden(self) -> None:
        run = run_experiment(qaoa(6, provider="deriv4.statevector"), quantum_registry)
        self.assertEqual(run.outcome.provenance.provider, "deriv4.statevector")


if __name__ == "__main__":
    unittest.main()
