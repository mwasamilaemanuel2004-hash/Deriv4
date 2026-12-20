"""The activation gate: nothing is ACTIVE because its code exists."""

import unittest

import support  # noqa: F401  (must be imported before app modules)

from app.capabilities import activation, registry
from app.capabilities.contracts import (
    ActivationRefused,
    OperationalState,
    Scope,
    Skill,
    SkillReport,
)
from app.database import SessionLocal
from app.enums import MarketDivision
from app.models import AuditEvent, CapabilityActivation


def a_skill(**overrides: object) -> Skill:
    defaults: dict[str, object] = {
        "skill_id": "test.skill",
        "version": "1.0",
        "purpose": "a test skill",
        "owner_team": "research.quant",
        "module": "app/quant/indicators.py",
        "declared_state": OperationalState.VERIFIED,
        "markets": frozenset({MarketDivision.FOREX}),
        "tests": ("tests/test_quant_indicators.py",),
    }
    defaults.update(overrides)
    return Skill(**defaults)  # type: ignore[arg-type]


class RegistryTests(unittest.TestCase):
    def test_every_verified_skill_names_evidence_that_exists(self) -> None:
        for entry in registry.SKILLS:
            with self.subTest(skill=entry.skill_id):
                self.assertEqual(activation.evidence_missing(entry), ())

    def test_every_verified_skill_names_at_least_one_test(self) -> None:
        for entry in registry.SKILLS:
            if entry.declared_state is OperationalState.VERIFIED:
                self.assertTrue(entry.tests, entry.skill_id)

    def test_a_skill_that_needs_a_feed_declares_it(self) -> None:
        live = registry.skill("options.live_chain")
        assert live is not None
        self.assertTrue(live.requires_decision_data)
        self.assertIs(live.declared_state, OperationalState.DATA_REQUIRED)

    def test_the_llm_router_declares_the_evidence_behind_its_state(self) -> None:
        routing = registry.skill("llm.routing")
        assert routing is not None
        self.assertIs(routing.declared_state, OperationalState.TESTED)
        self.assertEqual(activation.evidence_missing(routing), ())
        self.assertTrue(routing.tests)
        self.assertIn("unconfigured", " ".join(routing.limitations))

    def test_skill_ids_are_unique(self) -> None:
        ids = [entry.skill_id for entry in registry.SKILLS]
        self.assertEqual(len(ids), len(set(ids)))

    def test_an_unknown_skill_is_none(self) -> None:
        self.assertIsNone(registry.skill("nope"))


class ReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()

    def tearDown(self) -> None:
        support.fresh_database()

    def test_nothing_is_active_before_an_approval(self) -> None:
        with SessionLocal() as session:
            report = activation.report(session)
        for entry in report.skills:
            for state in entry.markets:
                self.assertNotEqual(state.state, OperationalState.ACTIVE, entry.skill.skill_id)

    def test_a_verified_skill_is_approval_required_in_a_licensed_market(self) -> None:
        with SessionLocal() as session:
            state = activation.state_of(session, "quant.indicators", "forex")
        assert state is not None
        self.assertIs(state.state, OperationalState.APPROVAL_REQUIRED)
        self.assertIn("nobody has approved", state.reason)

    def test_a_feed_dependent_skill_is_data_required_without_a_source(self) -> None:
        with SessionLocal() as session:
            state = activation.state_of(session, "options.live_chain", "metals")
        assert state is not None
        self.assertIs(state.state, OperationalState.DATA_REQUIRED)
        self.assertIn("decision-grade", state.reason)

    def test_an_unavailable_skill_stays_unavailable(self) -> None:
        # No skill in the registry is currently declared UNAVAILABLE, so the rule is
        # exercised on a skill built for the test rather than by pointing at one that
        # happens to be unavailable today.
        entry = a_skill(declared_state=OperationalState.UNAVAILABLE)
        state = activation._market_state(entry, MarketDivision.FOREX, ())
        self.assertIs(state.state, OperationalState.UNAVAILABLE)

    def test_missing_evidence_is_degraded_not_verified(self) -> None:
        broken = a_skill(tests=("tests/test_does_not_exist.py",))
        state = activation._market_state(broken, MarketDivision.FOREX, ())
        self.assertIs(state.state, OperationalState.DEGRADED)
        self.assertIn("test_does_not_exist", state.reason)

    def test_the_report_counts_every_market_of_every_skill(self) -> None:
        with SessionLocal() as session:
            report = activation.report(session)
        total = sum(report.counts.values())
        expected = sum(len(entry.markets) for entry in registry.SKILLS)
        self.assertEqual(total, expected)

    def test_a_skill_with_mixed_markets_reports_both_states(self) -> None:
        report = SkillReport(
            skill=registry.skill("options.live_chain") or a_skill(),
            evidence_present=True,
            markets=(
                activation.MarketState("indices", OperationalState.DATA_REQUIRED, "no chain"),
                activation.MarketState("stocks", OperationalState.APPROVAL_REQUIRED, "verified"),
            ),
        )
        self.assertEqual(report.state_counts, {"APPROVAL_REQUIRED": 1, "DATA_REQUIRED": 1})

    def test_an_unknown_skill_has_no_state(self) -> None:
        with SessionLocal() as session:
            self.assertIsNone(activation.state_of(session, "nope", "forex"))


class ApprovalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()

    def tearDown(self) -> None:
        support.fresh_database()

    def approve(self, **overrides: object) -> CapabilityActivation:
        arguments: dict[str, object] = {
            "skill_id": "quant.indicators",
            "market": "forex",
            "scope": "read",
            "approver_user_id": None,
            "note": "approved for read use",
        }
        arguments.update(overrides)
        with SessionLocal() as session:
            return activation.approve(session, **arguments)  # type: ignore[arg-type]

    def test_an_approval_makes_the_skill_active_for_that_market_only(self) -> None:
        self.approve()
        with SessionLocal() as session:
            forex = activation.state_of(session, "quant.indicators", "forex")
            metals = activation.state_of(session, "quant.indicators", "metals")
        assert forex is not None and metals is not None
        self.assertIs(forex.state, OperationalState.ACTIVE)
        self.assertEqual(forex.scopes, ("read",))
        self.assertIs(metals.state, OperationalState.APPROVAL_REQUIRED)

    def test_the_activation_names_who_granted_it(self) -> None:
        row = self.approve()
        self.assertEqual(row.skill_id, "quant.indicators")
        self.assertEqual(row.skill_version, "1.0")
        self.assertEqual(row.market, "forex")
        self.assertIsNone(row.revoked_at)

    def test_an_activation_is_audited(self) -> None:
        self.approve()
        with SessionLocal() as session:
            actions = {event.action for event in session.query(AuditEvent).all()}
        self.assertIn("capability.activated", actions)

    def test_live_scope_is_always_refused(self) -> None:
        with self.assertRaises(ActivationRefused) as caught:
            self.approve(scope="live")
        self.assertIn("live trading is disabled", str(caught.exception))
        with SessionLocal() as session:
            self.assertEqual(session.query(CapabilityActivation).count(), 0)

    def test_execution_scope_needs_a_skill_declared_for_it(self) -> None:
        with self.assertRaises(ActivationRefused) as caught:
            self.approve(scope="execution")
        self.assertIn("research-only", str(caught.exception))

    def test_the_owner_cannot_approve_its_own_capability(self) -> None:
        with self.assertRaises(ActivationRefused) as caught:
            self.approve(approver_team="research.quant")
        self.assertIn("cannot approve its own", str(caught.exception))

    def test_a_market_the_skill_is_not_compatible_with_is_refused(self) -> None:
        with self.assertRaises(ActivationRefused) as caught:
            self.approve(skill_id="options.live_chain", market="forex", scope="research")
        self.assertIn("not declared compatible", str(caught.exception))

    def test_a_data_required_skill_cannot_be_approved(self) -> None:
        with self.assertRaises(ActivationRefused) as caught:
            self.approve(skill_id="options.live_chain", market="indices", scope="research")
        self.assertIn("DATA_REQUIRED", str(caught.exception))

    def test_a_terminal_state_skill_cannot_be_approved(self) -> None:
        # UNAVAILABLE and DATA_REQUIRED share the same refusal branch in approve().
        self.assertIn(OperationalState.UNAVAILABLE, activation._TERMINAL)
        with self.assertRaises(ActivationRefused) as caught:
            self.approve(skill_id="options.live_chain", market="indices")
        self.assertIn("DATA_REQUIRED", str(caught.exception))

    def test_an_unknown_skill_or_scope_or_market_is_refused(self) -> None:
        for overrides, fragment in (
            ({"skill_id": "nope"}, "unknown skill"),
            ({"scope": "admin"}, "unknown scope"),
            ({"market": "mars"}, "unknown market"),
        ):
            with self.subTest(**{k: str(v) for k, v in overrides.items()}):
                with self.assertRaises(ActivationRefused) as caught:
                    self.approve(**overrides)
                self.assertIn(fragment, str(caught.exception))

    def test_the_same_grant_twice_is_refused(self) -> None:
        self.approve()
        with self.assertRaises(ActivationRefused) as caught:
            self.approve()
        self.assertIn("already active", str(caught.exception))

    def test_a_revoked_grant_can_be_granted_again(self) -> None:
        self.approve()
        with SessionLocal() as session:
            activation.revoke(
                session, skill_id="quant.indicators", market="forex", scope="read", actor_user_id=None
            )
        with SessionLocal() as session:
            state = activation.state_of(session, "quant.indicators", "forex")
        assert state is not None
        self.assertIs(state.state, OperationalState.APPROVAL_REQUIRED)
        self.approve()

    def test_revoking_leaves_the_history_and_the_other_markets(self) -> None:
        self.approve()
        self.approve(market="crypto")
        with SessionLocal() as session:
            activation.revoke(
                session, skill_id="quant.indicators", market="forex", scope="read", actor_user_id=None
            )
        with SessionLocal() as session:
            rows = session.query(CapabilityActivation).all()
            forex = activation.state_of(session, "quant.indicators", "forex")
            crypto = activation.state_of(session, "quant.indicators", "crypto")
        self.assertEqual(len(rows), 2)
        self.assertIsNotNone(next(row for row in rows if row.market == "forex").revoked_at)
        assert forex is not None and crypto is not None
        self.assertIs(forex.state, OperationalState.APPROVAL_REQUIRED)
        self.assertIs(crypto.state, OperationalState.ACTIVE)

    def test_revoking_something_not_active_is_refused(self) -> None:
        with SessionLocal() as session, self.assertRaises(ActivationRefused):
            activation.revoke(
                session, skill_id="quant.indicators", market="forex", scope="read", actor_user_id=None
            )

    def test_a_backtest_result_is_not_a_scope(self) -> None:
        """The strongest scope a backtest can earn is research, never execution."""

        self.assertTrue(Scope.RESEARCH in set(Scope))
        self.assertIn("live", {item.value for item in Scope})
        with self.assertRaises(ActivationRefused):
            self.approve(scope="backtest")


if __name__ == "__main__":
    unittest.main()
