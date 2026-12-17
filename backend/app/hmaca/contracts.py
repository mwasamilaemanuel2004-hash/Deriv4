"""Types shared by the registry, the probes and the discovery report."""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal


class TeamStatus(StrEnum):
    """How much is actually known about a team, weakest claim first.

    ``REGISTERED`` means the team is described in code. ``VERIFIED`` is only
    reachable by running probes; it is never assigned by hand.
    """

    PLANNED = "PLANNED"
    REGISTERED = "REGISTERED"
    IMPLEMENTED = "IMPLEMENTED"
    ACTIVE = "ACTIVE"
    TESTED = "TESTED"
    VERIFIED = "VERIFIED"
    DEGRADED = "DEGRADED"
    BLOCKED = "BLOCKED"
    DISABLED = "DISABLED"
    UNAVAILABLE = "UNAVAILABLE"


class Severity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    BLOCKER = "blocker"


@dataclass(frozen=True)
class Team:
    """A declared unit of the hierarchy, tied to the modules that implement it."""

    team_id: str
    department: str
    level: Literal["L1", "L2", "L3", "L4"]
    supervisor: str | None
    purpose: str
    modules: tuple[str, ...]
    agents: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()
    input_contracts: tuple[str, ...] = ()
    output_contracts: tuple[str, ...] = ()
    #: Job kinds this team owns in the worker registry. Verified against the live
    #: registry, so a kind that is renamed shows up as a failed probe.
    job_kinds: tuple[str, ...] = ()
    #: Test modules that exercise this team. Verified to exist on disk.
    test_modules: tuple[str, ...] = ()
    #: Maintained by hand. Nothing probes it, so it is reported as declared.
    improvement_history: tuple[str, ...] = ()
    verification_scope: str = ""
    known_weaknesses: tuple[str, ...] = ()
    probe_names: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "team_id": self.team_id,
            "department": self.department,
            "level": self.level,
            "supervisor": self.supervisor,
            "purpose": self.purpose,
            "modules": list(self.modules),
            "agents": list(self.agents),
            "dependencies": list(self.dependencies),
            "input_contracts": list(self.input_contracts),
            "output_contracts": list(self.output_contracts),
            "job_kinds": list(self.job_kinds),
            "test_modules": list(self.test_modules),
            "improvement_history": list(self.improvement_history),
            "verification_scope": self.verification_scope,
            "known_weaknesses": list(self.known_weaknesses),
        }


@dataclass(frozen=True)
class ProbeResult:
    """The outcome of running one claim against the live code."""

    team_id: str
    claim: str
    passed: bool
    detail: str

    def as_dict(self) -> dict[str, object]:
        return {
            "team_id": self.team_id,
            "claim": self.claim,
            "passed": self.passed,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class Finding:
    """A defect discovered while inspecting, with the evidence that found it."""

    code: str
    severity: Severity
    team_id: str | None
    detail: str
    evidence: str

    def as_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "severity": self.severity.value,
            "team_id": self.team_id,
            "detail": self.detail,
            "evidence": self.evidence,
        }


@dataclass(frozen=True)
class TeamReport:
    team: Team
    status: TeamStatus
    probes: tuple[ProbeResult, ...] = ()
    findings: tuple[Finding, ...] = field(default_factory=tuple)
    reason: str = ""
    #: Wall time the team's probes took in this call. Reported by the capability
    #: view; it measures the probes, not the team's own work.
    elapsed_ms: float = 0.0

    @property
    def passed_probes(self) -> int:
        return sum(1 for probe in self.probes if probe.passed)

    def as_dict(self) -> dict[str, object]:
        return {
            **self.team.as_dict(),
            "status": self.status.value,
            "reason": self.reason,
            "probes": [probe.as_dict() for probe in self.probes],
            "probes_passed": self.passed_probes,
            "probes_total": len(self.probes),
            "findings": [finding.as_dict() for finding in self.findings],
        }


@dataclass(frozen=True)
class RegistryReport:
    teams: tuple[TeamReport, ...]
    findings: tuple[Finding, ...]
    generated_at: str
    note: str

    def counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for report in self.teams:
            counts[report.status.value] = counts.get(report.status.value, 0) + 1
        return dict(sorted(counts.items()))

    def as_dict(self) -> dict[str, object]:
        return {
            "generated_at": self.generated_at,
            "counts": self.counts(),
            "teams": [team.as_dict() for team in self.teams],
            "findings": [finding.as_dict() for finding in self.findings],
            "note": self.note,
        }
