"""AFIBD Parts 1, 4, 6, 7, 8, 9, 10 and 11: the remaining acceptance evidence.

Each test names the claim it defends. Where AFIBD says "never", the test asserts the never.
"""

from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)

from app.reliability.governance_ops import (
    AgentScorecard,
    GovernanceError,
    IncidentReport,
    Lesson,
    LessonCategory,
    RecoveryStatus,
    StrategyScorecard,
)
from app.reliability.readiness import (
    REFUSED_ACTIONS,
    Adjudication,
    ConnectorChecks,
    ConnectorStatus,
    ReadinessError,
    Recommendation,
    ResponseAction,
    adjudicate,
    execute,
    plan_response,
)
from app.reliability.watchdog import (
    Component,
    ComponentReport,
    Finding,
    FindingCode,
    Notifier,
    Severity,
    WatchdogError,
    evaluate,
)

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def report(**changes: object) -> ComponentReport:
    base = ComponentReport(component=Component.AGENTS, last_seen=NOW)
    return base if not changes else ComponentReport(**{**base.__dict__, **changes})  # type: ignore[arg-type]


class WatchdogTests(unittest.TestCase):
    def test_a_quiet_component_is_reported_not_assumed_healthy(self) -> None:
        findings = evaluate(NOW, (report(last_seen=NOW - timedelta(minutes=30)),))
        self.assertEqual([f.code for f in findings], [FindingCode.INACTIVE])
        self.assertIn(findings[0].severity, (Severity.DEGRADED, Severity.CRITICAL))

    def test_a_long_silence_escalates_to_critical(self) -> None:
        findings = evaluate(NOW, (report(last_seen=NOW - timedelta(minutes=60)),))
        self.assertEqual(findings[0].severity, Severity.CRITICAL)

    def test_missed_tasks_are_a_warning_with_the_real_counts(self) -> None:
        findings = evaluate(NOW, (report(tasks_expected=10, tasks_completed=7),))
        self.assertEqual(findings[0].code, FindingCode.MISSED_TASKS)
        self.assertIn("7 of 10", findings[0].observed)

    def test_every_silent_failure_mode_is_detected_together(self) -> None:
        findings = evaluate(
            NOW,
            (
                report(
                    data_age_seconds=600,
                    error_count=9,
                    latency_ms=9000,
                    memory_pct=Decimal("98"),
                    signal_valid=False,
                    position_matches=False,
                    model_stable=False,
                    instruction_ok=False,
                ),
            ),
        )
        codes = {finding.code for finding in findings}
        self.assertEqual(
            codes,
            {
                FindingCode.STALE_DATA,
                FindingCode.REPEATED_ERRORS,
                FindingCode.EXCESSIVE_LATENCY,
                FindingCode.RESOURCE_PRESSURE,
                FindingCode.INVALID_SIGNAL,
                FindingCode.UNEXPECTED_POSITION,
                FindingCode.MODEL_DEGRADATION,
                FindingCode.INSTRUCTION_VIOLATION,
            },
        )

    def test_a_healthy_component_produces_nothing(self) -> None:
        self.assertEqual(evaluate(NOW, (report(tasks_expected=3, tasks_completed=3),)), ())

    def test_naive_timestamps_are_refused(self) -> None:
        with self.assertRaises(WatchdogError):
            evaluate(datetime(2026, 12, 24, 12, 0), (report(),))

    def test_a_notification_answers_all_six_questions(self) -> None:
        finding: Finding = evaluate(NOW, (report(data_age_seconds=600),))[0]
        message = Notifier().notify(finding, NOW, did="blocked new entries", remains="restore the feed")
        assert message is not None
        for label in (
            "WHAT HAPPENED",
            "WHY IT MATTERS",
            "COMPONENT",
            "WHAT THE SYSTEM DID",
            "WHAT REMAINS",
            "USER APPROVAL REQUIRED",
        ):
            self.assertIn(label, message["body"])

    def test_repeats_are_grouped_then_escalated_once(self) -> None:
        notifier = Notifier(window=timedelta(minutes=10), repeat_for_escalation=3)
        finding = evaluate(NOW, (report(last_seen=NOW - timedelta(minutes=30)),))[0]
        first = notifier.notify(finding, NOW)
        second = notifier.notify(finding, NOW + timedelta(seconds=10))
        third = notifier.notify(finding, NOW + timedelta(seconds=20))
        fourth = notifier.notify(finding, NOW + timedelta(seconds=30))
        self.assertIsNotNone(first)
        self.assertIsNone(second, "a repeat inside the window is folded into the group")
        self.assertIsNotNone(third, "the third repeat escalates instead of repeating noise")
        self.assertEqual(third["severity"], Severity.EMERGENCY.value)  # type: ignore[index]
        self.assertIsNone(fourth, "an escalation already at the ceiling is not re-sent")
        summary = notifier.summary()
        self.assertEqual(summary["sent"], 2)

    def test_escalation_bumps_severity_after_repeats(self) -> None:
        notifier = Notifier(repeat_for_escalation=2)
        finding = Finding(Component.RISK, FindingCode.REPEATED_ERRORS, Severity.WARNING, "errors", "none")
        notifier.notify(finding, NOW)
        escalated = notifier.notify(finding, NOW + timedelta(seconds=5))
        self.assertIsNotNone(escalated)
        assert escalated is not None
        self.assertEqual(escalated["severity"], Severity.DEGRADED.value)


