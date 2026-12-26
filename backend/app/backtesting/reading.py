"""Reading a stored proof report.

The gate, the weakness rules and the comparison all read the same mapping —
``ProofReport.as_dict`` as stored in ``BacktestRecord.metrics``. This module is the
single reader, so a change to the report shape is made once. It is deliberately
tolerant: a missing or malformed block becomes empty rather than raising, because
an older record may predate a field.
"""

from typing import Any


def number(value: object) -> float | None:
    """A float, or ``None`` when the value is absent, a bool, or not numeric."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def block(report: dict[str, Any], key: str) -> dict[str, Any]:
    value = report.get(key)
    return dict(value) if isinstance(value, dict) else {}


def windows(report: dict[str, Any]) -> list[dict[str, Any]]:
    value = report.get("walk_forward")
    if not isinstance(value, list):
        return []
    return [dict(item) for item in value if isinstance(item, dict)]


def sensitivity_flips(report: dict[str, Any]) -> list[str]:
    """Parameters whose neighbouring values disagree on the sign of profit.

    The sensitivity block is keyed ``"<param>@<value>"``. Values are grouped by
    parameter, and a group that spans both a profit and a loss is a sign flip.
    """

    grouped: dict[str, list[float]] = {}
    for key, value in block(report, "sensitivity").items():
        if not isinstance(value, dict):
            continue
        net = number(value.get("net_profit"))
        if net is not None:
            grouped.setdefault(str(key).split("@", 1)[0], []).append(net)
    return [
        name
        for name, values in grouped.items()
        if values and any(value > 0 for value in values) and any(value <= 0 for value in values)
    ]
