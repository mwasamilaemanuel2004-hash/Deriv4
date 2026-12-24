"""Python face of the C++ execution kernel, with a reference implementation beside it.

Two backends, one contract. The native library is used when it loads; otherwise the pure
Python reference runs. ``walk_book(..., backend="python")`` forces the reference, which is how
the parity tests prove the two agree rather than assuming it.

The kernel computes. It does not send. There is no socket, no clock and no order state in this
module: it takes a book and a quantity and returns what that trade would consume. The
gateway remains the only component that can reach a venue, and Hard Risk remains the only
component that can authorise it.
"""

from __future__ import annotations

import ctypes
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

Backend = Literal["native", "python"]

_LIBRARY_NAME = "libmw_kernel.so"
_DEFAULT_LIBRARY = Path(__file__).resolve().parents[2] / "native" / _LIBRARY_NAME

#: Bit meanings returned by ``mw_pretrade_check``; kept in step with the C++ source.
_FAILURE_NAMES: tuple[tuple[int, str], ...] = (
    (1, "QUANTITY_NOT_POSITIVE"),
    (2, "QUANTITY_ABOVE_CAP"),
    (4, "NOTIONAL_ABOVE_CAP"),
    (8, "PRICE_OUTSIDE_COLLAR"),
    (16, "PRICE_NOT_ON_TICK_GRID"),
)


class KernelError(ValueError):
    """The input cannot be priced: a book that is unsorted, empty or negative."""


@dataclass(frozen=True)
class Level:
    price: int  # ticks
    size: int  # lots


@dataclass(frozen=True)
class WalkResult:
    filled: int
    notional: int
    backend: Backend

    @property
    def complete(self) -> bool:
        return self.filled > 0

    def average_price(self) -> float | None:
        return None if self.filled == 0 else self.notional / self.filled


@dataclass(frozen=True)
class PretradeVerdict:
    ok: bool
    failures: tuple[str, ...]
    mask: int
    backend: Backend


class _Level(ctypes.Structure):
    _fields_ = [("price", ctypes.c_int64), ("size", ctypes.c_int64)]


