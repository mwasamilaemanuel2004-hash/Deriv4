"""Contracts for the quantum integration layer.

The vocabulary is deliberately narrow. A backend is either a classical
simulation of a quantum circuit or a physical device, and the two can never be
confused in a report: ``RunProvenance.is_hardware`` is derived from the
provider kind, never from a caller-supplied flag.

Status values mirror the Phase 3 verification table exactly:

===============  =========================================
Component        Allowed status
===============  =========================================
Provider         ``connected`` / ``unavailable``
Hardware         ``verified`` / ``unknown``
Simulator        ``verified`` / ``unavailable``
QML models       ``tested`` / ``unverified``
Optimisation     ``benchmarked`` / ``unverified``
Research result  ``validated`` / ``experimental``
===============  =========================================
"""

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

MAX_QUBITS = 14
MAX_SHOTS = 100_000
KEY_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")


class QuantumError(ValueError):
    """Raised when a quantum request violates the contract."""


class QuantumProviderKind(StrEnum):
    SIMULATOR = "simulator"
    HARDWARE = "hardware"
    CLASSICAL = "classical"


class QuantumProviderState(StrEnum):
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"
    UNAVAILABLE = "unavailable"


class HardwareStatus(StrEnum):
    VERIFIED = "verified"
    UNKNOWN = "unknown"


class SimulatorStatus(StrEnum):
    VERIFIED = "verified"
    UNAVAILABLE = "unavailable"


class ModelStatus(StrEnum):
    TESTED = "tested"
    UNVERIFIED = "unverified"


class OptimizationStatus(StrEnum):
    BENCHMARKED = "benchmarked"
    UNVERIFIED = "unverified"


class ResultStatus(StrEnum):
    VALIDATED = "validated"
    EXPERIMENTAL = "experimental"


class ExperimentKind(StrEnum):
    VQC = "vqc"
    QNN = "qnn"
    QSVM = "qsvm"
    KERNEL = "kernel"
    QAOA = "qaoa"
    ANNEALING = "annealing"
    PATTERN = "pattern"
    STRATEGY_SEARCH = "strategy_search"


SINGLE_QUBIT_GATES = {"h", "x", "y", "z", "s", "sdg", "t", "tdg", "rx", "ry", "rz", "p"}
TWO_QUBIT_GATES = {"cx", "cz", "swap", "cp"}
THREE_QUBIT_GATES = {"ccx"}
PARAMETERISED_GATES = {"rx", "ry", "rz", "p", "cp"}


@dataclass(frozen=True)
class Gate:
    name: str
    qubits: tuple[int, ...]
    params: tuple[float, ...] = ()

    def __post_init__(self) -> None:
        if self.name in SINGLE_QUBIT_GATES and len(self.qubits) != 1:
            raise QuantumError(f"Gate {self.name} acts on exactly one qubit")
        if self.name in TWO_QUBIT_GATES and len(self.qubits) != 2:
            raise QuantumError(f"Gate {self.name} acts on exactly two qubits")
        if self.name in THREE_QUBIT_GATES and len(self.qubits) != 3:
            raise QuantumError(f"Gate {self.name} acts on exactly three qubits")
        if self.name not in SINGLE_QUBIT_GATES | TWO_QUBIT_GATES | THREE_QUBIT_GATES:
            raise QuantumError(f"Unsupported gate: {self.name}")
        if len(set(self.qubits)) != len(self.qubits):
            raise QuantumError(f"Gate {self.name} repeats a qubit")
        expected = 1 if self.name in PARAMETERISED_GATES else 0
        if len(self.params) != expected:
            raise QuantumError(f"Gate {self.name} expects {expected} parameter(s)")

    def as_list(self) -> list[object]:
        return [self.name, list(self.qubits), [round(param, 12) for param in self.params]]


