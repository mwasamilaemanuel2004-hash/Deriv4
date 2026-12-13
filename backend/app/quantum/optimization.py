"""Quantum and quantum-inspired optimisation for research and strategy selection.

Three solvers are implemented:

* QAOA on the platform statevector simulator (a real variational algorithm with
  a phase-separation unitary and an X mixer);
* simulated annealing, which is quantum-inspired classical annealing and is
  always labelled as such;
* exhaustive search, used as the classical reference.

Every quantum result is returned next to a classical result for the same
problem, so a benchmark can state which one won instead of assuming it.
"""

import itertools
import time
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from app.quantum import simulator
from app.quantum.contracts import (
    BenchmarkReport,
    ExperimentKind,
    Gate,
    OptimizationStatus,
    QuantumError,
)
from app.quantum.providers import QuantumProvider

MAX_EXHAUSTIVE_BITS = 16


@dataclass(frozen=True)
class Graph:
    n_nodes: int
    edges: tuple[tuple[int, int, float], ...]

    def __post_init__(self) -> None:
        if not 2 <= self.n_nodes <= MAX_EXHAUSTIVE_BITS:
            raise QuantumError(
                f"graphs support 2 to {MAX_EXHAUSTIVE_BITS} nodes; larger problems need a dedicated solver"
            )
        for first, second, weight in self.edges:
            if not (0 <= first < self.n_nodes and 0 <= second < self.n_nodes):
                raise QuantumError("edge endpoint outside the graph")
            if first == second:
                raise QuantumError("self loops are not supported")
            if weight <= 0:
                raise QuantumError("edge weights must be positive")

    def cut_value(self, bits: int) -> float:
        total = 0.0
        for first, second, weight in self.edges:
            if ((bits >> first) & 1) != ((bits >> second) & 1):
                total += weight
        return total

    def cut_table(self) -> np.ndarray:
        return np.array([self.cut_value(bits) for bits in range(2**self.n_nodes)], dtype=float)


@dataclass(frozen=True)
class QAOAResult:
    best_bits: int
    best_value: float
    expectation: float
    parameters: tuple[float, ...]
    layers: int
    shots: int
    status: OptimizationStatus
    n_qubits: int = 1

    def as_dict(self) -> dict[str, object]:
        return {
            "best_bits": format(self.best_bits, f"0{self.n_qubits}b"),
            "best_value": self.best_value,
            "expectation": self.expectation,
            "parameters": list(self.parameters),
            "layers": self.layers,
            "shots": self.shots,
            "status": self.status.value,
        }


def _uniform_superposition(n_qubits: int) -> np.ndarray:
    state = simulator.zero_state(n_qubits)
    for qubit in range(n_qubits):
        state = simulator.apply_gate(state, n_qubits, Gate("h", (qubit,)))
    return state


def _qaoa_state(
    cost: np.ndarray,
    n_qubits: int,
    parameters: np.ndarray,
    layers: int,
) -> np.ndarray:
    state = _uniform_superposition(n_qubits)
    for layer in range(layers):
        gamma = float(parameters[2 * layer])
        beta = float(parameters[2 * layer + 1])
        state = simulator.apply_diagonal(state, -gamma * cost)
        for qubit in range(n_qubits):
            state = simulator.apply_gate(state, n_qubits, Gate("rx", (qubit,), (2.0 * beta,)))
    return state


def _qaoa_expectation(cost: np.ndarray, n_qubits: int, parameters: np.ndarray, layers: int) -> float:
    state = _qaoa_state(cost, n_qubits, parameters, layers)
    return float(np.sum(cost * np.abs(state) ** 2))


def _optimise_parameters(
    cost: np.ndarray,
    n_qubits: int,
    layers: int,
    grid_points: int = 9,
) -> tuple[np.ndarray, float]:
    """Deterministic grid search followed by coordinate refinement."""

    grid = np.linspace(0.0, np.pi, grid_points)
    if layers == 1:
        best = (np.array([0.0, 0.0]), np.inf)
        for gamma in grid:
            for beta in np.linspace(0.0, np.pi / 2, grid_points):
                parameters = np.array([gamma, beta])
                value = _qaoa_expectation(cost, n_qubits, parameters, layers)
                if value < best[1]:
                    best = (parameters, value)
    else:
        generator = np.random.default_rng(0)
        best = (generator.uniform(0.0, np.pi, size=2 * layers), np.inf)
        for _ in range(40):
            candidate = generator.uniform(0.0, np.pi, size=2 * layers)
            value = _qaoa_expectation(cost, n_qubits, candidate, layers)
            if value < best[1]:
                best = (candidate, value)

    parameters, value = best[0].copy(), best[1]
    step = 0.3
    for _ in range(60):
        improved = False
        for index in range(parameters.size):
            for delta in (step, -step):
                candidate = parameters.copy()
                candidate[index] += delta
                candidate_value = _qaoa_expectation(cost, n_qubits, candidate, layers)
                if candidate_value < value - 1e-12:
                    parameters, value = candidate, candidate_value
                    improved = True
        if not improved:
            step *= 0.5
            if step < 1e-4:
                break
    return parameters, value


