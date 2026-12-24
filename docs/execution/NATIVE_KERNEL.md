# Execution kernel: C++ where it measurably pays

Status: **IMPLEMENTED and TESTED; not wired into the gateway.** The kernel computes; it never
sends. Wiring it into the pre-trade path is `EXE-02`.

## 1. Why C++, and where it does not help

The benchmark answered this better than a design opinion. Same work, same machine
(2026-12-24, `scripts/bench_execution_kernel.py`):

| Path | Per operation | vs Python |
|---|---|---|
| walk a 20-level book, one ctypes call per book | 22,004 ns | **0.3x** (slower) |
| walk a 20-level book, Python reference | 5,743 ns | 1.0x |
| 200k books in 5k batches, Python objects converted per level | 27,129 ns/book | **0.2x** (slower) |
| 200k books in 5k batches, zero-copy int64 matrices | **73 ns/book** | **48x faster** |
| 200k pre-trade screens, Python | 3,926 ns | 1.0x |
| 200k pre-trade screens, native batch | 2,487 ns | 1.6x faster |

The lesson is not "C++ is fast". A single walk is a few dozen nanoseconds; a ctypes call and
the Python-to-struct conversion cost thousands. C++ only wins when the boundary is crossed
once per batch **and** the data already sits in a packed buffer. The module therefore exposes
three shapes and says which one is for what:

| Entry point | Use when |
|---|---|
| `walk_book(levels, qty)` | one book, or when the library is absent; reference semantics |
| `walk_book_batch(books, quantities)` | a few hundred books; convenient, not fastest |
| `walk_batch_numpy(prices, sizes, quantities, counts=...)` | thousands of books from packed arrays: **the fast path** |

## 2. Semantics that make it safe to use

- **Integer prices and sizes.** Prices are ticks, sizes are lots. A float in an execution
  path produces a 1e-9 discrepancy that becomes a venue rejection or a fill at a price
  nobody intended.
- **The book must be sorted, or it is refused.** The kernel returns `-1`; the Python wrapper
  raises `KernelError` before any C call. Guessing at an unsorted book is how a bad slippage
  estimate becomes a real bad fill.
- **Everything is a pure function.** No clock, no socket, no order state, no file access.
  No code path in `mw_kernel.cpp` can place an order even if called maliciously.
- **Refusals are a bitmask** (`mw_pretrade_check`), so the caller reports every reason:
  quantity not positive, above cap, notional above cap, price outside the collar, price off
  the tick grid.
- **A reference implementation ships with it.** When the library is absent the Python
  reference runs, and the tests compare both backends on 200 random books and 300 random
  screens. Native and reference disagreeing is a bug; silence would be worse.

## 3. What this is not

- It is **not** a matching engine, a smart order router or a gateway. Routing and order
  submission stay in `app/execution/router.py` and `gateway.py`, behind Hard Risk.
- It is **not** HFT infrastructure. No kernel bypass, no busy-polling, no lock-free queue, no
  network latency measurement. The 73 ns figure is computation only.
- It does **not** claim any firm's proprietary method. Walking a book to estimate
  immediate-or-cancel cost, price collars and tick-grid validation are public, standard
  practice. Reading how Jane Street, Citadel or JPMorgan describe their public engineering
  does not give access to their systems, and nothing here pretends otherwise.

## 4. Build and verify

```bash
cd backend/native && make            # g++ -O2, no third-party dependencies
cd backend && PYTHONPATH=. ../.venv/bin/python scripts/bench_execution_kernel.py
cd backend && PYTHONPATH=.:tests ../.venv/bin/python -m pytest tests/test_execution_native_kernel.py -q
```

The library is optional at runtime: `kernel_state()` reports `native` or `python` plus the
reason, and the tests skip native comparisons when it is not built. CI builds the Python path
and runs the reference tests; a host with `g++` gets the native path and the parity checks.

## 5. Next step and its blocker

`EXE-02` wires `pretrade_check` into the order path before `gateway.submit`, and uses
`walk_batch_numpy` for slippage estimates in the backtest cost model. It is blocked on
nothing technical, but it must land with tests proving that a screen failure cannot reach the
gateway and that live execution stays disabled.
