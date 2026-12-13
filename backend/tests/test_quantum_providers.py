import importlib
import unittest

import support  # noqa: F401  (must be imported before app modules)
from app.quantum.contracts import (
    CircuitSpec,
    Gate,
    HardwareStatus,
    QuantumError,
    QuantumProviderKind,
    QuantumProviderState,
    SimulatorStatus,
)
from app.quantum.providers import (
    QuantumProbeUnavailable,
    QuantumProviderRegistry,
    quantum_registry,
)


def qiskit_installed() -> bool:
    try:
        importlib.import_module("qiskit")
        importlib.import_module("qiskit_aer")
    except ModuleNotFoundError:
        return False
    return True


class ProviderHonestyTests(unittest.TestCase):
    def test_local_simulator_is_connected_and_verified(self) -> None:
        health = quantum_registry.get("deriv4.statevector").health()

        self.assertIs(health.state, QuantumProviderState.CONNECTED)
        self.assertIs(health.simulator, SimulatorStatus.VERIFIED)
        self.assertIs(health.hardware, HardwareStatus.UNKNOWN)
        self.assertFalse(health.detail.get("requires_network"))

    def test_simulator_provenance_never_claims_hardware(self) -> None:
        provider = quantum_registry.default_simulator()
        provenance = provider.provenance(spec_hash="abc", qubits=2, shots=10, seed=0)

        self.assertIs(provenance.kind, QuantumProviderKind.SIMULATOR)
        self.assertFalse(provenance.is_hardware)
        self.assertIs(provenance.hardware, HardwareStatus.UNKNOWN)

    def test_qiskit_status_matches_what_is_installed(self) -> None:
        health = quantum_registry.get("qiskit.aer").health()

        if qiskit_installed():
            self.assertIs(health.state, QuantumProviderState.CONNECTED)
            self.assertIs(health.simulator, SimulatorStatus.VERIFIED)
        else:
            self.assertIs(health.state, QuantumProviderState.UNAVAILABLE)
            self.assertIs(health.simulator, SimulatorStatus.UNAVAILABLE)
            self.assertIn("not installed", str(health.last_error))

    def test_hardware_providers_are_unavailable_and_never_verified(self) -> None:
        for provider in quantum_registry.hardware():
            health = provider.health()
            self.assertIs(health.state, QuantumProviderState.UNAVAILABLE)
            self.assertIs(health.hardware, HardwareStatus.UNKNOWN)
            self.assertFalse(health.detail.get("hardware_run"))
            self.assertTrue(health.last_error)

    def test_hardware_provider_refuses_to_run(self) -> None:
        provider = quantum_registry.get("ibm.quantum")
        circuit = CircuitSpec(1, (Gate("h", (0,)),))

        with self.assertRaises(QuantumError):
            provider.simulate(circuit, shots=10, seed=0)

    def test_probing_hardware_raises_a_conflict(self) -> None:
        with self.assertRaises(QuantumProbeUnavailable):
            quantum_registry.probe("ibm.quantum")

    def test_probing_the_simulator_returns_health(self) -> None:
        health = quantum_registry.probe("deriv4.statevector")

        self.assertIs(health.state, QuantumProviderState.CONNECTED)

    def test_unknown_provider_is_rejected(self) -> None:
        with self.assertRaises(KeyError):
            quantum_registry.get("not-a-provider")
        with self.assertRaises(KeyError):
            quantum_registry.probe("not-a-provider")

    def test_registry_describes_every_provider_honestly(self) -> None:
        descriptors = quantum_registry.describe()

        self.assertGreaterEqual(len(descriptors), 5)
        kinds = {descriptor["kind"] for descriptor in descriptors}
        self.assertEqual(kinds, {"simulator", "hardware"})
        for descriptor in descriptors:
            self.assertIn("notes", descriptor)
            self.assertTrue(descriptor["notes"])

    def test_only_connected_providers_are_offered_as_simulators(self) -> None:
        for provider in quantum_registry.simulators():
            self.assertIs(provider.health().state, QuantumProviderState.CONNECTED)

    def test_a_custom_registry_can_be_built_for_tests(self) -> None:
        registry = QuantumProviderRegistry([quantum_registry.get("deriv4.statevector")])

        self.assertEqual(len(registry.providers()), 1)
        self.assertEqual(registry.hardware(), [])
        self.assertEqual(registry.default_simulator().descriptor.provider, "deriv4.statevector")


if __name__ == "__main__":
    unittest.main()
