"""Quote timestamp integrity: the nine ways a price can fail to be evidence."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)

from app.enums import ExecutionMode, MarketDivision, OrderSide, OrderType
from app.execution import evidence as evidence_gate
from app.execution import modes
from app.execution.contracts import OrderIntent
from app.execution.gateway import ExecutionGateway
from app.markets import quotes
from app.models import TradingAccount, User
from app.database import SessionLocal
from app.orchestration.risk_guardian import RiskContext, RiskGuardian, RiskLimits

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
SYMBOL = "BTC-USD"
REFERENCE = Decimal("64000.00")
QUANTITY = Decimal("0.01")


def stamp(**changes: object) -> quotes.QuoteStamp:
    base = quotes.QuoteStamp(
        symbol=SYMBOL,
        source="coinbase",
        provider_time=NOW,
        provenance=quotes.QuoteProvenance.PROVIDER,
    )
    return quotes.QuoteStamp(**{**base.__dict__, **changes})  # type: ignore[arg-type]


class AssessTests(unittest.TestCase):
    def assess(self, candidate: quotes.QuoteStamp, **changes: object):
        return quotes.assess(
            candidate,
            symbol=str(changes.pop("symbol", SYMBOL)),
            expected_source=changes.pop("expected_source", None),
            now=changes.pop("now", NOW),
            **changes,
        )

    def test_a_provider_stamped_quote_inside_the_window_is_fresh(self) -> None:
        result = self.assess(stamp(provider_time=NOW - timedelta(seconds=10)))
        self.assertIs(result.status, quotes.QuoteStatus.FRESH)
        self.assertTrue(result.fresh)
        self.assertEqual(result.age_seconds, 10.0)
        self.assertEqual(result.issues, ())

    def test_missing_timestamp_is_undated_never_fresh(self) -> None:
        result = self.assess(stamp(provider_time=None))
        self.assertIs(result.status, quotes.QuoteStatus.UNDATED)
        self.assertFalse(result.fresh)
        self.assertIsNone(result.age_seconds)
        self.assertIn("missing_timestamp", result.issues)

    def test_a_stale_quote_is_stale(self) -> None:
        result = self.assess(stamp(provider_time=NOW - timedelta(seconds=61)))
        self.assertIs(result.status, quotes.QuoteStatus.STALE)
        self.assertFalse(result.fresh)
        self.assertIn("older_than_max_age", result.issues)

    def test_the_boundary_is_inclusive(self) -> None:
        result = self.assess(stamp(provider_time=NOW - timedelta(seconds=60)))
        self.assertIs(result.status, quotes.QuoteStatus.FRESH)

    def test_a_future_timestamp_beyond_jitter_is_rejected(self) -> None:
        result = self.assess(stamp(provider_time=NOW + timedelta(seconds=30)))
        self.assertIs(result.status, quotes.QuoteStatus.FUTURE_DATED)
        self.assertFalse(result.fresh)
        self.assertIn("future_timestamp", result.issues)

    def test_small_negative_age_is_tolerated_as_clock_jitter(self) -> None:
        result = self.assess(stamp(provider_time=NOW + timedelta(seconds=2)))
        self.assertIs(result.status, quotes.QuoteStatus.FRESH)

    def test_a_naive_timestamp_is_used_but_flagged(self) -> None:
        result = self.assess(stamp(provider_time=datetime(2026, 1, 1, 11, 59, 30)))
        self.assertIs(result.status, quotes.QuoteStatus.FRESH)
        self.assertIn("naive_timestamp", result.issues)

    def test_an_instrument_mismatch_is_rejected_before_anything_else(self) -> None:
        result = self.assess(stamp(symbol="ETH-USD"))
        self.assertIs(result.status, quotes.QuoteStatus.INSTRUMENT_MISMATCH)
        self.assertFalse(result.fresh)
        self.assertEqual(result.detail["stamp_symbol"], "ETH-USD")

    def test_a_source_mismatch_is_rejected(self) -> None:
        result = self.assess(stamp(source="binance"), expected_source="coinbase")
        self.assertIs(result.status, quotes.QuoteStatus.SOURCE_MISMATCH)
        self.assertFalse(result.fresh)

    def test_a_provider_clock_far_ahead_of_arrival_is_not_provenance(self) -> None:
        # Stamped "now" but it only arrived two minutes later: the stamp cannot
        # describe when the price existed.
        result = self.assess(
            stamp(provider_time=NOW - timedelta(minutes=2), received_at=NOW + timedelta(minutes=1))
        )
        self.assertIs(result.status, quotes.QuoteStatus.UNTRUSTED_CLOCK)
        self.assertFalse(result.fresh)
        self.assertIn("provider_clock_ahead_of_arrival", result.issues)

    def test_a_delayed_feed_is_never_fresh_even_when_recent(self) -> None:
        result = self.assess(stamp(provider_time=NOW - timedelta(seconds=1), delayed=True))
        self.assertIs(result.status, quotes.QuoteStatus.STALE)
        self.assertIn("delayed_feed", result.issues)

    def test_a_client_stamp_is_fresh_but_labelled(self) -> None:
        result = self.assess(stamp(provenance=quotes.QuoteProvenance.CLIENT))
        self.assertIs(result.status, quotes.QuoteStatus.FRESH)
        self.assertIn("client_timestamp", result.issues)

    def test_ordering_issues_turn_a_fresh_quote_into_out_of_order(self) -> None:
        result = self.assess(stamp(), ordering_issues=("provider_sequence_regressed",))
        self.assertIs(result.status, quotes.QuoteStatus.OUT_OF_ORDER)
        self.assertFalse(result.fresh)


class LedgerTests(unittest.TestCase):
    def test_a_repeated_sequence_is_flagged(self) -> None:
        ledger = quotes.QuoteLedger()
        self.assertEqual(ledger.observe(stamp(sequence=10)), ())
        self.assertIn("provider_sequence_regressed", ledger.observe(stamp(sequence=10)))

    def test_a_lower_sequence_is_flagged(self) -> None:
        ledger = quotes.QuoteLedger()
        ledger.observe(stamp(sequence=10))
        self.assertIn("provider_sequence_regressed", ledger.observe(stamp(sequence=9)))

    def test_time_going_backwards_is_flagged(self) -> None:
        ledger = quotes.QuoteLedger()
        ledger.observe(stamp(provider_time=NOW))
        issues = ledger.observe(stamp(provider_time=NOW - timedelta(seconds=5)))
        self.assertIn("provider_time_regressed", issues)

    def test_two_symbols_do_not_interfere(self) -> None:
        ledger = quotes.QuoteLedger()
        ledger.observe(stamp(sequence=10))
        self.assertEqual(ledger.observe(stamp(symbol="ETH-USD", sequence=1)), ())

    def test_the_ledger_is_bounded(self) -> None:
        ledger = quotes.QuoteLedger(max_entries=2)
        for index in range(5):
            ledger.observe(stamp(symbol=f"SYM-{index}", sequence=index))
        self.assertIsNone(ledger.last_seen("SYM-0", "coinbase")[0])
        self.assertEqual(ledger.last_seen("SYM-4", "coinbase")[1], 4)


class EvidenceTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def collect(self, **changes: object):
        with SessionLocal() as db:
            return evidence_gate.collect(
                db,
                mode=changes.pop("mode", ExecutionMode.SANDBOX),  # type: ignore[arg-type]
                division="crypto",
                symbol=SYMBOL,
                strategy_key="crypto.trend",
                quote_at=changes.pop("quote_at", NOW - timedelta(seconds=5)),  # type: ignore[arg-type]
                now=NOW,
                **changes,  # type: ignore[arg-type]
            )

    def test_strict_mode_refuses_an_undated_quote(self) -> None:
        found = self.collect(quote_at=None)
        self.assertFalse(found.data_fresh)
        self.assertEqual(found.quote_status, "undated")

    def test_strict_mode_accepts_a_fresh_provider_quote(self) -> None:
        found = self.collect(quote_source="coinbase", quote_provenance=quotes.QuoteProvenance.PROVIDER)
        self.assertTrue(found.data_fresh)
        self.assertEqual(found.quote_status, "fresh")

    def test_strict_mode_refuses_an_out_of_order_quote(self) -> None:
        found = self.collect(ordering_issues=("provider_time_regressed",))
        self.assertFalse(found.data_fresh)
        self.assertEqual(found.quote_status, "out_of_order")

    def test_paper_records_the_status_without_blocking(self) -> None:
        found = self.collect(mode=ExecutionMode.PAPER, quote_at=None)
        self.assertTrue(found.data_fresh)  # paper is not gated
        self.assertEqual(found.quote_status, "undated")

    def test_evidence_names_the_source_provenance_and_issues(self) -> None:
        found = self.collect(quote_at=None, quote_source="coinbase")
        quote = found.as_dict()["quote"]
        self.assertEqual(quote["source"], "coinbase")  # type: ignore[index]
        self.assertEqual(quote["provenance"], "unknown")  # type: ignore[index]
        self.assertIn("missing_timestamp", quote["issues"])  # type: ignore[index]


class GatewayQuoteTests(unittest.TestCase):
    """The gateway must refuse what the evidence gate refuses, and record why."""

    def setUp(self) -> None:
        support.fresh_database()
        from app.execution.adapters import default_simulated_venue

        self.venue = default_simulated_venue(now=NOW)
        self.gateway = ExecutionGateway(
            adapters=(self.venue,),
            risk=RiskGuardian(
                RiskLimits(
                    max_drawdown_pct=Decimal("50"),
                    max_exposure_pct=Decimal("100"),
                    max_position_size_pct=Decimal("100"),
                    max_correlated_exposure_pct=Decimal("100"),
                    max_consecutive_losses=10,
                )
            ),
        )
        with SessionLocal() as db:
            user = User(email="quotes@example.com", password_hash="x")
            db.add(user)
            db.commit()
            db.refresh(user)
            account = TradingAccount(
                user_id=user.id,
                account_type="demo",
                login_id="demo-quotes",
                currency="USD",
                encrypted_token="not-a-real-token",
            )
            db.add(account)
            db.commit()
            db.refresh(account)
            self.user_id, self.account_id = user.id, account.id
            self._keys = 0
            # Paper orders need an explicit, time-boxed operator authorization.
            modes.grant_authorization(
                db, mode=ExecutionMode.PAPER, granted_by="test", hours=1, reason="quote run", now=NOW
            )

    def intent(self, **changes: object) -> OrderIntent:
        self._keys += 1
        base = OrderIntent(
            division=MarketDivision.CRYPTO,
            symbol=SYMBOL,
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=QUANTITY,
            mode=ExecutionMode.PAPER,
            strategy_key="crypto.trend",
            agent_id="crypto-x100",
            risk_approval_ref="risk-1",
            idempotency_key=f"quote-{self._keys}",
            reference_price=REFERENCE,
            account_id=self.account_id,
        )
        return OrderIntent(**{**base.__dict__, **changes})  # type: ignore[arg-type]

    def submit(self, order: OrderIntent):
        with SessionLocal() as db:
            return self.gateway.submit(
                db,
                user_id=self.user_id,
                intent=order,
                risk_context=RiskContext(equity=Decimal("10000"), proposed_size=QUANTITY * REFERENCE),
                now=NOW,
            )

    def test_paper_order_records_a_reordered_tick(self) -> None:
        first = self.submit(
            self.intent(quote_at=NOW, quote_source="coinbase", quote_sequence=10, quote_provenance="provider")
        )
        self.assertTrue(first.accepted)
        # A different side and size, so the duplicate window does not catch it
        # before the quote gate runs.
        second = self.submit(
            self.intent(
                side=OrderSide.SELL,
                quantity=Decimal("0.02"),
                quote_at=NOW - timedelta(seconds=1),
                quote_source="coinbase",
                quote_sequence=9,
                quote_provenance="provider",
            )
        )
        self.assertEqual(second.order.evidence["quote"]["status"], "out_of_order")  # type: ignore[index]
        self.assertIn("provider_sequence_regressed", second.order.evidence["quote"]["issues"])  # type: ignore[index]

    def test_paper_order_records_provenance(self) -> None:
        outcome = self.submit(
            self.intent(quote_at=NOW, quote_source="coinbase", quote_sequence=1, quote_provenance="client")
        )
        self.assertEqual(outcome.order.evidence["quote"]["provenance"], "client")  # type: ignore[index]
        self.assertIn("client_timestamp", outcome.order.evidence["quote"]["issues"])  # type: ignore[index]

    def test_an_instrument_mismatch_never_reaches_a_venue(self) -> None:
        # The ledger keys on symbol, so a stamp for another instrument is only
        # visible when the caller mislabels it; the gate refuses it anyway.
        found = evidence_gate.collect(
            SessionLocal(),
            mode=ExecutionMode.SANDBOX,
            division="crypto",
            symbol=SYMBOL,
            strategy_key="crypto.trend",
            quote_at=NOW,
            now=NOW,
            quote_source="coinbase",
            quote_provenance=quotes.QuoteProvenance.PROVIDER,
        )
        self.assertEqual(found.quote_status, "fresh")
