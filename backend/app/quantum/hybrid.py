"""Hybrid quantum-classical execution planning.

The complex cases are the ones that cannot fit an exact simulation. The planner
answers one question per problem: can the simulator run it exactly, is a
verified hardware provider available, or must the platform fall back to a
classical method? A fallback is recorded as a classical result. It is never
labelled quantum and never labelled hardware.
"""

from dataclasses import dataclass
from typing import Literal

from app.quantum.contracts import QuantumError, QuantumProviderState
from app.quantum.providers import QuantumProviderRegistry, quantum_registry

ExecutionTarget = Literal["simulator", "hardware", "classical"]


class HardwareUnavailable(QuantumError):
    """Hardware was required but no verified hardware provider can serve it."""


@dataclass(frozen=True)
class HybridLimits:
    """Where each backend stops being a sane choice.

    ``simulator_qubits`` is the institutional research budget: exact
    statevector work above it is treated as a complex workload and routed to
    verified hardware when available, otherwise to the classical fallback.
    ``classical_bits`` is the largest problem the classical fallback will
    attempt; beyond it the platform refuses rather than returning a guess.
    """

    simulator_qubits: int = 10
    hardware_qubits: int = 100
    classical_bits: int = 24

    def __post_init__(self) -> None:
        if not 1 <= self.simulator_qubits <= 30:
            raise ValueError("simulator_qubits must be between 1 and 30")
        if self.hardware_qubits < self.simulator_qubits:
            raise ValueError("hardware_qubits cannot be smaller than simulator_qubits")
        if self.classical_bits < 1:
            raise ValueError("classical_bits must be positive")


@dataclass(frozen=True)
class ExecutionPlan:
    target: ExecutionTarget
    provider: str | None
    is_hardware: bool
    method: str
    reason: str

    def as_dict(self) -> dict[str, object]:
        return {
            "target": self.target,
            "provider": self.provider,
            "is_hardware": self.is_hardware,
            "method": self.method,
            "reason": self.reason,
        }


def _verified_hardware(registry: QuantumProviderRegistry, bits: int) -> list[tuple[str, int]]:
    candidates = []
    for provider in registry.hardware():
        descriptor = provider.descriptor
        health = provider.health()
        if health.state is not QuantumProviderState.CONNECTED:
            continue
        if descriptor.max_qubits < bits:
            continue
        candidates.append((descriptor.provider, descriptor.max_qubits))
    return candidates


def plan(
    bits: int,
    *,
    registry: QuantumProviderRegistry | None = None,
    limits: HybridLimits | None = None,
    require_hardware: bool = False,
    allow_classical_fallback: bool = False,
) -> ExecutionPlan:
    """Choose a backend for a problem of ``bits`` qubits or binary variables."""
    if bits < 1:
        raise ValueError("bits must be at least 1")
    rules = limits or HybridLimits()
    providers = registry or quantum_registry
    hardware = _verified_hardware(providers, bits)

    if require_hardware:
        if not hardware:
            raise HardwareUnavailable(
                f"hardware was required for {bits} bits, but no verified hardware provider "
                "is connected with that capacity; configure a provider or allow the "
                "classical fallback"
            )
        name, _ = hardware[0]
        return ExecutionPlan(
            target="hardware",
            provider=name,
            is_hardware=True,
            method="hardware",
            reason=f"hardware required and {name} is connected with {bits} bits of capacity",
        )

    if bits <= rules.simulator_qubits:
        simulator = providers.default_simulator().descriptor.provider
        return ExecutionPlan(
            target="simulator",
            provider=simulator,
            is_hardware=False,
            method="statevector",
            reason=f"{bits} bits fit the exact simulator limit of {rules.simulator_qubits}",
        )

    if hardware:
        name, capacity = hardware[0]
        return ExecutionPlan(
            target="hardware",
            provider=name,
            is_hardware=True,
            method="hardware",
            reason=f"{bits} bits exceed the simulator limit and {name} reports {capacity} bits",
        )

    if allow_classical_fallback:
        if bits > rules.classical_bits:
            raise QuantumError(
                f"{bits} bits exceed the classical fallback limit of {rules.classical_bits}; "
                "the platform will not return an unvalidated answer"
            )
        return ExecutionPlan(
            target="classical",
            provider=None,
            is_hardware=False,
            method="classical_fallback",
            reason=(
                f"{bits} bits exceed the simulator limit of {rules.simulator_qubits} and no "
                "hardware provider is connected, so the classical fallback is used"
            ),
        )

    raise QuantumError(
        f"{bits} bits exceed the simulator limit of {rules.simulator_qubits}, no hardware "
        "provider is connected, and the classical fallback is disabled"
    )
