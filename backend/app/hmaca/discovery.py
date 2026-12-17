"""Inspect the live system and report what is true about each team.

The report is built by running probes, not by reading the declarations. A team
whose probes all pass is ``VERIFIED`` for its declared scope; a team with a
failing probe is ``DEGRADED``; a team whose supervisor is not a registered agent
is ``BLOCKED`` whatever its probes say, because nothing above it can delegate to
it.

Structural defects are reported as findings so the same call that scores the
teams also produces the work list.
"""

import time
from datetime import UTC, datetime

from app.hmaca.contracts import (
    Finding,
    ProbeResult,
    RegistryReport,
    Severity,
    TeamReport,
    TeamStatus,
)
from app.hmaca.probes import PROBES
from app.hmaca.teams import ABSENT_DEPARTMENTS, TEAMS
from app.orchestration.agent_policy import POLICIES


def hierarchy_findings() -> tuple[Finding, ...]:
    """Defects in the delegation graph itself."""

    findings: list[Finding] = []
    for agent_id, policy in sorted(POLICIES.items()):
        supervisor = policy.supervisor
        if supervisor is None:
            continue
        if supervisor == "mother_brain":
            continue
        if supervisor not in POLICIES:
            findings.append(
                Finding(
                    code="dangling_supervisor",
                    severity=Severity.BLOCKER,
                    team_id="agent.intelligence",
                    detail=(
                        f"agent {agent_id} reports to {supervisor}, which is not a registered "
                        f"agent, so no delegation chain exists above {agent_id}"
                    ),
                    evidence="app/orchestration/agent_policy.py POLICIES",
                )
            )
    return tuple(findings)


def _supervisor_blocked(team_supervisor: str | None) -> str | None:
    if team_supervisor is None or team_supervisor == "mother_brain":
        return None
    if team_supervisor in POLICIES:
        return None
    return f"supervisor {team_supervisor} is not a registered agent"


def _run_probes(team_id: str, names: tuple[str, ...]) -> tuple[ProbeResult, ...]:
    results: list[ProbeResult] = []
    for name in names:
        probe = PROBES.get(name)
        if probe is None:
            results.append(
                ProbeResult(
                    team_id=team_id,
                    claim=f"probe {name} is declared",
                    passed=False,
                    detail="the team declares a probe that does not exist",
                )
            )
            continue
        try:
            results.append(probe())
        except Exception as error:  # a probe that cannot run is a failure, not a skip
            results.append(
                ProbeResult(
                    team_id=team_id,
                    claim=f"probe {name} runs",
                    passed=False,
                    detail=f"{type(error).__name__}: {error}",
                )
            )
    return tuple(results)


def _status(probes: tuple[ProbeResult, ...], blocked: str | None) -> tuple[TeamStatus, str]:
    if blocked:
        return TeamStatus.BLOCKED, blocked
    if not probes:
        return TeamStatus.REGISTERED, "declared, with no probe that exercises it"
    failed = [probe for probe in probes if not probe.passed]
    if failed:
        return (
            TeamStatus.DEGRADED,
            f"{len(failed)} of {len(probes)} probes failed: " + "; ".join(probe.claim for probe in failed),
        )
    return TeamStatus.VERIFIED, f"all {len(probes)} probes passed"


def inspect() -> RegistryReport:
    """Build the registry by running every probe. No I/O beyond reading files."""

    findings: list[Finding] = list(hierarchy_findings())
    reports: list[TeamReport] = []

    for team in TEAMS:
        probe_started = time.perf_counter()
        probes = _run_probes(team.team_id, team.probe_names)
        elapsed_ms = (time.perf_counter() - probe_started) * 1000
        blocked = _supervisor_blocked(team.supervisor)
        status, reason = _status(probes, blocked)
        team_findings: list[Finding] = []
        if blocked:
            team_findings.append(
                Finding(
                    code="unreachable_team",
                    severity=Severity.BLOCKER,
                    team_id=team.team_id,
                    detail=f"{team.team_id} cannot be delegated to: {blocked}",
                    evidence=f"app/hmaca/teams.py {team.team_id}.supervisor",
                )
            )
        for probe in probes:
            if not probe.passed:
                team_findings.append(
                    Finding(
                        code="probe_failed",
                        severity=Severity.WARNING,
                        team_id=team.team_id,
                        detail=f"{probe.claim}: {probe.detail}",
                        evidence="app/hmaca/probes.py",
                    )
                )
        findings.extend(team_findings)
        reports.append(
            TeamReport(
                team=team,
                status=status,
                probes=probes,
                findings=tuple(team_findings),
                reason=reason,
                elapsed_ms=elapsed_ms,
            )
        )

    for department, reason in ABSENT_DEPARTMENTS.items():
        findings.append(
            Finding(
                code="department_absent",
                severity=Severity.INFO,
                team_id=None,
                detail=f"{department}: {reason}",
                evidence="app/hmaca/teams.py ABSENT_DEPARTMENTS",
            )
        )

    return RegistryReport(
        teams=tuple(reports),
        findings=tuple(findings),
        generated_at=datetime.now(UTC).isoformat(),
        note=(
            "Statuses are computed by running the probes in this request. VERIFIED covers "
            "only the declared scope of a team, never the whole department, and no probe "
            "contacts a broker, a provider or a language model."
        ),
    )


def team_report(team_id: str) -> TeamReport | None:
    for report in inspect().teams:
        if report.team.team_id == team_id:
            return report
    return None
