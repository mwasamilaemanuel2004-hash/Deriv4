"""Exact statevector simulation of the platform's gate set.

This is classical simulation: it reproduces the amplitudes a fault-tolerant
quantum computer would produce for the same circuit, but no quantum hardware is
involved. Every provider wraps it as ``QuantumProviderKind.SIMULATOR`` so a
result can never be mistaken for a hardware run.

Qubit ``i`` is bit ``i`` of the basis-state index (little endian), so the state
of a 2-qubit register is ordered ``|q1 q0>``.
"""

from dataclasses import dataclass

import numpy as np

from app.quantum.contracts import CircuitSpec, Gate, QuantumError

_I2 = np.eye(2, dtype=complex)
_X = np.array([[0, 1], [1, 0]], dtype=complex)
_Y = np.array([[0, -1j], [1j, 0]], dtype=complex)
_Z = np.array([[1, 0], [0, -1]], dtype=complex)
_H = np.array([[1, 1], [1, -1]], dtype=complex) / np.sqrt(2)
_S = np.diag(np.array([1, 1j], dtype=complex))
_SDG = np.diag(np.array([1, -1j], dtype=complex))
_T = np.diag(np.array([1, np.exp(1j * np.pi / 4)], dtype=complex))
_TDG = np.diag(np.array([1, np.exp(-1j * np.pi / 4)], dtype=complex))

_CX = np.array(
    [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 0, 1], [0, 0, 1, 0]],
    dtype=complex,
)
_CZ = np.diag(np.array([1, 1, 1, -1], dtype=complex))
_SWAP = np.array(
    [[1, 0, 0, 0], [0, 0, 1, 0], [0, 1, 0, 0], [0, 0, 0, 1]],
    dtype=complex,
)
_CCX = np.eye(8, dtype=complex)
_CCX[6, 6] = _CCX[7, 7] = 0
_CCX[6, 7] = _CCX[7, 6] = 1

NORM_TOLERANCE = 1e-9


def _single_qubit_matrix(gate: Gate) -> np.ndarray:
    name = gate.name
    if name == "h":
        return _H
    if name == "x":
        return _X
    if name == "y":
        return _Y
    if name == "z":
        return _Z
    if name == "s":
        return _S
    if name == "sdg":
        return _SDG
    if name == "t":
        return _T
    if name == "tdg":
        return _TDG
    (theta,) = gate.params
    if name == "rx":
        return np.cos(theta / 2) * _I2 - 1j * np.sin(theta / 2) * _X
    if name == "ry":
        return np.array(
            [[np.cos(theta / 2), -np.sin(theta / 2)], [np.sin(theta / 2), np.cos(theta / 2)]],
            dtype=complex,
        )
    if name == "rz":
        return np.diag(np.array([np.exp(-1j * theta / 2), np.exp(1j * theta / 2)], dtype=complex))
    if name == "p":
        return np.diag(np.array([1, np.exp(1j * theta)], dtype=complex))
    raise QuantumError(f"Unsupported single-qubit gate: {name}")


def _two_qubit_matrix(gate: Gate) -> np.ndarray:
    if gate.name == "cx":
        return _CX
    if gate.name == "cz":
        return _CZ
    if gate.name == "swap":
        return _SWAP
    if gate.name == "cp":
        (theta,) = gate.params
        return np.diag(np.array([1, 1, 1, np.exp(1j * theta)], dtype=complex))
    raise QuantumError(f"Unsupported two-qubit gate: {gate.name}")


def _apply_single(state: np.ndarray, n_qubits: int, qubit: int, matrix: np.ndarray) -> np.ndarray:
    tensor = np.moveaxis(state.reshape((2,) * n_qubits), qubit, 0)
    tensor = np.tensordot(matrix, tensor, axes=([1], [0]))
    return np.moveaxis(tensor, 0, qubit).reshape(-1)


def _apply_pair(
    state: np.ndarray,
    n_qubits: int,
    first: int,
    second: int,
    matrix: np.ndarray,
) -> np.ndarray:
    tensor = np.moveaxis(state.reshape((2,) * n_qubits), [first, second], [0, 1])
    tensor = np.tensordot(matrix.reshape(2, 2, 2, 2), tensor, axes=([2, 3], [0, 1]))
    return np.moveaxis(tensor, [0, 1], [first, second]).reshape(-1)


