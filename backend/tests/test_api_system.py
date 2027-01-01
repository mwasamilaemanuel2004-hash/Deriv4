import unittest

import support  # noqa: F401  (must be imported before app modules)
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import AuditEvent, RiskAssessment, TradingAccount, User
from app.security import assign_role, encrypt_token

PASSWORD = "password1234"


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class SystemApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()
        cls.client = TestClient(app)

    def register(self, email: str) -> dict[str, object]:
        response = self.client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def promote(self, email: str, role: str) -> None:
        with SessionLocal() as db:
            user = db.query(User).filter(User.email == email).one()
            assign_role(db, user.id, role)
            db.commit()

    def test_healthz_is_unchanged(self) -> None:
        response = self.client.get("/api/healthz")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_openapi_keeps_existing_routes(self) -> None:
        response = self.client.get("/api/openapi.json")

        self.assertEqual(response.status_code, 200)
        schema = response.text
        self.assertIn('"/api/markets"', schema)
        self.assertIn('"/api/agents/demo-cycle"', schema)
        self.assertIn('"/api/system/health"', schema)

    def test_security_headers_are_present(self) -> None:
        response = self.client.get("/api/healthz")

        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")
        self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_register_login_and_me(self) -> None:
        payload = self.register("session@example.com")
        token = str(payload["access_token"])

        me = self.client.get("/api/auth/me", headers=auth(token))
        login = self.client.post(
            "/api/auth/login", json={"email": "session@example.com", "password": PASSWORD}
        )

        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["email"], "session@example.com")
        self.assertEqual(login.status_code, 200)

    def test_duplicate_registration_is_rejected(self) -> None:
        self.register("duplicate@example.com")
        response = self.client.post(
            "/api/auth/register", json={"email": "duplicate@example.com", "password": PASSWORD}
        )

        self.assertEqual(response.status_code, 409)

    def test_failed_login_is_audited(self) -> None:
        self.register("audited@example.com")
        self.client.post(
            "/api/auth/login", json={"email": "audited@example.com", "password": "wrong-password"}
        )

        with SessionLocal() as db:
            event = (
                db.query(AuditEvent)
                .filter(AuditEvent.action == "auth.login", AuditEvent.outcome == "denied")
                .first()
            )
        self.assertIsNotNone(event)
        self.assertIsNone(event.actor_user_id)

    def test_system_health_reports_database_and_schema(self) -> None:
        response = self.client.get("/api/system/health")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        # The scheduler has never run in a fresh database, so a required component
        # is unknown and the system is honestly degraded rather than "ok".
        self.assertEqual(body["status"], "degraded")
        self.assertEqual(body["schema_revision"], support.head_revision())
        self.assertFalse(body["execution"]["live_trading_enabled"])
        self.assertFalse(body["execution"]["mother_brain_routes_orders"])
        self.assertEqual(body["execution"]["order_gateway"], "simulated_only")
        database = next(item for item in body["components"] if item["name"] == "database")
        self.assertEqual(database["status"], "ok")
        scheduler = next(item for item in body["components"] if item["name"] == "research:scheduler")
        self.assertEqual(scheduler["status"], "unknown")
        self.assertTrue(scheduler["required"])
        unimplemented = next(item for item in body["components"] if item["name"] == "integration:binance")
        self.assertEqual(unimplemented["status"], "unavailable")
        self.assertFalse(unimplemented["required"])
        coinbase = next(item for item in body["components"] if item["name"] == "integration:coinbase")
        self.assertEqual(coinbase["status"], "ok")
        self.assertIn("Probe to verify", coinbase["detail"])
        self.assertNotIn("connected", coinbase["detail"].lower())

    def test_llm_status_is_honest_when_nothing_is_configured(self) -> None:
        self.assertEqual(self.client.get("/api/system/llm").status_code, 401)
        token = str(self.register("llm@example.com")["access_token"])
        response = self.client.get("/api/system/llm", headers=auth(token))
        self.assertEqual(response.status_code, 200)
        body = response.json()
        if body["configured"]:
            # A deployment may configure providers; then availability must still be
            # evidence-based, so nothing may be listed as available without a call.
            self.assertEqual(body["ledger"]["calls"], 0)
            self.assertEqual(body["available_models"], [])
        else:
            self.assertEqual(body["providers"], [])
            self.assertIn("never by a key being present", body["note"])

    def test_integrations_require_authentication(self) -> None:
        self.assertEqual(self.client.get("/api/system/integrations").status_code, 401)

    def test_integrations_list_is_honest(self) -> None:
        token = str(self.register("integrations@example.com")["access_token"])
        response = self.client.get("/api/system/integrations", headers=auth(token))

        self.assertEqual(response.status_code, 200)
        providers = {item["provider"]: item for item in response.json()}
        self.assertEqual(providers["deriv"]["capabilities"]["market_discovery"], "implemented")
        # Binance refuses this host (HTTP 451), so its connection is unverified and it is
        # marked unreachable; a venue that answered is tested but still cannot send an order.
        self.assertEqual(providers["binance"]["capabilities"]["connection"], "unverified")
        self.assertFalse(providers["binance"]["reachable"])
        self.assertEqual(providers["okx"]["capabilities"]["connection"], "tested")
        self.assertEqual(providers["okx"]["capabilities"]["order_execution"], "unavailable")
        self.assertEqual(providers["ultron_mcp"]["capabilities"]["job_execution"], "unavailable")

    def test_provider_facts_are_authenticated_and_sourced(self) -> None:
        self.assertEqual(self.client.get("/api/system/provider-facts").status_code, 401)
        token = str(self.register("facts@example.com")["access_token"])
        response = self.client.get("/api/system/provider-facts", headers=auth(token))

        self.assertEqual(response.status_code, 200)
        body = response.json()
        providers = {item["provider"]: item for item in body["providers"]}
        self.assertEqual(providers["coinbase"]["instruments"][0]["tick_size"], "0.01")
        self.assertEqual(providers["kraken"]["fees"][0]["taker"], "0.01")
        self.assertEqual(providers["binance"]["access_status"], "restricted")
        self.assertEqual(providers["binance"]["instruments"], [])
        for provider in body["providers"]:
            for spec in provider["instruments"]:
                self.assertTrue(spec["source_url"].startswith("https://"))
                self.assertTrue(spec["checked_at"])
        self.assertEqual(body["summary"]["providers"], len(body["providers"]))

    def test_architecture_reports_seven_divisions(self) -> None:
        token = str(self.register("architecture@example.com")["access_token"])
        response = self.client.get("/api/system/architecture", headers=auth(token))

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(len(body["divisions"]), 7)
        states = {division["division"]: division["state"] for division in body["divisions"]}
        self.assertEqual(states["deriv"], "implemented")
        self.assertEqual(states["crypto"], "implemented")
        self.assertEqual(states["forex"], "unavailable")
        crypto = next(item for item in body["divisions"] if item["division"] == "crypto")
        self.assertFalse(crypto["execution_available"])

    def test_architecture_limitations_are_derived_not_hand_written(self) -> None:
        token = str(self.register("limitations@example.com")["access_token"])
        body = self.client.get("/api/system/architecture", headers=auth(token)).json()
        limitations = " ".join(body["limitations"])

        divisions = {item["division"]: item for item in body["divisions"]}
        with_data = sorted(name for name, item in divisions.items() if item["registered"])
        with_execution = sorted(name for name, item in divisions.items() if item["execution_available"])
        without = sorted(name for name, item in divisions.items() if not item["registered"])

        self.assertIn(f"Market data adapters are registered for: {', '.join(with_data)}", limitations)
        self.assertIn(f"Execution adapters are registered for: {', '.join(with_execution)}", limitations)
        self.assertIn(f"Divisions without a data adapter: {', '.join(without)}", limitations)
        # The stale claim that only Deriv has adapters must not come back.
        self.assertNotIn("Only the Deriv division has market data", limitations)
        self.assertNotIn("Six market divisions are declared boundaries", limitations)
        self.assertNotIn("Four risk scenarios stay blocked", limitations)

    def test_trader_cannot_read_audit_events(self) -> None:
        token = str(self.register("trader-audit@example.com")["access_token"])
        response = self.client.get("/api/system/audit-events", headers=auth(token))

        self.assertEqual(response.status_code, 403)

    def test_admin_can_read_audit_events(self) -> None:
        payload = self.register("admin-audit@example.com")
        self.promote("admin-audit@example.com", "admin")
        response = self.client.get("/api/system/audit-events", headers=auth(str(payload["access_token"])))

        self.assertEqual(response.status_code, 200)
        self.assertGreater(len(response.json()), 0)

    def test_trader_cannot_probe_integrations(self) -> None:
        token = str(self.register("trader-probe@example.com")["access_token"])
        response = self.client.post("/api/system/integrations/binance/probe", headers=auth(token))

        self.assertEqual(response.status_code, 403)

    def test_unimplemented_integration_probe_is_refused(self) -> None:
        payload = self.register("admin-probe@example.com")
        self.promote("admin-probe@example.com", "admin")
        response = self.client.post(
            "/api/system/integrations/binance/probe", headers=auth(str(payload["access_token"]))
        )

        self.assertEqual(response.status_code, 409)

    def test_unknown_integration_probe_is_404(self) -> None:
        payload = self.register("admin-unknown@example.com")
        self.promote("admin-unknown@example.com", "admin")
        response = self.client.post(
            "/api/system/integrations/unknown/probe", headers=auth(str(payload["access_token"]))
        )

        self.assertEqual(response.status_code, 404)

    def evaluation_payload(self, **overrides: object) -> dict[str, object]:
        payload: dict[str, object] = {
            "symbol": "R_100",
            "division": "deriv",
            "data": {"usable": True, "reason": "fresh", "freshness_seconds": 1.0},
            "intelligence": {"regime": "trending", "confidence": 0.8},
            "strategy": {"key": "s1", "direction": "long", "size": 1, "confidence": 0.8},
            "risk": {"equity": 1000, "proposed_size": 1, "market_open": True},
            "policy": {"environment": "demo"},
        }
        payload.update(overrides)
        return payload

    def test_mother_brain_approves_but_never_routes_in_phase_1(self) -> None:
        token = str(self.register("brain@example.com")["access_token"])
        response = self.client.post(
            "/api/system/mother-brain/evaluate",
            headers=auth(token),
            json=self.evaluation_payload(),
        )

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        # Risk approves the intent, but no gateway exists, so the platform waits.
        self.assertEqual(body["command"], "WAIT")
        self.assertFalse(body["execution_permitted"])
        self.assertTrue(body["advisory_only"])
        self.assertEqual(body["context_source"], "caller_supplied_advisory")
        self.assertEqual(body["risk_authority"], "mother_brain_process_singleton")
        stages = {stage["stage"]: stage["passed"] for stage in body["stages"]}
        self.assertTrue(stages["hard_risk"])
        self.assertFalse(stages["execution"])
        self.assertIn("gateway", body["reason"].lower())

    def test_mother_brain_uses_persisted_news_as_a_non_authorising_hold(self) -> None:
        from datetime import UTC, datetime, timedelta

        from app.news import store as news_store
        from app.news.contracts import ConfirmationStatus, RawItem, SourceTier
        from app.news.pipeline import EventPipeline

        token = str(self.register("brain-news@example.com")["access_token"])
        now = datetime.now(UTC)
        event = RawItem(
            source="test.official",
            headline="Federal Reserve announces emergency interest rate cut",
            published_at=now,
            event_at=now + timedelta(minutes=5),
            retrieved_at=now,
            tier=SourceTier.OFFICIAL,
            confirmation=ConfirmationStatus.OFFICIAL,
            divisions=("forex",),
            symbols=("EURUSD",),
        )
        record = EventPipeline().ingest(event, now=now).record
        with SessionLocal() as db:
            news_store.record_event(db, record)
            db.commit()

        response = self.client.post(
            "/api/system/mother-brain/evaluate",
            headers=auth(token),
            json=self.evaluation_payload(symbol="EURUSD", division="forex"),
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        stages = {stage["stage"]: stage for stage in body["stages"]}
        self.assertIn("news", stages)
        self.assertFalse(stages["news"]["passed"])
        self.assertEqual(body["command"], "WAIT")
        self.assertFalse(body["execution_permitted"])
        self.assertIn("Event intelligence holds", body["reason"])

    def test_mother_brain_decision_trace_is_durable_and_owner_scoped(self) -> None:
        owner_token = str(self.register("brain-trace-owner@example.com")["access_token"])
        response = self.client.post(
            "/api/system/mother-brain/evaluate",
            headers=auth(owner_token),
            json=self.evaluation_payload(),
        )
        self.assertEqual(response.status_code, 200, response.text)
        correlation_id = response.json()["correlation_id"]
        self.assertEqual(len(correlation_id), 32)
        with SessionLocal() as db:
            risk_record = db.query(RiskAssessment).order_by(RiskAssessment.id.desc()).first()
            self.assertIsNotNone(risk_record)
            self.assertEqual(risk_record.inputs["correlation_id"], correlation_id)

        trace = self.client.get(
            f"/api/system/mother-brain/traces/{correlation_id}",
            headers=auth(owner_token),
        )
        self.assertEqual(trace.status_code, 200, trace.text)
        self.assertEqual(trace.json()["correlation_id"], correlation_id)
        self.assertEqual(trace.json()["symbol"], "R_100")
        self.assertEqual(trace.json()["decision"]["command"], "WAIT")

        other_token = str(self.register("brain-trace-other@example.com")["access_token"])
        foreign = self.client.get(
            f"/api/system/mother-brain/traces/{correlation_id}",
            headers=auth(other_token),
        )
        self.assertEqual(foreign.status_code, 404, foreign.text)

    def test_mother_brain_trace_rejects_malformed_correlation_id(self) -> None:
        token = str(self.register("brain-trace-invalid@example.com")["access_token"])
        response = self.client.get(
            "/api/system/mother-brain/traces/not-a-trace",
            headers=auth(token),
        )
        self.assertEqual(response.status_code, 422, response.text)

    def test_request_policy_cannot_weaken_the_process_risk_guardian(self) -> None:
        token = str(self.register("brain-policy-boundary@example.com")["access_token"])
        response = self.client.post(
            "/api/system/mother-brain/evaluate",
            headers=auth(token),
            json=self.evaluation_payload(
                risk={"equity": 1000, "proposed_size": 100},
                policy={"environment": "demo", "max_position_size_pct": 100},
            ),
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["command"], "REDUCE")
        self.assertEqual(body["risk_verdict"], "reduce")
        self.assertTrue(body["advisory_only"])
        self.assertFalse(body["execution_permitted"])

    def test_mother_brain_emergency_mode_on_kill_switch(self) -> None:
        token = str(self.register("brain-kill@example.com")["access_token"])
        response = self.client.post(
            "/api/system/mother-brain/evaluate",
            headers=auth(token),
            json=self.evaluation_payload(risk={"equity": 1000, "proposed_size": 1, "kill_switch": True}),
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["command"], "EMERGENCY_MODE")
        self.assertFalse(response.json()["execution_permitted"])

    def test_mother_brain_never_permits_live_execution_by_default(self) -> None:
        token = str(self.register("brain-live@example.com")["access_token"])
        response = self.client.post(
            "/api/system/mother-brain/evaluate",
            headers=auth(token),
            json=self.evaluation_payload(policy={"environment": "live"}),
        )

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["command"], "WAIT")
        self.assertFalse(body["execution_permitted"])

    def test_live_trade_is_blocked_while_disabled(self) -> None:
        payload = self.register("live-guard@example.com")
        token = str(payload["access_token"])
        user_id = int(payload["user"]["id"])  # type: ignore[index]
        with SessionLocal() as db:
            db.add(
                TradingAccount(
                    user_id=user_id,
                    account_type="live",
                    login_id="CR000000",
                    currency="USD",
                    encrypted_token=encrypt_token("fake-token"),
                )
            )
            db.commit()

        response = self.client.post(
            "/api/trades",
            headers=auth(token),
            json={
                "symbol": "R_100",
                "contract_type": "CALL",
                "stake": 1,
                "duration": 5,
                "duration_unit": "t",
                "acknowledge_live_risk": True,
            },
        )

        self.assertEqual(response.status_code, 403)
        self.assertIn("Live trading is disabled", response.json()["detail"])