@dataclass(frozen=True)
class CircuitSpec:
    n_qubits: int
    gates: tuple[Gate, ...] = ()
    measurements: int = 0

    def __post_init__(self) -> None:
        if not 1 <= self.n_qubits <= MAX_QUBITS:
            raise QuantumError(f"n_qubits must be between 1 and {MAX_QUBITS}")
        if not 0 <= self.measurements <= self.n_qubits:
            raise QuantumError("measurements must be between 0 and n_qubits")
        for gate in self.gates:
            for qubit in gate.qubits:
                if not 0 <= qubit < self.n_qubits:
                    raise QuantumError(f"Gate {gate.name} targets qubit {qubit} outside the circuit")

    @property
    def depth(self) -> int:
        layers: list[set[int]] = []
        for gate in self.gates:
            targets = set(gate.qubits)
            for layer in layers:
                if not layer & targets:
                    layer |= targets
                    break
            else:
                layers.append(targets)
        return len(layers)

    def fingerprint(self) -> str:
        payload = {
            "n_qubits": self.n_qubits,
            "measurements": self.measurements,
            "gates": [gate.as_list() for gate in self.gates],
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()


@dataclass(frozen=True)
class ExperimentSpec:
    """A reproducible research request.

    ``seed`` and ``payload`` are part of the fingerprint, so two runs of the same
    spec on the same provider must produce identical metrics.
    """

    key: str
    kind: ExperimentKind
    division: str
    symbol: str
    seed: int = 0
    payload: dict[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not KEY_PATTERN.match(self.key):
            raise QuantumError("key must be 3-64 lowercase characters: a-z, 0-9, '.', '_', '-'")
        if self.seed < 0:
            raise QuantumError("seed must be non-negative")
        if not self.symbol:
            raise QuantumError("symbol is required")

    def fingerprint(self) -> str:
        payload = {
            "key": self.key,
            "kind": self.kind.value,
            "division": self.division,
            "symbol": self.symbol,
            "seed": self.seed,
            "payload": self.payload,
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(canonical.encode()).hexdigest()


@dataclass(frozen=True)
class RunProvenance:
    """Where a result came from. Never inferred from a caller's claim."""

    provider: str
    kind: QuantumProviderKind
    library: str
    qubits: int
    shots: int
    seed: int
    spec_hash: str
    simulator: SimulatorStatus
    hardware: HardwareStatus
    checked_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def is_hardware(self) -> bool:
        return self.kind is QuantumProviderKind.HARDWARE

    def as_dict(self) -> dict[str, object]:
        return {
            "provider": self.provider,
            "kind": self.kind.value,
            "library": self.library,
            "qubits": self.qubits,
            "shots": self.shots,
            "seed": self.seed,
            "spec_hash": self.spec_hash,
            "simulator": self.simulator.value,
            "hardware": self.hardware.value,
            "is_hardware": self.is_hardware,
            "checked_at": self.checked_at.isoformat(),
        }


@dataclass(frozen=True)
class ExperimentOutcome:
    status: ResultStatus
    metrics: dict[str, float]
    provenance: RunProvenance
    notes: str
    artifacts: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status.value,
            "metrics": dict(self.metrics),
            "provenance": self.provenance.as_dict(),
            "notes": self.notes,
            "artifacts": self.artifacts,
        }


@dataclass(frozen=True)
class BenchmarkReport:
    """Classical and quantum results for the same problem, measured once."""

    problem: str
    size: int
    classical_objective: float
    quantum_objective: float
    classical_seconds: float
    quantum_seconds: float
    optimum: float | None
    provenance: RunProvenance

    @property
    def winner(self) -> str:
        tolerance = 1e-9
        if self.quantum_objective > self.classical_objective + tolerance:
            return "quantum"
        if self.classical_objective > self.quantum_objective + tolerance:
            return "classical"
        return "tie"

    @property
    def quantum_matched_optimum(self) -> bool:
        if self.optimum is None:
            return False
        return abs(self.quantum_objective - self.optimum) <= 1e-9

    def as_dict(self) -> dict[str, object]:
        return {
            "problem": self.problem,
            "size": self.size,
            "classical_objective": self.classical_objective,
            "quantum_objective": self.quantum_objective,
            "classical_seconds": self.classical_seconds,
            "quantum_seconds": self.quantum_seconds,
            "optimum": self.optimum,
            "quantum_matched_optimum": self.quantum_matched_optimum,
            "winner": self.winner,
            "provenance": self.provenance.as_dict(),
        }


@dataclass(frozen=True)
class ProviderDescriptor:
    provider: str
    display_name: str
    kind: QuantumProviderKind
    vendor: str
    library: str
    docs_url: str
    requires_credentials: bool
    credential_variables: tuple[str, ...]
    max_qubits: int
    notes: str
    supported_kinds: tuple[ExperimentKind, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "provider": self.provider,
            "display_name": self.display_name,
            "kind": self.kind.value,
            "vendor": self.vendor,
            "library": self.library,
            "docs_url": self.docs_url,
            "requires_credentials": self.requires_credentials,
            "credential_variables": list(self.credential_variables),
            "max_qubits": self.max_qubits,
            "notes": self.notes,
            "supported_kinds": [kind.value for kind in self.supported_kinds],
        }


@dataclass(frozen=True)
class BackendHealth:
    provider: str
    state: QuantumProviderState
    kind: QuantumProviderKind
    simulator: SimulatorStatus
    hardware: HardwareStatus
    authenticated: bool | None
    max_qubits: int
    last_error: str | None
    checked_at: datetime
    detail: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "provider": self.provider,
            "state": self.state.value,
            "kind": self.kind.value,
            "simulator": self.simulator.value,
            "hardware": self.hardware.value,
            "authenticated": self.authenticated,
            "max_qubits": self.max_qubits,
            "last_error": self.last_error,
            "checked_at": self.checked_at.isoformat(),
            "detail": self.detail,
        }
