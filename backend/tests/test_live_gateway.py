"""The one authoritative live execution path: ownership, cap, idempotency, submission states."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

import support  # noqa: F401  (must be imported before app modules)

from app.database import SessionLocal
from app.execution import live_gateway
from app.execution.live_gateway import (
    GatewayRefusal,
    LiveOrderRequest,
    Refusal,
    reconcile,
    reserve_slot,
    submit,
)
from app.models import Order, TradingAccount, User
from app.venue_http import SubmissionState, VenueHttpError

NOW = datetime(2026, 12, 26, 10, 30, tzinfo=UTC)


class FakeAdapter:
    name = "fake"

    def __init__(
        self,
        *,
        error: VenueHttpError | None = None,
        order_state: dict | None = None,
        unresolved: bool = False,
    ) -> None:
        self.calls: list[dict] = []
        self.error = error
        self.order_state = order_state
        if unresolved:
            self.error = VenueHttpError(
                "timed out after send", status=None, submission_state=SubmissionState.SUBMISSION_UNKNOWN
            )

    def submit(self, order: dict) -> dict:
        self.calls.append(order)
        if self.error is not None:
            raise self.error
        return {"order_id": "venue-1", "status": "new"}

    def get_order(self, client_order_id: str) -> dict | None:
        return self.order_state


@pytest.fixture()
def db():
    support.fresh_database()
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def make_user(db, email: str) -> User:
    user = User(email=email, password_hash="x" * 20)
    db.add(user)
    db.flush()
    account = TradingAccount(
        user_id=user.id,
        account_type="demo",
        login_id=f"login-{user.id}",
        currency="USD",
        encrypted_token="enc",
    )
    db.add(account)
    db.flush()
    # The slot reservation commits on its own connection, so the owner must exist for it.
    db.commit()
    return user


def account_of(db, user: User) -> int:
    account = db.query(TradingAccount).filter(TradingAccount.user_id == user.id).one()
    return int(account.id)


def request(db, user: User, **overrides) -> LiveOrderRequest:
    values = {
        "account_id": account_of(db, user),
        "venue": "bybit",
        "symbol": "BTCUSDT",
        "side": "buy",
        "quantity": Decimal("1"),
        "mode": "demo",
        "idempotency_key": "key-1",
    }
    values.update(overrides)
    return LiveOrderRequest(**values)


class TestOwnership:
    def test_the_owner_can_submit(self, db) -> None:
        owner = make_user(db, "owner@example.com")
        result = submit(db, user=owner, request=request(db, owner), adapter=FakeAdapter(), now=NOW)
        assert result.state is SubmissionState.SUBMITTED

    def test_another_user_cannot_spend_from_this_account(self, db) -> None:
        owner = make_user(db, "owner@example.com")
        stranger = make_user(db, "stranger@example.com")
        adapter = FakeAdapter()
        with pytest.raises(GatewayRefusal) as caught:
            submit(
                db,
                user=stranger,
                request=request(db, owner, account_id=account_of(db, owner)),
                adapter=adapter,
                now=NOW,
            )
        assert caught.value.refusal is Refusal.NOT_OWNER
        assert adapter.calls == [], "the venue must never be contacted for a foreign account"
        assert db.query(Order).count() == 0

    def test_an_unknown_account_is_refused(self, db) -> None:
        user = make_user(db, "u@example.com")
        with pytest.raises(GatewayRefusal) as caught:
            submit(
                db, user=user, request=request(db, user, account_id=999999), adapter=FakeAdapter(), now=NOW
            )
        assert caught.value.refusal is Refusal.UNKNOWN_ACCOUNT

    def test_live_mode_is_refused_while_disabled(self, db) -> None:
        user = make_user(db, "u@example.com")
        with pytest.raises(GatewayRefusal) as caught:
            submit(db, user=user, request=request(db, user, mode="live"), adapter=FakeAdapter(), now=NOW)
        assert caught.value.refusal is Refusal.LIVE_DISABLED

    def test_a_non_positive_quantity_is_refused(self, db) -> None:
        user = make_user(db, "u@example.com")
        with pytest.raises(GatewayRefusal) as caught:
            submit(
                db,
                user=user,
                request=request(db, user, quantity=Decimal("0")),
                adapter=FakeAdapter(),
                now=NOW,
            )
        assert caught.value.refusal is Refusal.INVALID_QUANTITY


class TestSubmissionStates:
    def test_a_successful_order_records_both_states_and_the_currency(self, db) -> None:
        user = make_user(db, "u@example.com")
        result = submit(db, user=user, request=request(db, user), adapter=FakeAdapter(), now=NOW)
        order = db.get(Order, result.order_id)
        states = [entry["state"] for entry in order.evidence["lifecycle"]]
        assert states == ["NOT_SENT", "SUBMITTED"]
        assert order.evidence["quote_currency"] == "USDT"
        assert order.provider_order_id == "venue-1"

    def test_an_unknown_instrument_records_no_currency_rather_than_usd(self, db) -> None:
        user = make_user(db, "u@example.com")
        result = submit(
            db, user=user, request=request(db, user, symbol="US500"), adapter=FakeAdapter(), now=NOW
        )
        assert result.quote_currency is None
        assert db.get(Order, result.order_id).evidence["quote_currency"] is None

    def test_a_timeout_after_venue_acceptance_is_not_retried(self, db) -> None:
        user = make_user(db, "u@example.com")
        adapter = FakeAdapter(
            error=VenueHttpError(
                "unreachable: timed out", submission_state=SubmissionState.SUBMISSION_UNKNOWN
            )
        )
        result = submit(db, user=user, request=request(db, user), adapter=adapter, now=NOW)
        assert result.state is SubmissionState.SUBMISSION_UNKNOWN
        assert len(adapter.calls) == 1, "an uncertain submission must never be repeated"
        order = db.get(Order, result.order_id)
        assert order.status == "reconciliation_required"

    def test_a_venue_rejection_is_recorded_as_rejected(self, db) -> None:
        user = make_user(db, "u@example.com")
        adapter = FakeAdapter(
            error=VenueHttpError("HTTP 400", status=400, submission_state=SubmissionState.REJECTED)
        )
        result = submit(db, user=user, request=request(db, user), adapter=adapter, now=NOW)
        assert result.state is SubmissionState.REJECTED
        order = db.get(Order, result.order_id)
        assert order.status == "rejected"
        assert order.rejection_reason

    def test_a_failure_before_sending_is_distinguishable(self, db) -> None:
        user = make_user(db, "u@example.com")
        adapter = FakeAdapter(error=VenueHttpError("dns failure", submission_state=SubmissionState.NOT_SENT))
        result = submit(db, user=user, request=request(db, user), adapter=adapter, now=NOW)
        assert result.state is SubmissionState.NOT_SENT
        assert db.get(Order, result.order_id).status == "rejected"


class TestIdempotency:
    def test_the_same_key_submits_once(self, db) -> None:
        user = make_user(db, "u@example.com")
        adapter = FakeAdapter()
        first = submit(db, user=user, request=request(db, user), adapter=adapter, now=NOW)
        second = submit(db, user=user, request=request(db, user), adapter=adapter, now=NOW)
        assert len(adapter.calls) == 1
        assert second.order_id == first.order_id
        assert second.detail["idempotent_replay"] is True


class TestHourlyCap:
    def test_the_cap_stops_the_next_order(self, db) -> None:
        user = make_user(db, "u@example.com")
        adapter = FakeAdapter()
        for index in range(2):
            submit(
                db,
                user=user,
                request=request(db, user, idempotency_key=f"k{index}"),
                adapter=adapter,
                now=NOW,
                cap=2,
            )
        with pytest.raises(GatewayRefusal) as caught:
            submit(
                db,
                user=user,
                request=request(db, user, idempotency_key="k3"),
                adapter=adapter,
                now=NOW,
                cap=2,
            )
        assert caught.value.refusal is Refusal.HOURLY_CAP_REACHED
        assert len(adapter.calls) == 2

    def test_a_new_hour_starts_with_free_slots(self, db) -> None:
        user = make_user(db, "u@example.com")
        adapter = FakeAdapter()
        submit(db, user=user, request=request(db, user, idempotency_key="a"), adapter=adapter, now=NOW, cap=1)
        with pytest.raises(GatewayRefusal):
            submit(
                db, user=user, request=request(db, user, idempotency_key="b"), adapter=adapter, now=NOW, cap=1
            )
        later = NOW.replace(hour=11)
        result = submit(
            db, user=user, request=request(db, user, idempotency_key="c"), adapter=adapter, now=later, cap=1
        )
        assert result.state is SubmissionState.SUBMITTED

    def test_two_sessions_cannot_take_the_same_last_slot(self, db) -> None:
        user = make_user(db, "u@example.com")
        db.commit()
        window = live_gateway.hour_window(NOW)
        first = SessionLocal()
        second = SessionLocal()
        try:
            winner = reserve_slot(first, user_id=user.id, window_start=window, cap=1)
            assert winner is not None
            first.commit()
            loser = reserve_slot(second, user_id=user.id, window_start=window, cap=1)
            assert loser is None, "the unique constraint must refuse the second reservation"
        finally:
            first.close()
            second.close()

    def test_concurrent_threads_never_exceed_the_cap(self, db) -> None:
        import threading

        user = make_user(db, "u@example.com")
        db.commit()
        window = live_gateway.hour_window(NOW)
        results: list[str] = []
        lock = threading.Lock()

        def attempt() -> None:
            session = SessionLocal()
            try:
                slot = reserve_slot(session, user_id=user.id, window_start=window, cap=3)
                session.commit()
                with lock:
                    results.append("reserved" if slot else "refused")
            finally:
                session.close()

        threads = [threading.Thread(target=attempt) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert results.count("reserved") <= 3, results


class TestReconciliation:
    def test_a_filled_order_is_resolved(self, db) -> None:
        user = make_user(db, "u@example.com")
        adapter = FakeAdapter(
            error=VenueHttpError(
                "unreachable: timed out", submission_state=SubmissionState.SUBMISSION_UNKNOWN
            )
        )
        pending = submit(db, user=user, request=request(db, user), adapter=adapter, now=NOW)
        adapter.order_state = {"status": "filled"}
        result = reconcile(db, user=user, order_id=pending.order_id, adapter=adapter)
        assert result.state is SubmissionState.SUBMITTED
        assert db.get(Order, pending.order_id).status == "submitted"

    def test_a_venue_without_a_record_stays_unresolved(self, db) -> None:
        user = make_user(db, "u@example.com")
        adapter = FakeAdapter(
            error=VenueHttpError(
                "unreachable: timed out", submission_state=SubmissionState.SUBMISSION_UNKNOWN
            )
        )
        pending = submit(db, user=user, request=request(db, user), adapter=adapter, now=NOW)
        result = reconcile(db, user=user, order_id=pending.order_id, adapter=adapter)
        assert result.state is SubmissionState.RECONCILIATION_REQUIRED
        assert result.detail["found"] is False
        assert len(adapter.calls) == 1, "reconciliation must not resubmit"

    def test_a_rejected_order_is_resolved_as_rejected(self, db) -> None:
        user = make_user(db, "u@example.com")
        adapter = FakeAdapter(
            error=VenueHttpError(
                "unreachable: timed out", submission_state=SubmissionState.SUBMISSION_UNKNOWN
            )
        )
        pending = submit(db, user=user, request=request(db, user), adapter=adapter, now=NOW)
        adapter.order_state = {"status": "rejected"}
        assert (
            reconcile(db, user=user, order_id=pending.order_id, adapter=adapter).state
            is SubmissionState.REJECTED
        )

    def test_reconciling_an_unknown_order_is_refused(self, db) -> None:
        user = make_user(db, "u@example.com")
        with pytest.raises(GatewayRefusal):
            reconcile(db, user=user, order_id=12345, adapter=FakeAdapter())

    def test_reconciling_another_users_order_is_refused(self, db) -> None:
        owner = make_user(db, "owner@example.com")
        stranger = make_user(db, "stranger@example.com")
        adapter = FakeAdapter()
        placed = submit(db, user=owner, request=request(db, owner), adapter=adapter, now=NOW)
        with pytest.raises(GatewayRefusal) as caught:
            reconcile(db, user=stranger, order_id=placed.order_id, adapter=adapter)
        assert caught.value.refusal is Refusal.NOT_OWNER


class TestAuditFindings:
    """Defects found by reviewing this module rather than by a failing user report."""

    def test_two_users_may_reuse_the_same_idempotency_key(self, db) -> None:
        first = make_user(db, "a@example.com")
        second = make_user(db, "b@example.com")
        adapter = FakeAdapter()
        one = submit(
            db, user=first, request=request(db, first, idempotency_key="same"), adapter=adapter, now=NOW
        )
        two = submit(
            db, user=second, request=request(db, second, idempotency_key="same"), adapter=adapter, now=NOW
        )
        assert one.order_id != two.order_id
        assert len(adapter.calls) == 2
        replay = submit(
            db, user=second, request=request(db, second, idempotency_key="same"), adapter=adapter, now=NOW
        )
        assert replay.order_id == two.order_id, "a replay must never return another user's order"

    def test_an_unexpected_adapter_error_is_an_unknown_submission(self, db) -> None:
        user = make_user(db, "u@example.com")

        class Exploding:
            name = "boom"

            def submit(self, order: dict) -> dict:
                raise KeyError("order_id")

            def get_order(self, client_order_id: str) -> dict | None:
                return None

        result = submit(db, user=user, request=request(db, user), adapter=Exploding(), now=NOW)
        assert result.state is SubmissionState.SUBMISSION_UNKNOWN
        assert db.get(Order, result.order_id).status == "reconciliation_required"

    def test_a_refused_slot_leaves_earlier_work_intact(self, db) -> None:
        """The reservation writes on its own connection, so a refusal must not undo anything else."""
        user = make_user(db, "u@example.com")
        window = live_gateway.hour_window(NOW)
        assert reserve_slot(db, user_id=user.id, window_start=window, cap=1) is not None
        db.add(User(email="pending@example.com", password_hash="y" * 20))
        db.commit()
        assert reserve_slot(db, user_id=user.id, window_start=window, cap=1) is None
        assert db.query(User).filter(User.email == "pending@example.com").count() == 1


class TestDuplicateGuard:
    """A second identical order is refused while the first is unresolved."""

    def test_a_repeat_while_the_first_is_in_flight_is_refused(self, db) -> None:
        user = make_user(db, "u@example.com")
        adapter = FakeAdapter(unresolved=True)
        first = submit(
            db, user=user, request=request(db, user, idempotency_key="k1"), adapter=adapter, now=NOW
        )
        assert db.get(Order, first.order_id).status == "reconciliation_required"
        with pytest.raises(GatewayRefusal) as caught:
            submit(db, user=user, request=request(db, user, idempotency_key="k2"), adapter=adapter, now=NOW)
        assert caught.value.refusal is Refusal.DUPLICATE_ORDER
        assert len(adapter.calls) == 1

    def test_a_fresh_key_does_not_bypass_the_guard(self, db) -> None:
        user = make_user(db, "u@example.com")
        adapter = FakeAdapter(unresolved=True)
        submit(db, user=user, request=request(db, user, idempotency_key="a"), adapter=adapter, now=NOW)
        with pytest.raises(GatewayRefusal):
            submit(db, user=user, request=request(db, user, idempotency_key="b"), adapter=adapter, now=NOW)

    def test_a_different_size_is_a_different_order(self, db) -> None:
        user = make_user(db, "u@example.com")
        adapter = FakeAdapter(unresolved=True)
        submit(db, user=user, request=request(db, user, idempotency_key="k1"), adapter=adapter, now=NOW)
        second = request(db, user, idempotency_key="k2", quantity=Decimal("2"))
        assert submit(db, user=user, request=second, adapter=adapter, now=NOW).state

    def test_a_resolved_order_may_be_repeated(self, db) -> None:
        user = make_user(db, "u@example.com")
        adapter = FakeAdapter()
        submit(db, user=user, request=request(db, user), adapter=adapter, now=NOW)
        assert (
            submit(db, user=user, request=request(db, user), adapter=adapter, now=NOW).state
            is SubmissionState.SUBMITTED
        )


class TestParameterValidation:
    def test_nan_is_not_a_quantity(self, db) -> None:
        user = make_user(db, "u@example.com")
        with pytest.raises(GatewayRefusal) as caught:
            submit(
                db,
                user=user,
                request=request(db, user, quantity=float("nan")),
                adapter=FakeAdapter(),
                now=NOW,
            )
        assert caught.value.refusal is Refusal.INVALID_QUANTITY

    def test_too_many_decimals_is_refused(self, db) -> None:
        user = make_user(db, "u@example.com")
        with pytest.raises(GatewayRefusal):
            submit(
                db,
                user=user,
                request=request(db, user, quantity=Decimal("0.000000001")),
                adapter=FakeAdapter(),
                now=NOW,
            )

    def test_a_symbol_with_spaces_is_refused(self, db) -> None:
        user = make_user(db, "u@example.com")
        with pytest.raises(GatewayRefusal) as caught:
            submit(
                db, user=user, request=request(db, user, symbol="BTC USDT"), adapter=FakeAdapter(), now=NOW
            )
        assert caught.value.refusal is Refusal.INVALID_SYMBOL

    def test_a_symbol_is_normalised(self, db) -> None:
        user = make_user(db, "u@example.com")
        placed = submit(db, user=user, request=request(db, user), adapter=FakeAdapter(), now=NOW)
        assert db.get(Order, placed.order_id).symbol == "BTCUSDT"