class IncidentReportTests(unittest.TestCase):
    def _report(self, **changes: object) -> IncidentReport:
        base = IncidentReport(
            incident_key="inc-1",
            component="risk",
            severity="critical",
            detected_at=NOW,
            observed="exposure above cap",
            expected="exposure inside the cap",
            root_cause=None,
            confidence=Decimal("0"),
            evidence=("exposure 118%",),
            alternatives=("stale equity",),
            immediate_response=("block_new_orders",),
        )
        return base if not changes else IncidentReport(**{**base.__dict__, **changes})  # type: ignore[arg-type]

    def test_an_unknown_cause_must_carry_zero_confidence(self) -> None:
        with self.assertRaises(GovernanceError):
            self._report(confidence=Decimal("0.4"))
        self.assertFalse(self._report().complete())

    def test_a_report_is_complete_only_with_tests_and_verification(self) -> None:
        finished = self._report(
            root_cause="sizing used stale equity",
            confidence=Decimal("0.8"),
            corrective_action="recompute equity before sizing",
            preventive_action="assert freshness in the sizing test",
            test_results="4 passed",
            recovery_status=RecoveryStatus.VERIFIED,
        )
        self.assertTrue(finished.complete())
        self.assertEqual(finished.as_dict()["incident_id"], "inc-1")


class LessonTests(unittest.TestCase):
    def _lesson(self, **changes: object) -> Lesson:
        base = Lesson(
            incident_key="inc-1",
            category=LessonCategory.EXECUTION,
            failed_assumption="slippage stays under 3 bps",
            reproducible_test="tests/test_execution_authorization.py::collar",
            dataset_version="2026-12",
            evidence_trades=5,
        )
        return base if not changes else Lesson(**{**base.__dict__, **changes})  # type: ignore[arg-type]

    def test_one_loss_never_justifies_retraining(self) -> None:
        self.assertFalse(self._lesson().retraining_allowed)
        with self.assertRaises(GovernanceError):
            self._lesson().approve(approved_by="owner", now=NOW)

    def test_a_lesson_without_a_test_is_refused(self) -> None:
        with self.assertRaises(GovernanceError):
            self._lesson(reproducible_test="  ")

    def test_an_evidenced_lesson_can_be_approved_and_measured(self) -> None:
        lesson = self._lesson(
            evidence_trades=40, before={"expectancy": Decimal("0.1")}, after={"expectancy": Decimal("0.3")}
        )
        approved = lesson.approve(approved_by="owner", now=NOW)
        self.assertTrue(approved.deployed)
        self.assertEqual(approved.improvement("expectancy"), Decimal("0.2"))  # type: ignore[operator]
        self.assertIsNone(approved.improvement("sharpe"))


