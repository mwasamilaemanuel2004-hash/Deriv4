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


if __name__ == "__main__":
    unittest.main()