def _load(path: Path) -> tuple[ctypes.CDLL | None, str]:
    """Load the library and bind signatures. Returns (library, reason-if-absent)."""
    if not path.exists():
        return None, f"kernel library not built at {path}"
    try:
        library = ctypes.CDLL(str(path))
    except OSError as error:  # pragma: no cover - depends on the host toolchain
        return None, f"kernel library could not be loaded: {error}"

    level_pointer = ctypes.POINTER(_Level)
    library.mw_walk_asks.argtypes = [
        level_pointer,
        ctypes.c_int32,
        ctypes.c_int64,
        ctypes.POINTER(ctypes.c_int64),
        ctypes.POINTER(ctypes.c_int64),
    ]
    library.mw_walk_asks.restype = ctypes.c_int
    library.mw_walk_bids.argtypes = library.mw_walk_asks.argtypes
    library.mw_walk_bids.restype = ctypes.c_int
    library.mw_pretrade_check.argtypes = [ctypes.c_int64] * 7
    library.mw_pretrade_check.restype = ctypes.c_uint32

    int64_pointer = ctypes.POINTER(ctypes.c_int64)
    library.mw_walk_batch.argtypes = [
        level_pointer,
        ctypes.POINTER(ctypes.c_int32),
        int64_pointer,
        ctypes.c_int32,
        ctypes.c_int,
        int64_pointer,
        int64_pointer,
    ]
    library.mw_walk_batch.restype = ctypes.c_int
    library.mw_pretrade_batch.argtypes = [int64_pointer] * 7 + [
        ctypes.c_int32,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    library.mw_pretrade_batch.restype = ctypes.c_int
    return library, ""


_LIB, _LOAD_REASON = _load(Path(os.environ.get("MWASA_KERNEL_PATH", str(_DEFAULT_LIBRARY))))


def kernel_state() -> dict[str, object]:
    """What the process is actually running, and why. Never claims a backend it lacks."""
    return {
        "backend": "native" if _LIB is not None else "python",
        "native_loaded": _LIB is not None,
        "library": str(_DEFAULT_LIBRARY),
        "reason_if_python": _LOAD_REASON,
        "note": "the Python reference is slower and semantically identical; parity is tested",
    }


def _validate(levels: list[Level], quantity: int, side: str) -> None:
    if side not in ("buy", "sell"):
        raise KernelError("side must be buy or sell")
    if quantity < 0:
        raise KernelError("quantity cannot be negative")
    if not levels:
        raise KernelError("an empty book cannot price a trade")
    prices = [level.price for level in levels]
    if any(price <= 0 for price in prices) or any(level.size <= 0 for level in levels):
        raise KernelError("levels need a positive price and size")
    expected = sorted(prices) if side == "buy" else sorted(prices, reverse=True)
    if prices != expected:
        raise KernelError("the book side is not sorted by price; refuse rather than guess")


def _walk_python(levels: list[Level], quantity: int) -> tuple[int, int]:
    remaining = quantity
    filled = 0
    notional = 0
    for level in levels:
        if remaining <= 0:
            break
        take = min(level.size, remaining)
        filled += take
        notional += take * level.price
        remaining -= take
    return filled, notional


def walk_book(
    levels: list[Level],
    quantity: int,
    *,
    side: Literal["buy", "sell"] = "buy",
    backend: Backend | None = None,
) -> WalkResult:
    """Consume ``quantity`` from one book side, cheapest (buy) or highest (sell) first."""
    _validate(levels, quantity, side)
    chosen: Backend = backend or ("native" if _LIB is not None else "python")
    if chosen == "native" and _LIB is None:
        raise KernelError("the native backend is not available in this process")
    if chosen == "python" or quantity == 0:
        filled, notional = _walk_python(levels, quantity)
        return WalkResult(filled, notional, "python")

    library = _LIB
    assert library is not None
    array = (_Level * len(levels))(*[_Level(level.price, level.size) for level in levels])
    filled_out = ctypes.c_int64(0)
    notional_out = ctypes.c_int64(0)
    function = library.mw_walk_asks if side == "buy" else library.mw_walk_bids
    status = function(array, len(levels), quantity, ctypes.byref(filled_out), ctypes.byref(notional_out))
    if status != 0:
        raise KernelError(f"the native kernel rejected the book (status {status})")
    return WalkResult(filled_out.value, notional_out.value, "native")


def _pretrade_python(
    price: int,
    quantity: int,
    *,
    tick_size: int,
    max_quantity: int,
    max_notional: int,
    reference_price: int,
    collar_bps: int,
) -> int:
    mask = 0
    if quantity <= 0:
        mask |= 1
    if max_quantity > 0 and quantity > max_quantity:
        mask |= 2
    if max_notional > 0 and price > 0 and quantity > max_notional // price:
        mask |= 4
    if reference_price > 0 and collar_bps > 0 and price > 0:
        drift = abs(price - reference_price)
        if drift * 10_000 > reference_price * collar_bps:
            mask |= 8
    if tick_size > 0 and price % tick_size != 0:
        mask |= 16
    return mask


def pretrade_check(
    price: int,
    quantity: int,
    *,
    tick_size: int = 0,
    max_quantity: int = 0,
    max_notional: int = 0,
    reference_price: int = 0,
    collar_bps: int = 0,
    backend: Backend | None = None,
) -> PretradeVerdict:
    """Integer pre-trade checks. This is a screen, not an authorisation: Hard Risk decides."""
    chosen: Backend = backend or ("native" if _LIB is not None else "python")
    if chosen == "native" and _LIB is not None:
        mask = int(
            _LIB.mw_pretrade_check(
                price, quantity, tick_size, max_quantity, max_notional, reference_price, collar_bps
            )
        )
    else:
        mask = _pretrade_python(
            price,
            quantity,
            tick_size=tick_size,
            max_quantity=max_quantity,
            max_notional=max_notional,
            reference_price=reference_price,
            collar_bps=collar_bps,
        )
    failures = tuple(name for bit, name in _FAILURE_NAMES if mask & bit)
    return PretradeVerdict(ok=mask == 0, failures=failures, mask=mask, backend=chosen)


def walk_book_batch(
    books: list[list[Level]],
    quantities: list[int],
    *,
    side: Literal["buy", "sell"] = "buy",
    backend: Backend | None = None,
) -> list[WalkResult]:
    """Price many books in one boundary crossing.

    A single walk is tens of nanoseconds of work and a ctypes call is thousands, so the batch
    is where native code pays. Falls back to the reference per book when the library is absent.
    """
    if len(books) != len(quantities):
        raise KernelError("one quantity per book")
    for levels, quantity in zip(books, quantities, strict=True):
        _validate(levels, quantity, side)
    chosen: Backend = backend or ("native" if _LIB is not None else "python")
    if chosen == "native" and _LIB is None:
        raise KernelError("the native backend is not available in this process")
    if chosen == "python":
        return [
            WalkResult(*_walk_python(levels, quantity), "python")
            for levels, quantity in zip(books, quantities, strict=True)
        ]

    library = _LIB
    assert library is not None
    level_buffer: list[_Level] = []
    counts = (ctypes.c_int32 * len(books))()
    for index, levels in enumerate(books):
        counts[index] = len(levels)
        level_buffer.extend(_Level(level.price, level.size) for level in levels)
    flat = (_Level * len(level_buffer))(*level_buffer)
    quantity_array = (ctypes.c_int64 * len(quantities))(*quantities)
    filled_array = (ctypes.c_int64 * len(books))()
    notional_array = (ctypes.c_int64 * len(books))()
    status = library.mw_walk_batch(
        flat,
        counts,
        quantity_array,
        len(books),
        0 if side == "buy" else 1,
        filled_array,
        notional_array,
    )
    if status != 0:
        raise KernelError(f"the native kernel rejected the batch (status {status})")
    return [WalkResult(filled_array[index], notional_array[index], "native") for index in range(len(books))]


def pretrade_check_batch(
    orders: list[dict[str, int]], *, backend: Backend | None = None
) -> list[PretradeVerdict]:
    """Run the integer screen over many candidate orders in one call."""
    chosen: Backend = backend or ("native" if _LIB is not None else "python")
    if chosen == "native" and _LIB is not None:
        library = _LIB
        assert library is not None
        names = (
            "price",
            "quantity",
            "tick_size",
            "max_quantity",
            "max_notional",
            "reference_price",
            "collar_bps",
        )
        columns = [[order.get(name, 0) for order in orders] for name in names]
        arrays = [(ctypes.c_int64 * len(orders))(*column) for column in columns]
        masks = (ctypes.c_uint32 * len(orders))()
        status = library.mw_pretrade_batch(*arrays, len(orders), masks)
        if status != 0:
            raise KernelError(f"the native kernel rejected the batch (status {status})")
        values = [int(mask) for mask in masks]
    else:
        values = [
            _pretrade_python(
                order.get("price", 0),
                order.get("quantity", 0),
                tick_size=order.get("tick_size", 0),
                max_quantity=order.get("max_quantity", 0),
                max_notional=order.get("max_notional", 0),
                reference_price=order.get("reference_price", 0),
                collar_bps=order.get("collar_bps", 0),
            )
            for order in orders
        ]
    return [
        PretradeVerdict(
            ok=mask == 0,
            failures=tuple(name for bit, name in _FAILURE_NAMES if mask & bit),
            mask=mask,
            backend=chosen,
        )
        for mask in values
    ]


def walk_batch_numpy(
    prices: Any,
    sizes: Any,
    quantities: Any,
    *,
    side: Literal["buy", "sell"] = "buy",
    counts: Any = None,
) -> tuple[Any, Any]:
    """Zero-copy batch walk over packed arrays.

    Converting Python ``Level`` objects into C structs costs more than the walk itself, which
    the object path shows in the benchmark. With a contiguous int64 matrix there is one copy
    in NumPy and then nothing per level, and the native kernel is finally faster than a Python
    loop. ``counts`` marks how many levels of each row are real; trailing padding is ignored.
    """
    import numpy as np

    price_matrix = np.ascontiguousarray(prices, dtype=np.int64)
    size_matrix = np.ascontiguousarray(sizes, dtype=np.int64)
    quantity_array = np.ascontiguousarray(quantities, dtype=np.int64).reshape(-1)
    if price_matrix.ndim != 2 or price_matrix.shape != size_matrix.shape:
        raise KernelError("prices and sizes must be the same 2-D shape")
    books, levels = price_matrix.shape
    if quantity_array.size != books:
        raise KernelError("one quantity per book")
    if counts is None:
        count_array = np.full(books, levels, dtype=np.int32)
    else:
        count_array = np.ascontiguousarray(counts, dtype=np.int32).reshape(-1)
        if count_array.size != books:
            raise KernelError("one count per book")
    if (price_matrix < 0).any() or (size_matrix < 0).any() or (quantity_array < 0).any():
        raise KernelError("prices, sizes and quantities cannot be negative")

    if _LIB is None:
        filled = np.zeros(books, dtype=np.int64)
        notional = np.zeros(books, dtype=np.int64)
        for index in range(books):
            count = int(count_array[index])
            if count <= 0:
                continue
            rows = list(
                zip(price_matrix[index, :count].tolist(), size_matrix[index, :count].tolist(), strict=True)
            )
            got = 0
            value = 0
            remaining = int(quantity_array[index])
            for price, size in rows:
                if remaining <= 0:
                    break
                take = min(size, remaining)
                got += take
                value += take * price
                remaining -= take
            filled[index] = got
            notional[index] = value
        return filled, notional

    interleaved = np.ascontiguousarray(np.stack([price_matrix, size_matrix], axis=-1), dtype=np.int64)
    filled = np.zeros(books, dtype=np.int64)
    notional = np.zeros(books, dtype=np.int64)
    library = _LIB
    status = library.mw_walk_batch(
        ctypes.cast(interleaved.ctypes.data, ctypes.POINTER(_Level)),
        count_array.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        quantity_array.ctypes.data_as(ctypes.POINTER(ctypes.c_int64)),
        books,
        0 if side == "buy" else 1,
        filled.ctypes.data_as(ctypes.POINTER(ctypes.c_int64)),
        notional.ctypes.data_as(ctypes.POINTER(ctypes.c_int64)),
    )
    if status != 0:
        raise KernelError(f"the native kernel rejected the batch (status {status})")
    return filled, notional
