import unittest
from decimal import Decimal

from app.agent_team import estimate_win_probability, review_trade
from app.schemas import TradeAnalysisOut


def analysis() -> TradeAnalysisOut:
    return TradeAnalysisOut(
        symbol="R_100",
        market_name="Synthetic Indices",
        exchange_is_open=True,
        balance=Decimal("100"),
        contract_type="CALL",
        probability=Decimal("0.70"),
        ev=Decimal("0.20"),
        confidence=70,
        sample_size=200,
        last_tick=Decimal("100"),
        payout=Decimal("1.20"),
        recommendation="enter",
    )


def review(account_type: str = "demo", daily_profit: str = "0", **overrides: object):
    settings: dict[str, object] = {
        "analysis": analysis(),
        "account_type": account_type,
        "stake": Decimal("0.35"),
        "balance": Decimal("100"),
        "max_trade_stake": Decimal("100"),
        "min_trade_stake": Decimal("0.35"),
        "open_contracts": 0,
        "open_exposure": Decimal("0"),
        "daily_profit": Decimal(daily_profit),
        "daily_profit_target": Decimal("10"),
        "daily_loss_limit": Decimal("5"),
        "demo_automation_enabled": True,
        "live_execution_enabled": False,
    }
    settings.update(overrides)
    return review_trade(**settings)  # type: ignore[arg-type]


class AgentTeamTests(unittest.TestCase):
    def test_probability_uses_forward_contract_horizon(self) -> None:
        ticks = [(index, float(index)) for index in range(301)]

        call_probability, call_samples, _, _ = estimate_win_probability(
            ticks, "CALL", 2, "t"
        )
        put_probability, put_samples, _, _ = estimate_win_probability(
            ticks, "PUT", 2, "t"
        )

        # 150 winning observations shrink towards 0.5 with a Beta(10, 10) prior: 160/170.
        self.assertEqual(call_probability.quantize(Decimal("0.0001")), Decimal("0.9412"))
        self.assertEqual(put_probability.quantize(Decimal("0.0001")), Decimal("0.0588"))
        self.assertEqual(call_samples, put_samples)

    def test_probability_is_calibrated_for_small_samples(self) -> None:
        empty_probability, samples, _, _ = estimate_win_probability([], "CALL", 1, "t")
        self.assertEqual(empty_probability, Decimal("0.5"))
        self.assertEqual(samples, 0)

        few = [(index, float(index)) for index in range(5)]
        small_probability, small_samples, _, _ = estimate_win_probability(few, "CALL", 1, "t")
        self.assertEqual(small_samples, 4)
        # Four wins in a row must not report certainty.
        self.assertLess(small_probability, Decimal("0.75"))
        self.assertGreater(small_probability, Decimal("0.5"))

    def test_time_duration_uses_timestamp_horizon(self) -> None:
        ticks = [(index, float(index)) for index in range(601)]

        probability, sample_size, _, _ = estimate_win_probability(
            ticks, "CALL", 60, "s"
        )

        # 10 wins in 10 observations shrink to 20/30 with the Beta(10, 10) prior.
        self.assertEqual(probability.quantize(Decimal("0.0001")), Decimal("0.6667"))
        self.assertEqual(sample_size, 10)

    def test_demo_cycle_can_enter_only_when_every_gate_passes(self) -> None:
        decision, reports = review()

        self.assertEqual(decision, "enter")
        self.assertTrue(all(report.status == "pass" for report in reports))

    def test_live_account_receives_signal_but_no_execution(self) -> None:
        decision, reports = review(account_type="live")

        self.assertEqual(decision, "signal")
        self.assertEqual(reports[-1].status, "signal")

    def test_live_execution_enters_only_when_enabled_and_goals_set(self) -> None:
        decision, reports = review(account_type="live", live_execution_enabled=True)
        self.assertEqual(decision, "enter")
        self.assertEqual(reports[-1].status, "pass")

    def test_live_execution_without_goals_waits(self) -> None:
        decision, reports = review(
            account_type="live",
            live_execution_enabled=True,
            daily_profit_target=None,
            daily_loss_limit=None,
        )
        self.assertEqual(decision, "wait")
        self.assertEqual(reports[3].status, "block")
        self.assertIn("Set both a daily profit target", reports[3].summary)

    def test_live_execution_disabled_keeps_signal_only(self) -> None:
        decision, reports = review(account_type="live")
        self.assertEqual(decision, "signal")
        self.assertIn("enable live agent execution", reports[-1].summary)

    def test_daily_loss_limit_blocks_demo_cycle(self) -> None:
        decision, reports = review(daily_profit="-5")

        self.assertEqual(decision, "wait")
        self.assertEqual(reports[3].status, "block")

    def test_reaching_daily_profit_target_stops_new_entries(self) -> None:
        decision, reports = review(daily_profit="10")

        self.assertEqual(decision, "wait")
        self.assertEqual(reports[3].status, "block")

    def test_closed_market_blocks_entry(self) -> None:
        closed_analysis = analysis().model_copy(update={"exchange_is_open": False})
        decision, reports = review(analysis=closed_analysis)

        self.assertEqual(decision, "wait")
        self.assertEqual(reports[0].status, "block")

    def test_unconfigured_daily_targets_block_demo_execution(self) -> None:
        decision, _ = review(daily_profit_target=None, daily_loss_limit=None)

        self.assertEqual(decision, "wait")


if __name__ == "__main__":
    unittest.main()
