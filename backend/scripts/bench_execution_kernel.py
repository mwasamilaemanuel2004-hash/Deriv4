"""Measure the execution kernel: native versus the Python reference, same work.

Run: PYTHONPATH=. ../.venv/bin/python scripts/bench_execution_kernel.py
"""

from __future__ import annotations

import os
import random
import time

# The execution package imports settings-backed modules; a benchmark needs none of them.
os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/deriv4-bench.db")
os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("JWT_SECRET", "bench-secret-" + "x" * 40)
os.environ.setdefault("TOKEN_ENCRYPTION_KEY", "0" * 64)
os.environ.setdefault("LIVE_TRADING_ENABLED", "false")

from app.execution.native_kernel import (  # noqa: E402
    Level,
    kernel_state,
    pretrade_check,
    pretrade_check_batch,
    walk_batch_numpy,
    walk_book,
    walk_book_batch,
)


def build_book(seed: int, levels: int = 20) -> list[Level]:
    generator = random.Random(seed)
    prices = sorted(generator.sample(range(100_000, 110_000), levels))
    return [Level(price=prices[index], size=generator.randint(50, 500)) for index in range(levels)]


def run(label: str, function, operations: int) -> float:
    """Time one call that performs ``operations`` units of work."""
    started = time.perf_counter()
    function()
    elapsed = time.perf_counter() - started
    print(f"{label:<42}{elapsed:>10.4f} s   {elapsed / operations * 1e9:>10,.0f} ns/op")
    return elapsed


def main() -> None:
    state = kernel_state()
    print(f"backend in this process: {state['backend']}")
    if not state["native_loaded"]:
        print(f"native unavailable: {state['reason_if_python']}")

    books = [build_book(seed) for seed in range(64)]
    walks = 200_000

    def python_walk() -> None:
        for index in range(walks // 64):
            walk_book(books[index % 64], 4_000, backend="python")

    def native_walk() -> None:
        for index in range(walks // 64):
            walk_book(books[index % 64], 4_000, backend="native")

    python_seconds = run("walk the book (python reference)", python_walk, walks // 64)
    if state["native_loaded"]:
        native_seconds = run("walk the book (native kernel)", native_walk, walks // 64)
        print(f"{'speed-up':<42}{python_seconds / native_seconds:>10.1f} x")

    # Batch: 200k books crossed in 5,000-book chunks, which is where native pays.
    books_flat = [build_book(seed % 64) for seed in range(200_000)]
    quantities = [(seed * 137) % 6_000 for seed in range(200_000)]

    def python_batch() -> None:
        walk_book_batch(books_flat, quantities, backend="python")

    def native_batch() -> None:
        size = 5_000
        for start in range(0, len(books_flat), size):
            walk_book_batch(
                books_flat[start : start + size], quantities[start : start + size], backend="native"
            )

    batch_seconds = run("200k books, python reference", python_batch, len(books_flat))
    if state["native_loaded"]:
        native_batch_seconds = run("200k books, native batch (5k per call)", native_batch, len(books_flat))
        print(f"{'speed-up':<42}{batch_seconds / native_batch_seconds:>10.1f} x")

    order_batch = [
        {
            "price": 100_000 + (index % 40) * 10,
            "quantity": 100,
            "tick_size": 10,
            "max_quantity": 5_000,
            "max_notional": 1_000_000_000,
            "reference_price": 100_000,
            "collar_bps": 50,
        }
        for index in range(200_000)
    ]

    def python_order_batch() -> None:
        pretrade_check_batch(order_batch, backend="python")

    def native_order_batch() -> None:
        size = 5_000
        for start in range(0, len(order_batch), size):
            pretrade_check_batch(order_batch[start : start + size], backend="native")

    order_seconds = run("200k screens, python reference", python_order_batch, len(order_batch))
    if state["native_loaded"]:
        native_order_seconds = run(
            "200k screens, native batch (5k per call)", native_order_batch, len(order_batch)
        )
        print(f"{'speed-up':<42}{order_seconds / native_order_seconds:>10.1f} x")

    # Zero-copy: packed int64 matrices, one copy in NumPy, nothing per level.
    import numpy as np

    price_rows = np.array([[level.price for level in levels] for levels in books_flat], dtype=np.int64)
    size_rows = np.array([[level.size for level in levels] for levels in books_flat], dtype=np.int64)
    quantity_rows = np.array(quantities, dtype=np.int64)

    def python_array_loop() -> None:
        filled = np.zeros(len(price_rows), dtype=np.int64)
        notional = np.zeros(len(price_rows), dtype=np.int64)
        for index in range(len(price_rows)):
            remaining = int(quantity_rows[index])
            got = 0
            value = 0
            for price, size in zip(price_rows[index].tolist(), size_rows[index].tolist(), strict=True):
                if remaining <= 0:
                    break
                take = min(size, remaining)
                got += take
                value += take * price
                remaining -= take
            filled[index] = got
            notional[index] = value
        _ = (filled, notional)

    def native_array_batch() -> None:
        size = 5_000
        for start in range(0, len(price_rows), size):
            walk_batch_numpy(
                price_rows[start : start + size],
                size_rows[start : start + size],
                quantity_rows[start : start + size],
            )

    array_seconds = run("200k books, numpy loop", python_array_loop, len(price_rows))
    if state["native_loaded"]:
        native_array_seconds = run(
            "200k books, native zero-copy (5k per call)", native_array_batch, len(price_rows)
        )
        print(f"{'speed-up':<42}{array_seconds / native_array_seconds:>10.1f} x")

    checks = 200_000

    def python_checks() -> None:
        for index in range(checks):
            pretrade_check(
                100_000 + index % 40 * 10,
                100,
                tick_size=10,
                max_quantity=5_000,
                max_notional=1_000_000_000,
                reference_price=100_000,
                collar_bps=50,
                backend="python",
            )

    def native_checks() -> None:
        for index in range(checks):
            pretrade_check(
                100_000 + index % 40 * 10,
                100,
                tick_size=10,
                max_quantity=5_000,
                max_notional=1_000_000_000,
                reference_price=100_000,
                collar_bps=50,
                backend="native",
            )

    python_checks_seconds = run("pre-trade checks (python reference)", python_checks, checks)
    if state["native_loaded"]:
        native_checks_seconds = run("pre-trade checks (native kernel)", native_checks, checks)
        print(f"{'speed-up':<42}{python_checks_seconds / native_checks_seconds:>10.1f} x")

    result = walk_book(books[0], 4_000, backend="native" if state["native_loaded"] else "python")
    print()
    print(
        f"sample: filled {result.filled} lots, average {result.average_price():.2f} ticks, "
        f"backend {result.backend}"
    )
    print("what this measures: in-process computation only. No network, no venue, no order.")


if __name__ == "__main__":
    main()
