"""Venue adapters.

The only adapter in this release is a deterministic simulator. It exists so the
gateway, the lifecycle and the reconciliation logic can be exercised end to end
without a broker. It claims ``simulation_only`` and nothing else: no simulated
fill is evidence about a real venue.
"""

from app.execution.adapters.simulated import (
    CancelBehaviour,
    FillBehaviour,
    SimulatedVenue,
    SimulatedVenueConfig,
    default_simulated_venue,
)

__all__ = [
    "CancelBehaviour",
    "FillBehaviour",
    "SimulatedVenue",
    "SimulatedVenueConfig",
    "default_simulated_venue",
]
