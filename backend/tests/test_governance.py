"""Incidents, flags and the emergency stop."""

import unittest
from datetime import UTC, datetime

import support  # noqa: F401  (must be imported before app modules)

from app.database import SessionLocal
from app.governance import incidents
from app.models import Incident, SystemFlag

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


class IncidentTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def test_raising_the_same_key_twice_keeps_one_row(self) -> None:
        with SessionLocal() as session:
            incidents.raise_incident(session, key="k1", source="test", title="first", now=NOW)
            incidents.raise_incident(session, key="k1", source="test", title="second", now=NOW)
            rows = session.query(Incident).all()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].title, "second")

    def test_resolved_incident_reopens_on_recurrence(self) -> None:
        with SessionLocal() as session:
            row = incidents.raise_incident(session, key="k1", source="test", title="first", now=NOW)
            incidents.resolve_incident(session, row.id, actor="ops@example.com", note="fixed", now=NOW)
            self.assertEqual(incidents.open_incidents(session), [])
            incidents.raise_incident(session, key="k1", source="test", title="again", now=NOW)
            reopened = session.query(Incident).one()
            self.assertEqual(reopened.status, "open")
            self.assertIsNone(reopened.resolved_at)
            self.assertEqual(reopened.detail["history"][-1]["resolution"], "fixed")

    def test_acknowledge_and_resolve(self) -> None:
        with SessionLocal() as session:
            row = incidents.raise_incident(
                session, key="k2", source="test", title="ack me", severity="critical", now=NOW
            )
            acknowledged = incidents.acknowledge_incident(session, row.id, actor="ops@example.com", now=NOW)
            self.assertEqual(acknowledged.status, "acknowledged")
            resolved = incidents.resolve_incident(session, row.id, actor="ops@example.com", now=NOW)
            self.assertEqual(resolved.status, "resolved")
            with self.assertRaises(incidents.IncidentError):
                incidents.acknowledge_incident(session, row.id, actor="ops@example.com", now=NOW)

    def test_unknown_incident_raises(self) -> None:
        with SessionLocal() as session, self.assertRaises(incidents.IncidentError):
            incidents.resolve_incident(session, 999, actor="ops@example.com", now=NOW)

    def test_summary_counts_open_by_severity(self) -> None:
        with SessionLocal() as session:
            incidents.raise_incident(session, key="a", source="t", title="a", severity="critical", now=NOW)
            incidents.raise_incident(session, key="b", source="t", title="b", severity="warning", now=NOW)
            row = incidents.raise_incident(
                session, key="c", source="t", title="c", severity="critical", now=NOW
            )
            incidents.resolve_incident(session, row.id, actor="ops@example.com", now=NOW)
            summary = incidents.incident_summary(session)
            self.assertEqual(summary["total"], 3)
            self.assertEqual(summary["open_by_severity"], {"critical": 1, "warning": 1})
            self.assertEqual(summary["by_status"]["resolved"], 1)

    def test_emergency_stop_sets_flag_and_records_an_incident(self) -> None:
        with SessionLocal() as session:
            incidents.set_emergency_stop(
                session, active=True, actor="ops@example.com", reason="drill", now=NOW
            )
            self.assertTrue(incidents.emergency_stop_active(session))
            flag = session.query(SystemFlag).filter(SystemFlag.key == "emergency_stop").one()
            self.assertTrue(flag.value["active"])
            self.assertEqual(flag.updated_by, "ops@example.com")
            keys = {row.key for row in session.query(Incident).all()}
            self.assertEqual(keys, {"emergency_stop:engaged"})

            incidents.set_emergency_stop(
                session, active=False, actor="ops@example.com", reason="drill over", now=NOW
            )
            self.assertFalse(incidents.emergency_stop_active(session))
            self.assertEqual(session.query(Incident).count(), 2)

    def test_flags_are_upserted(self) -> None:
        with SessionLocal() as session:
            incidents.set_flag(session, "maintenance", {"on": True}, actor="a", now=NOW)
            incidents.set_flag(session, "maintenance", {"on": False}, actor="b", now=NOW)
            rows = session.query(SystemFlag).filter(SystemFlag.key == "maintenance").all()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].value, {"on": False})
            self.assertEqual(rows[0].updated_by, "b")


if __name__ == "__main__":
    unittest.main()
