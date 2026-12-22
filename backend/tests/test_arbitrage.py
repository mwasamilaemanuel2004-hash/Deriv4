"""Cross-venue edge after every cost, including the costs that usually erase it.

The profitable case is the easy one. The tests that matter are the refusals: a spread that
looks like 89 bps and pays 25 bps of fees is worth 64, and one that pays 95 is worth
nothing - and the module has to say which is which rather than print the spread.
"""

from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta

import support  # noqa: F401  (must be imported before app modules)

from app.markets.arbitrage import (
    ArbStatus,
    VenueQuote,
    best,
    evaluate,
)

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


def quote(
    venue: str,
    bid: float,
    ask: float,
    *,
    fee_bps: float = 10.0,
    bid_size: float | None = 5.0,
    ask_size: float | None = 5.0,
    age_seconds: int = 0,
) -> VenueQuote:
    return VenueQuote(
        venue=venue,
        bid=bid,
        ask=ask,
        fee_bps=fee_bps,
        bid_size=bid_size,
        ask_size=ask_size,
        quoted_at=NOW - timedelta(seconds=age_seconds),
    )


class ProfitableTests(unittest.TestCase):
    def test_a_wide_spread_after_costs_is_viable_and_sized_by_the_thinner_side(self) -> None:
        buy = quote("okx", 100.0, 100.1, ask_size=5.0)
        sell = quote("kraken", 101.0, 101.1, bid_size=3.0)
        result = evaluate(buy, sell, now=NOW)
        self.assertEqual(result.status, ArbStatus.VIABLE)
        self.assertTrue(result.viable)
        self.assertEqual(result.size, 3.0)
        self.assertAlmostEqual(result.gross_bps, 89.9101, places=3)
        self.assertAlmostEqual(result.cost_bps, 20.0, places=6)
        self.assertAlmostEqual(result.net_bps, 69.9101, places=3)
        self.assertGreater(result.net_profit, 0)

    def test_the_reported_profit_matches_the_notional_and_the_net_rate(self) -> None:
        buy = quote("okx", 100.0, 100.0, ask_size=2.0)
        sell = quote("kraken", 102.0, 102.0, bid_size=2.0)
        result = evaluate(buy, sell, now=NOW)
        expected = result.notional * result.net_bps / 10_000
        self.assertAlmostEqual(result.net_profit, expected, places=6)

    def test_a_buffer_reduces_the_edge_rather_than_being_ignored(self) -> None:
        buy = quote("okx", 100.0, 100.0)
        sell = quote("kraken", 100.5, 100.6)
        without = evaluate(buy, sell, now=NOW)
        with_buffer = evaluate(buy, sell, safety_bps=10.0, now=NOW)
        self.assertAlmostEqual(without.net_bps - with_buffer.net_bps, 10.0, places=6)


