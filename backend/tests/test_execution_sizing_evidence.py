"""Sizing and evidence tests for the execution gateway.

Two claims are under test:

* the quantity a venue receives comes from the risk budget, not from a wish,
  and every formula delegates to ``app.markets.sizing``;
* the facts Hard Risk depends on (kill switch, proof gate, quote age) are read
  from the database, cannot be cleared by the caller, and are recorded on the
  order whether or not the mode enforces them.
"""

import unittest
from datetime import timedelta
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)

from app.database import SessionLocal
from app.enums import ExecutionMode, MarketDivision, OrderState
from app.execution import modes
from app.execution.sizing import ContractSpec, SizingKind, size_position
from app.governance.incidents import set_emergency_stop
from app.intelligence.champion import promote_if_eligible
from app.markets import sizing as market_sizing
from app.models import Order, StrategyEvaluation
from test_execution_gateway import NOW, QUANTITY, GatewayTestCase, context, intent

D = Decimal


def spec(kind: SizingKind, **fields: object) -> ContractSpec:
    return ContractSpec(kind=kind, source="test", **fields)  # type: ignore[arg-type]


def size(**changes: object):
    base = {
        "quantity_step": D("0.0001"),
        "min_quantity": D("0.0001"),
        "min_notional": D("10"),
        "tick_size": D("0.01"),
        "approved_notional": D("500"),
        "equity": D("10000"),
        "entry": D("64000"),
        "stop": D("63000"),
        "risk_fraction": D("0.01"),
        "spec": spec(SizingKind.SPOT),
        "requested_quantity": None,
    }
    return size_position(**{**base, **changes})  # type: ignore[arg-type]


class SizingMathTests(unittest.TestCase):
    def test_a_spot_size_comes_from_the_risk_budget(self) -> None:
        outcome = size(approved_notional=D("100000"), requested_quantity=D("1"))
        # 1% of 10,000 is 100; a 1,000 move per unit buys 0.1 units.
        self.assertEqual(outcome.quantity, D("0.1"))
        self.assertEqual(outcome.method, "risk_budget")
        self.assertEqual(outcome.verification, "venue_spec")
        self.assertEqual(outcome.estimated_risk, D("100.0000"))

    def test_the_risk_cap_still_wins_when_it_is_tighter(self) -> None:
        outcome = size()
        self.assertEqual(outcome.quantity, D("0.0078"))
        self.assertLessEqual(outcome.quantity * D("64000"), D("500"))
        self.assertTrue(any("risk-approved notional" in note for note in outcome.notes))
        # The formula that ran was the budget; the constraint that decided the
        # final number was the notional cap, and the record must say so.
        self.assertEqual(outcome.method, "risk_budget")
        self.assertEqual(outcome.binding, "notional_cap")
        self.assertEqual(outcome.as_dict()["binding"], "notional_cap")

    def test_the_binding_constraint_is_the_budget_when_it_is_tightest(self) -> None:
        outcome = size(approved_notional=D("100000"), requested_quantity=D("1"))
        self.assertEqual(outcome.binding, "risk_budget")
        self.assertEqual(outcome.as_dict()["binding"], "risk_budget")

    def test_a_request_below_both_limits_binds_the_size(self) -> None:
        outcome = size(approved_notional=D("100000"), requested_quantity=D("0.001"))
        self.assertEqual(outcome.binding, "requested")

    def test_the_notional_fallback_names_itself_as_the_binding_constraint(self) -> None:
        outcome = size(spec=None, stop=None, risk_fraction=None)
        self.assertEqual(outcome.method, "notional_cap")
        self.assertEqual(outcome.binding, "notional_cap")

    def test_a_budget_below_the_minimum_is_refused_not_rounded_up(self) -> None:
        with self.assertRaises(market_sizing.RiskBudgetError):
            size(approved_notional=D("0.10"))

    def test_the_requested_quantity_can_only_lower_the_size(self) -> None:
        outcome = size(requested_quantity=D("0.001"))
        self.assertEqual(outcome.quantity, D("0.001"))
        self.assertEqual(outcome.estimated_risk, D("1.0000"))
        self.assertLess(outcome.quantity, size().quantity)

    def test_forex_sizes_lots_from_a_pip_stop(self) -> None:
        outcome = size(
            spec=spec(
                SizingKind.FOREX,
                contract_size=D("100000"),
                pip_size=D("0.0001"),
                max_lot=D("50"),
                leverage=D("30"),
            ),
            quantity_step=D("0.01"),
            min_quantity=D("0.01"),
            min_notional=D("0"),
            tick_size=D("0.00001"),
            approved_notional=D("200000"),
            entry=D("1.1000"),
            stop=D("1.0980"),
        )
        self.assertEqual(outcome.quantity, D("0.5"))
        self.assertEqual(outcome.units, "lots")
        self.assertEqual(outcome.estimated_risk, D("100.00000"))

    def test_futures_are_whole_contracts(self) -> None:
        outcome = size(
            spec=spec(
                SizingKind.FUTURES,
                contract_multiplier=D("50"),
                tick_value=D("12.5"),
                initial_margin=D("1500"),
                maintenance_margin=D("1200"),
            ),
            quantity_step=D("1"),
            min_quantity=D("1"),
            min_notional=D("0"),
            tick_size=D("0.25"),
            approved_notional=D("1000000"),
            equity=D("100000"),
            entry=D("4500"),
            stop=D("4490"),
        )
        self.assertEqual(outcome.quantity, D("2"))
        self.assertEqual(outcome.units, "contracts")

    def test_a_deriv_stake_is_capped_by_the_risk_budget(self) -> None:
        outcome = size(
            spec=spec(
                SizingKind.DERIV_STAKE,
                min_stake=D("0.35"),
                max_stake=D("100"),
                stake_step=D("0.01"),
            ),
            quantity_step=D("0.01"),
            min_quantity=D("0.35"),
            min_notional=D("0"),
            approved_notional=D("50"),
            entry=None,
            stop=None,
        )
        self.assertEqual(outcome.quantity, D("50"))
        self.assertEqual(outcome.units, "stake")
        self.assertEqual(outcome.estimated_risk, D("50"))

    def test_without_a_specification_the_fallback_says_so(self) -> None:
        outcome = size(spec=None, stop=None, risk_fraction=None)
        self.assertEqual(outcome.method, "notional_cap")
        self.assertEqual(outcome.verification, "notional_cap")
        self.assertIsNone(outcome.estimated_risk)
        self.assertTrue(any("unknown" in note for note in outcome.notes))

    def test_an_incomplete_specification_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            size(spec=spec(SizingKind.FOREX, contract_size=D("100000")))

    def test_a_missing_price_cannot_be_sized(self) -> None:
        with self.assertRaises(market_sizing.SizingError):
            size(spec=None, entry=None, stop=None, risk_fraction=None)


