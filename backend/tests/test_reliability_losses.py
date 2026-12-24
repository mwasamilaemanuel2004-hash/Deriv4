"""AFIBD acceptance evidence: classification, discipline, incident recording.

The claims tested here are the ones that distinguish a reliability engine from a dashboard:
a normal loss is not turned into a panic, a real fault is not explained away, an unknown cause
stays unknown, and no response ever raises risk.
"""

from __future__ import annotations

import unittest
from datetime import UTC, datetime
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)
from sqlalchemy import select

from app.database import SessionLocal
from app.governance.incidents import raise_incident
from app.models import Incident
from app.reliability.discipline import (
    Compliance,
    DisciplineError,
    Instruction,
    Level,
    ProposedAction,
    check,
)
from app.reliability.losses import (
    FORBIDDEN_ACTIONS,
    AutoAction,
    FailureKind,
    LossError,
    LossEvidence,
    diagnose,
)
from app.enums import IncidentSeverity

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def evidence(**changes: object) -> LossEvidence:
    base = LossEvidence(
        loss_pct_of_equity=Decimal("1.0"),
        expected_max_loss_pct=Decimal("2.0"),
        slippage_bps=Decimal("2"),
        expected_slippage_bps=Decimal("2"),
        data_age_seconds=1,
    )
    return base if not changes else LossEvidence(**{**base.__dict__, **changes})  # type: ignore[arg-type]


class LossClassificationTests(unittest.TestCase):
    def test_a_loss_inside_the_envelope_is_normal_and_changes_nothing(self) -> None:
        result = diagnose(evidence())
        self.assertEqual(result.kind, FailureKind.NORMAL_EXPECTED_LOSS)
        self.assertEqual(result.actions, (AutoAction.MONITOR,))
        self.assertFalse(result.requires_human)
        self.assertFalse(result.preventable)

    def test_a_breach_outranks_every_other_signal(self) -> None:
        result = diagnose(evidence(risk_limit_exceeded=True, data_age_seconds=600))
        self.assertEqual(result.kind, FailureKind.RISK_BREACH)
        self.assertTrue(result.requires_human)

    def test_a_position_mismatch_is_an_infrastructure_failure(self) -> None:
        result = diagnose(evidence(position_mismatch=True))
        self.assertEqual(result.kind, FailureKind.INFRASTRUCTURE_FAILURE)
        self.assertIn(AutoAction.RECONCILE_BROKER_STATE, result.actions)

    def test_missing_or_contradictory_evidence_is_a_reasoning_failure(self) -> None:
        self.assertEqual(diagnose(evidence(evidence_attached=False)).kind, FailureKind.AI_REASONING_FAILURE)
        self.assertEqual(
            diagnose(evidence(contradictory_recommendations=2)).kind, FailureKind.AI_REASONING_FAILURE
        )

    def test_stale_data_blocks_entries(self) -> None:
        result = diagnose(evidence(data_age_seconds=600))
        self.assertEqual(result.kind, FailureKind.DATA_FAILURE)
        self.assertIn(AutoAction.BLOCK_NEW_ENTRIES, result.actions)

    def test_slippage_far_beyond_expectation_is_an_execution_failure_without_retry(self) -> None:
        result = diagnose(evidence(slippage_bps=Decimal("25"), expected_slippage_bps=Decimal("2")))
        self.assertEqual(result.kind, FailureKind.EXECUTION_FAILURE)
        self.assertIn(AutoAction.RECONCILE_BROKER_STATE, result.actions)
        self.assertNotIn("retry_order", {action.value for action in result.actions})

    def test_out_of_sample_deterioration_pauses_the_strategy(self) -> None:
        result = diagnose(evidence(out_of_sample_deterioration=Decimal("0.8")))
        self.assertEqual(result.kind, FailureKind.STRATEGY_DEGRADATION)
        self.assertIn(AutoAction.PAUSE_STRATEGY, result.actions)
        self.assertTrue(result.requires_human)

    def test_a_hostile_regime_reduces_exposure(self) -> None:
        result = diagnose(evidence(regime_quality=Decimal("0.2")))
        self.assertEqual(result.kind, FailureKind.MARKET_REGIME_MISMATCH)
        self.assertIn(AutoAction.REDUCE_NEW_EXPOSURE, result.actions)

    def test_a_loss_beyond_the_envelope_with_no_fault_is_not_given_a_fake_cause(self) -> None:
        result = diagnose(evidence(loss_pct_of_equity=Decimal("9")))
        self.assertEqual(result.kind, FailureKind.UNDETERMINED)
        self.assertEqual(result.confidence, Decimal("0"))
        self.assertTrue(result.requires_human)
        self.assertIsNone(result.preventable)

    def test_no_diagnosis_ever_raises_risk(self) -> None:
        cases = [
            evidence(),
            evidence(risk_limit_exceeded=True),
            evidence(position_mismatch=True),
            evidence(data_age_seconds=600),
            evidence(regime_quality=Decimal("0.1")),
            evidence(loss_pct_of_equity=Decimal("9")),
            evidence(out_of_sample_deterioration=Decimal("2")),
            evidence(slippage_bps=Decimal("50")),
        ]
        for case in cases:
            result = diagnose(case)
            chosen = {action.value for action in result.actions}
            with self.subTest(kind=result.kind):
                self.assertEqual(chosen & FORBIDDEN_ACTIONS, set())
                self.assertTrue(result.evidence, "a diagnosis must cite evidence")
                self.assertTrue(result.alternatives, "a diagnosis must name alternatives")

    def test_malformed_evidence_is_refused(self) -> None:
        for bad in (
            {"loss_pct_of_equity": Decimal("-1")},
            {"expected_max_loss_pct": Decimal("0")},
            {"data_age_seconds": -1},
            {"regime_quality": Decimal("1.4")},
            {"slippage_bps": Decimal("-1")},
        ):
            arguments: dict[str, object] = {
                "loss_pct_of_equity": Decimal("1"),
                "expected_max_loss_pct": Decimal("2"),
                "slippage_bps": Decimal("1"),
                "expected_slippage_bps": Decimal("1"),
                "data_age_seconds": 0,
            }
            arguments.update(bad)
            with self.subTest(bad=bad), self.assertRaises(LossError):
                LossEvidence(**arguments)  # type: ignore[arg-type]