def qaoa_minimise(
    provider: QuantumProvider,
    cost: np.ndarray,
    n_qubits: int,
    *,
    layers: int = 1,
    shots: int = 2048,
    seed: int = 0,
) -> QAOAResult:
    """Minimise a diagonal cost with QAOA and return the best sampled bitstring."""

    if cost.size != 2**n_qubits:
        raise QuantumError("Cost vector does not match the number of qubits")
    if not 1 <= layers <= 3:
        raise QuantumError("layers must be between 1 and 3")
    parameters, expectation = _optimise_parameters(cost, n_qubits, layers)
    state = _qaoa_state(cost, n_qubits, parameters, layers)
    probabilities = np.abs(state) ** 2

    generator = np.random.default_rng(seed)
    samples = generator.choice(state.size, size=shots, p=probabilities)
    best_bits = int(samples[np.argmin(cost[samples])])
    most_probable = int(np.argmax(probabilities))
    if cost[most_probable] < cost[best_bits]:
        best_bits = most_probable
    return QAOAResult(
        best_bits=best_bits,
        best_value=float(cost[best_bits]),
        expectation=expectation,
        parameters=tuple(float(value) for value in parameters),
        layers=layers,
        shots=shots,
        status=OptimizationStatus.BENCHMARKED,
        n_qubits=n_qubits,
    )


def exhaustive_minimise(cost: np.ndarray, n_qubits: int) -> tuple[int, float]:
    if n_qubits > MAX_EXHAUSTIVE_BITS:
        raise QuantumError("exhaustive search is limited to 16 qubits")
    best_bits = int(np.argmin(cost))
    return best_bits, float(cost[best_bits])


@dataclass(frozen=True)
class AnnealingResult:
    best_bits: int
    best_value: float
    steps: int
    method: str
    is_quantum_hardware: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "best_bits": self.best_bits,
            "best_value": self.best_value,
            "steps": self.steps,
            "method": self.method,
            "is_quantum_hardware": self.is_quantum_hardware,
        }


def simulated_annealing_minimise(
    cost: np.ndarray,
    n_qubits: int,
    *,
    steps: int = 2000,
    seed: int = 0,
) -> AnnealingResult:
    """Quantum-inspired classical annealing. Not quantum hardware."""

    generator = np.random.default_rng(seed)
    bits = int(generator.integers(0, 2**n_qubits))
    current = float(cost[bits])
    best_bits, best = bits, current
    temperature = 1.0
    for step in range(steps):
        temperature = max(0.01, 1.0 - step / steps)
        candidate = bits ^ (1 << int(generator.integers(0, n_qubits)))
        candidate_value = float(cost[candidate])
        delta = candidate_value - current
        if delta <= 0 or generator.random() < np.exp(-delta / temperature):
            bits, current = candidate, candidate_value
            if current < best:
                best_bits, best = bits, current
    return AnnealingResult(
        best_bits=best_bits,
        best_value=best,
        steps=steps,
        method="simulated_annealing",
        is_quantum_hardware=False,
    )


def maxcut_cost(graph: Graph) -> np.ndarray:
    """Cost to minimise: negative cut value."""

    return -graph.cut_table()


def benchmark_maxcut(
    provider: QuantumProvider,
    graph: Graph,
    *,
    layers: int = 1,
    shots: int = 2048,
    seed: int = 0,
) -> BenchmarkReport:
    cost = maxcut_cost(graph)

    started = time.perf_counter()
    _, classical_value = exhaustive_minimise(cost, graph.n_nodes)
    classical_seconds = time.perf_counter() - started

    started = time.perf_counter()
    quantum = qaoa_minimise(provider, cost, graph.n_nodes, layers=layers, shots=shots, seed=seed)
    quantum_seconds = time.perf_counter() - started

    provenance = provider.provenance(
        spec_hash=f"maxcut:{graph.n_nodes}:{len(graph.edges)}",
        qubits=graph.n_nodes,
        shots=shots,
        seed=seed,
    )
    return BenchmarkReport(
        problem="maxcut",
        size=graph.n_nodes,
        classical_objective=-classical_value,
        quantum_objective=-quantum.best_value,
        classical_seconds=classical_seconds,
        quantum_seconds=quantum_seconds,
        optimum=-classical_value,
        provenance=provenance,
    )


