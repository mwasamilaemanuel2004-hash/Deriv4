"""BT - the terminal-intelligence specialist's backend.

Three public pieces:

* ``contracts`` - evidence, findings, conflicts and the report type. A claim without a
  source cannot be constructed.
* ``engine.brief`` - turns a candle snapshot into a brief, or refuses with a named code.
* ``engine.policy`` - the freshness rule, exposed so a caller can read the same limits
  the engine enforces.
"""

from app.intelligence.bt.contracts import (
    BTRefusal,
    BTReport,
    Conflict,
    Evidence,
    EvidenceKind,
    Finding,
    RefusalCode,
)
from app.intelligence.bt.engine import MIN_BARS, Snapshot, brief, policy

__all__ = [
    "BTRefusal",
    "BTReport",
    "Conflict",
    "Evidence",
    "EvidenceKind",
    "Finding",
    "MIN_BARS",
    "RefusalCode",
    "Snapshot",
    "brief",
    "policy",
]
