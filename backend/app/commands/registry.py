"""A command registry that refuses rather than pretends.

Each command declares what it needs and what it does. Read-only commands return data assembled
from the live registries; commands that would change state are declared DISABLED with the exact
reason, because printing "restarting" without restarting anything is worse than saying no.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import text

from app.accounts.venues import VENUES
from app.quant.registry import CAPABILITIES, Status

LOGGER = logging.getLogger("mwasa.commands")
BACKEND = Path(__file__).resolve().parents[2]
ENVIRONMENT_JSON = BACKEND.parent / "docs/operations/environment.json"


class UnknownCommand(KeyError):
    """No command is registered under that name."""


class InvalidArguments(ValueError):
    """The command received an argument it does not accept."""


@dataclass(frozen=True)
class Context:
    actor_id: int
    actor_email: str
    db: object  # Session; typed loosely so the registry imports no database layer

    def scalar(self, sql: str) -> object:
        return self.db.execute(text(sql)).scalar()  # type: ignore[attr-defined]


@dataclass(frozen=True)
class Command:
    name: str
    summary: str
    permission: str
    handler: Callable[[Context, dict[str, str]], dict[str, object]]
    state: str = "enabled"
    reason: str = ""
    args: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "name": f"/{self.name}",
            "summary": self.summary,
            "permission": self.permission,
            "state": self.state,
            "reason": self.reason,
            "args": list(self.args),
        }


def _capability_counts() -> dict[str, int]:
    counts: dict[str, int] = {}
    for capability in CAPABILITIES:
        counts[capability.status.value] = counts.get(capability.status.value, 0) + 1
    return counts


def cmd_help(ctx: Context, args: dict[str, str]) -> dict[str, object]:
    return {"commands": [command.as_dict() for command in REGISTRY.values()]}


def cmd_status(ctx: Context, args: dict[str, str]) -> dict[str, object]:
    return {
        "environment": os.environ.get("ENVIRONMENT", "unknown"),
        "live_trading_enabled": os.environ.get("LIVE_TRADING_ENABLED", "false").lower() == "true",
        "commands": len(REGISTRY),
        "capabilities": len(CAPABILITIES),
        "venues": len(VENUES),
        "checked_at": datetime.now(UTC).isoformat(),
    }


def cmd_health(ctx: Context, args: dict[str, str]) -> dict[str, object]:
    try:
        ctx.scalar("SELECT 1")
    except Exception as error:  # noqa: BLE001 - reported, not hidden
        return {"state": "degraded", "database": f"{type(error).__name__}: {error}"}
    return {"state": "ok", "database": "reachable"}


def cmd_capabilities(ctx: Context, args: dict[str, str]) -> dict[str, object]:
    wanted = args.get("status")
    rows = [
        capability.as_dict() for capability in CAPABILITIES if not wanted or capability.status.value == wanted
    ]
    return {
        "total": len(CAPABILITIES),
        "returned": len(rows),
        "by_status": _capability_counts(),
        "capabilities": rows,
    }


def cmd_gaps(ctx: Context, args: dict[str, str]) -> dict[str, object]:
    open_states = {Status.NOT_IMPLEMENTED, Status.DATA_REQUIRED}
    rows = [
        {
            "id": capability.key,
            "title": capability.title,
            "status": capability.status.value,
            "requirement": capability.data_requirement,
            "note": capability.notes,
        }
        for capability in CAPABILITIES
        if capability.status in open_states
    ]
    return {"open": len(rows), "gaps": rows, "note": "a closed gap needs evidence, not a status edit"}


def cmd_connectors(ctx: Context, args: dict[str, str]) -> dict[str, object]:
    implemented = sorted(name for name, spec in VENUES.items() if spec.implemented)
    blocked = sorted(name for name, spec in VENUES.items() if not spec.implemented)
    return {
        "venues": len(VENUES),
        "implemented": implemented,
        "blocked": blocked,
        "note": "a declared venue is not a connected venue",
    }


def cmd_environment(ctx: Context, args: dict[str, str]) -> dict[str, object]:
    if not ENVIRONMENT_JSON.exists():
        return {"status": "unverified", "reason": "run scripts/environment_inventory.py to probe the host"}
    inventory = json.loads(ENVIRONMENT_JSON.read_text())
    tools = inventory.get("tools", [])
    return {
        "status": "ok",
        "checked_at": inventory.get("checked_at"),
        "platform": inventory.get("platform"),
        "present": [tool["name"] for tool in tools if tool.get("status") == "present"],
        "absent": [tool["name"] for tool in tools if tool.get("status") == "absent"],
        "python_modules": inventory.get("python_modules", {}),
    }


def cmd_version(ctx: Context, args: dict[str, str]) -> dict[str, object]:
    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import version as package_version

    try:
        version = package_version("deriv4")
    except PackageNotFoundError:
        version = "unknown"
    return {"version": version, "python": sys.version.split()[0]}


def _disabled(reason: str) -> Callable[[Context, dict[str, str]], dict[str, object]]:
    def handler(ctx: Context, args: dict[str, str]) -> dict[str, object]:
        return {"state": "refused", "reason": reason}

    return handler


REGISTRY: dict[str, Command] = {
    command.name: command
    for command in (
        Command("help", "List every command, its permission and its state", "system.read", cmd_help),
        Command(
            "status", "Application status: environment, live flag, registry sizes", "system.read", cmd_status
        ),
        Command("health", "Database reachability, verified by a query", "system.read", cmd_health),
        Command("version", "Application and Python versions", "system.read", cmd_version),
        Command(
            "capabilities",
            "Capability register counts, optionally filtered by status",
            "system.read",
            cmd_capabilities,
            args=("status",),
        ),
        Command(
            "gaps", "Capabilities that are not implemented, blocked or data-required", "system.read", cmd_gaps
        ),
        Command("connectors", "Venue catalogue: implemented versus blocked", "system.read", cmd_connectors),
        Command(
            "environment", "Host inventory produced by an executed probe", "system.read", cmd_environment
        ),
        Command(
            "audit",
            "Audit trail",
            "audit.read",
            _disabled("the audit trail is read through /api/audit, which applies its own scope"),
        ),
        Command(
            "restart",
            "Restart the service",
            "system.operate",
            _disabled("a process cannot restart itself from inside a request; use the supervisor"),
            state="disabled",
            reason="a process cannot restart itself from inside a request; use the supervisor",
        ),
        Command(
            "shutdown",
            "Stop the service",
            "system.operate",
            _disabled("shutdown requires an operator action outside the API process"),
            state="disabled",
            reason="shutdown requires an operator action outside the process",
        ),
        Command(
            "kill-switch",
            "Stop all trading activity",
            "governance.operate",
            _disabled("trading stop is owned by /api/governance emergency stop, not by a command"),
            state="disabled",
            reason="the emergency stop lives in /api/governance; a second switch would be a second authority",
        ),
        Command(
            "deploy",
            "Deploy a release",
            "system.operate",
            _disabled("deployment runs in CI with repository credentials, not from a request"),
            state="disabled",
            reason="deployment runs in CI with repository credentials",
        ),
        Command(
            "install-dependencies",
            "Install missing toolchains",
            "system.operate",
            _disabled("installing system packages needs an administrator on the host"),
            state="disabled",
            reason="installing system packages needs an administrator on the host",
        ),
        Command(
            "order-submit",
            "Submit an order",
            "trade.write",
            _disabled("orders are routed only by the execution gateway after the hard risk gate"),
            state="disabled",
            reason="orders are routed only by the execution gateway after the hard risk gate",
        ),
    )
}


@dataclass
class Outcome:
    command: str
    status: str
    data: dict[str, object] = field(default_factory=dict)
    reason: str = ""
    duration_ms: int = 0

    def as_dict(self) -> dict[str, object]:
        return {
            "command": f"/{self.command}",
            "status": self.status,
            "data": self.data,
            "reason": self.reason or None,
            "duration_ms": self.duration_ms,
        }


def get(name: str) -> Command:
    key = name.strip().lstrip("/").lower()
    try:
        return REGISTRY[key]
    except KeyError as error:
        raise UnknownCommand(name) from error


def execute(name: str, *, context: Context, args: dict[str, str] | None = None) -> Outcome:
    command = get(name)
    supplied = dict(args or {})
    unknown = set(supplied) - set(command.args)
    if unknown:
        raise InvalidArguments(f"{command.name} does not accept {sorted(unknown)}")
    if command.state != "enabled":
        outcome = Outcome(command.name, "refused", reason=command.reason)
    else:
        started = time.perf_counter()
        data = command.handler(context, supplied)
        outcome = Outcome(
            command.name, "ok", data=data, duration_ms=int((time.perf_counter() - started) * 1000)
        )
        if data.get("state") == "refused":
            outcome.status = "refused"
            outcome.reason = str(data.get("reason", ""))
    LOGGER.info(
        "command", extra={"command": command.name, "actor": context.actor_id, "status": outcome.status}
    )
    return outcome
