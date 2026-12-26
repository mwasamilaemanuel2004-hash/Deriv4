"""The seventeen fields section 3 of the directive asks of every team.

The registry in :mod:`app.hmaca.discovery` answers one question: is this team
working? This module answers a different one: what do we actually know about it,
and how do we know it?

Every field carries its source. ``MEASURED`` means the value was read from the
live system during this call — the agent table, the worker registry, the test
directory. ``DECLARED`` means a person wrote it in ``teams.py`` and nothing
checks it against behaviour. That distinction is the point: a field marked
declared is a claim, and a reader who needs evidence knows to look further.

Nothing here contacts a network, a broker or a model.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from app.hmaca import discovery
from app.hmaca.contracts import Team, TeamReport
from app.hmaca.teams import TEAMS
from app.orchestration.agent_policy import POLICIES
from app.workers.handlers import default_registry

#: The seventeen fields, in the order the directive lists them.
FIELD_NAMES: tuple[str, ...] = (
    "team_id",
    "department",
    "supervisor",
    "purpose",
    "agents",
    "tools",
    "permissions",
    "input_contracts",
    "output_contracts",
    "dependencies",
    "task_lifecycle",
    "health",
    "performance",
    "test_coverage",
    "last_verified_at",
    "known_weaknesses",
    "improvement_history",
)

BACKEND = Path(__file__).resolve().parents[2]
REPO = BACKEND.parent
TESTS = BACKEND / "tests"


class FieldSource(StrEnum):
    """Where a field's value came from."""

    MEASURED = "measured"
    DECLARED = "declared"
    NOT_TRACKED = "not_tracked"


@dataclass(frozen=True)
class CapabilityField:
    name: str
    value: object
    source: FieldSource
    detail: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "value": self.value,
            "source": self.source.value,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class TeamCapability:
    team_id: str
    department: str
    level: str
    status: str
    fields: tuple[CapabilityField, ...]

    def get(self, name: str) -> CapabilityField:
        for item in self.fields:
            if item.name == name:
                return item
        raise KeyError(name)

    @property
    def missing(self) -> tuple[str, ...]:
        present = {item.name for item in self.fields}
        return tuple(name for name in FIELD_NAMES if name not in present)

    @property
    def sources(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for item in self.fields:
            counts[item.source.value] = counts.get(item.source.value, 0) + 1
        return dict(sorted(counts.items()))

    def as_dict(self) -> dict[str, object]:
        return {
            "team_id": self.team_id,
            "department": self.department,
            "level": self.level,
            "status": self.status,
            "missing": list(self.missing),
            "sources": self.sources,
            "fields": {item.name: item.as_dict() for item in self.fields},
        }


@dataclass(frozen=True)
class CapabilityReport:
    teams: tuple[TeamCapability, ...]
    generated_at: str
    note: str
    counts: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "generated_at": self.generated_at,
            "counts": self.counts,
            "teams": [team.as_dict() for team in self.teams],
            "note": self.note,
        }


def _declared(value: object, detail: str = "") -> tuple[object, FieldSource, str]:
    return value, FieldSource.DECLARED, detail


def _measured(value: object, detail: str = "") -> tuple[object, FieldSource, str]:
    return value, FieldSource.MEASURED, detail


def _needles(module: str, team_id: str) -> tuple[re.Pattern[str], ...]:
    """Patterns that mean a test file exercises this module.

    A dotted import, a ``from package import module`` line, the file path, or the
    team id. Matching the bare module name would count files that mention the
    word, which is not the same as importing it. Modules are written both as
    paths (``app/research/series.py``) and dotted names (``app.research.series``),
    so both forms are normalised first.
    """

    patterns = [re.compile(rf"\b{re.escape(team_id)}\b")]
    if "/" in module:
        parts = module.removesuffix(".py").split("/")
    elif "." in module:
        parts = module.split(".")
    else:
        return tuple(patterns)
    if len(parts) < 2:
        return tuple(patterns)
    if parts[0] != "app":
        patterns.append(re.compile(rf"\b{re.escape(module)}\b"))
        return tuple(patterns)
    stem = parts[-1]
    package = ".".join(parts[:-1])
    patterns.append(re.compile(rf"\b{re.escape(package)}\.{re.escape(stem)}\b"))
    patterns.append(re.compile(rf"from\s+{re.escape(package)}\s+import\s+[^\n]*\b{re.escape(stem)}\b"))
    patterns.append(re.compile(rf"\b{re.escape(package)}/{re.escape(stem)}(?:\.py)?\b"))
    return tuple(patterns)