@dataclass(frozen=True)
class StrategyCandidate:
    key: str
    expected_value: float
    risk: float
    conflicts: tuple[str, ...] = ()


def _strategy_energy(candidates: tuple[StrategyCandidate, ...], risk_penalty: float) -> np.ndarray:
    size = 2 ** len(candidates)
    index = {candidate.key: position for position, candidate in enumerate(candidates)}
    energies = np.zeros(size, dtype=float)
    conflict_pairs = [
        (index[candidate.key], index[other])
        for candidate in candidates
        for other in candidate.conflicts
        if other in index and index[other] > index[candidate.key]
    ]
    for bits in range(size):
        value = 0.0
        for position, candidate in enumerate(candidates):
            if (bits >> position) & 1:
                value -= candidate.expected_value
                value += risk_penalty * candidate.risk
        for first, second in conflict_pairs:
            if ((bits >> first) & 1) and ((bits >> second) & 1):
                value += 1.0
        energies[bits] = value
    return energies


@dataclass(frozen=True)
class StrategySelection:
    keys: tuple[str, ...]
    energy: float
    method: str
    is_quantum_hardware: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "keys": list(self.keys),
            "energy": self.energy,
            "method": self.method,
            "is_quantum_hardware": self.is_quantum_hardware,
        }


def _keys_for_bits(candidates: tuple[StrategyCandidate, ...], bits: int) -> tuple[str, ...]:
    return tuple(candidate.key for position, candidate in enumerate(candidates) if (bits >> position) & 1)


def select_strategies_exhaustive(
    candidates: tuple[StrategyCandidate, ...],
    *,
    risk_penalty: float = 0.5,
) -> StrategySelection:
    energies = _strategy_energy(candidates, risk_penalty)
    best = int(np.argmin(energies))
    return StrategySelection(
        keys=_keys_for_bits(candidates, best),
        energy=float(energies[best]),
        method="exhaustive",
        is_quantum_hardware=False,
    )


def select_strategies_qaoa(
    provider: QuantumProvider,
    candidates: tuple[StrategyCandidate, ...],
    *,
    risk_penalty: float = 0.5,
    layers: int = 1,
    shots: int = 2048,
    seed: int = 0,
) -> StrategySelection:
    if len(candidates) > 8:
        raise QuantumError("QAOA strategy selection supports up to 8 candidates")
    energies = _strategy_energy(candidates, risk_penalty)
    result = qaoa_minimise(provider, energies, len(candidates), layers=layers, shots=shots, seed=seed)
    return StrategySelection(
        keys=_keys_for_bits(candidates, result.best_bits),
        energy=result.best_value,
        method="qaoa",
        is_quantum_hardware=False,
    )


def benchmark_strategy_selection(
    provider: QuantumProvider,
    candidates: tuple[StrategyCandidate, ...],
    *,
    risk_penalty: float = 0.5,
    layers: int = 1,
    shots: int = 2048,
    seed: int = 0,
) -> BenchmarkReport:
    started = time.perf_counter()
    classical = select_strategies_exhaustive(candidates, risk_penalty=risk_penalty)
    classical_seconds = time.perf_counter() - started

    started = time.perf_counter()
    quantum = select_strategies_qaoa(
        provider,
        candidates,
        risk_penalty=risk_penalty,
        layers=layers,
        shots=shots,
        seed=seed,
    )
    quantum_seconds = time.perf_counter() - started

    provenance = provider.provenance(
        spec_hash=f"strategy-selection:{len(candidates)}",
        qubits=len(candidates),
        shots=shots,
        seed=seed,
    )
    return BenchmarkReport(
        problem="strategy_selection",
        size=len(candidates),
        classical_objective=-classical.energy,
        quantum_objective=-quantum.energy,
        classical_seconds=classical_seconds,
        quantum_seconds=quantum_seconds,
        optimum=-classical.energy,
        provenance=provenance,
    )


def grid_search_parameters(
    grid: dict[str, tuple[float, ...]],
    evaluate: Callable[[dict[str, float]], float],
) -> tuple[dict[str, float], float]:
    """Classical exhaustive parameter search.

    ``evaluate`` is a callable taking a parameter dictionary and returning a
    score to maximise. This is the baseline a quantum search must beat.
    """

    best: dict[str, float] = {}
    best_score = -np.inf
    names = sorted(grid)
    for combination in itertools.product(*(grid[name] for name in names)):
        parameters = dict(zip(names, combination, strict=True))
        score = float(evaluate(parameters))
        if score > best_score:
            best, best_score = parameters, score
    return best, best_score


SUPPORTED_KINDS = (
    ExperimentKind.QAOA,
    ExperimentKind.ANNEALING,
    ExperimentKind.STRATEGY_SEARCH,
)
