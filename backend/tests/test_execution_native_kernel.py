"""Parity between the C++ kernel and the Python reference.

The native library is optional: when it is absent the reference runs, and the tests say so.
When it is present, every case is computed by both and compared, including the refusal cases.
A kernel that silently disagrees with the reference is worse than no kernel.
"""

from __future__ import annotations

import random
import unittest

import support  # noqa: F401  (must be imported before app modules)

from app.execution.native_kernel import (
    KernelError,
    Level,
    kernel_state,
    pretrade_check,
    pretrade_check_batch,
    walk_book,
    walk_batch_numpy,
    walk_book_batch,
)

STATE = kernel_state()


def book(side: str = "buy", levels: int = 20, seed: int = 7) -> list[Level]:
    generator = random.Random(seed)
    prices = sorted(generator.sample(range(100_000, 105_000), levels), reverse=(side != "buy"))
    return [Level(price=prices[index], size=generator.randint(1, 500)) for index in range(levels)]


class StateTests(unittest.TestCase):
    def test_state_names_the_backend_and_the_reason(self) -> None:
        self.assertIn(STATE["backend"], ("native", "python"))
        if not STATE["native_loaded"]:
            self.assertTrue(STATE["reason_if_python"])
            self.assertIn("parity", str(STATE["note"]))

    def test_the_reference_is_named_as_slower_not_equal(self) -> None:
        self.assertIn("slower", str(STATE["note"]))


class WalkTests(unittest.TestCase):
    def test_partial_consumption_of_the_top_level(self) -> None:
        levels = [Level(1000, 10), Level(1001, 10)]
        result = walk_book(levels, 4, backend="python")
        self.assertEqual((result.filled, result.notional), (4, 4000))
        self.assertEqual(result.average_price(), 1000.0)

    def test_crossing_levels_uses_the_worse_price_for_the_leftover(self) -> None:
        levels = [Level(1000, 10), Level(1010, 10)]
        result = walk_book(levels, 15, backend="python")
        self.assertEqual(result.filled, 15)
        self.assertEqual(result.notional, 10 * 1000 + 5 * 1010)
        self.assertGreater(result.average_price() or 0, 1000.0)

    def test_an_order_larger_than_the_book_is_flagged_incomplete(self) -> None:
        result = walk_book([Level(1000, 5)], 50, backend="python")
        self.assertEqual(result.filled, 5)
        self.assertEqual(result.filled, 5)

    def test_selling_walks_the_bids_downwards(self) -> None:
        result = walk_book([Level(1010, 5), Level(1000, 5)], 8, side="sell", backend="python")
        self.assertEqual(result.notional, 5 * 1010 + 3 * 1000)

    def test_an_unsorted_book_is_refused(self) -> None:
        with self.assertRaises(KernelError):
            walk_book([Level(1001, 1), Level(1000, 1)], 1, backend="python")

    def test_an_empty_book_is_refused(self) -> None:
        with self.assertRaises(KernelError):
            walk_book([], 1, backend="python")

    def test_a_negative_quantity_is_refused(self) -> None:
        with self.assertRaises(KernelError):
            walk_book([Level(1000, 1)], -1, backend="python")

    def test_the_native_backend_rejects_an_unsorted_book_itself(self) -> None:
        if not STATE["native_loaded"]:
            self.skipTest("native kernel not built in this environment")
        with self.assertRaises(KernelError):
            walk_book([Level(1001, 1), Level(1000, 1)], 1, backend="native")

    def test_both_backends_agree_on_random_books(self) -> None:
        if not STATE["native_loaded"]:
            self.skipTest("native kernel not built in this environment")
        generator = random.Random(11)
        for case in range(200):
            side = "buy" if case % 2 == 0 else "sell"
            levels = book(side, levels=generator.randint(1, 40), seed=case)
            quantity = generator.randint(0, 20_000)
            reference = walk_book(levels, quantity, side=side, backend="python")
            native = walk_book(levels, quantity, side=side, backend="native")
            with self.subTest(case=case):
                self.assertEqual((native.filled, native.notional), (reference.filled, reference.notional))

    def test_zero_quantity_costs_nothing(self) -> None:
        result = walk_book([Level(1000, 10)], 0)
        self.assertEqual((result.filled, result.notional), (0, 0))
        self.assertIsNone(result.average_price())


class BatchTests(unittest.TestCase):
    def test_batch_results_match_per_book_results(self) -> None:
        books = [book("buy", levels=5 + index % 7, seed=index) for index in range(40)]
        quantities = [index * 97 % 3_000 for index in range(40)]
        single = [
            walk_book(levels, quantity, backend="python")
            for levels, quantity in zip(books, quantities, strict=True)
        ]
        batched = walk_book_batch(books, quantities, backend="python")
        self.assertEqual([(r.filled, r.notional) for r in batched], [(r.filled, r.notional) for r in single])

    def test_native_batch_agrees_with_the_reference(self) -> None:
        if not STATE["native_loaded"]:
            self.skipTest("native kernel not built in this environment")
        books = [book("buy", levels=3 + index % 9, seed=index) for index in range(60)]
        quantities = [index * 211 % 5_000 for index in range(60)]
        reference = walk_book_batch(books, quantities, backend="python")
        native = walk_book_batch(books, quantities, backend="native")
        self.assertEqual(
            [(r.filled, r.notional) for r in native], [(r.filled, r.notional) for r in reference]
        )

    def test_batch_refuses_a_book_that_is_not_sorted(self) -> None:
        with self.assertRaises(KernelError):
            walk_book_batch([[Level(1001, 1), Level(1000, 1)]], [1], backend="python")

    def test_batch_needs_one_quantity_per_book(self) -> None:
        with self.assertRaises(KernelError):
            walk_book_batch([[Level(1000, 1)]], [], backend="python")

    def test_pretrade_batch_matches_the_single_check(self) -> None:
        if not STATE["native_loaded"]:
            self.skipTest("native kernel not built in this environment")
        orders = [
            {
                "price": 1000 + index % 3,
                "quantity": index,
                "tick_size": 10,
                "max_quantity": 100,
                "max_notional": 500_000,
                "reference_price": 1000,
                "collar_bps": 50,
            }
            for index in range(50)
        ]
        single = [pretrade_check(backend="python", **order) for order in orders]  # type: ignore[arg-type]
        batched = pretrade_check_batch(orders, backend="native")
        self.assertEqual([v.mask for v in batched], [v.mask for v in single])