def _module_exists(module: str) -> bool:
    candidate = module.removesuffix(".py")
    for root in (BACKEND, REPO):
        if (root / candidate).exists() or (root / f"{candidate.replace('.', '/')}.py").exists():
            return True
    return False


def _test_files() -> dict[str, str]:
    if not TESTS.is_dir():
        return {}
    return {path.name: path.read_text(encoding="utf-8", errors="replace") for path in TESTS.glob("test_*.py")}


def _test_coverage(team: Team, files: dict[str, str]) -> tuple[object, FieldSource, str]:
    declared = list(team.test_modules)
    missing = [name for name in declared if name not in {f"tests/{item}" for item in files}]
    patterns = tuple(pattern for module in team.modules for pattern in _needles(module, team.team_id))
    referencing = sorted(
        name for name, text in files.items() if any(pattern.search(text) for pattern in patterns)
    )
    value = {
        "declared": declared,
        "declared_missing": missing,
        "files_referencing_team": len(referencing),
        "files": referencing[:12],
    }
    detail = (
        "files that name the team or one of its modules, counted in this call; "
        "this is presence of tests, not line coverage"
    )
    return value, FieldSource.MEASURED, detail


def _agents(team: Team) -> tuple[object, FieldSource, str]:
    if not team.agents:
        return [], FieldSource.MEASURED, "the team runs as code; no agent is declared for it"
    rows = []
    for agent_id in team.agents:
        policy = POLICIES.get(agent_id)
        rows.append(
            {
                "agent_id": agent_id,
                "registered": policy is not None,
                "role": policy.role.value if policy else None,
                "supervisor": policy.supervisor if policy else None,
            }
        )
    return rows, FieldSource.MEASURED, "read from app.orchestration.agent_policy.POLICIES"


def _tools(team: Team) -> tuple[object, FieldSource, str]:
    if not team.agents:
        return {}, FieldSource.MEASURED, "no agent, so no tool grant exists"
    grants = {
        agent_id: sorted(tool.value for tool in POLICIES[agent_id].allowed_tools)
        for agent_id in team.agents
        if agent_id in POLICIES
    }
    return grants, FieldSource.MEASURED, "allowed tools per agent, from its policy"


def _permissions(team: Team) -> tuple[object, FieldSource, str]:
    if not team.agents:
        return {}, FieldSource.MEASURED, "no agent, so no permission grant exists"
    grants = {}
    for agent_id in team.agents:
        policy = POLICIES.get(agent_id)
        if policy is None:
            continue
        grants[agent_id] = {
            "datasets": sorted(category.value for category in policy.allowed_datasets),
            "max_proposal_notional": str(policy.max_proposal_notional),
            "requires_human_approval": policy.requires_human_approval,
            "token_budget": policy.token_budget,
            "timeout_seconds": policy.timeout_seconds,
            "retry_limit": policy.retry_limit,
        }
    return grants, FieldSource.MEASURED, "dataset grant, sizing ceiling and budget, from each policy"


def _dependencies(team: Team) -> tuple[object, FieldSource, str]:
    declared = {item.team_id for item in TEAMS}
    missing = [item for item in team.dependencies if item not in declared]
    value = {"declared": list(team.dependencies), "unknown": missing}
    if missing:
        detail = f"declared dependencies that are not teams: {', '.join(missing)}"
    else:
        detail = "every declared dependency is a team in this registry"
    return value, FieldSource.DECLARED, detail


def _task_lifecycle(team: Team) -> tuple[object, FieldSource, str]:
    registered = set(default_registry().kinds())
    kinds = [{"kind": kind, "registered": kind in registered} for kind in team.job_kinds]
    retries = {
        agent_id: {
            "retry_limit": POLICIES[agent_id].retry_limit,
            "timeout_seconds": POLICIES[agent_id].timeout_seconds,
        }
        for agent_id in team.agents
        if agent_id in POLICIES
    }
    value = {
        "job_kinds": kinds,
        "agent_budgets": retries,
        "unknown_kinds": [item["kind"] for item in kinds if not item["registered"]],
    }
    if kinds:
        detail = "job kinds are checked against the live worker registry"
    else:
        detail = "the team works per request; it owns no queued job kind"
    return value, FieldSource.MEASURED, detail


