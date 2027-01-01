"""News and event intelligence: classification, dedupe, materiality, and the
guarantee that a headline can only hold or dampen a Mother Brain decision."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)

from app.enums import DecisionCommand, MarketDivision, PipelineStage
from app.markets.contracts import DataQuality, MarketIntelligence, StrategyIntent
from app.news import impact
from app.news.classify import classify
from app.news.contracts import (
    ConfirmationStatus,
    Direction,
    EventCategory,
    RawItem,
    SourceTier,
)
from app.news.pipeline import EventPipeline, HOLD_MATERIALITY, NewsAssessment
from app.news.sources import news_sources
from app.orchestration.mother_brain import BrainContext, ExecutionPolicy, MotherBrain
from app.orchestration.risk_guardian import RiskContext

NOW = datetime(2026, 3, 12, 14, 0, tzinfo=UTC)


def item(**changes: object) -> RawItem:
    base = RawItem(
        source="test.wire",
        headline="Federal Reserve cuts interest rate by 25 basis points",
        published_at=NOW,
        event_at=NOW,
        retrieved_at=NOW,
        tier=SourceTier.OFFICIAL,
        confirmation=ConfirmationStatus.OFFICIAL,
    )
    return RawItem(**{**base.__dict__, **changes})  # type: ignore[arg-type]


class ClassificationTests(unittest.TestCase):
    def test_monetary_policy_is_recognised(self) -> None:
        found = classify("Federal Reserve cuts interest rate by 25 basis points")
        self.assertIs(found.category, EventCategory.MONETARY_POLICY)
        self.assertIn("interest rate", found.matched)

    def test_crypto_regulation_is_recognised_and_maps_to_crypto(self) -> None:
        found = classify("SEC opens investigation into a major crypto exchange")
        self.assertIs(found.category, EventCategory.REGULATION)
        self.assertIn("crypto", found.divisions)

    def test_oil_supply_disruption_maps_to_commodities(self) -> None:
        found = classify("Pipeline outage disrupts crude oil supply")
        self.assertIs(found.category, EventCategory.SUPPLY_DISRUPTION)
        self.assertIn("commodities", found.divisions)

    def test_an_unknown_story_is_other_not_guessed(self) -> None:
        found = classify("Local bakery wins a regional award")
        self.assertIs(found.category, EventCategory.OTHER)
        self.assertEqual(found.matched, ())

    def test_declared_divisions_are_kept_and_extended(self) -> None:
        found = classify("Gold rallies as yields fall", declared_divisions=("metals",))
        self.assertIn("metals", found.divisions)

    def test_tickers_become_entities(self) -> None:
        found = classify("BTC-USD breaks 70k as ETF inflows accelerate")
        self.assertIn("BTC-USD", found.entities)


class MaterialityTests(unittest.TestCase):
    def test_an_official_rate_decision_outranks_a_rumour(self) -> None:
        official = impact.materiality(
            EventCategory.MONETARY_POLICY, SourceTier.OFFICIAL, ConfirmationStatus.OFFICIAL
        )
        rumour = impact.materiality(
            EventCategory.MONETARY_POLICY, SourceTier.SOCIAL, ConfirmationStatus.RUMOUR
        )
        self.assertGreater(official, rumour)
        self.assertGreaterEqual(official, HOLD_MATERIALITY)

    def test_a_retracted_story_has_no_materiality(self) -> None:
        score = impact.materiality(
            EventCategory.CONFLICT_SANCTIONS, SourceTier.OFFICIAL, ConfirmationStatus.RETRACTED
        )
        self.assertEqual(score, 0.0)

    def test_an_unclassified_story_cannot_be_material(self) -> None:
        score = impact.materiality(EventCategory.OTHER, SourceTier.PRIMARY_NEWS, ConfirmationStatus.CONFIRMED)
        self.assertLess(score, HOLD_MATERIALITY)

    def test_surprise_is_none_when_values_are_not_numeric(self) -> None:
        self.assertIsNone(impact.surprise("strong", "moderate"))

    def test_surprise_measures_released_against_expected(self) -> None:
        self.assertAlmostEqual(impact.surprise("3.4%", "3.0%") or 0.0, 0.1333, places=3)

    def test_scenarios_never_reduce_to_one_direction(self) -> None:
        found = impact.scenarios(
            EventCategory.MONETARY_POLICY,
            ("forex",),
            materiality_score=0.9,
            surprise_value=0.1,
            confirmation=ConfirmationStatus.OFFICIAL,
        )
        directions = {scenario.direction for scenario in found}
        self.assertGreaterEqual(len(directions), 2)
        self.assertIn(Direction.NEUTRAL, directions)

    def test_a_risk_off_event_leans_bearish_but_keeps_an_alternative(self) -> None:
        found = impact.scenarios(
            EventCategory.SUPPLY_DISRUPTION,
            ("commodities",),
            materiality_score=0.8,
            surprise_value=None,
            confirmation=ConfirmationStatus.CONFIRMED,
        )
        self.assertIs(found[0].direction, Direction.BEARISH)
        self.assertIs(found[1].direction, Direction.BULLISH)


class PipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = EventPipeline()

    def test_ingest_produces_a_complete_record(self) -> None:
        result = self.engine.ingest(item(), now=NOW)
        record = result.record
        self.assertFalse(result.duplicate)
        self.assertIs(record.category, EventCategory.MONETARY_POLICY)
        self.assertGreaterEqual(record.materiality, HOLD_MATERIALITY)
        self.assertTrue(record.divisions)
        self.assertTrue(record.event_id)
        self.assertEqual(len(record.scenarios), 3)

    def test_syndicated_copies_collapse(self) -> None:
        first = self.engine.ingest(item(), now=NOW)
        second = self.engine.ingest(
            item(source="test.aggregator", tier=SourceTier.SECONDARY), now=NOW + timedelta(minutes=1)
        )
        self.assertTrue(second.duplicate)
        self.assertEqual(second.record.event_id, first.record.event_id)
        self.assertEqual(len(self.engine.events()), 1)

    def test_a_better_confirmed_copy_replaces_the_rumour(self) -> None:
        self.engine.ingest(item(tier=SourceTier.SOCIAL, confirmation=ConfirmationStatus.RUMOUR), now=NOW)
        upgraded = self.engine.ingest(item(), now=NOW + timedelta(minutes=5))
        self.assertIs(upgraded.record.confirmation, ConfirmationStatus.OFFICIAL)
        self.assertGreaterEqual(upgraded.record.materiality, HOLD_MATERIALITY)

    def test_a_blank_headline_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            self.engine.ingest(item(headline="   "), now=NOW)

    def test_an_undated_story_is_flagged_and_cannot_hold(self) -> None:
        self.engine.ingest(item(published_at=None, event_at=None), now=NOW)
        assessment = self.engine.assess(divisions=("forex",), now=NOW)
        self.assertFalse(assessment.hold)
        self.assertTrue(any("cannot be dated" in note for note in assessment.events[0].notes))

    def test_a_material_event_in_its_window_holds(self) -> None:
        self.engine.ingest(item(event_at=NOW), now=NOW)
        assessment = self.engine.assess(divisions=("forex",), now=NOW + timedelta(minutes=5))
        self.assertTrue(assessment.hold)
        self.assertEqual(assessment.dampener, 0.0)
        self.assertIn("release window", assessment.reason)

    def test_an_old_event_dampens_instead_of_holding(self) -> None:
        self.engine.ingest(item(event_at=NOW - timedelta(hours=2)), now=NOW)
        assessment = self.engine.assess(divisions=("forex",), now=NOW)
        self.assertFalse(assessment.hold)
        self.assertGreater(assessment.dampener, 0.0)

    def test_an_event_far_outside_the_window_is_ignored(self) -> None:
        self.engine.ingest(item(event_at=NOW - timedelta(days=2)), now=NOW)
        assessment = self.engine.assess(divisions=("forex",), now=NOW)
        self.assertFalse(assessment.hold)
        self.assertEqual(assessment.dampener, 0.0)

    def test_a_correction_supersedes_the_original_event(self) -> None:
        original = self.engine.ingest(item(), now=NOW).record
        corrected = self.engine.ingest(
            item(
                headline="Federal Reserve clarifies its previous interest rate statement",
                published_at=None,
                event_at=None,
                correction_of=original.event_id,
            ),
            now=NOW + timedelta(minutes=1),
        )
        self.assertEqual(corrected.record.correction_of, original.event_id)
        assessment = self.engine.assess(divisions=("forex",), now=NOW + timedelta(minutes=5))
        self.assertFalse(assessment.hold)
        self.assertNotIn(original.event_id, {event.event_id for event in assessment.events})

    def test_a_retracted_story_does_not_affect_a_decision(self) -> None:
        self.engine.ingest(item(confirmation=ConfirmationStatus.RETRACTED), now=NOW)
        assessment = self.engine.assess(divisions=("forex",), now=NOW)
        self.assertFalse(assessment.hold)
        self.assertEqual(assessment.events, ())

    def test_an_unrelated_market_is_unaffected(self) -> None:
        self.engine.ingest(item(), now=NOW)
        assessment = self.engine.assess(divisions=("deriv",), now=NOW)
        self.assertFalse(assessment.hold)
        self.assertEqual(assessment.events, ())

    def test_conflicts_are_reported_for_review(self) -> None:
        self.engine.ingest(item(), now=NOW)
        conflicts = self.engine.conflicts(divisions=("forex",), now=NOW)
        self.assertEqual(len(conflicts), 1)


class SourceRegistryTests(unittest.TestCase):
    def test_no_source_claims_to_be_connected(self) -> None:
        for source in news_sources.describe():
            self.assertFalse(source["connected"])
            self.assertIn(source["state"], {"unavailable", "credentials_missing"})

    def test_credentials_are_named_not_invented(self) -> None:
        for source in news_sources.all():
            for name in source.credentials:
                self.assertTrue(name.isupper())


class BrainIntegrationTests(unittest.TestCase):
    """News can hold or dampen. It can never approve or enlarge a trade."""

    def context(self, news: NewsAssessment | None) -> BrainContext:
        return BrainContext(
            symbol="EUR-USD",
            division=MarketDivision.FOREX,
            data=DataQuality.fresh(1.0),
            intelligence=MarketIntelligence(
                symbol="EUR-USD",
                division=MarketDivision.FOREX,
                regime="trend",
                confidence=Decimal("0.8"),
            ),
            intent=StrategyIntent(
                strategy_key="fx.trend",
                division=MarketDivision.FOREX,
                symbol="EUR-USD",
                direction="long",
                size=Decimal("1"),
                rationale="test",
                confidence=Decimal("0.8"),
            ),
            risk=RiskContext(equity=Decimal("10000"), proposed_size=Decimal("1000")),
            policy=ExecutionPolicy(gateway_enabled=True, live_allowed=False),
            news=news,
        )

    def test_a_hold_turns_trade_into_wait(self) -> None:
        decision = MotherBrain().decide(
            self.context(NewsAssessment(hold=True, reason="CPI in 5 minutes", dampener=0.0))
        )
        self.assertIs(decision.command, DecisionCommand.WAIT)
        self.assertIn(PipelineStage.NEWS, [stage.stage for stage in decision.stages])
        self.assertFalse(decision.execution_permitted)

    def test_a_dampener_lowers_confidence_and_can_block_the_strategy_gate(self) -> None:
        decision = MotherBrain().decide(
            self.context(NewsAssessment(hold=False, reason="material event live", dampener=0.5))
        )
        self.assertIs(decision.command, DecisionCommand.WAIT)
        strategy = next(stage for stage in decision.stages if stage.stage is PipelineStage.STRATEGY)
        self.assertIn("dampened", strategy.detail)

    def test_news_never_increases_confidence(self) -> None:
        base = MotherBrain().decide(self.context(None))
        with_news = MotherBrain().decide(
            self.context(NewsAssessment(hold=False, reason="quiet", dampener=0.0))
        )
        self.assertEqual(base.command, with_news.command)

    def test_a_negative_dampener_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            NewsAssessment(hold=False, reason="bad", dampener=-0.1)