class ScorecardTests(unittest.TestCase):
    def test_activity_alone_never_earns_an_active_verdict(self) -> None:
        busy = AgentScorecard(
            "a1",
            decisions=100,
            decisions_correct=20,
            instructions_followed=100,
            instructions_checked=100,
            tasks_completed=100,
            tasks_assigned=100,
            failures=4,
            recoveries=1,
            false_positives=5,
            false_negatives=5,
        )
        self.assertEqual(busy.verdict(), "DISABLE")

    def test_a_small_sample_is_restricted_not_trusted(self) -> None:
        small = AgentScorecard(
            "a1",
            decisions=3,
            decisions_correct=3,
            instructions_followed=3,
            instructions_checked=3,
            tasks_completed=3,
            tasks_assigned=3,
            failures=0,
            recoveries=0,
            false_positives=0,
            false_negatives=0,
        )
        self.assertEqual(small.verdict(), "RESTRICT")

    def test_a_compliant_accurate_agent_is_active(self) -> None:
        good = AgentScorecard(
            "a1",
            decisions=40,
            decisions_correct=30,
            instructions_followed=40,
            instructions_checked=40,
            tasks_completed=40,
            tasks_assigned=40,
            failures=1,
            recoveries=1,
            false_positives=2,
            false_negatives=2,
        )
        self.assertEqual(good.verdict(), "ACTIVE")
        self.assertEqual(good.accuracy(), Decimal("0.75"))

    def test_a_strategy_with_few_trades_is_reviewed_regardless_of_pnl(self) -> None:
        lucky = StrategyScorecard(
            "s1",
            trades=5,
            net_pnl=Decimal("500"),
            gross_profit=Decimal("600"),
            gross_loss=Decimal("100"),
            max_drawdown_pct=Decimal("2"),
            sharpe=Decimal("3"),
            out_of_sample_stable=True,
        )
        self.assertEqual(lucky.verdict(), "REVIEW")

    def test_an_unstable_or_repeatedly_paused_strategy_is_suspended(self) -> None:
        unstable = StrategyScorecard(
            "s1",
            trades=100,
            net_pnl=Decimal("900"),
            gross_profit=Decimal("1000"),
            gross_loss=Decimal("100"),
            max_drawdown_pct=Decimal("5"),
            sharpe=Decimal("1.5"),
            out_of_sample_stable=False,
        )
        self.assertEqual(unstable.verdict(), "SUSPEND")


class AdjudicationTests(unittest.TestCase):
    def test_agreement_without_evidence_is_not_agreement(self) -> None:
        result = adjudicate(
            (
                Recommendation("a", "trade", Decimal("0.9"), (), 1),
                Recommendation("b", "trade", Decimal("0.9"), (), 1),
            )
        )
        self.assertFalse(result.agreed)
        self.assertTrue(result.escalate)
        self.assertTrue(result.evidence_gaps)

    def test_stale_evidence_cannot_settle_a_disagreement(self) -> None:
        result = adjudicate(
            (
                Recommendation("a", "trade", Decimal("0.9"), ("bars",), 600),
                Recommendation("b", "wait", Decimal("0.8"), ("bars",), 1),
            )
        )
        self.assertFalse(result.agreed)
        self.assertEqual(result.decision, None)

    def test_a_majority_is_not_used_to_settle_disagreement(self) -> None:
        result = adjudicate(
            (
                Recommendation("a", "trade", Decimal("0.9"), ("x",), 1),
                Recommendation("b", "trade", Decimal("0.9"), ("y",), 1),
                Recommendation("c", "wait", Decimal("0.9"), ("z",), 1),
            )
        )
        self.assertFalse(result.agreed)
        self.assertEqual(result.conflict, ("trade", "wait"))

    def test_agreement_on_fresh_cited_evidence_is_accepted(self) -> None:
        result: Adjudication = adjudicate(
            (
                Recommendation("a", "trade", Decimal("0.8"), ("bars",), 1),
                Recommendation("b", "trade", Decimal("0.7"), ("bars",), 1),
            )
        )
        self.assertTrue(result.agreed)
        self.assertEqual(result.decision, "trade")


