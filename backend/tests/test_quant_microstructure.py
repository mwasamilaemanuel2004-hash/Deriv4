import unittest

import numpy as np

from app.quant.microstructure import (
    MicrostructureError,
    amihud_illiquidity,
    anchored_vwap,
    book_imbalance,
    execution_cost_bps,
    microprice,
    order_flow_imbalance,
    point_of_control,
    quoted_spread,
    relative_spread_bps,
    slippage_bps,
    volume_profile,
    vwap,
)


class QuoteTests(unittest.TestCase):
    def test_spread_is_the_ask_minus_the_bid(self) -> None:
        self.assertAlmostEqual(quoted_spread(99.99, 100.01), 0.02)

    def test_relative_spread_is_in_basis_points(self) -> None:
        self.assertAlmostEqual(relative_spread_bps(99.99, 100.01), 2.0, places=3)

    def test_crossed_book_is_refused(self) -> None:
        with self.assertRaises(MicrostructureError):
            quoted_spread(100.02, 100.0)

    def test_imbalance_is_zero_for_a_balanced_book(self) -> None:
        self.assertEqual(book_imbalance(500.0, 500.0), 0.0)

    def test_imbalance_sign_follows_the_heavier_side(self) -> None:
        self.assertGreater(book_imbalance(900.0, 100.0), 0.0)
        self.assertLess(book_imbalance(100.0, 900.0), 0.0)

    def test_empty_book_is_refused(self) -> None:
        with self.assertRaises(MicrostructureError):
            book_imbalance(0.0, 0.0)

    def test_microprice_leans_towards_the_thin_side(self) -> None:
        # Heavy bid size means the ask is the scarce side, so the microprice is
        # closer to the ask.
        self.assertGreater(microprice(99.0, 101.0, 900.0, 100.0), 100.0)
        self.assertLess(microprice(99.0, 101.0, 100.0, 900.0), 100.0)


class VolumeTests(unittest.TestCase):
    def test_vwap_is_the_volume_weighted_mean(self) -> None:
        self.assertAlmostEqual(vwap([10.0, 20.0], [1.0, 3.0]), 17.5)

    def test_zero_total_volume_is_refused(self) -> None:
        with self.assertRaises(MicrostructureError):
            vwap([10.0, 20.0], [0.0, 0.0])

    def test_anchored_vwap_starts_at_the_anchor(self) -> None:
        prices = np.array([10.0, 20.0, 30.0, 40.0])
        volumes = np.array([1.0, 1.0, 1.0, 1.0])
        result = anchored_vwap(prices, volumes, start_index=2)
        self.assertTrue(np.all(np.isnan(result[:2])))
        self.assertAlmostEqual(result[2], 30.0)
        self.assertAlmostEqual(result[3], 35.0)

    def test_volume_profile_sums_to_total_volume(self) -> None:
        prices = np.array([10.0, 11.0, 12.0, 13.0, 14.0])
        volumes = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
        profile = volume_profile(prices, volumes, bins=4)
        self.assertEqual(len(profile), 4)
        self.assertAlmostEqual(sum(volume for _, volume in profile), 15.0)

    def test_point_of_control_is_the_busiest_bucket(self) -> None:
        prices = np.array([10.0, 10.0, 10.0, 20.0])
        volumes = np.array([5.0, 5.0, 5.0, 1.0])
        profile = volume_profile(prices, volumes, bins=2)
        self.assertAlmostEqual(point_of_control(profile), profile[0][0])


class FlowTests(unittest.TestCase):
    def test_order_flow_imbalance_is_signed_and_bounded(self) -> None:
        self.assertAlmostEqual(order_flow_imbalance(70.0, 30.0), 0.4)
        self.assertAlmostEqual(order_flow_imbalance(30.0, 70.0), -0.4)

    def test_no_traded_volume_is_refused(self) -> None:
        with self.assertRaises(MicrostructureError):
            order_flow_imbalance(0.0, 0.0)

    def test_amihud_illiquidity_scales_with_thin_volume(self) -> None:
        thick = amihud_illiquidity([0.01, 0.01], [1e9, 1e9])
        thin = amihud_illiquidity([0.01, 0.01], [1e6, 1e6])
        self.assertGreater(thin, thick)


class CostModelTests(unittest.TestCase):
    def test_slippage_grows_with_participation(self) -> None:
        small = slippage_bps(1_000.0, 1_000_000.0, 2.0)
        large = slippage_bps(100_000.0, 1_000_000.0, 2.0)
        self.assertGreater(large, small)

    def test_slippage_includes_at_least_half_the_spread(self) -> None:
        self.assertGreaterEqual(slippage_bps(1.0, 1_000_000.0, 4.0), 2.0)

    def test_participation_is_capped_at_one(self) -> None:
        self.assertAlmostEqual(
            slippage_bps(5_000_000.0, 1_000_000.0, 2.0),
            slippage_bps(1_000_000.0, 1_000_000.0, 2.0),
        )

    def test_execution_cost_adds_its_components(self) -> None:
        self.assertAlmostEqual(execution_cost_bps(3.0, fee_bps=1.0, funding_bps=0.5), 4.5)

    def test_negative_cost_component_is_refused(self) -> None:
        with self.assertRaises(MicrostructureError):
            execution_cost_bps(-1.0)


if __name__ == "__main__":
    unittest.main()
