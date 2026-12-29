"""Phase 8 intelligence layer: performance metrics, detectors, incident diagnosis."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app import detection, diagnosis, performance
from app.database import SessionLocal
from app.models import OrderAudit, TickSample, Trade, User
from tests.test_api import register


def outcome(profit: str, stake: str = "10", at: float = 0.0) -> performance.Outcome:
    return performance.Outcome(profit=Decimal(profit), stake=Decimal(stake), at=at)


# ---------------------------------------------------------------- performance


def test_high_win_rate_with_bad_payoff_scores_below_a_balanced_edge():
    accurate = [outcome("1", at=float(index)) for index in range(36)] + [
        outcome("-12", at=float(100 + index)) for index in range(4)
    ]
    asymmetric = [outcome("30", at=float(index)) for index in range(20)] + [
        outcome("-10", at=float(100 + index)) for index in range(20)
    ]

    accurate_report = performance.metrics(accurate, min_sample=30)
    asymmetric_report = performance.metrics(asymmetric, min_sample=30)

    assert accurate_report["win_rate"] > asymmetric_report["win_rate"]
    assert accurate_report["net"] == "-12", "36 tiny wins do not pay for four 12-unit losses"
    assert asymmetric_report["net"] == "400"
    assert asymmetric_report["quality_score"] > accurate_report["quality_score"], (
        "a 90% win rate with a 1:12 payoff must not outrank a proven 3:1 edge"
    )


def test_small_samples_refuse_to_issue_ratios_or_a_score():
    report = performance.metrics([outcome("5", at=1.0), outcome("-5", at=2.0)], min_sample=30)
    assert report["insufficient_data"] is True
    assert report["sharpe"] is None
    assert report["quality_score"] is None
    assert "required before a score is issued" in report["quality_notes"][0]


def test_a_sample_with_no_losses_is_flagged_rather_than_rewarded():
    report = performance.metrics([outcome("2", at=float(index)) for index in range(40)], min_sample=30)
    assert report["profit_factor"] is None
    assert report["no_losses"] is True
    assert any("halved" in note for note in report["quality_notes"])


def test_drawdown_and_consecutive_losses_are_computed_from_the_equity_curve():
    profits = ["10", "-5", "-5", "-5", "20", "-10"]
    report = performance.metrics([outcome(value, at=float(i)) for i, value in enumerate(profits)])
    assert report["max_drawdown"] == "15", "peak 10 -> trough -5 is a 15 drawdown"
    assert report["max_consecutive_losses"] == 3
    assert report["net"] == "5"


def test_empty_history_is_an_explicit_zero_state():
    report = performance.metrics([])
    assert report["trades"] == 0
    assert report["insufficient_data"] is True
    assert report["win_rate"] is None


# ---------------------------------------------------------------- detectors


def series(values: list[float], start: int = 1_700_000_000, step: int = 1) -> list[tuple[int, float]]:
    return [(start + index * step, value) for index, value in enumerate(values)]


def test_no_ticks_is_data_required_not_ok():
    findings = detection.data_quality([])
    assert findings[0].severity == detection.DATA_REQUIRED
    assert "no ticks stored" in findings[0].evidence["reason"]


def test_duplicate_out_of_order_and_gaps_are_all_named():
    ticks = [(100, 1.0), (101, 1.1), (101, 1.1), (103, 1.2), (102, 1.15), (900, 1.3)]
    findings = {item.subject: item for item in detection.data_quality(ticks, max_gap_seconds=120)}
    assert findings["duplicate_ticks"].evidence["duplicates"] == 1
    assert findings["out_of_order_ticks"].severity == detection.SEVERE
    assert findings["gaps"].evidence["largest_gap_seconds"] == 798


def test_volatility_expansion_is_detected_against_its_own_baseline():
    calm = [100 + (index % 2) * 0.01 for index in range(120)]
    shock = [100 + (index % 2) * 2.0 for index in range(20)]
    findings = detection.volatility_regime(series(calm + shock))
    assert findings[0].subject == "expansion"
    assert findings[0].severity == detection.WARNING
    assert findings[0].evidence["ratio"] > 1.5


def test_a_short_series_never_claims_a_volatility_regime():
    findings = detection.volatility_regime(series([100, 101, 102]))
    assert findings[0].severity == detection.DATA_REQUIRED


def test_break_of_structure_is_reported_with_the_level_that_broke():
    prices = [100, 101, 102, 101, 100, 101, 103, 102, 101, 102, 104, 103, 105]
    findings = {item.subject: item for item in detection.structure(series(prices))}
    assert "bos" in findings
    broken = findings["bos"].evidence["broken_swing_high"]
    assert findings["bos"].evidence["price"] > broken


def test_conflicting_swings_are_reported_as_mixed_not_as_a_trend():
    # Higher highs with lower lows: an expanding range, which is neither an uptrend nor a downtrend.
    prices = [100, 105, 98, 108, 95, 110, 92, 112, 90, 114]
    trend = next(
        item for item in detection.structure(series(prices), swing=1) if item.subject == "trend"
    )
    assert trend.evidence["trend"] == "mixed"
    assert trend.confidence == 0.4


def test_grouping_keeps_the_worst_finding_per_subject():
    findings = [
        detection.Finding("data_quality", "gaps", detection.INFO, 0.5, {}, ""),
        detection.Finding("data_quality", "gaps", detection.SEVERE, 0.9, {}, ""),
        detection.Finding("data_quality", "gaps", detection.WARNING, 0.7, {}, ""),
    ]
    grouped = detection.group(findings)
    assert len(grouped) == 1
    assert grouped[0]["severity"] == detection.SEVERE
    assert detection.worst_severity(grouped) == detection.SEVERE


def test_anomaly_needs_dispersion_before_it_speaks():
    flat = detection.anomaly(series([100] * 60))
    assert flat[0].severity == detection.DATA_REQUIRED
    jumpy = detection.anomaly(series([100 + (index % 2) * 0.1 for index in range(59)] + [120]))
    assert jumpy[0].subject == "price"
    assert jumpy[0].severity == detection.WARNING


# ---------------------------------------------------------------- diagnosis


def audit(**overrides) -> OrderAudit:
    values = {
        "user_id": 1,
        "trade_id": None,
        "source": "agent",
        "account_type": "demo",
        "symbol": "R_100",
        "contract_type": "CALL",
        "stake": Decimal("10"),
        "currency": "USD",
        "outcome": "rejected",
        "reason": "HTTP 401: unauthorized",
        "venue_order_id": None,
        "created_at": datetime.now(timezone.utc) - timedelta(hours=1),
    }
    values.update(overrides)
    return OrderAudit(**values)


def test_an_expired_key_is_an_authentication_incident():
    incident = diagnosis.classify_audit(audit())
    assert incident.cause == diagnosis.AUTHENTICATION_FAILURE
    assert incident.severity == "severe"
    assert incident.impact == Decimal("10")


def test_an_unknown_venue_order_is_never_classified_as_a_retry_candidate():
    incident = diagnosis.classify_audit(
        audit(outcome="submitted", reason="awaiting venue", venue_order_id="abc-1")
    )
    assert incident.cause == diagnosis.UNKNOWN_ORDER_STATUS
    assert "never be retried" in incident.recommendation


def test_a_record_that_explains_nothing_stays_unclassified():
    incident = diagnosis.classify_audit(audit(outcome="blocked", reason="risk gate"))
    assert incident.cause == diagnosis.UNCLASSIFIED
    assert "missing" in incident.evidence


def test_a_filled_order_raises_no_incident():
    assert diagnosis.classify_audit(audit(outcome="filled", reason="ok")) is None


def test_young_orders_are_left_alone_until_the_settle_window_passes():
    fresh = audit(created_at=datetime.now(timezone.utc))
    assert diagnosis.diagnose(audits=[fresh], stale_minutes=15) == []


def test_identical_causes_are_counted_as_recurring_with_a_combined_impact():
    rows = [
        audit(reason="HTTP 401: unauthorized"),
        audit(reason="HTTP 401: unauthorized"),
        audit(reason="HTTP 401: unauthorized"),
    ]
    found = diagnosis.diagnose(audits=rows)
    assert len(found) == 1
    assert found[0]["recurring"] == 3
    assert found[0]["impact"] == "30"
    assert diagnosis.summarise(found)["severe"] == 1


def test_severe_incidents_are_ordered_first():
    rows = [
        audit(outcome="rejected", reason="HTTP 400: bad stake"),
        audit(outcome="submitted", reason="awaiting", venue_order_id="x-1"),
    ]
    found = diagnosis.diagnose(audits=rows)
    assert found[0]["severity"] == "severe"


# ---------------------------------------------------------------- endpoints


def seed_user(client) -> tuple[dict, int]:
    account = register(client)
    with SessionLocal() as db:
        user_id = db.query(User).filter(User.email == account["email"]).one().id
    return account, user_id


def test_performance_endpoint_reports_the_users_own_settled_trades(client):
    account, user_id = seed_user(client)
    with SessionLocal() as db:
        for index in range(32):
            db.add(
                Trade(
                    user_id=user_id,
                    symbol="R_100",
                    contract_type="CALL",
                    stake=Decimal("10"),
                    currency="USD",
                    duration=5,
                    duration_unit="t",
                    status="settled",
                    profit=Decimal("2") if index % 3 else Decimal("-10"),
                    created_at=datetime.now(timezone.utc) - timedelta(minutes=32 - index),
                )
            )
        db.commit()

    response = client.get("/api/intelligence/performance", headers=account["headers"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["trades"] == 32
    assert body["insufficient_data"] is False
    assert Decimal(body["net"]) == Decimal("2") * 21 - Decimal("10") * 11


def test_detectors_endpoint_uses_stored_ticks(client):
    account, _ = seed_user(client)
    with SessionLocal() as db:
        for index in range(200):
            db.add(TickSample(symbol="R_25", epoch=1_700_000_000 + index, quote=100 + (index % 5) * 0.1))
        db.commit()

    response = client.get("/api/intelligence/detectors/R_25", headers=account["headers"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ticks"] == 200
    assert body["findings"], "a healthy series still reports its data-quality finding"
    assert body["worst_severity"] in {"ok", "info", "warning", "severe", "data_required"}


def test_incidents_endpoint_is_scoped_to_the_caller(client):
    account, user_id = seed_user(client)
    other_account, other_id = seed_user(client)
    with SessionLocal() as db:
        db.add(audit(user_id=user_id, reason="HTTP 401: unauthorized"))
        db.add(audit(user_id=other_id, reason="HTTP 401: unauthorized"))
        db.commit()

    response = client.get("/api/intelligence/incidents", headers=account["headers"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["summary"]["total"] == 1
    assert body["incidents"][0]["cause"] == diagnosis.AUTHENTICATION_FAILURE


def test_incident_detail_refuses_another_users_record(client):
    account, _ = seed_user(client)
    _, other_id = seed_user(client)
    with SessionLocal() as db:
        row = audit(user_id=other_id)
        db.add(row)
        db.commit()
        audit_id = row.id

    response = client.get(f"/api/intelligence/incidents/{audit_id}", headers=account["headers"])
    assert response.status_code == 404
