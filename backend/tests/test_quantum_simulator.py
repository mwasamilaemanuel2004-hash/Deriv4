import unittest

import numpy as np

import support  # noqa: F401  (must be imported before app modules)
from app.quantum.contracts import CircuitSpec, Gate, QuantumError
from app.quantum.simulator import (
    apply_diagonal,
    expectation_diagonal,
    fidelity,
    simulate,
)


class SimulatorTests(unittest.TestCase):
    def test_bell_state_has_two_equal_amplitudes(self) -> None:
        circuit = CircuitSpec(2, (Gate("h", (0,)), Gate("cx", (0, 1))), measurements=2)
        result = simulate(circuit)

        np.testing.assert_allclose(result.probabilities, [0.5, 0.0, 0.0, 0.5], atol=1e-12)
        self.assertAlmostEqual(result.expectation_z(0), 0.0, places=12)
        self.assertAlmostEqual(result.expectation_z(1), 0.0, places=12)

    def test_ghz_state_only_produces_all_zero_and_all_one(self) -> None:
        circuit = CircuitSpec(
            3,
            (Gate("h", (0,)), Gate("cx", (0, 1)), Gate("cx", (1, 2))),
            measurements=3,
        )
        result = simulate(circuit, shots=2000, seed=4)

        self.assertEqual(set(result.counts), {"000", "111"})
        self.assertEqual(sum(result.counts.values()), 2000)

    def test_sampling_is_deterministic_for_a_seed(self) -> None:
        circuit = CircuitSpec(2, (Gate("h", (0,)), Gate("cx", (0, 1))), measurements=2)
        first = simulate(circuit, shots=500, seed=11)
        second = simulate(circuit, shots=500, seed=11)

        self.assertEqual(first.counts, second.counts)

    def test_x_gate_flips_the_qubit(self) -> None:
        result = simulate(CircuitSpec(1, (Gate("x", (0,)),)))

        np.testing.assert_allclose(result.probabilities, [0.0, 1.0], atol=1e-12)

    def test_ry_half_pi_creates_an_equal_superposition(self) -> None:
        result = simulate(CircuitSpec(1, (Gate("ry", (0,), (np.pi / 2,)),)))

        np.testing.assert_allclose(result.probabilities, [0.5, 0.5], atol=1e-12)

    def test_rotation_composition_matches_a_single_rotation(self) -> None:
        composed = simulate(CircuitSpec(1, (Gate("rx", (0,), (0.3,)), Gate("rx", (0,), (0.9,)))))
        single = simulate(CircuitSpec(1, (Gate("rx", (0,), (1.2,)),)))

        self.assertAlmostEqual(fidelity(composed.statevector, single.statevector), 1.0, places=9)

    def test_toffoli_flips_only_when_both_controls_are_set(self) -> None:
        circuit = CircuitSpec(
            3,
            (Gate("x", (0,)), Gate("x", (1,)), Gate("ccx", (0, 1, 2))),
            measurements=3,
        )
        result = simulate(circuit)

        self.assertAlmostEqual(float(result.probabilities[7]), 1.0, places=12)

    def test_diagonal_phase_flips_the_marked_amplitude(self) -> None:
        superposition = simulate(CircuitSpec(1, (Gate("h", (0,)),))).statevector
        phased = apply_diagonal(superposition, np.array([0.0, np.pi]))

        self.assertAlmostEqual(abs(phased[0]), 1 / np.sqrt(2), places=12)
        self.assertAlmostEqual(phased[1].real, -1 / np.sqrt(2), places=12)

    def test_expectation_of_a_diagonal_observable(self) -> None:
        circuit = CircuitSpec(1, (Gate("ry", (0,), (np.pi / 2,)),))
        result = simulate(circuit)

        self.assertAlmostEqual(expectation_diagonal(result, np.array([1.0, -1.0])), 0.0, places=12)

    def test_circuit_fingerprint_is_stable_and_parameter_sensitive(self) -> None:
        first = CircuitSpec(1, (Gate("rx", (0,), (0.5,)),))
        same = CircuitSpec(1, (Gate("rx", (0,), (0.5,)),))
        different = CircuitSpec(1, (Gate("rx", (0,), (0.6,)),))

        self.assertEqual(first.fingerprint(), same.fingerprint())
        self.assertNotEqual(first.fingerprint(), different.fingerprint())

    def test_depth_counts_parallel_layers(self) -> None:
        circuit = CircuitSpec(2, (Gate("h", (0,)), Gate("h", (1,)), Gate("cx", (0, 1))))

        self.assertEqual(circuit.depth, 2)

    def test_invalid_gate_arity_is_rejected(self) -> None:
        with self.assertRaises(QuantumError):
            Gate("cx", (0,))

    def test_gate_outside_the_register_is_rejected(self) -> None:
        with self.assertRaises(QuantumError):
            CircuitSpec(2, (Gate("x", (2,)),))

    def test_parameterised_gate_requires_a_parameter(self) -> None:
        with self.assertRaises(QuantumError):
            Gate("rx", (0,))

    def test_register_size_is_bounded(self) -> None:
        with self.assertRaises(QuantumError):
            CircuitSpec(15)


if __name__ == "__main__":
    unittest.main()
