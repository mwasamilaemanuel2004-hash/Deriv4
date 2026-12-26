"""Probe the host. A tool counts as present only when it executes and prints a version."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

PROBES: dict[str, tuple[str, tuple[str, ...]]] = {
    "python": ("python3", ("--version",)),
    "node": ("node", ("--version",)),
    "npm": ("npm", ("--version",)),
    "docker": ("docker", ("--version",)),
    "docker_compose": ("docker", ("compose", "version")),
    "git": ("git", ("--version",)),
    "java": ("java", ("-version",)),
    "gradle": ("gradle", ("--version",)),
    "android_sdk": ("sdkmanager", ("--version",)),
    "adb": ("adb", ("version",)),
    "psql": ("psql", ("--version",)),
    "sqlite3": ("sqlite3", ("--version",)),
    "chromium": ("chromium", ("--version",)),
    "google_chrome": ("google-chrome", ("--version",)),
    "make": ("make", ("--version",)),
    "gcc": ("gcc", ("--version",)),
    "ffmpeg": ("ffmpeg", ("-version",)),
}


@dataclass(frozen=True)
class Tool:
    name: str
    executable: str | None
    version: str | None
    status: str
    detail: str = ""


def _run(command: tuple[str, ...], timeout: float) -> tuple[int, str]:
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError) as error:
        return 127, f"{type(error).__name__}: {error}"
    return done.returncode, (done.stdout or done.stderr or "").strip().splitlines()[0:1][0] if (
        done.stdout or done.stderr
    ) else ""


def probe_tool(name: str, *, timeout: float = 10) -> Tool:
    executable, arguments = PROBES[name]
    path = shutil.which(executable)
    if path is None:
        return Tool(
            name=name, executable=None, version=None, status="absent", detail=f"{executable} is not on PATH"
        )
    code, output = _run((path, *arguments), timeout)
    if code != 0:
        return Tool(
            name=name, executable=path, version=None, status="broken", detail=f"exit {code}: {output[:120]}"
        )
    return Tool(name=name, executable=path, version=output[:80] or "unknown", status="present")


def probe_all(*, timeout: float = 10) -> dict[str, object]:
    tools = [probe_tool(name, timeout=timeout) for name in PROBES]
    try:
        import importlib.util

        modules = {
            module: importlib.util.find_spec(module) is not None
            for module in ("playwright", "MetaTrader5", "ib_insync", "ccxt", "torch")
        }
    except Exception:  # noqa: BLE001 - a probe never fails the report
        modules = {}
    machine: dict[str, object] = {
        "checked_at": datetime.now(UTC).isoformat(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python_runtime": platform.python_version(),
        "cpu_count": None,
        "tools": [asdict(tool) for tool in tools],
        "python_modules": modules,
    }
    machine["cpu_count"] = os.cpu_count()
    return machine


def summary(inventory: dict[str, object]) -> dict[str, int]:
    tools = inventory.get("tools", [])
    counts: dict[str, int] = {}
    for tool in tools if isinstance(tools, list) else []:
        status = str(tool.get("status"))
        counts[status] = counts.get(status, 0) + 1
    return counts


def dumps(inventory: dict[str, object]) -> str:
    return json.dumps(inventory, indent=2, sort_keys=True)