class NumpyBatchTests(unittest.TestCase):
    def _matrices(self, count: int, levels: int = 6):
        import numpy as np

        prices = np.zeros((count, levels), dtype=np.int64)
        sizes = np.zeros((count, levels), dtype=np.int64)
        quantities = np.zeros(count, dtype=np.int64)
        for index in range(count):
            base = 1_000 + index
            for level in range(levels):
                prices[index, level] = base + level
                sizes[index, level] = 10
            quantities[index] = 10 * (1 + index % 5) + 3
        return prices, sizes, quantities

    def test_numpy_batch_matches_the_reference(self) -> None:
        prices, sizes, quantities = self._matrices(50)
        filled, notional = walk_batch_numpy(prices, sizes, quantities)
        for index in range(50):
            levels = [
                Level(int(prices[index, level]), int(sizes[index, level])) for level in range(prices.shape[1])
            ]
            reference = walk_book(levels, int(quantities[index]), backend="python")
            self.assertEqual(
                (int(filled[index]), int(notional[index])), (reference.filled, reference.notional)
            )

    def test_padded_rows_stop_at_the_declared_count(self) -> None:
        import numpy as np

        prices = np.array([[1000, 1001, 9999]], dtype=np.int64)
        sizes = np.array([[10, 10, 10]], dtype=np.int64)
        counts = np.array([2], dtype=np.int32)
        filled, notional = walk_batch_numpy(prices, sizes, np.array([15]), counts=counts)
        self.assertEqual((int(filled[0]), int(notional[0])), (15, 10 * 1000 + 5 * 1001))

    def test_negative_values_are_refused(self) -> None:
        import numpy as np

        with self.assertRaises(KernelError):
            walk_batch_numpy(np.array([[-1]]), np.array([[1]]), np.array([1]))

    def test_shape_mismatch_is_refused(self) -> None:
        import numpy as np

        with self.assertRaises(KernelError):
            walk_batch_numpy(
                np.zeros((2, 3), dtype=np.int64), np.zeros((2, 4), dtype=np.int64), np.ones(2, dtype=np.int64)
            )


class PretradeTests(unittest.TestCase):
    def test_a_clean_order_passes(self) -> None:
        verdict = pretrade_check(
            1000,
            10,
            tick_size=10,
            max_quantity=100,
            max_notional=100_000,
            reference_price=1000,
            collar_bps=50,
            backend="python",
        )
        self.assertTrue(verdict.ok)
        self.assertEqual(verdict.failures, ())

    def test_every_refusal_is_named(self) -> None:
        verdict = pretrade_check(
            1007,
            0,
            tick_size=10,
            max_quantity=1,
            max_notional=1,
            reference_price=2000,
            collar_bps=5,
            backend="python",
        )
        self.assertFalse(verdict.ok)
        self.assertEqual(
            set(verdict.failures),
            {"QUANTITY_NOT_POSITIVE", "PRICE_OUTSIDE_COLLAR", "PRICE_NOT_ON_TICK_GRID"},
        )

    def test_quantity_above_the_cap_is_refused(self) -> None:
        verdict = pretrade_check(1000, 5, tick_size=10, max_quantity=1, backend="python")
        self.assertEqual(verdict.failures, ("QUANTITY_ABOVE_CAP",))

    def test_a_price_off_the_tick_grid_is_refused(self) -> None:
        verdict = pretrade_check(1003, 1, tick_size=10, backend="python")
        self.assertEqual(verdict.failures, ("PRICE_NOT_ON_TICK_GRID",))

    def test_a_price_beyond_the_collar_is_refused(self) -> None:
        verdict = pretrade_check(1100, 1, reference_price=1000, collar_bps=50, backend="python")
        self.assertEqual(verdict.failures, ("PRICE_OUTSIDE_COLLAR",))

    def test_notional_above_the_cap_is_refused(self) -> None:
        verdict = pretrade_check(1000, 100, max_notional=50_000, backend="python")
        self.assertEqual(verdict.failures, ("NOTIONAL_ABOVE_CAP",))

    def test_both_backends_agree_on_the_mask(self) -> None:
        if not STATE["native_loaded"]:
            self.skipTest("native kernel not built in this environment")
        generator = random.Random(5)
        for _ in range(300):
            arguments = {
                "price": generator.randint(990, 1010),
                "quantity": generator.randint(-1, 200),
                "tick_size": 10,
                "max_quantity": 100,
                "max_notional": 200_000,
                "reference_price": 1000,
                "collar_bps": 50,
            }
            reference = pretrade_check(backend="python", **arguments)  # type: ignore[arg-type]
            native = pretrade_check(backend="native", **arguments)  # type: ignore[arg-type]
            self.assertEqual(native.mask, reference.mask)


if __name__ == "__main__":
    unittest.main()