if __name__ == "__main__":
    unittest.main()


class ProbeTruthTests(unittest.TestCase):
    """A probe must record what actually happened and gate the research queue."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)

    def setUp(self) -> None:
        support.fresh_database()

    def admin_token(self) -> str:
        response = self.client.post(
            "/api/auth/register", json={"email": "probe-admin@example.com", "password": PASSWORD}
        )
        token = str(response.json()["access_token"])
        with SessionLocal() as db:
            user = db.query(User).filter(User.email == "probe-admin@example.com").one()
            assign_role(db, user.id, "admin")
            db.commit()
        return token

    def test_deriv_probe_is_supported_and_records_a_real_failure(self) -> None:
        from unittest.mock import patch

        from app.config import settings
        from app.integrations import connectivity
        from app.models import Incident

        token = self.admin_token()
        with patch.object(settings, "deriv_ws_url", "ws://127.0.0.1:1/websockets/v3"):
            response = self.client.post("/api/system/integrations/deriv/probe", headers=auth(token))

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["state"], "disconnected")
        self.assertTrue(body["last_error"])

        with SessionLocal() as db:
            observed = connectivity.latest(db, "deriv")
            assert observed is not None
            self.assertEqual(observed.state, "disconnected")
            self.assertIn("Could not reach", observed.error or "")
            incident = db.query(Incident).filter(Incident.key == "provider:deriv:unreachable").one()
            self.assertEqual(incident.status, "open")
            self.assertEqual(incident.detail["error"], observed.error)


class ProbeEvidenceTests(unittest.TestCase):
    """A stored probe must carry enough evidence to be audited later."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)

    def setUp(self) -> None:
        support.fresh_database()

    def admin_token(self) -> str:
        response = self.client.post(
            "/api/auth/register", json={"email": "evidence-admin@example.com", "password": PASSWORD}
        )
        token = str(response.json()["access_token"])
        with SessionLocal() as db:
            user = db.query(User).filter(User.email == "evidence-admin@example.com").one()
            assign_role(db, user.id, "admin")
            db.commit()
        return token

    def test_probe_response_and_record_share_one_correlation_id(self) -> None:
        from unittest.mock import patch

        from app.config import settings
        from app.models import SystemHealthSnapshot

        token = self.admin_token()
        with patch.object(settings, "deriv_ws_url", "ws://127.0.0.1:1/websockets/v3"):
            response = self.client.post("/api/system/integrations/deriv/probe", headers=auth(token))

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        correlation_id = body["detail"]["correlation_id"]
        self.assertEqual(len(correlation_id), 32)

        with SessionLocal() as db:
            row = (
                db.query(SystemHealthSnapshot)
                .filter(SystemHealthSnapshot.component == "integration:deriv")
                .order_by(SystemHealthSnapshot.id.desc())
                .first()
            )
        assert row is not None
        detail = row.detail
        self.assertEqual(detail["correlation_id"], correlation_id)
        self.assertEqual(detail["probe_version"], "probe.v1")
        self.assertEqual(detail["endpoint"], "ws://127.0.0.1:1/websockets/v3")
        self.assertIsInstance(detail["latency_ms"], float)
        self.assertFalse(detail["authenticated"])
        self.assertEqual(detail["source"], "system.probe")
        # One probe is one observation: the failure must not be recorded twice.
        with SessionLocal() as db:
            count = (
                db.query(SystemHealthSnapshot)
                .filter(SystemHealthSnapshot.component == "integration:deriv")
                .count()
            )
        self.assertEqual(count, 1)

    def test_each_probe_gets_its_own_correlation_id(self) -> None:
        from unittest.mock import patch

        from app.config import settings

        token = self.admin_token()
        ids = []
        with patch.object(settings, "deriv_ws_url", "ws://127.0.0.1:1/websockets/v3"):
            for _ in range(2):
                response = self.client.post("/api/system/integrations/deriv/probe", headers=auth(token))
                ids.append(response.json()["detail"]["correlation_id"])
        self.assertNotEqual(ids[0], ids[1])