def _apply_triple(
    state: np.ndarray,
    n_qubits: int,
    qubits: tuple[int, int, int],
    matrix: np.ndarray,
) -> np.ndarray:
    tensor = np.moveaxis(state.reshape((2,) * n_qubits), list(qubits), [0, 1, 2])
    tensor = np.tensordot(matrix.reshape(2, 2, 2, 2, 2, 2), tensor, axes=([3, 4, 5], [0, 1, 2]))
    return np.moveaxis(tensor, [0, 1, 2], list(qubits)).reshape(-1)


def zero_state(n_qubits: int) -> np.ndarray:
    state = np.zeros(2**n_qubits, dtype=complex)
    state[0] = 1.0
    return state


def apply_gate(state: np.ndarray, n_qubits: int, gate: Gate) -> np.ndarray:
    if len(gate.qubits) == 1:
        return _apply_single(state, n_qubits, gate.qubits[0], _single_qubit_matrix(gate))
    if len(gate.qubits) == 2:
        return _apply_pair(state, n_qubits, gate.qubits[0], gate.qubits[1], _two_qubit_matrix(gate))
    if gate.name == "ccx":
        return _apply_triple(state, n_qubits, (gate.qubits[0], gate.qubits[1], gate.qubits[2]), _CCX)
    raise QuantumError(f"Unsupported gate: {gate.name}")


def apply_diagonal(state: np.ndarray, diagonal: np.ndarray) -> np.ndarray:
    """Apply ``diag(exp(1j * diagonal))`` to a state vector.

    This is the phase-separation step of QAOA: the same diagonal unitary a
    hardware device implements with multi-qubit phase gadgets.
    """

    if diagonal.size != state.size:
        raise QuantumError("Diagonal phase does not match the register size")
    return state * np.exp(1j * diagonal)


@dataclass(frozen=True)
class SimulationResult:
    statevector: np.ndarray
    probabilities: np.ndarray
    counts: dict[str, int]
    spec_hash: str
    shots: int

    def expectation_z(self, qubit: int) -> float:
        """<Z> on one qubit, computed from the exact amplitudes."""

        indices = np.arange(self.statevector.size)
        sign = np.where((indices >> qubit) & 1, -1.0, 1.0)
        return float(np.sum(sign * np.abs(self.statevector) ** 2))


def simulate(
    circuit: CircuitSpec,
    *,
    shots: int = 0,
    seed: int = 0,
) -> SimulationResult:
    """Run a circuit exactly and optionally sample measurement outcomes."""

    state = zero_state(circuit.n_qubits)
    for gate in circuit.gates:
        state = apply_gate(state, circuit.n_qubits, gate)

    norm = float(np.sum(np.abs(state) ** 2))
    if abs(norm - 1.0) > NORM_TOLERANCE:
        raise QuantumError(f"State vector lost normalisation: {norm}")

    probabilities = np.abs(state) ** 2
    counts: dict[str, int] = {}
    if shots:
        generator = np.random.default_rng(seed)
        outcomes = generator.choice(state.size, size=shots, p=probabilities)
        measured = circuit.measurements or circuit.n_qubits
        for outcome in outcomes:
            key = format(int(outcome) & ((1 << measured) - 1), f"0{measured}b")
            counts[key] = counts.get(key, 0) + 1

    return SimulationResult(
        statevector=state,
        probabilities=probabilities,
        counts=counts,
        spec_hash=circuit.fingerprint(),
        shots=shots,
    )


def expectation_diagonal(result: SimulationResult, values: np.ndarray) -> float:
    """<psi|D|psi> for a diagonal observable given by ``values``."""

    if values.size != result.statevector.size:
        raise QuantumError("Diagonal observable does not match the register size")
    return float(np.sum(values * result.probabilities))


def fidelity(first: np.ndarray, second: np.ndarray) -> float:
    """Squared overlap |<a|b>|^2 between two normalised state vectors."""

    if first.size != second.size:
        raise QuantumError("State vectors must have the same dimension")
    return float(abs(np.vdot(first, second)) ** 2)
