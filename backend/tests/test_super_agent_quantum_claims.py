"""Quantum claim validation and the cryptographic inventory.

Both modules exist to refuse sentences the records do not support.
"""

import unittest

import support  # noqa: F401  (must be imported before app modules)

from app.security.crypto_inventory import QuantumStatus, inventory, summary
from app.super_agent.quantum_claims import (
    MIN_ADVANTAGE_REPETITIONS,
    BenchmarkRecord,
    ClaimKind,
    EvidenceClass,
    RunRecord,
    classify_run,
    validate_claim,
)


def benchmark(
    *,
    spec_hash: str = "spec-1",
    problem: str = "portfolio",
    size: int = 8,
    classical: float = 1.0,
    quantum: float = 1.0,
    classical_seconds: float = 0.5,
    quantum_seconds: float = 0.4,
    hardware: bool = False,
) -> BenchmarkRecord:
    return BenchmarkRecord(
        problem=problem,
        size=size,
        classical_objective=classical,
        quantum_objective=quantum,
        classical_seconds=classical_seconds,
        quantum_seconds=quantum_seconds,
        is_hardware=hardware,
        spec_hash=spec_hash,
    )


class ClassificationTests(unittest.TestCase):
    def test_a_simulator_run_is_never_hardware(self):
        run = RunRecord(
            provider="statevector", provider_kind="simulator", is_hardware=False, status="succeeded"
        )
        self.assertEqual(classify_run(run), EvidenceClass.QUANTUM_SIMULATOR)

    def test_a_failed_run_is_unverified(self):
        run = RunRecord(provider="ibm", provider_kind="hardware", is_hardware=True, status="failed")
        self.assertEqual(classify_run(run), EvidenceClass.UNVERIFIED)

    def test_hardware_without_a_healthy_backend_is_unverified(self):
        run = RunRecord(
            provider="ibm",
            provider_kind="hardware",
            is_hardware=True,
            status="succeeded",
            hardware_status="unknown",
        )
        self.assertEqual(classify_run(run), EvidenceClass.UNVERIFIED)

    def test_quantum_inspired_classical_is_its_own_class(self):
        run = RunRecord(
            provider="numpy-sa", provider_kind="quantum_inspired", is_hardware=False, status="succeeded"
        )
        self.assertEqual(classify_run(run), EvidenceClass.QUANTUM_INSPIRED_CLASSICAL)


class ClaimTests(unittest.TestCase):
    def test_a_hardware_claim_without_a_hardware_run_is_refused(self):
        decision = validate_claim(
            claim=ClaimKind.HARDWARE_EXECUTION,
            runs=[RunRecord("statevector", "simulator", False, "succeeded")],
        )
        self.assertFalse(decision.accepted)
        self.assertIn("cannot support a hardware claim", " ".join(decision.reasons))

    def test_a_hardware_claim_with_a_hardware_run_is_accepted(self):
        decision = validate_claim(
            claim=ClaimKind.HARDWARE_EXECUTION,
            runs=[RunRecord("ibm", "hardware", True, "succeeded", hardware_status="available")],
        )
        self.assertTrue(decision.accepted)
        self.assertEqual(decision.evidence_class, EvidenceClass.QUANTUM_HARDWARE)

    def test_advantage_needs_repetitions(self):
        decision = validate_claim(
            claim=ClaimKind.ADVANTAGE,
            benchmarks=[benchmark(), benchmark()],
        )
        self.assertFalse(decision.accepted)
        self.assertIn(f"{MIN_ADVANTAGE_REPETITIONS} independent runs", " ".join(decision.reasons))

    def test_advantage_is_refused_when_the_classical_baseline_wins_once(self):
        decision = validate_claim(
            claim=ClaimKind.ADVANTAGE,
            benchmarks=[
                benchmark(quantum=1.0, classical=1.0),
                benchmark(quantum=0.9, classical=1.0),
                benchmark(quantum=1.0, classical=1.0),
            ],
        )
        self.assertFalse(decision.accepted)
        self.assertIn("classical method scoring better", " ".join(decision.reasons))

    def test_advantage_is_refused_across_different_specifications(self):
        decision = validate_claim(
            claim=ClaimKind.ADVANTAGE,
            benchmarks=[
                benchmark(spec_hash="a"),
                benchmark(spec_hash="b"),
                benchmark(spec_hash="c"),
            ],
        )
        self.assertFalse(decision.accepted)
        self.assertIn("different specifications", " ".join(decision.reasons))

    def test_a_repeated_consistent_record_supports_an_advantage_claim(self):
        decision = validate_claim(
            claim=ClaimKind.ADVANTAGE,
            benchmarks=[benchmark() for _ in range(MIN_ADVANTAGE_REPETITIONS)],
        )
        self.assertTrue(decision.accepted, decision.reasons)
        self.assertEqual(decision.evidence_class, EvidenceClass.QUANTUM_SIMULATOR)

    def test_a_speedup_claim_needs_every_run_to_be_faster(self):
        decision = validate_claim(
            claim=ClaimKind.SPEEDUP,
            benchmarks=[
                benchmark(quantum_seconds=0.1),
                benchmark(quantum_seconds=0.9),
                benchmark(quantum_seconds=0.1),
            ],
        )
        self.assertFalse(decision.accepted)
        self.assertIn("not faster", " ".join(decision.reasons))

    def test_matching_the_classical_objective_is_an_accuracy_claim_not_an_advantage(self):
        decision = validate_claim(
            claim=ClaimKind.ACCURACY,
            benchmarks=[benchmark() for _ in range(MIN_ADVANTAGE_REPETITIONS)],
        )
        self.assertTrue(decision.accepted)

    def test_no_benchmark_means_no_claim(self):
        decision = validate_claim(claim=ClaimKind.ADVANTAGE, benchmarks=[])
        self.assertFalse(decision.accepted)
        self.assertEqual(decision.evidence_class, EvidenceClass.UNVERIFIED)

    def test_a_research_note_claims_nothing_and_is_allowed(self):
        decision = validate_claim(claim=ClaimKind.RESEARCH_NOTE)
        self.assertTrue(decision.accepted)


class CryptoInventoryTests(unittest.TestCase):
    def test_the_inventory_names_the_real_algorithms(self):
        entries = {entry.key: entry for entry in inventory()}
        self.assertIn("Fernet", entries["broker_credentials"].algorithm)
        self.assertIn("Argon2id", entries["password_hashing"].algorithm)
        self.assertIn("HS256", entries["session_tokens"].algorithm)

    def test_nothing_is_claimed_post_quantum(self):
        statuses = {entry.quantum_status for entry in inventory()}
        self.assertNotIn(QuantumStatus.PQC_IMPLEMENTED, statuses)
        self.assertNotIn(QuantumStatus.PQC_VERIFIED, statuses)
        self.assertNotIn(QuantumStatus.HYBRID_MODE, statuses)

    def test_the_summary_says_the_application_is_not_quantum_safe(self):
        result = summary()
        self.assertFalse(result.quantum_safe)
        self.assertIn("not quantum-safe", result.statement)
        self.assertEqual(sum(result.by_status.values()), result.entries)

    def test_api_keys_are_reported_as_absent_rather_than_assumed(self):
        entries = {entry.key: entry for entry in inventory()}
        self.assertIn("no issuance path", entries["api_keys"].algorithm)

    def test_every_entry_carries_a_migration_path(self):
        for entry in inventory():
            with self.subTest(entry=entry.key):
                self.assertTrue(entry.migration)
                self.assertTrue(entry.rotation)
