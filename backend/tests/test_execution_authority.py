"""Pins the execution seam until Stage 3.2 closes it.

Today there are two paths: the API route drives an in-process simulator through ExecutionGateway, and
the venue gateway (live_gateway + real adapters) is reachable from nowhere. That is safe — no request
can reach a broker — but it is not unified. These tests fail the moment a third path appears, or the
API layer starts talking to a venue directly, so the seam cannot widen by accident.
"""

from __future__ import annotations

import support  # noqa: F401

import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
API = BACKEND / "app" / "api"
VENUE_ADAPTERS = ("bybit_adapter", "binance_adapter")


def _sources(directory: Path) -> dict[Path, str]:
    return {path: path.read_text() for path in directory.rglob("*.py")}


def test_no_api_module_reaches_a_venue_adapter():
    """Only the execution package may hold a venue adapter; an API route must not."""
    offenders = [
        str(path.relative_to(BACKEND))
        for path, text in _sources(API).items()
        if any(adapter in text for adapter in VENUE_ADAPTERS)
    ]
    assert offenders == [], f"API modules reach venue adapters directly: {offenders}"


def test_no_api_module_calls_the_venue_gateway():
    # Imports and attribute access only: a JSON key such as "live_gateways" is not a call.
    pattern = re.compile(r"(?:from|import)\s+[\w.]*live_gateway\b|\blive_gateway\.")
    offenders = [
        str(path.relative_to(BACKEND)) for path, text in _sources(API).items() if pattern.search(text)
    ]
    assert offenders == [], f"API modules call the venue gateway directly: {offenders}"


def test_the_venue_gateway_is_imported_only_by_its_own_package_and_tests():
    """A second caller is a design decision that needs a review, not a quiet import."""
    # contract.py translates live_gateway's vocabulary; it cannot submit anything.
    allowed = {"app/execution/live_gateway.py", "app/execution/contract.py"}
    callers = []
    for path, text in _sources(BACKEND / "app").items():
        relative = str(path.relative_to(BACKEND))
        if relative in allowed:
            continue
        if "live_gateway import" in text or "from app.execution import live_gateway" in text:
            callers.append(relative)
    assert callers == [], f"unexpected callers of the venue gateway: {callers}"


def test_the_api_execution_route_uses_the_gateway_dependency():
    """The one order route must keep going through ExecutionGateway, never around it."""
    source = (API / "execution.py").read_text()
    assert "gateway.submit(" in source
    assert "Depends(get_gateway)" in source
