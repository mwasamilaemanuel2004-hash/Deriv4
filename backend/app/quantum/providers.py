"""Quantum provider registry.

Two rules hold for every provider:

* a provider that cannot be reached reports ``unavailable`` and refuses work; it
  never returns an optimistic default;
* ``simulator`` and ``hardware`` are reported separately, so a run on the local
  statevector simulator can never be presented as a hardware run.

The only provider that is verified in this deployment is the platform's own
statevector simulator. The others are declared adapters whose status is derived
from what is actually installed and configured at probe time.
"""

import importlib
import os
from abc import ABC, abstractmethod
from datetime import UTC, datetime
from typing import Any

import numpy as np

from app.quantum import simulator
from app.quantum.contracts import (
    BackendHealth,
    CircuitSpec,
    ExperimentKind,
    HardwareStatus,
    ProviderDescriptor,
    QuantumError,
    QuantumProviderKind,
    QuantumProviderState,
    RunProvenance,
    SimulatorStatus,
)


class QuantumProbeUnavailable(RuntimeError):
    """Raised when a provider cannot be probed with the credentials available."""


class QuantumProvider(ABC):
    descriptor: ProviderDescriptor

    @abstractmethod
    def health(self) -> BackendHealth: ...

    @abstractmethod
    def simulate(self, circuit: CircuitSpec, *, shots: int, seed: int) -> simulator.SimulationResult: ...

    def supports(self, kind: ExperimentKind) -> bool:
        return kind in self.descriptor.supported_kinds

    def provenance(self, *, spec_hash: str, qubits: int, shots: int, seed: int) -> RunProvenance:
        health = self.health()
        return RunProvenance(
            provider=self.descriptor.provider,
            kind=self.descriptor.kind,
            library=self.descriptor.library,
            qubits=qubits,
            shots=shots,
            seed=seed,
            spec_hash=spec_hash,
            simulator=health.simulator,
            hardware=health.hardware,
        )

    def _require_available(self) -> None:
        health = self.health()
        if health.state is not QuantumProviderState.CONNECTED:
            raise QuantumError(f"Provider {self.descriptor.provider} is {health.state.value}")


class StatevectorSimulatorProvider(QuantumProvider):
    """The platform's own exact simulator. Verified by the test suite."""

    descriptor = ProviderDescriptor(
        provider="deriv4.statevector",
        display_name="Deriv4 statevector simulator",
        kind=QuantumProviderKind.SIMULATOR,
        vendor="MWASA AI",
        library="deriv4-statevector",
        docs_url="docs/quantum/QUANTUM_ARCHITECTURE.md",
        requires_credentials=False,
        credential_variables=(),
        max_qubits=14,
        notes=(
            "Exact classical simulation of the platform gate set. Deterministic for a fixed seed. "
            "This is not quantum hardware and is never reported as such."
        ),
        supported_kinds=tuple(ExperimentKind),
    )

    def health(self) -> BackendHealth:
        return BackendHealth(
            provider=self.descriptor.provider,
            state=QuantumProviderState.CONNECTED,
            kind=QuantumProviderKind.SIMULATOR,
            simulator=SimulatorStatus.VERIFIED,
            hardware=HardwareStatus.UNKNOWN,
            authenticated=None,
            max_qubits=self.descriptor.max_qubits,
            last_error=None,
            checked_at=datetime.now(UTC),
            detail={"local": True, "requires_network": False},
        )

    def simulate(self, circuit: CircuitSpec, *, shots: int, seed: int) -> simulator.SimulationResult:
        return simulator.simulate(circuit, shots=shots, seed=seed)


