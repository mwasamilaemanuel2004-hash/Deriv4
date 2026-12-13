import unittest

import numpy as np

import support  # noqa: F401  (must be imported before app modules)
from app.quantum.contracts import QuantumError
from app.quantum.optimization import (
    Graph,
    StrategyCandidate,
    benchmark_maxcut,
    benchmark_strategy_selection,
    exhaustive_minimise,
    grid_search_parameters,
    maxcut_cost,
    qaoa_minimise,
    select_strategies_exhaustive,
    select_strategies_qaoa,
    simulated_annealing_minimise,
)
from app.quantum.providers import quantum_registry

TRIANGLE = Graph(3, ((0, 1, 1.0), (1, 2, 1.0), (0, 2, 1.0)))
SQUARE = Graph(4, ((0, 1, 1.0), (1, 2, 1.0), (2, 3, 1.0), (3, 0, 1.0)))


class OptimizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.provider = quantum_registry.default_simulator()

    def test_maxcut_table_matches_hand_computed_values(self) -> None:
        table = TRIANGLE.cut_table()

        self.assertEqual(table[0b000], 0.0)
        self.assertEqual(table[0b101], 2.0)
        self.assertEqual(float(np.max(table)), 2.0)

    def test_exhaustive_search_finds_the_known_optimum(self) -> None:
        _, value = exhaustive_minimise(maxcut_cost(SQUARE), 4)

        self.assertEqual(value, -4.0)

    def test_qaoa_matches_the_optimum_on_a_square(self) -> None:
        result = qaoa_minimise(self.provider, maxcut_cost(SQUARE), 4, layers=1, shots=4096, seed=2)

        self.assertEqual(-result.best_value, 4.0)
        self.assertEqual(result.status.value, "benchmarked")

    def test_qaoa_matches_the_optimum_on_a_triangle(self) -> None:
        result = qaoa_minimise(self.provider, maxcut_cost(TRIANGLE), 3, layers=1, shots=4096, seed=5)

        self.assertEqual(-result.best_value, 2.0)

    def test_annealing_is_labelled_as_classical(self) -> None:
        result = simulated_annealing_minimise(maxcut_cost(SQUARE), 4, steps=500, seed=1)

        self.assertEqual(result.method, "simulated_annealing")
        self.assertFalse(result.is_quantum_hardware)
        self.assertEqual(-result.best_value, 4.0)

    def test_benchmark_records_both_objectives_and_no_hardware(self) -> None:
        report = benchmark_maxcut(self.provider, SQUARE, layers=1, shots=2048, seed=3)

        self.assertEqual(report.classical_objective, 4.0)
        self.assertEqual(report.quantum_objective, 4.0)
        self.assertEqual(report.optimum, 4.0)
        self.assertFalse(report.provenance.is_hardware)
        self.assertEqual(report.provenance.provider, "deriv4.statevector")
        self.assertIn(report.winner, {"quantum", "classical", "tie"})
        self.assertGreater(report.classical_seconds, 0.0)
        self.assertGreater(report.quantum_seconds, 0.0)

    def test_strategy_selection_prefers_value_and_avoids_conflicts(self) -> None:
        candidates = (
            StrategyCandidate("trend", expected_value=0.30, risk=0.20, conflicts=("meanrev",)),
            StrategyCandidate("meanrev", expected_value=0.25, risk=0.15),
            StrategyCandidate("breakout", expected_value=0.20, risk=0.10),
        )
        selection = select_strategies_exhaustive(candidates, risk_penalty=0.4)

        self.assertIn("trend", selection.keys)
        self.assertNotIn("meanrev", selection.keys)
        self.assertEqual(selection.method, "exhaustive")

    def test_qaoa_strategy_selection_matches_the_classical_optimum(self) -> None:
        candidates = (
            StrategyCandidate("trend", expected_value=0.30, risk=0.20, conflicts=("meanrev",)),
            StrategyCandidate("meanrev", expected_value=0.25, risk=0.15),
            StrategyCandidate("breakout", expected_value=0.20, risk=0.10),
            StrategyCandidate("scalp", expected_value=0.12, risk=0.05),
        )
        classical = select_strategies_exhaustive(candidates, risk_penalty=0.4)
        quantum = select_strategies_qaoa(self.provider, candidates, risk_penalty=0.4, shots=4096, seed=2)

        self.assertAlmostEqual(quantum.energy, classical.energy, places=9)
        self.assertFalse(quantum.is_quantum_hardware)

    def test_strategy_benchmark_reports_a_winner(self) -> None:
        candidates = (
            StrategyCandidate("a", expected_value=0.2, risk=0.1),
            StrategyCandidate("b", expected_value=0.15, risk=0.2),
        )
        report = benchmark_strategy_selection(self.provider, candidates, layers=1, shots=1024, seed=1)

        self.assertEqual(report.problem, "strategy_selection")
        self.assertFalse(report.provenance.is_hardware)
        self.assertIn(report.winner, {"quantum", "classical", "tie"})

    def test_classical_grid_search_is_deterministic(self) -> None:
        best, score = grid_search_parameters(
            {"stop_loss": (0.01, 0.02), "take_profit": (0.03, 0.04)},
            lambda params: -((params["stop_loss"] - 0.02) ** 2) - (params["take_profit"] - 0.03) ** 2,
        )

        self.assertEqual(best, {"stop_loss": 0.02, "take_profit": 0.03})
        self.assertAlmostEqual(score, 0.0)

    def test_invalid_graph_is_rejected(self) -> None:
        with self.assertRaises(QuantumError):
            Graph(2, ((0, 2, 1.0),))
        with self.assertRaises(QuantumError):
            Graph(2, ((0, 1, -1.0),))

    def test_qaoa_rejects_a_mismatched_cost_vector(self) -> None:
        with self.assertRaises(QuantumError):
            qaoa_minimise(self.provider, np.zeros(3), 2)


if __name__ == "__main__":
    unittest.main()
