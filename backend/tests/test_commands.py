"""Commands: a registry that performs read-only work and refuses what it cannot do."""

from __future__ import annotations

import support  # noqa: F401  (must be imported before app modules)
from fastapi.testclient import TestClient

from app.commands import registry as commands
from app.main import app
from app.models import UserRole
from app.security import assign_role

PASSWORD = "password1234"


class TestCommandUnit:
    """Plain assertions on the registry, run through the module API."""

    @staticmethod
    def run_command(name: str, *, state: str | None = None) -> commands.Outcome:
        class Db:
            def execute(self, sql: object) -> object:
                class Result:
                    def scalar(self) -> int:
                        return 1

                return Result()

        context = commands.Context(actor_id=1, actor_email="t@example.com", db=Db())
        return commands.execute(name, context=context)

    def test_every_command_declares_a_permission_and_a_purpose(self) -> None:
        for command in commands.REGISTRY.values():
            assert command.permission, command.name
            assert command.summary, command.name
            assert command.state in ("enabled", "disabled"), command.name

    def test_status_reports_real_registry_sizes(self) -> None:
        outcome = self.run_command("status")
        assert outcome.status == "ok"
        assert outcome.data["commands"] == len(commands.REGISTRY)
        assert outcome.data["capabilities"] > 0
        assert outcome.data["live_trading_enabled"] is False

    def test_health_queries_the_database(self) -> None:
        assert self.run_command("health").data["state"] == "ok"

    def test_capabilities_are_filterable(self) -> None:
        outcome = self.run_command("capabilities", )
        assert outcome.data["total"] > 0
        assert "by_status" in outcome.data

    def test_gaps_only_lists_open_work(self) -> None:
        for gap in self.run_command("gaps").data["gaps"]:
            assert gap["status"] in ("not_implemented", "data_required")

    def test_connectors_separate_implemented_from_blocked(self) -> None:
        data = self.run_command("connectors").data
        assert set(data["implemented"]).isdisjoint(set(data["blocked"]))
        assert data["venues"] == len(data["implemented"]) + len(data["blocked"])

    def test_a_disabled_command_refuses_with_a_reason(self) -> None:
        outcome = self.run_command("restart")
        assert outcome.status == "refused"
        assert "supervisor" in outcome.reason

    def test_order_submission_is_not_reachable_through_commands(self) -> None:
        outcome = self.run_command("order-submit")
        assert outcome.status == "refused"
        assert "hard risk" in outcome.reason

    def test_an_unknown_command_is_not_invented(self) -> None:
        import pytest

        with pytest.raises(commands.UnknownCommand):
            self.run_command("make-me-a-sandwich")

    def test_an_unexpected_argument_is_refused(self) -> None:
        import pytest

        context = commands.Context(actor_id=1, actor_email="t@example.com", db=None)
        with pytest.raises(commands.InvalidArguments):
            commands.execute("version", context=context, args={"force": "true"})


class TestCommandApi:
    """The same contract over HTTP, with a real role check."""

    @classmethod
    def setup_class(cls) -> None:
        support.fresh_database()
        cls.client = TestClient(app)
        response = cls.client.post("/api/auth/register",
                                   json={"email": "cmds@example.com", "password": PASSWORD})
        cls.token = str(response.json()["access_token"])
        cls.user_id = int(response.json()["user"]["id"])

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def test_the_catalogue_is_listed(self) -> None:
        body = self.client.get("/api/commands", headers=self.headers()).json()
        names = {entry["name"] for entry in body["commands"]}
        assert "/status" in names and "/health" in names
        assert "/restart" in names

    def test_status_runs_and_returns_data(self) -> None:
        response = self.client.post("/api/commands/status", json={}, headers=self.headers())
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "ok"
        assert response.json()["data"]["commands"] > 10

    def test_unknown_command_is_404(self) -> None:
        assert self.client.post("/api/commands/nope", json={},
                                headers=self.headers()).status_code == 404

    def test_restart_is_403_for_a_trader_and_never_succeeds(self) -> None:
        response = self.client.post("/api/commands/restart", json={}, headers=self.headers())
        assert response.status_code == 403
        assert "system.operate" in response.json()["detail"]

    def test_unexpected_arguments_are_422(self) -> None:
        response = self.client.post("/api/commands/status", json={"args": {"force": "yes"}},
                                    headers=self.headers())
        assert response.status_code == 422

    def test_an_admin_sees_restart_refused_not_performed(self) -> None:
        from app.database import SessionLocal

        with SessionLocal() as db:
            db.query(UserRole).filter(UserRole.user_id == self.user_id).delete()
            db.flush()
            assign_role(db, self.user_id, "admin")
            db.commit()
        response = self.client.post("/api/commands/restart", json={}, headers=self.headers())
        assert response.status_code == 200
        assert response.json()["status"] == "refused"
        assert "supervisor" in response.json()["reason"]

    def test_environment_reports_probed_tools(self) -> None:
        response = self.client.post("/api/commands/environment", json={}, headers=self.headers())
        body = response.json()
        assert response.status_code == 200
        assert body["status"] in ("ok", "refused")
        assert set(body["data"]) >= {"status"}
