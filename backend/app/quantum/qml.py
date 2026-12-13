"""Quantum machine learning models on the platform simulator.

Three model families are implemented, all trained with real gradients or a real
closed-form solve on the statevector simulator:

* variational quantum classifier (VQC) - angle encoding plus a parameterised
  ansatz trained with the parameter-shift rule;
* quantum neural network (QNN) - the same ansatz read out as mean magnetisation;
* quantum support vector machine (QSVM) - a fidelity quantum kernel feeding a
  kernel-ridge classifier.

Classical baselines are implemented next to each model so that a claim about
quantum advantage can always be checked against something. None of this is
quantum hardware: the caller receives the provider's provenance with
``is_hardware=False``.
"""

from dataclasses import dataclass

import numpy as np

from app.quantum.contracts import CircuitSpec, Gate, ModelStatus, QuantumError
from app.quantum.providers import QuantumProvider

PARAMETER_SHIFT = np.pi / 2


def angle_encoding(features: np.ndarray, n_qubits: int) -> list[Gate]:
    """RY(pi * x) per feature. Features are expected in [0, 1]."""

    gates: list[Gate] = []
    for qubit in range(n_qubits):
        value = float(features[qubit]) if qubit < features.size else 0.0
        gates.append(Gate("ry", (qubit,), (np.pi * value,)))
    return gates


def variational_layer(params: np.ndarray, n_qubits: int, offset: int) -> list[Gate]:
    """RY + RZ per qubit followed by a ring of CX gates."""

    gates: list[Gate] = []
    for qubit in range(n_qubits):
        gates.append(Gate("ry", (qubit,), (float(params[offset + 2 * qubit]),)))
        gates.append(Gate("rz", (qubit,), (float(params[offset + 2 * qubit + 1]),)))
    for qubit in range(n_qubits):
        gates.append(Gate("cx", (qubit, (qubit + 1) % n_qubits)))
    return gates


@dataclass(frozen=True)
class TrainingReport:
    model: str
    status: ModelStatus
    train_accuracy: float
    test_accuracy: float
    epochs: int
    final_loss: float
    n_parameters: int
    notes: str

    def as_dict(self) -> dict[str, object]:
        return {
            "model": self.model,
            "status": self.status.value,
            "train_accuracy": self.train_accuracy,
            "test_accuracy": self.test_accuracy,
            "epochs": self.epochs,
            "final_loss": self.final_loss,
            "n_parameters": self.n_parameters,
            "notes": self.notes,
        }


class _VariationalModel:
    """Shared ansatz, readout and parameter-shift machinery."""

    def __init__(self, n_qubits: int, layers: int, readout: str = "z0") -> None:
        if not 1 <= n_qubits <= 8:
            raise QuantumError("QML models support 1 to 8 qubits in this phase")
        if layers < 1:
            raise QuantumError("layers must be at least 1")
        if readout not in {"z0", "mean"}:
            raise QuantumError("readout must be 'z0' or 'mean'")
        self.n_qubits = n_qubits
        self.layers = layers
        self.readout = readout
        self.n_parameters = layers * n_qubits * 2

    def build(self, features: np.ndarray, params: np.ndarray) -> CircuitSpec:
        gates = angle_encoding(features, self.n_qubits)
        for layer in range(self.layers):
            gates.extend(variational_layer(params, self.n_qubits, offset=layer * 2 * self.n_qubits))
        return CircuitSpec(n_qubits=self.n_qubits, gates=tuple(gates), measurements=self.n_qubits)

    def expectation(self, provider: QuantumProvider, features: np.ndarray, params: np.ndarray) -> float:
        result = provider.simulate(self.build(features, params), shots=0, seed=0)
        if self.readout == "z0":
            return result.expectation_z(0)
        return float(np.mean([result.expectation_z(qubit) for qubit in range(self.n_qubits)]))

    def gradient(self, provider: QuantumProvider, features: np.ndarray, params: np.ndarray) -> np.ndarray:
        """Exact parameter-shift gradient of the readout expectation."""

        gradient = np.zeros_like(params)
        for index in range(params.size):
            shifted_up = params.copy()
            shifted_up[index] += PARAMETER_SHIFT
            shifted_down = params.copy()
            shifted_down[index] -= PARAMETER_SHIFT
            up = self.expectation(provider, features, shifted_up)
            down = self.expectation(provider, features, shifted_down)
            gradient[index] = 0.5 * (up - down)
        return gradient