class RefusalTests(unittest.TestCase):
    def test_costs_that_consume_the_spread_are_not_reported_as_an_edge(self) -> None:
        buy = quote("okx", 100.0, 100.0, fee_bps=30.0)
        sell = quote("kraken", 100.4, 100.5, fee_bps=30.0)
        result = evaluate(buy, sell, now=NOW)
        self.assertEqual(result.status, ArbStatus.NO_EDGE)
        self.assertFalse(result.viable)
        self.assertLessEqual(result.net_bps, 0)
        self.assertIn("consumed", result.detail)

    def test_an_undated_quote_is_refused(self) -> None:
        buy = VenueQuote("okx", 100.0, 100.0, 1.0, bid_size=1.0, ask_size=1.0, quoted_at=None)
        sell = quote("kraken", 110.0, 110.1)
        self.assertEqual(evaluate(buy, sell, now=NOW).status, ArbStatus.STALE_QUOTE)

    def test_a_quote_older_than_ten_seconds_is_refused(self) -> None:
        buy = quote("okx", 100.0, 100.0, age_seconds=11)
        sell = quote("kraken", 110.0, 110.1)
        result = evaluate(buy, sell, now=NOW)
        self.assertEqual(result.status, ArbStatus.STALE_QUOTE)
        self.assertIn("10 seconds", result.detail)

    def test_a_quote_exactly_at_the_limit_is_still_accepted(self) -> None:
        buy = quote("okx", 100.0, 100.0, age_seconds=10)
        sell = quote("kraken", 110.0, 110.1, age_seconds=10)
        self.assertEqual(evaluate(buy, sell, now=NOW).status, ArbStatus.VIABLE)

    def test_unknown_depth_is_refused_rather_than_assumed(self) -> None:
        buy = quote("okx", 100.0, 100.0, ask_size=None)
        sell = quote("kraken", 110.0, 110.1)
        result = evaluate(buy, sell, now=NOW)
        self.assertEqual(result.status, ArbStatus.UNKNOWN_DEPTH)
        self.assertEqual(result.size, 0.0)
        self.assertEqual(result.net_profit, 0.0)

    def test_zero_size_on_the_book_is_refused(self) -> None:
        buy = quote("okx", 100.0, 100.0, ask_size=0.0)
        sell = quote("kraken", 110.0, 110.1, bid_size=2.0)
        self.assertEqual(evaluate(buy, sell, now=NOW).status, ArbStatus.NEGATIVE_SIZE)

    def test_a_venue_cannot_arbitrage_itself(self) -> None:
        buy = quote("okx", 100.0, 100.0)
        sell = quote("okx", 110.0, 110.1)
        self.assertEqual(evaluate(buy, sell, now=NOW).status, ArbStatus.SAME_VENUE)

    def test_a_refusal_carries_no_number_that_could_be_mistaken_for_profit(self) -> None:
        buy = quote("okx", 100.0, 100.0, ask_size=None)
        sell = quote("kraken", 110.0, 110.1)
        payload = evaluate(buy, sell, now=NOW).as_dict()
        self.assertEqual(payload["net_bps"], 0.0)
        self.assertEqual(payload["net_profit"], 0.0)
        self.assertEqual(payload["size"], 0.0)


class ValidationTests(unittest.TestCase):
    def test_an_ask_below_the_bid_is_rejected_at_construction(self) -> None:
        with self.assertRaises(ValueError):
            VenueQuote("okx", 100.0, 99.0, 1.0)

    def test_a_negative_fee_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            VenueQuote("okx", 100.0, 101.0, -1.0)

    def test_a_zero_price_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            VenueQuote("okx", 0.0, 101.0, 1.0)

    def test_the_mid_is_the_average_of_the_two_sides(self) -> None:
        self.assertAlmostEqual(quote("okx", 99.0, 101.0).mid, 100.0)


class BestTests(unittest.TestCase):
    def test_the_best_pair_is_chosen_across_every_direction(self) -> None:
        cheap = quote("okx", 99.9, 100.0)
        middle = quote("kucoin", 100.4, 100.5)
        rich = quote("kraken", 101.5, 101.6)
        result = best([cheap, middle, rich], now=NOW)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.buy_venue, "okx")
        self.assertEqual(result.sell_venue, "kraken")

    def test_one_quote_cannot_be_a_pair(self) -> None:
        self.assertIsNone(best([quote("okx", 100.0, 100.1)]))

    def test_an_empty_set_returns_nothing_rather_than_raising(self) -> None:
        self.assertIsNone(best([]))

    def test_the_best_pair_is_still_refused_when_every_pair_is_stale(self) -> None:
        stale_a = quote("okx", 100.0, 100.1, age_seconds=60)
        stale_b = quote("kraken", 120.0, 120.1, age_seconds=60)
        result = best([stale_a, stale_b], now=NOW)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.status, ArbStatus.STALE_QUOTE)
        self.assertFalse(result.viable)


if __name__ == "__main__":
    unittest.main()
