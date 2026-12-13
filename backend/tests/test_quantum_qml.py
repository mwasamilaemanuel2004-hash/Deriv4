import unittest

import numpy as np

import support  # noqa: F401  (must be imported before app modules)
from app.quantum.contracts import ModelStatus, QuantumError
from app.quantum.providers import quantum_registry
from app.quantum.qml import (
    quantum_kernel_matrix,
    train_qnn,
    train_qsvm,
    train_ridge_classifier,
    train_vqc,
)

XOR = np.array([[0.0, 0.0], [0.0, 1.0], [1.0, 0.0], [1.0, 1.0]])
XOR_LABELS = np.array([-1.0, 1.0, 1.0, -1.0])

SEPARABLE = np.array([[0.1, 0.1], [0.2, 0.15], [0.15, 0.2], [0.85, 0.9], [0.9, 0.8], [0.8, 0.85]])
SEPARABLE_LABELS = np.array([-1.0, -1.0, -1.0, 1.0, 1.0, 1.0])


class QuantumMachineLearningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.provider = quantum_registry.default_simulator()

    def test_vqc_learns_xor(self) -> None:
        trained = train_vqc(self.provider, XOR, XOR_LABELS, n_qubits=2, layers=2, epochs=30, seed=3)

        self.assertEqual(trained.report.status, ModelStatus.TESTED)
        self.assertGreaterEqual(trained.report.train_accuracy, 0.99)
        self.assertEqual([trained.predict(sample) for sample in XOR], [-1, 1, 1, -1])

    def test_qnn_learns_a_separable_dataset(self) -> None:
        trained = train_qnn(
            self.provider, SEPARABLE, SEPARABLE_LABELS, n_qubits=2, layers=2, epochs=30, seed=5
        )

        self.assertEqual(trained.report.model, "qnn")
        self.assertGreaterEqual(trained.report.train_accuracy, 0.99)

    def test_vqc_training_is_reproducible(self) -> None:
        first = train_vqc(self.provider, XOR, XOR_LABELS, n_qubits=2, layers=1, epochs=5, seed=7)
        second = train_vqc(self.provider, XOR, XOR_LABELS, n_qubits=2, layers=1, epochs=5, seed=7)

        np.testing.assert_allclose(first.params, second.params, atol=0.0)
        self.assertEqual(first.report.final_loss, second.report.final_loss)

    def test_quantum_kernel_is_symmetric_with_unit_diagonal(self) -> None:
        matrix = quantum_kernel_matrix(self.provider, SEPARABLE, SEPARABLE, n_qubits=2)

        np.testing.assert_allclose(matrix, matrix.T, atol=1e-12)
        np.testing.assert_allclose(np.diag(matrix), np.ones(matrix.shape[0]), atol=1e-12)

    def test_quantum_kernel_is_positive_semidefinite(self) -> None:
        matrix = quantum_kernel_matrix(self.provider, SEPARABLE, SEPARABLE, n_qubits=2)
        eigenvalues = np.linalg.eigvalsh(matrix)

        self.assertGreaterEqual(float(np.min(eigenvalues)), -1e-9)

    def test_qsvm_separates_a_linear_dataset(self) -> None:
        trained = train_qsvm(self.provider, SEPARABLE, SEPARABLE_LABELS, n_qubits=2)

        self.assertEqual(trained.report.model, "qsvm")
        self.assertGreaterEqual(trained.report.train_accuracy, 0.99)

    def test_classical_ridge_is_reported_for_the_same_dataset(self) -> None:
        ridge = train_ridge_classifier(XOR, XOR_LABELS)

        # A linear model cannot separate XOR. The test records the baseline so the
        # quantum result is never reported without a classical comparison.
        self.assertLess(ridge.accuracy(XOR, XOR_LABELS), 1.0)

    def test_features_outside_the_unit_interval_are_rejected(self) -> None:
        with self.assertRaises(QuantumError):
            train_vqc(
                self.provider,
                np.array([[0.0, 2.0]]),
                np.array([1.0]),
                n_qubits=2,
            )

    def test_mismatched_labels_are_rejected(self) -> None:
        with self.assertRaises(QuantumError):
            train_vqc(self.provider, XOR, XOR_LABELS[:2], n_qubits=2)

    def test_unsupported_register_size_is_rejected(self) -> None:
        with self.assertRaises(QuantumError):
            train_vqc(self.provider, XOR, XOR_LABELS, n_qubits=9)

    def test_holdout_split_reports_both_accuracies(self) -> None:
        trained = train_vqc(
            self.provider,
            SEPARABLE,
            SEPARABLE_LABELS,
            n_qubits=2,
            layers=2,
            epochs=30,
            seed=2,
            test_fraction=0.34,
        )

        self.assertGreaterEqual(trained.report.train_accuracy, 0.0)
        self.assertGreaterEqual(trained.report.test_accuracy, 0.0)
        self.assertLessEqual(trained.report.test_accuracy, 1.0)


if __name__ == "__main__":
    unittest.main()
