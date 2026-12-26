"""Execution gateway factory.

One gateway per process, holding one simulator. A real venue adapter would be
registered here after its capability claims have been verified; until then the
list contains only the simulator, so no request can reach a broker.
"""

from __future__ import annotations

from functools import lru_cache

from app.execution.adapters import default_simulated_venue
from app.execution.gateway import ExecutionGateway


@lru_cache(maxsize=1)
def get_gateway() -> ExecutionGateway:
    return ExecutionGateway(adapters=(default_simulated_venue(),))