class EvidenceTests(GatewayTestCase):
    def order_row(self, order_id: int) -> Order:
        with SessionLocal() as db:
            row = db.get(Order, order_id)
            assert row is not None
            db.expunge(row)
            return row

    def test_a_paper_order_records_that_the_strategy_is_unproven(self) -> None:
        outcome = self.submit()
        self.assertEqual(outcome.state, OrderState.FILLED)
        evidence = self.order_row(outcome.order.id).evidence or {}
        self.assertFalse(evidence["enforced"])  # type: ignore[index]
        self.assertEqual(evidence["strategy_proof"]["status"], "no_champion")  # type: ignore[index]
        self.assertEqual(evidence["quote"]["status"], "undated")  # type: ignore[index]
        self.assertFalse(evidence["kill_switch"]["engaged"])  # type: ignore[index]

    def test_sizing_is_recorded_on_the_order(self) -> None:
        outcome = self.submit()
        row = self.order_row(outcome.order.id)
        self.assertEqual(row.sizing_method, "notional_cap")
        detail = row.sizing_detail or {}
        self.assertEqual(detail["verification"], "notional_cap")  # type: ignore[index]
        self.assertEqual(Decimal(str(detail["quantity"])), row.quantity)  # type: ignore[index]

    def test_the_operator_kill_switch_blocks_paper(self) -> None:
        with SessionLocal() as db:
            set_emergency_stop(db, active=True, actor="operator", reason="drill", now=NOW)
        outcome = self.submit()
        self.assertEqual(outcome.state, OrderState.REJECTED)
        self.assertIn("Emergency stop", outcome.reasons[0])
        self.assertEqual(self.order_row(outcome.order.id).risk_verdict, "emergency_stop")

    def test_a_caller_cannot_clear_the_kill_switch(self) -> None:
        with SessionLocal() as db:
            set_emergency_stop(db, active=True, actor="operator", reason="drill", now=NOW)
        outcome = self.submit(risk=context(kill_switch=False))
        self.assertEqual(outcome.state, OrderState.REJECTED)

    def test_a_caller_can_tighten_but_not_loosen_the_evidence(self) -> None:
        outcome = self.submit(risk=context(data_fresh=False))
        self.assertEqual(outcome.state, OrderState.REJECTED)
        self.assertIn("stale", outcome.reasons[0].lower())

    def test_a_strict_mode_refuses_an_unproven_strategy(self) -> None:
        outcome = self.submit(intent(mode=ExecutionMode.SANDBOX, account_id=self.account_id))
        self.assertEqual(outcome.state, OrderState.REJECTED)
        self.assertIn("Strategy is not approved", outcome.reasons[0])
        self.assertEqual(self.venue.known_orders(), ())

    def test_a_strict_mode_refuses_an_undated_quote(self) -> None:
        self.promote("crypto.trend")
        outcome = self.submit(intent(mode=ExecutionMode.SANDBOX, account_id=self.account_id))
        self.assertEqual(outcome.state, OrderState.REJECTED)
        self.assertIn("stale", outcome.reasons[0].lower())

    def test_a_strict_mode_refuses_a_stale_quote(self) -> None:
        self.promote("crypto.trend")
        outcome = self.submit(
            intent(
                mode=ExecutionMode.SANDBOX,
                account_id=self.account_id,
                quote_at=NOW - timedelta(minutes=5),
            )
        )
        self.assertEqual(outcome.state, OrderState.REJECTED)
        self.assertIn("stale", outcome.reasons[0].lower())

    def test_a_proven_strategy_with_a_fresh_quote_passes_the_evidence_gate(self) -> None:
        self.promote("crypto.trend")
        with SessionLocal() as db:
            modes.grant_authorization(
                db, mode=ExecutionMode.SANDBOX, granted_by="test", hours=1, reason="proof", now=NOW
            )
        outcome = self.submit(
            intent(
                mode=ExecutionMode.SANDBOX,
                account_id=self.account_id,
                quote_at=NOW - timedelta(seconds=5),
            )
        )
        row = self.order_row(outcome.order.id)
        self.assertEqual(row.risk_verdict, "allow")
        evidence = row.evidence or {}
        self.assertEqual(evidence["strategy_proof"]["status"], "champion")  # type: ignore[index]
        self.assertEqual(evidence["quote"]["status"], "fresh")  # type: ignore[index]
        # No sandbox venue is registered, so routing is where it stops.
        self.assertEqual(outcome.state, OrderState.REJECTED)
        self.assertIn("no_eligible_venue", outcome.reasons[0])

    def test_a_different_strategy_is_not_the_champion(self) -> None:
        self.promote("crypto.mean_reversion")
        outcome = self.submit(
            intent(
                mode=ExecutionMode.SANDBOX,
                account_id=self.account_id,
                quote_at=NOW - timedelta(seconds=5),
            )
        )
        self.assertEqual(outcome.state, OrderState.REJECTED)
        self.assertIn("Strategy is not approved", outcome.reasons[0])
        evidence = self.order_row(outcome.order.id).evidence or {}
        self.assertEqual(evidence["strategy_proof"]["status"], "not_champion")  # type: ignore[index]

    @staticmethod
    def promote(strategy_key: str) -> None:
        """Record a validated evaluation and promote it through the real path."""

        evaluation = StrategyEvaluation(
            strategy_key=strategy_key,
            fingerprint="fp-test",
            division=MarketDivision.CRYPTO.value,
            symbol="BTC-USD",
            dataset_version=1,
            sample_size=500,
            status="validated",
            in_sample_return=0.11,
            out_of_sample_return=0.07,
            walk_forward_positive=0.8,
            trades=40,
            gates={},
            reasons={},
            evidence={},
            created_at=NOW,
        )
        db = SessionLocal()
        try:
            db.add(evaluation)
            db.commit()
            db.refresh(evaluation)
            result = promote_if_eligible(db, evaluation, now=NOW)
            assert result["promoted"] is True, result
        finally:
            db.close()


class QuantityTests(GatewayTestCase):
    def test_the_gateway_sizes_with_a_stop_and_records_the_budget(self) -> None:
        outcome = self.submit(
            intent(
                account_id=self.account_id,
                stop_price=D("63000"),
                risk_fraction=D("0.01"),
            ),
            risk=context(proposed_size=D("100000")),
        )
        self.assertEqual(outcome.state, OrderState.FILLED)
        row = self.order_row(outcome.order.id)
        self.assertEqual(row.sizing_method, "risk_budget")
        self.assertLessEqual(row.quantity, QUANTITY)
        detail = row.sizing_detail or {}
        self.assertEqual(detail["verification"], "venue_spec")  # type: ignore[index]
        self.assertEqual(detail["units"], "base units")  # type: ignore[index]

    def order_row(self, order_id: int) -> Order:
        with SessionLocal() as db:
            row = db.get(Order, order_id)
            assert row is not None
            db.expunge(row)
            return row


if __name__ == "__main__":
    unittest.main()