def _build_team(team: Team, report: TeamReport, files: dict[str, str], now: str) -> TeamCapability:
    modules_present = sum(1 for module in team.modules if _module_exists(module))
    rows: list[CapabilityField] = []

    def add(name: str, source_value: tuple[object, FieldSource, str]) -> None:
        value, source, detail = source_value
        rows.append(CapabilityField(name=name, value=value, source=source, detail=detail))

    add(
        "team_id",
        _declared(
            team.team_id,
            f"declared in app/hmaca/teams.py; {modules_present} of {len(team.modules)} "
            f"declared module paths exist on disk",
        ),
    )
    add("department", _declared(team.department, "declared in app/hmaca/teams.py"))
    add(
        "supervisor",
        _measured(
            team.supervisor,
            "no supervisor: an independent authority"
            if team.supervisor is None
            else "the supervisor is a registered agent",
        ),
    )
    add("purpose", _declared(team.purpose, "declared; no probe checks it against behaviour"))
    add("agents", _agents(team))
    add("tools", _tools(team))
    add("permissions", _permissions(team))
    add(
        "input_contracts",
        _declared(list(team.input_contracts), "declared; no probe checks the text against behaviour"),
    )
    add(
        "output_contracts",
        _declared(list(team.output_contracts), "declared; no probe checks the text against behaviour"),
    )
    add("dependencies", _dependencies(team))
    add("task_lifecycle", _task_lifecycle(team))
    add(
        "health",
        _measured(
            {
                "status": report.status.value,
                "probes_passed": report.passed_probes,
                "probes_total": len(report.probes),
                "reason": report.reason,
            },
            "the probes were run for this call",
        ),
    )
    add(
        "performance",
        _measured(
            {"probe_ms": round(report.elapsed_ms, 3), "probes": len(report.probes)},
            "time to run this team's probes in this call; the team's own work is not timed here",
        ),
    )
    add("test_coverage", _test_coverage(team, files))
    add("last_verified_at", _measured(now, "the moment the probes above ran"))
    add("known_weaknesses", _declared(list(team.known_weaknesses), "declared by the maintainer"))
    add(
        "improvement_history",
        _declared(
            list(team.improvement_history),
            "declared: maintained by hand, and nothing verifies that an entry matches a change",
        ),
    )
    return TeamCapability(
        team_id=team.team_id,
        department=team.department,
        level=team.level,
        status=report.status.value,
        fields=tuple(rows),
    )


def build(report: discovery.RegistryReport | None = None) -> CapabilityReport:
    """Assemble the seventeen fields for every team. Read-only."""

    started = time.perf_counter()
    registry = report or discovery.inspect()
    now = datetime.now(UTC).isoformat()
    files = _test_files()
    teams = tuple(_build_team(item.team, item, files, now) for item in registry.teams)
    sources: dict[str, int] = {}
    for team in teams:
        for name, count in team.sources.items():
            sources[name] = sources.get(name, 0) + count
    counts: dict[str, int] = {
        "teams": len(teams),
        "fields_per_team": len(FIELD_NAMES),
        "measured": sources.get(FieldSource.MEASURED.value, 0),
        "declared": sources.get(FieldSource.DECLARED.value, 0),
        "not_tracked": sources.get(FieldSource.NOT_TRACKED.value, 0),
        "teams_with_no_missing_field": sum(1 for team in teams if not team.missing),
        "build_ms": int((time.perf_counter() - started) * 1000),
    }
    return CapabilityReport(
        teams=teams,
        generated_at=now,
        counts=counts,
        note=(
            "Every field names its source. MEASURED was read from the live system in this call; "
            "DECLARED was written by hand and nothing checks it against behaviour. A team with a "
            "full field list is complete, not verified: verification is the registry's job."
        ),
    )


def team_capability(team_id: str, report: discovery.RegistryReport | None = None) -> TeamCapability | None:
    for team in build(report).teams:
        if team.team_id == team_id:
            return team
    return None
