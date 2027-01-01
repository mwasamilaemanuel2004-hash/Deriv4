"""Buddy domain routing is explicit and never implies an unimplemented skill ran."""

from __future__ import annotations

import unittest

from app.super_agent.buddy import BuddyDomain, route_request


class BuddyDomainRoutingTests(unittest.TestCase):
    def test_existing_market_work_stays_in_the_trading_domain(self) -> None:
        route = route_request("Analyse the forex market regime")
        self.assertIs(route.domain, BuddyDomain.TRADING)
        self.assertEqual(route.skill_status, "implemented")

    def test_non_trading_domains_are_identified_without_claiming_execution(self) -> None:
        cases = (
            ("Build a dropshipping online store", BuddyDomain.ECOMMERCE),
            ("Create a short AI video", BuddyDomain.MEDIA),
            ("Help me with game development", BuddyDomain.GAMING),
            ("Debug this Python repository", BuddyDomain.CODING),
            ("Prepare a PDF report", BuddyDomain.DOCUMENTS),
            ("Automate a weekly workflow", BuddyDomain.AUTOMATION),
            ("Teach me linear algebra", BuddyDomain.EDUCATION),
            ("Research this topic", BuddyDomain.RESEARCH),
            ("Explain the Aviator betting game", BuddyDomain.BETTING),
        )
        for request, expected in cases:
            with self.subTest(request=request):
                route = route_request(request)
                self.assertIs(route.domain, expected)
                self.assertEqual(route.skill_status, "not_implemented")
                self.assertTrue(any("not implemented" in note for note in route.limitations))

    def test_domain_routing_does_not_grant_financial_permissions(self) -> None:
        route = route_request("Build a dropshipping online store")
        self.assertFalse(route.requires_approval)
        self.assertEqual(route.capability.value, "buddy_assist")

    def test_buddy_route_returns_the_canonical_structured_skill_contract(self) -> None:
        route = route_request("Analyse the forex market regime")
        payload = route.as_dict()
        contract = payload["skill_contract"]
        self.assertIsInstance(contract, dict)
        self.assertEqual(contract["domain"], "trading")
        self.assertEqual(contract["execution_mode"], "review_only")
        self.assertTrue(contract["audit_required"])
        self.assertEqual(contract["failure_policy"], "fail_closed")

        unavailable = route_request("Build a dropshipping online store").as_dict()
        ecommerce = unavailable["skill_contract"]
        self.assertEqual(ecommerce["execution_mode"], "approval_gated_not_connected")
        self.assertFalse(ecommerce["route_enabled"])
        self.assertTrue(ecommerce["requires_approval"])

    def test_domain_catalog_reports_real_substrate_without_claiming_actions(self) -> None:
        from app.super_agent.catalog import domain_skill_catalog

        skills = {item["domain"]: item for item in domain_skill_catalog()}
        self.assertEqual(skills["trading"]["status"], "implemented")
        self.assertTrue(skills["trading"]["route_enabled"])
        self.assertEqual(skills["research"]["status"], "partial")
        self.assertFalse(skills["research"]["route_enabled"])
        self.assertEqual(skills["betting"]["status"], "not_implemented")
        self.assertEqual(skills["betting"]["state"], "blocked")
        self.assertFalse(skills["betting"]["route_enabled"])
        self.assertIn("jurisdiction", skills["betting"]["detail"])
        self.assertTrue(skills["ecommerce"]["requires_approval"])


if __name__ == "__main__":
    unittest.main()
