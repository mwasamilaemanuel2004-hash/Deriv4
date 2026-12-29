import unittest
from pathlib import Path

from app.quant import registry
from app.quant.registry import Status

BACKEND = Path(__file__).resolve().parents[1]
REPOSITORY = BACKEND.parent


class RegistryIntegrityTests(unittest.TestCase):
    """The registry must not claim what the repository cannot show."""

    def test_every_entry_has_a_unique_key(self) -> None:
        keys = [capability.key for capability in registry.CAPABILITIES]
        self.assertEqual(len(keys), len(set(keys)))

    def test_implemented_entries_name_a_real_module_and_test(self) -> None:
        for capability in registry.CAPABILITIES:
            if capability.status is not Status.IMPLEMENTED:
                continue
            with self.subTest(capability=capability.key):
                self.assertNotEqual(capability.implementation, "none")
                self.assertNotEqual(capability.evidence, "none")
                module = capability.implementation.split(":")[0].strip()
                path = BACKEND / (module.replace(".", "/") + ".py")
                self.assertTrue(path.exists(), f"missing module {module}")
                test_path = BACKEND / capability.evidence
                self.assertTrue(test_path.exists(), f"missing test {capability.evidence}")

    def test_unimplemented_entries_do_not_claim_an_implementation(self) -> None:
        for capability in registry.CAPABILITIES:
            if capability.status in {Status.NOT_IMPLEMENTED, Status.UNAVAILABLE}:
                with self.subTest(capability=capability.key):
                    self.assertEqual(capability.implementation, "none")
                    self.assertEqual(capability.evidence, "none")

    def test_data_dependent_entries_name_their_requirement(self) -> None:
        for capability in registry.CAPABILITIES:
            if capability.status in {Status.DATA_REQUIRED, Status.UNAVAILABLE}:
                with self.subTest(capability=capability.key):
                    self.assertNotEqual(capability.data_requirement, "none")

    def test_live_orders_are_not_reported_as_available(self) -> None:
        """The gateway exists, but nothing may claim live orders work.

        PARTIAL is the ceiling while no adapter implements the gateway and no route calls it; the
        original guard asserted UNAVAILABLE because the gateway did not exist yet.
        """
        entry = registry.by_key("execution.live_orders")
        self.assertIsNot(entry.status, Status.IMPLEMENTED)
        self.assertIs(entry.status, Status.PARTIAL)
        self.assertEqual(entry.implementation, "app.execution.live_gateway")

    def test_summary_counts_every_entry(self) -> None:
        summary = registry.summary()
        self.assertEqual(summary["total"], len(registry.CAPABILITIES))
        counts = summary["by_status"]
        assert isinstance(counts, dict)
        self.assertEqual(sum(counts.values()), len(registry.CAPABILITIES))

    def test_the_documented_registry_matches_the_code(self) -> None:
        from app.quant import registry_doc

        document = (REPOSITORY / "docs" / "quant" / "CAPABILITY_REGISTRY.md").read_text()
        self.assertEqual(
            registry_doc.render(document),
            document,
            "docs/quant/CAPABILITY_REGISTRY.md is stale; run backend/scripts/generate_capability_registry.py",
        )

    def test_unknown_key_raises(self) -> None:
        with self.assertRaises(KeyError):
            registry.by_key("capability.that.does.not.exist")

    def test_the_registry_is_honest_about_the_gap(self) -> None:
        # If this ever becomes zero the claim is that Phase 4B is complete, which
        # would need evidence in docs/quant/CAPABILITY_REGISTRY.md first.
        summary = registry.summary()
        counts = summary["by_status"]
        assert isinstance(counts, dict)
        self.assertGreater(counts[Status.NOT_IMPLEMENTED.value], 0)


if __name__ == "__main__":
    unittest.main()