class QiskitAerProvider(QuantumProvider):
    """Optional adapter for Qiskit Aer. Unavailable until the package exists."""

    descriptor = ProviderDescriptor(
        provider="qiskit.aer",
        display_name="Qiskit Aer simulator",
        kind=QuantumProviderKind.SIMULATOR,
        vendor="IBM",
        library="qiskit-aer",
        docs_url="https://qiskit.github.io/qiskit-aer/",
        requires_credentials=False,
        credential_variables=(),
        max_qubits=20,
        notes=(
            "Used only when qiskit and qiskit-aer are installed in the runtime. "
            "Absent by default, in which case the provider reports unavailable."
        ),
        supported_kinds=tuple(ExperimentKind),
    )

    def _load(self) -> tuple[Any, Any] | None:
        try:
            qiskit = importlib.import_module("qiskit")
            aer = importlib.import_module("qiskit_aer")
        except ModuleNotFoundError:
            return None
        return qiskit, aer

    def health(self) -> BackendHealth:
        modules = self._load()
        if modules is None:
            return BackendHealth(
                provider=self.descriptor.provider,
                state=QuantumProviderState.UNAVAILABLE,
                kind=QuantumProviderKind.SIMULATOR,
                simulator=SimulatorStatus.UNAVAILABLE,
                hardware=HardwareStatus.UNKNOWN,
                authenticated=None,
                max_qubits=self.descriptor.max_qubits,
                last_error="qiskit and qiskit-aer are not installed",
                checked_at=datetime.now(UTC),
                detail={"installed": False},
            )
        return BackendHealth(
            provider=self.descriptor.provider,
            state=QuantumProviderState.CONNECTED,
            kind=QuantumProviderKind.SIMULATOR,
            simulator=SimulatorStatus.VERIFIED,
            hardware=HardwareStatus.UNKNOWN,
            authenticated=None,
            max_qubits=self.descriptor.max_qubits,
            last_error=None,
            checked_at=datetime.now(UTC),
            detail={"installed": True},
        )

    def simulate(self, circuit: CircuitSpec, *, shots: int, seed: int) -> simulator.SimulationResult:
        self._require_available()
        modules = self._load()
        if modules is None:  # pragma: no cover - health() already gates this
            raise QuantumError("qiskit is not installed")
        qiskit, _ = modules
        quantum_circuit = _to_qiskit(qiskit, circuit)
        state = qiskit.quantum_info.Statevector.from_instruction(quantum_circuit)
        amplitudes = np.asarray(state.data, dtype=complex)
        probabilities = np.abs(amplitudes) ** 2
        counts: dict[str, int] = {}
        if shots:
            generator = np.random.default_rng(seed)
            outcomes = generator.choice(amplitudes.size, size=shots, p=probabilities)
            measured = circuit.measurements or circuit.n_qubits
            for outcome in outcomes:
                key = format(int(outcome) & ((1 << measured) - 1), f"0{measured}b")
                counts[key] = counts.get(key, 0) + 1
        return simulator.SimulationResult(
            statevector=amplitudes,
            probabilities=probabilities,
            counts=counts,
            spec_hash=circuit.fingerprint(),
            shots=shots,
        )


def _to_qiskit(qiskit: Any, circuit: CircuitSpec) -> Any:
    """Translate the platform gate set into a Qiskit circuit."""

    builder = qiskit.QuantumCircuit(circuit.n_qubits)
    for gate in circuit.gates:
        if gate.name == "h":
            builder.h(gate.qubits[0])
        elif gate.name == "x":
            builder.x(gate.qubits[0])
        elif gate.name == "y":
            builder.y(gate.qubits[0])
        elif gate.name == "z":
            builder.z(gate.qubits[0])
        elif gate.name == "s":
            builder.s(gate.qubits[0])
        elif gate.name == "sdg":
            builder.sdg(gate.qubits[0])
        elif gate.name == "t":
            builder.t(gate.qubits[0])
        elif gate.name == "tdg":
            builder.tdg(gate.qubits[0])
        elif gate.name == "rx":
            builder.rx(gate.params[0], gate.qubits[0])
        elif gate.name == "ry":
            builder.ry(gate.params[0], gate.qubits[0])
        elif gate.name == "rz":
            builder.rz(gate.params[0], gate.qubits[0])
        elif gate.name == "p":
            builder.p(gate.params[0], gate.qubits[0])
        elif gate.name == "cx":
            builder.cx(gate.qubits[0], gate.qubits[1])
        elif gate.name == "cz":
            builder.cz(gate.qubits[0], gate.qubits[1])
        elif gate.name == "swap":
            builder.swap(gate.qubits[0], gate.qubits[1])
        elif gate.name == "cp":
            builder.cp(gate.params[0], gate.qubits[0], gate.qubits[1])
        elif gate.name == "ccx":
            builder.ccx(gate.qubits[0], gate.qubits[1], gate.qubits[2])
        else:  # pragma: no cover - Gate validation rejects unknown names
            raise QuantumError(f"Unsupported gate: {gate.name}")
    return builder


class _UnconfiguredHardware(QuantumProvider):
    """A declared hardware adapter with no credentials or SDK in this runtime."""

    def health(self) -> BackendHealth:
        missing = [name for name in self.descriptor.credential_variables if not os.environ.get(name)]
        reason = (
            f"credentials not configured: {', '.join(missing)}"
            if missing
            else "provider SDK is not installed in this runtime"
        )
        return BackendHealth(
            provider=self.descriptor.provider,
            state=QuantumProviderState.UNAVAILABLE,
            kind=self.descriptor.kind,
            simulator=SimulatorStatus.UNAVAILABLE,
            hardware=HardwareStatus.UNKNOWN,
            authenticated=False,
            max_qubits=self.descriptor.max_qubits,
            last_error=reason,
            checked_at=datetime.now(UTC),
            detail={"hardware_run": False},
        )

    def simulate(self, circuit: CircuitSpec, *, shots: int, seed: int) -> simulator.SimulationResult:
        raise QuantumError(
            f"{self.descriptor.provider} is unavailable: {self.health().last_error}. "
            "No hardware execution is possible."
        )