INSTRUCTIONS = (
    Instruction(Level.SECURITY_AND_LEGAL, "no unapproved live trading", "owner", "1"),
    Instruction(Level.OWNER_POLICY, "risk per trade never above the class budget", "owner", "3"),
    Instruction(Level.TEMPORARY_TASK, "focus on BTC today", "operator", "1"),
)


class DisciplineTests(unittest.TestCase):
    def test_a_compliant_trade_with_a_stop_is_allowed(self) -> None:
        result: Compliance = check(
            ProposedAction(kind="trade", requested_by=Level.MARKET_RESPONSIBILITY), INSTRUCTIONS
        )
        self.assertTrue(result.allowed)
        self.assertEqual(result.violations, ())
        self.assertIn("permitted", result.explanation)

    def test_a_lower_level_cannot_raise_risk(self) -> None:
        result = check(
            ProposedAction(kind="raise_risk", requested_by=Level.STRATEGY_CONFIGURATION), INSTRUCTIONS
        )
        self.assertFalse(result.allowed)
        self.assertIn("OWNER_APPROVAL_REQUIRED: raise_risk", result.violations)
        self.assertIn("cannot widen", result.explanation)

    def test_an_owner_approved_risk_change_is_permitted_by_this_check_alone(self) -> None:
        result = check(
            ProposedAction(
                kind="raise_risk", requested_by=Level.STRATEGY_CONFIGURATION, approved_by_owner=True
            ),
            INSTRUCTIONS,
        )
        self.assertTrue(result.allowed)

    def test_live_trading_without_approval_is_refused(self) -> None:
        result = check(
            ProposedAction(kind="enable_live_trading", requested_by=Level.MOTHER_BRAIN), INSTRUCTIONS
        )
        self.assertFalse(result.allowed)
        self.assertIn("OWNER_APPROVAL_REQUIRED: enable_live_trading", result.violations)

    def test_a_trade_without_a_stop_is_refused(self) -> None:
        result = check(
            ProposedAction(kind="trade", requested_by=Level.MARKET_RESPONSIBILITY, stop_defined=False),
            INSTRUCTIONS,
        )
        self.assertFalse(result.allowed)
        self.assertIn("STOP_REQUIRED", result.violations)

    def test_every_blocking_condition_is_reported_together(self) -> None:
        result = check(
            ProposedAction(
                kind="trade",
                requested_by=Level.TEMPORARY_TASK,
                in_scope=False,
                market_supported=False,
                strategy_approved=False,
                data_reliable=False,
                capital_within_class=False,
                risk_within_limits=False,
                stop_defined=False,
            ),
            INSTRUCTIONS,
        )
        self.assertEqual(len(result.violations), 7)

    def test_an_empty_instruction_set_is_refused(self) -> None:
        with self.assertRaises(DisciplineError):
            check(ProposedAction(kind="trade", requested_by=Level.TEMPORARY_TASK), ())

    def test_the_security_instruction_cannot_be_omitted(self) -> None:
        with self.assertRaises(DisciplineError):
            check(
                ProposedAction(kind="trade", requested_by=Level.TEMPORARY_TASK),
                (Instruction(Level.OWNER_POLICY, "x", "owner", "1"),),
            )


class IncidentIntegrationTests(unittest.TestCase):
    def test_a_diagnosis_can_be_recorded_in_the_existing_incident_registry(self) -> None:
        support.fresh_database()
        result = diagnose(evidence(data_age_seconds=600))
        with SessionLocal() as db:
            row = raise_incident(
                db,
                key="loss-1",
                source="reliability.losses",
                title=result.kind.value,
                severity=IncidentSeverity.WARNING,
                detail=result.as_dict(),
                now=NOW,
            )
            db.commit()
            stored = db.scalar(select(Incident).where(Incident.key == "loss-1"))
            self.assertEqual(row.key, "loss-1")
            self.assertIsNotNone(stored)
            self.assertEqual(stored.source, "reliability.losses")


if __name__ == "__main__":
    unittest.main()