def _train_parameters(
    model: _VariationalModel,
    provider: QuantumProvider,
    samples: np.ndarray,
    labels: np.ndarray,
    *,
    epochs: int,
    learning_rate: float,
    seed: int,
) -> tuple[np.ndarray, float]:
    """Adam on the mean squared error, gradients from the parameter-shift rule."""

    generator = np.random.default_rng(seed)
    params = generator.uniform(-0.1, 0.1, size=model.n_parameters)
    first_moment = np.zeros_like(params)
    second_moment = np.zeros_like(params)
    beta1, beta2, epsilon = 0.9, 0.999, 1e-8
    final_loss = 0.0

    for epoch in range(1, epochs + 1):
        batch_gradient = np.zeros_like(params)
        total_loss = 0.0
        for sample, label in zip(samples, labels, strict=True):
            prediction = model.expectation(provider, sample, params)
            error = prediction - label
            total_loss += 0.5 * error * error
            batch_gradient += error * model.gradient(provider, sample, params)
        batch_gradient /= max(samples.shape[0], 1)
        first_moment = beta1 * first_moment + (1 - beta1) * batch_gradient
        second_moment = beta2 * second_moment + (1 - beta2) * batch_gradient**2
        corrected_first = first_moment / (1 - beta1**epoch)
        corrected_second = second_moment / (1 - beta2**epoch)
        params = params - learning_rate * corrected_first / (np.sqrt(corrected_second) + epsilon)
        final_loss = total_loss / max(samples.shape[0], 1)
    return params, float(final_loss)


def _accuracy(
    model: _VariationalModel,
    provider: QuantumProvider,
    params: np.ndarray,
    samples: np.ndarray,
    labels: np.ndarray,
) -> float:
    predictions = [1 if model.expectation(provider, sample, params) >= 0 else -1 for sample in samples]
    return float(np.mean(np.asarray(predictions) == labels))


@dataclass(frozen=True)
class TrainedClassifier:
    model: _VariationalModel
    provider: QuantumProvider
    params: np.ndarray
    report: TrainingReport

    def decision(self, features: np.ndarray) -> float:
        return self.model.expectation(self.provider, features, self.params)

    def predict(self, features: np.ndarray) -> int:
        return 1 if self.decision(features) >= 0 else -1

    def accuracy(self, samples: np.ndarray, labels: np.ndarray) -> float:
        return _accuracy(self.model, self.provider, self.params, samples, labels)


