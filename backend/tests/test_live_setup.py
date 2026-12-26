"""Live-trading readiness: the checks an operator needs before real money can move."""

from decimal import Decimal

from app.live_setup import BLOCK, PASS, WARN, activation_checks, build_readiness, environment_checks


def _status(checks, check_id):
    return next(check.status for check in checks if check.id == check_id)


def test_environment_checks_reflect_settings():
    checks = environment_checks()
    assert _status(checks, "halt") == PASS
    assert _status(checks, "caps") == PASS
    assert _status(checks, "encryption") == PASS
    assert _status(checks, "deriv_app") == PASS
    assert {check.id for check in checks} >= {"store", "tls"}


def test_activation_blocks_when_no_live_account_exists():
    checks = activation_checks(
        account_type=None,
        live_execution_enabled=True,
        daily_profit_target=Decimal("5"),
        daily_loss_limit=Decimal("5"),
        stored_ticks=500,
        stored_symbols=3,
    )
    assert _status(checks, "account") == BLOCK

    demo_checks = activation_checks(
        account_type="demo",
        live_execution_enabled=True,
        daily_profit_target=Decimal("5"),
        daily_loss_limit=Decimal("5"),
        stored_ticks=500,
        stored_symbols=3,
    )
    assert _status(demo_checks, "account") == BLOCK
    assert "demo account" in next(c.detail for c in demo_checks if c.id == "account")


def test_activation_blocks_without_toggle_or_goals():
    checks = activation_checks(
        account_type="live",
        live_execution_enabled=False,
        daily_profit_target=Decimal("5"),
        daily_loss_limit=None,
        stored_ticks=500,
        stored_symbols=3,
    )
    assert _status(checks, "live_toggle") == BLOCK
    assert _status(checks, "goals") == BLOCK
    assert _status(checks, "account") == PASS


def test_thin_history_is_a_warning_not_a_block():
    checks = activation_checks(
        account_type="live",
        live_execution_enabled=True,
        daily_profit_target=Decimal("5"),
        daily_loss_limit=Decimal("5"),
        stored_ticks=0,
        stored_symbols=0,
    )
    assert _status(checks, "history") == WARN

    ready = build_readiness(
        account_type="live",
        live_execution_enabled=True,
        daily_profit_target=Decimal("5"),
        daily_loss_limit=Decimal("5"),
        stored_ticks=0,
        stored_symbols=0,
    )
    assert ready.ready is True


def test_readiness_is_false_until_every_blocking_check_passes():
    blocked = build_readiness(
        account_type="demo",
        live_execution_enabled=False,
        daily_profit_target=None,
        daily_loss_limit=None,
        stored_ticks=10,
        stored_symbols=1,
    )
    assert blocked.ready is False
    blocking = {check.id for check in blocked.checks if check.status == BLOCK}
    assert {"account", "live_toggle", "goals"} <= blocking


def test_endpoint_reports_demo_user_as_not_ready(client):
    from tests.test_api import register

    account = register(client)
    response = client.get("/api/system/live-readiness", headers=account["headers"])
    assert response.status_code == 200
    body = response.json()
    assert body["ready"] is False
    statuses = {check["id"]: check["status"] for check in body["checks"]}
    assert statuses["account"] == "block"
    assert statuses["live_toggle"] == "block"
    assert statuses["caps"] == "pass"