class IbmQuantumHardware(_UnconfiguredHardware):
    descriptor = ProviderDescriptor(
        provider="ibm.quantum",
        display_name="IBM Quantum hardware",
        kind=QuantumProviderKind.HARDWARE,
        vendor="IBM",
        library="qiskit-ibm-runtime",
        docs_url="https://quantum.cloud.ibm.com/docs",
        requires_credentials=True,
        credential_variables=("QISKIT_IBM_TOKEN", "QISKIT_IBM_CHANNEL"),
        max_qubits=156,
        notes=(
            "Physical superconducting hardware. Status is unknown until a real backend answers a "
            "calibration and a submitted job. Never reported as verified from configuration alone."
        ),
        supported_kinds=(ExperimentKind.VQC, ExperimentKind.QNN, ExperimentKind.QSVM, ExperimentKind.KERNEL),
    )


class AwsBraketHardware(_UnconfiguredHardware):
    descriptor = ProviderDescriptor(
        provider="aws.braket",
        display_name="Amazon Braket hardware",
        kind=QuantumProviderKind.HARDWARE,
        vendor="Amazon",
        library="amazon-braket-sdk",
        docs_url="https://docs.aws.amazon.com/braket/",
        requires_credentials=True,
        credential_variables=("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_DEFAULT_REGION"),
        max_qubits=256,
        notes="IonQ, Rigetti and IQM devices are reached through Braket. Unavailable in this deployment.",
        supported_kinds=(ExperimentKind.VQC, ExperimentKind.QNN, ExperimentKind.QSVM, ExperimentKind.KERNEL),
    )


class DwaveAnnealer(_UnconfiguredHardware):
    descriptor = ProviderDescriptor(
        provider="dwave.annealer",
        display_name="D-Wave annealing hardware",
        kind=QuantumProviderKind.HARDWARE,
        vendor="D-Wave",
        library="dwave-system",
        docs_url="https://docs.ocean.dwavesys.com/",
        requires_credentials=True,
        credential_variables=("DWAVE_API_TOKEN",),
        max_qubits=5000,
        notes=(
            "Quantum annealer for QUBO problems. The platform's implemented annealing is "
            "quantum-inspired classical simulated annealing and is labelled as such."
        ),
        supported_kinds=(ExperimentKind.ANNEALING, ExperimentKind.STRATEGY_SEARCH),
    )


class QuantumProviderRegistry:
    def __init__(self, providers: list[QuantumProvider] | None = None) -> None:
        built = providers or [
            StatevectorSimulatorProvider(),
            QiskitAerProvider(),
            IbmQuantumHardware(),
            AwsBraketHardware(),
            DwaveAnnealer(),
        ]
        self._providers = {provider.descriptor.provider: provider for provider in built}

    def providers(self) -> list[QuantumProvider]:
        return list(self._providers.values())

    def get(self, name: str) -> QuantumProvider:
        try:
            return self._providers[name]
        except KeyError as exc:
            raise KeyError(f"Unknown quantum provider: {name}") from exc

    def describe(self) -> list[dict[str, object]]:
        return [provider.descriptor.as_dict() for provider in self._providers.values()]

    def health_all(self) -> list[BackendHealth]:
        return [provider.health() for provider in self._providers.values()]

    def simulators(self) -> list[QuantumProvider]:
        return [
            provider
            for provider in self._providers.values()
            if provider.descriptor.kind is QuantumProviderKind.SIMULATOR
            and provider.health().state is QuantumProviderState.CONNECTED
        ]

    def hardware(self) -> list[QuantumProvider]:
        return [
            provider
            for provider in self._providers.values()
            if provider.descriptor.kind is QuantumProviderKind.HARDWARE
        ]

    def default_simulator(self) -> QuantumProvider:
        provider = self._providers["deriv4.statevector"]
        provider._require_available()
        return provider

    def probe(self, name: str) -> BackendHealth:
        provider = self.get(name)
        health = provider.health()
        if provider.descriptor.kind is QuantumProviderKind.HARDWARE:
            raise QuantumProbeUnavailable(health.last_error or "hardware provider is unavailable")
        return health


quantum_registry = QuantumProviderRegistry()
