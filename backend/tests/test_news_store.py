"""Event persistence: identity, replacement, retention and assessment from rows."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta

import support  # noqa: F401  (must be imported before app modules)
from sqlalchemy import select

from app.database import SessionLocal
from app.models import MarketEvent
from app.news import store
from app.news.contracts import (
    ConfirmationStatus,
    EventCategory,
    RawItem,
    SourceTier,
)
from app.news.pipeline import EventPipeline, assess_records

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


def analyse(headline: str, **overrides: object):
    item = RawItem(
        source=str(overrides.pop("source", "test.wire")),
        headline=headline,
        tier=overrides.pop("tier", SourceTier.PRIMARY_NEWS),  # type: ignore[arg-type]
        confirmation=overrides.pop("confirmation", ConfirmationStatus.CONFIRMED),  # type: ignore[arg-type]
        divisions=overrides.pop("divisions", ()),  # type: ignore[arg-type]
        event_at=overrides.pop("event_at", None),  # type: ignore[arg-type]
        published_at=overrides.pop("published_at", None),  # type: ignore[arg-type]
        **overrides,  # type: ignore[arg-type]
    )
    return EventPipeline().ingest(item, now=NOW).record


class MarketEventStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def tearDown(self) -> None:
        support.fresh_database()

    def rows(self) -> list[MarketEvent]:
        with SessionLocal() as db:
            return list(db.execute(select(MarketEvent)).scalars())

    def test_a_record_round_trips(self) -> None:
        record = analyse(
            "OPEC announces production cut",
            divisions=("commodities",),
            event_at=NOW + timedelta(hours=1),
        )
        with SessionLocal() as db:
            stored, created = store.record_event(db, record)
            db.commit()

        self.assertTrue(created)
        self.assertEqual(stored.event_id, record.event_id)
        self.assertEqual(stored.category, EventCategory.ENERGY_INVENTORY)
        self.assertEqual(stored.divisions, ("commodities",))
        self.assertAlmostEqual(stored.materiality, record.materiality)
        self.assertEqual(len(stored.scenarios), len(record.scenarios))
        self.assertEqual(stored.scenarios[0].direction, record.scenarios[0].direction)
        self.assertEqual(stored.scenarios[0].rationale, record.scenarios[0].rationale)
        self.assertEqual(stored.retrieved_at.tzinfo is not None, True)

    def test_a_duplicate_keeps_one_row_and_upgrades_it(self) -> None:
        rumour = analyse(
            "Central bank raises rates",
            confirmation=ConfirmationStatus.RUMOUR,
            tier=SourceTier.SECONDARY,
        )
        confirmed = analyse(
            "Central bank raises rates",
            confirmation=ConfirmationStatus.OFFICIAL,
            tier=SourceTier.OFFICIAL,
        )
        self.assertEqual(rumour.event_id, confirmed.event_id)

        with SessionLocal() as db:
            store.record_event(db, rumour)
            db.commit()
            stored, created = store.record_event(db, confirmed)
            db.commit()

        self.assertFalse(created)
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(stored.confirmation, ConfirmationStatus.OFFICIAL)
        self.assertGreater(stored.materiality, rumour.materiality)

    def test_a_weaker_copy_cannot_downgrade_a_confirmed_story(self) -> None:
        confirmed = analyse(
            "Central bank raises rates",
            confirmation=ConfirmationStatus.OFFICIAL,
            tier=SourceTier.OFFICIAL,
        )
        weaker = analyse(
            "Central bank raises rates",
            confirmation=ConfirmationStatus.RUMOUR,
            tier=SourceTier.SOCIAL,
        )
        with SessionLocal() as db:
            store.record_event(db, confirmed)
            db.commit()
            stored, created = store.record_event(db, weaker)
            db.commit()

        self.assertFalse(created)
        self.assertEqual(stored.confirmation, ConfirmationStatus.OFFICIAL)
        self.assertAlmostEqual(stored.materiality, confirmed.materiality)

    def test_listing_is_newest_first_and_bounded(self) -> None:
        with SessionLocal() as db:
            for index in range(3):
                record = analyse(f"Exchange outage number {index} halts trading")
                object.__setattr__(record, "retrieved_at", NOW + timedelta(minutes=index))
                store.record_event(db, record)
            db.commit()
            listed = store.list_events(db, limit=2)

        self.assertEqual(len(listed), 2)
        self.assertGreaterEqual(listed[0].retrieved_at, listed[1].retrieved_at)

    def test_recent_excludes_events_outside_the_monitor(self) -> None:
        fresh = analyse("Gold hits record high", divisions=("metals",), published_at=NOW - timedelta(hours=1))
        old = analyse(
            "Gold price rally continues", divisions=("metals",), published_at=NOW - timedelta(days=10)
        )
        with SessionLocal() as db:
            store.record_event(db, fresh)
            store.record_event(db, old)
            db.commit()
            recent = store.recent(db, now=NOW)

        ids = {record.event_id for record in recent}
        self.assertIn(fresh.event_id, ids)
        self.assertNotIn(old.event_id, ids)

    def test_assessment_from_stored_rows_holds_near_a_release(self) -> None:
        record = analyse(
            "Federal Reserve announces emergency rate cut",
            tier=SourceTier.OFFICIAL,
            confirmation=ConfirmationStatus.OFFICIAL,
            divisions=("forex",),
            event_at=NOW + timedelta(minutes=10),
        )
        with SessionLocal() as db:
            store.record_event(db, record)
            db.commit()
            events = store.recent(db, now=NOW)

        assessment = assess_records(events, divisions=("forex",), now=NOW)
        self.assertTrue(assessment.hold, assessment.reason)
        self.assertEqual(assessment.dampener, 0.0)

        elsewhere = assess_records(events, divisions=("metals",), now=NOW)
        self.assertFalse(elsewhere.hold)

    def test_purge_removes_only_old_rows(self) -> None:
        keep = analyse("Bitcoin halving scheduled", divisions=("crypto",), published_at=NOW)
        drop = analyse(
            "Ethereum upgrade delayed",
            divisions=("crypto",),
            published_at=NOW - timedelta(days=120),
            retrieved_at=NOW - timedelta(days=120),
        )
        with SessionLocal() as db:
            store.record_event(db, keep)
            db.commit()
            store.record_event(db, drop)
            db.commit()
            removed = store.purge_before(db, cutoff=store.retention_cutoff(NOW, days=90))
            db.commit()

        self.assertEqual(removed, 1)
        remaining = {row.event_id for row in self.rows()}
        self.assertEqual(remaining, {keep.event_id})


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