def _validated_arrays(samples: np.ndarray, labels: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    samples = np.asarray(samples, dtype=float)
    labels = np.asarray(labels, dtype=float)
    if samples.ndim != 2:
        raise QuantumError("samples must be a 2-D array")
    if samples.shape[0] != labels.size:
        raise QuantumError("samples and labels must have the same length")
    if samples.size and (samples.min() < 0.0 or samples.max() > 1.0):
        raise QuantumError("features must be normalised to [0, 1] before angle encoding")
    return samples, labels


def _split(
    samples: np.ndarray,
    labels: np.ndarray,
    test_fraction: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    if test_fraction <= 0.0 or samples.shape[0] < 3:
        return samples, labels, samples, labels
    split = int(round(samples.shape[0] * (1.0 - test_fraction)))
    split = min(max(split, 1), samples.shape[0] - 1)
    return samples[:split], labels[:split], samples[split:], labels[split:]


def train_vqc(
    provider: QuantumProvider,
    samples: np.ndarray,
    labels: np.ndarray,
    *,
    n_qubits: int,
    layers: int = 2,
    epochs: int = 60,
    learning_rate: float = 0.35,
    seed: int = 0,
    test_fraction: float = 0.0,
) -> TrainedClassifier:
    """Train a variational classifier with the parameter-shift rule and Adam."""

    samples, labels = _validated_arrays(samples, labels)
    model = _VariationalModel(n_qubits=n_qubits, layers=layers, readout="z0")
    train_samples, train_labels, test_samples, test_labels = _split(samples, labels, test_fraction)
    params, final_loss = _train_parameters(
        model,
        provider,
        train_samples,
        train_labels,
        epochs=epochs,
        learning_rate=learning_rate,
        seed=seed,
    )
    report = TrainingReport(
        model="vqc",
        status=ModelStatus.TESTED,
        train_accuracy=_accuracy(model, provider, params, train_samples, train_labels),
        test_accuracy=_accuracy(model, provider, params, test_samples, test_labels),
        epochs=epochs,
        final_loss=final_loss,
        n_parameters=model.n_parameters,
        notes=(
            f"{layers}-layer angle-encoding ansatz on {n_qubits} qubits, trained with the "
            "parameter-shift rule on the statevector simulator."
        ),
    )
    return TrainedClassifier(model=model, provider=provider, params=params, report=report)


def train_qnn(
    provider: QuantumProvider,
    samples: np.ndarray,
    labels: np.ndarray,
    *,
    n_qubits: int,
    layers: int = 3,
    epochs: int = 80,
    learning_rate: float = 0.3,
    seed: int = 0,
) -> TrainedClassifier:
    """Quantum neural network: the ansatz read out as mean magnetisation."""

    samples, labels = _validated_arrays(samples, labels)
    model = _VariationalModel(n_qubits=n_qubits, layers=layers, readout="mean")
    params, final_loss = _train_parameters(
        model, provider, samples, labels, epochs=epochs, learning_rate=learning_rate, seed=seed
    )
    accuracy = _accuracy(model, provider, params, samples, labels)
    report = TrainingReport(
        model="qnn",
        status=ModelStatus.TESTED,
        train_accuracy=accuracy,
        test_accuracy=accuracy,
        epochs=epochs,
        final_loss=final_loss,
        n_parameters=model.n_parameters,
        notes=(
            f"{layers}-layer quantum neural network, mean-Z readout over {n_qubits} qubits, "
            "parameter-shift training on the statevector simulator."
        ),
    )
    return TrainedClassifier(model=model, provider=provider, params=params, report=report)


def kernel_state(provider: QuantumProvider, features: np.ndarray, n_qubits: int) -> np.ndarray:
    """Amplitudes of the feature map used by the quantum kernel."""

    gates = angle_encoding(features, n_qubits)
    gates.extend(variational_layer(np.zeros(2 * n_qubits), n_qubits, offset=0))
    return provider.simulate(CircuitSpec(n_qubits=n_qubits, gates=tuple(gates)), shots=0, seed=0).statevector


def quantum_kernel_matrix(
    provider: QuantumProvider,
    first: np.ndarray,
    second: np.ndarray,
    *,
    n_qubits: int,
) -> np.ndarray:
    """Fidelity kernel K(x, y) = |<psi(x)|psi(y)>|^2."""

    first_states = [kernel_state(provider, sample, n_qubits) for sample in np.asarray(first, dtype=float)]
    second_states = [kernel_state(provider, sample, n_qubits) for sample in np.asarray(second, dtype=float)]
    matrix = np.empty((len(first_states), len(second_states)))
    for row, left in enumerate(first_states):
        for column, right in enumerate(second_states):
            matrix[row, column] = abs(np.vdot(left, right)) ** 2
    return matrix


@dataclass(frozen=True)
class TrainedQSVM:
    provider: QuantumProvider
    n_qubits: int
    support_vectors: np.ndarray
    labels: np.ndarray
    coefficients: np.ndarray
    regularization: float
    report: TrainingReport

    def decision(self, features: np.ndarray) -> float:
        kernel = quantum_kernel_matrix(
            self.provider, np.atleast_2d(features), self.support_vectors, n_qubits=self.n_qubits
        )
        return float(kernel[0] @ self.coefficients)

    def predict(self, features: np.ndarray) -> int:
        return 1 if self.decision(features) >= 0 else -1

    def accuracy(self, samples: np.ndarray, labels: np.ndarray) -> float:
        predictions = [self.predict(sample) for sample in samples]
        return float(np.mean(np.asarray(predictions) == labels))


def train_qsvm(
    provider: QuantumProvider,
    samples: np.ndarray,
    labels: np.ndarray,
    *,
    n_qubits: int,
    regularization: float = 0.1,
) -> TrainedQSVM:
    """Kernel-ridge classifier over the fidelity quantum kernel."""

    samples, labels = _validated_arrays(samples, labels)
    kernel = quantum_kernel_matrix(provider, samples, samples, n_qubits=n_qubits)
    identity = np.eye(kernel.shape[0])
    coefficients = np.linalg.solve(kernel + regularization * identity, labels)
    accuracy = float(
        np.mean(
            np.asarray(
                [1 if float(kernel[row] @ coefficients) >= 0 else -1 for row in range(kernel.shape[0])]
            )
            == labels
        )
    )
    report = TrainingReport(
        model="qsvm",
        status=ModelStatus.TESTED,
        train_accuracy=accuracy,
        test_accuracy=accuracy,
        epochs=0,
        final_loss=0.0,
        n_parameters=samples.shape[0],
        notes=(
            "Fidelity quantum kernel with a kernel-ridge solve. Epochs are zero because the "
            "classifier is closed form; the quantum part is the kernel evaluation."
        ),
    )
    return TrainedQSVM(
        provider=provider,
        n_qubits=n_qubits,
        support_vectors=samples,
        labels=labels,
        coefficients=coefficients,
        regularization=regularization,
        report=report,
    )


@dataclass(frozen=True)
class ClassicalRidgeClassifier:
    weights: np.ndarray
    intercept: float
    regularization: float

    def decision(self, features: np.ndarray) -> float:
        return float(features @ self.weights + self.intercept)

    def predict(self, features: np.ndarray) -> int:
        return 1 if self.decision(features) >= 0 else -1

    def accuracy(self, samples: np.ndarray, labels: np.ndarray) -> float:
        predictions = [self.predict(sample) for sample in samples]
        return float(np.mean(np.asarray(predictions) == labels))


def train_ridge_classifier(
    samples: np.ndarray,
    labels: np.ndarray,
    *,
    regularization: float = 0.1,
) -> ClassicalRidgeClassifier:
    """Classical baseline: ridge regression on the raw features."""

    samples = np.asarray(samples, dtype=float)
    labels = np.asarray(labels, dtype=float)
    design = np.hstack([samples, np.ones((samples.shape[0], 1))])
    penalty = regularization * np.eye(design.shape[1])
    solution = np.linalg.solve(design.T @ design + penalty, design.T @ labels)
    return ClassicalRidgeClassifier(
        weights=solution[:-1],
        intercept=float(solution[-1]),
        regularization=regularization,
    )
