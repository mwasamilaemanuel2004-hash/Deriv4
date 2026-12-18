"""Bot supervision: reviews are built from recorded evidence, never inferred."""

import unittest

import support  # noqa: F401  (must be imported before app modules)

from app.database import SessionLocal
from app.models import (
    Bot,
    StrategyDefinition,
    StrategyEvaluation,
    StrategyVersion,
    User,
)
from app.security import hash_password
from app.super_agent.bots import compare_candidate, review_bot


class BotReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()

    def setUp(self) -> None:
        self.db = SessionLocal()
        self.user = User(email="bot-owner@example.com", password_hash=hash_password("password1234"))
        self.db.add(self.user)
        self.db.commit()

    def tearDown(self) -> None:
        self.db.close()
        support.fresh_database()

    def make_bot(self, *, with_strategy: bool = True, config: dict | None = None) -> Bot:
        version_id = None
        if with_strategy:
            definition = StrategyDefinition(
                key="crypto.trend", division="crypto", name="Trend", status="active"
            )
            self.db.add(definition)
            self.db.flush()
            version = StrategyVersion(strategy_id=definition.id, version=1, parameters={"fast": 10})
            self.db.add(version)
            self.db.flush()
            version_id = version.id
        bot = Bot(
            user_id=self.user.id,
            name="btc-bot",
            division="crypto",
            status="paused",
            strategy_version_id=version_id,
            config=config or {},
        )
        self.db.add(bot)
        self.db.commit()
        return bot

    def add_evaluation(self, *, status: str, out_of_sample: float, failed: list[str] | None = None) -> None:
        self.db.add(
            StrategyEvaluation(
                strategy_key="crypto.trend",
                fingerprint="f" * 32,
                division="crypto",
                symbol="BTC-USD",
                dataset_version=1,
                dataset_hash="h" * 64,
                sample_size=900,
                status=status,
                in_sample_return=0.12,
                out_of_sample_return=out_of_sample,
                walk_forward_positive=0.6,
                trades=40,
                gates={},
                reasons={"failed_gates": failed or []},
                evidence={},
            )
        )
        self.db.commit()

    def test_a_bot_without_a_strategy_is_flagged(self):
        bot = self.make_bot(with_strategy=False)
        review = review_bot(self.db, bot)
        codes = {finding.code for finding in review.findings}
        self.assertIn("no_strategy_version", codes)
        self.assertEqual(review.verdict, "needs_operator")

    def test_no_history_means_no_performance_claim(self):
        bot = self.make_bot()
        review = review_bot(self.db, bot)
        codes = {finding.code for finding in review.findings}
        self.assertIn("insufficient_history", codes)
        self.assertEqual(review.verdict, "insufficient_evidence")
        self.assertEqual(review.proposals, ())
        self.assertEqual(review.evidence["evaluations"], 0)

    def test_a_rejected_evaluation_produces_a_gate_proposal(self):
        bot = self.make_bot()
        self.add_evaluation(status="rejected", out_of_sample=-0.03, failed=["walk_forward", "trades"])
        review = review_bot(self.db, bot)
        self.assertIn("proof_gate_rejected", {finding.code for finding in review.findings})
        proposals = {proposal.key for proposal in review.proposals}
        self.assertIn("review_gate_failures", proposals)
        self.assertTrue(all(item.requires_authorization for item in review.proposals))
        self.assertEqual(review.verdict, "rejected_evidence")

    def test_a_validated_evaluation_is_reported_as_measured(self):
        bot = self.make_bot()
        self.add_evaluation(status="validated", out_of_sample=0.18)
        review = review_bot(self.db, bot)
        self.assertEqual(review.verdict, "measured")
        self.assertIn("validated_evidence", {finding.code for finding in review.findings})

    def test_a_high_risk_fraction_is_flagged_with_a_proposal(self):
        bot = self.make_bot(config={"risk_fraction": 0.05})
        review = review_bot(self.db, bot)
        self.assertIn("risk_fraction_high", {finding.code for finding in review.findings})
        self.assertIn("reduce_risk_fraction", {proposal.key for proposal in review.proposals})

    def test_live_enabled_is_reported_not_changed(self):
        bot = self.make_bot()
        bot.live_enabled = True
        self.db.commit()
        review = review_bot(self.db, bot)
        self.assertIn("live_flag_set", {finding.code for finding in review.findings})
        self.assertTrue(review.live_enabled)
        self.assertEqual(bot.live_enabled, True)  # the review never writes

    def test_the_review_does_not_modify_the_bot(self):
        bot = self.make_bot(config={"risk_fraction": 0.09})
        before = dict(bot.config)
        review_bot(self.db, bot)
        self.db.refresh(bot)
        self.assertEqual(bot.config, before)
        self.assertEqual(bot.status, "paused")


class ChallengerTests(unittest.TestCase):
    def test_a_marginal_gain_keeps_the_champion(self):
        result = compare_candidate(
            champion_return=0.10,
            challenger_return=0.11,
            challenger_passed_gates=True,
            challenger_trades=50,
        )
        self.assertEqual(result.verdict, "keep_champion")

    def test_a_clear_gain_with_gates_passed_is_a_promotion_candidate(self):
        result = compare_candidate(
            champion_return=0.10,
            challenger_return=0.20,
            challenger_passed_gates=True,
            challenger_trades=50,
        )
        self.assertEqual(result.verdict, "promotion_candidate")
        self.assertIn("operator may now consider", result.reason)

    def test_a_failed_gate_blocks_promotion_whatever_the_return(self):
        result = compare_candidate(
            champion_return=0.10,
            challenger_return=0.90,
            challenger_passed_gates=False,
            challenger_trades=50,
        )
        self.assertEqual(result.verdict, "rejected")

    def test_too_few_trades_is_not_evidence(self):
        result = compare_candidate(
            champion_return=0.10,
            challenger_return=0.90,
            challenger_passed_gates=True,
            challenger_trades=3,
        )
        self.assertEqual(result.verdict, "rejected")

    def test_no_champion_means_there_is_nothing_to_replace(self):
        result = compare_candidate(
            champion_return=None,
            challenger_return=0.30,
            challenger_passed_gates=True,
            challenger_trades=50,
        )
        self.assertEqual(result.verdict, "no_champion")