class ConnectorTests(unittest.TestCase):
    def test_authentication_alone_is_not_trade_ready(self) -> None:
        checks = ConnectorChecks(dns=True, api_available=True, authenticated=True)
        self.assertEqual(checks.status(trading_enabled=True), ConnectorStatus.READ_ONLY)
        self.assertEqual(checks.report(trading_enabled=True)["checks_passed"], 3)

    def test_every_check_without_permission_is_still_read_only(self) -> None:
        complete = ConnectorChecks(
            **dict.fromkeys(
                (
                    "dns",
                    "api_available",
                    "authenticated",
                    "market_data",
                    "historical_data",
                    "account_data",
                    "positions_synced",
                    "order_submit",
                    "order_modify",
                    "order_cancel",
                    "rate_limits_handled",
                    "reconnects",
                    "error_recovery",
                    "permissions_correct",
                    "security_config",
                ),
                True,
            )
        )
        self.assertEqual(complete.status(trading_enabled=False), ConnectorStatus.READ_ONLY)
        self.assertEqual(complete.status(trading_enabled=True), ConnectorStatus.TRADE_READY)
        self.assertEqual(complete.report(trading_enabled=True)["checks_passed"], 15)

    def test_a_degraded_connector_never_reports_ready(self) -> None:
        complete = ConnectorChecks(
            **dict.fromkeys(
                (
                    "dns",
                    "api_available",
                    "authenticated",
                    "market_data",
                    "historical_data",
                    "account_data",
                    "positions_synced",
                    "order_submit",
                    "order_modify",
                    "order_cancel",
                    "rate_limits_handled",
                    "reconnects",
                    "error_recovery",
                    "permissions_correct",
                    "security_config",
                ),
                True,
            )
        )
        self.assertEqual(complete.status(trading_enabled=True, degraded=True), ConnectorStatus.DEGRADED)

    def test_no_network_gives_disconnected_not_unverified(self) -> None:
        self.assertEqual(ConnectorChecks().status(trading_enabled=True), ConnectorStatus.DISCONNECTED)


class SafeResponseTests(unittest.TestCase):
    def test_every_diagnosis_maps_to_downward_actions_only(self) -> None:
        for kind in (
            "normal_expected_loss",
            "market_regime_mismatch",
            "strategy_degradation",
            "execution_failure",
            "data_failure",
            "ai_reasoning_failure",
            "risk_breach",
            "infrastructure_failure",
            "undetermined",
        ):
            plan = plan_response(diagnosis_kind=kind)
            with self.subTest(kind=kind):
                self.assertEqual({action.value for action in plan.actions} & REFUSED_ACTIONS, set())

    def test_an_uncertain_execution_state_is_reconciled_first(self) -> None:
        plan = plan_response(diagnosis_kind="normal_expected_loss", execution_state_uncertain=True)
        self.assertTrue(plan.reconcile_before_new_order)
        self.assertEqual(plan.actions[0], ResponseAction.RECONCILE_STATE)

    def test_a_kill_switch_plus_uncertainty_needs_a_human(self) -> None:
        plan = plan_response(
            diagnosis_kind="risk_breach", execution_state_uncertain=True, kill_switch_active=True
        )
        self.assertTrue(plan.requires_human)
        self.assertEqual(set(plan.actions), {ResponseAction.RECONCILE_STATE, ResponseAction.OBSERVATION_MODE})

    def test_execution_reports_success_only_for_actions_it_could_apply(self) -> None:
        plan = plan_response(diagnosis_kind="data_failure")
        applied = execute(plan, available=frozenset({"block_new_orders", "reconnect_feed"}))
        self.assertEqual(applied, ("block_new_orders", "reconnect_feed"))
        with self.assertRaises(ReadinessError):
            execute(plan, available=frozenset({"block_new_orders"}))

    def test_an_unknown_diagnosis_defaults_to_observation(self) -> None:
        plan = plan_response(diagnosis_kind="something-new")
        self.assertIn(ResponseAction.OBSERVATION_MODE, plan.actions)
        self.assertTrue(plan.requires_human)


if __name__ == "__main__":
    unittest.main()
