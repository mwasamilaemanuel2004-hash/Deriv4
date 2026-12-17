"""The registry must describe the code, not a plan for it."""

import dataclasses
import unittest
from dataclasses import replace

import support  # noqa: F401  (must be imported before app modules)

from app.hmaca import discovery, probes, teams
from app.hmaca.contracts import ProbeResult, Severity, Team, TeamStatus
from app.orchestration.agent_policy import POLICIES


class RegistryTests(unittest.TestCase):
    def test_every_declared_probe_exists(self) -> None:
        for team in teams.TEAMS:
            for name in team.probe_names:
                self.assertIn(name, probes.PROBES, f"{team.team_id} declares {name}")

    def test_every_declared_agent_is_registered(self) -> None:
        for team in teams.TEAMS:
            for agent_id in team.agents:
                self.assertIn(agent_id, POLICIES, f"{team.team_id} names {agent_id}")

    def test_the_registry_reports_no_blocker(self) -> None:
        report = discovery.inspect()
        blockers = [finding for finding in report.findings if finding.severity is Severity.BLOCKER]
        self.assertEqual(blockers, [], [finding.detail for finding in blockers])

    def test_every_team_is_verified_and_says_what_that_covers(self) -> None:
        report = discovery.inspect()
        self.assertEqual(len(report.teams), len(teams.TEAMS))
        for team in report.teams:
            self.assertIs(team.status, TeamStatus.VERIFIED, f"{team.team.team_id}: {team.reason}")
            self.assertTrue(team.team.verification_scope, team.team.team_id)
            self.assertTrue(team.probes, team.team.team_id)

    def test_a_team_without_probes_stays_registered(self) -> None:
        team = Team(
            team_id="probe.only",
            department="None",
            level="L2",
            supervisor=None,
            purpose="a team nobody exercises",
            modules=("app/hmaca/contracts.py",),
        )
        status, reason = discovery._status((), None)
        self.assertIs(status, TeamStatus.REGISTERED)
        self.assertIn("no probe", reason)
        self.assertEqual(team.probe_names, ())

    def test_a_failing_probe_degrades_the_team(self) -> None:
        failed = ProbeResult(team_id="x", claim="claim", passed=False, detail="broken")
        status, reason = discovery._status((failed,), None)
        self.assertIs(status, TeamStatus.DEGRADED)
        self.assertIn("claim", reason)

    def test_a_missing_supervisor_blocks_a_team(self) -> None:
        status, reason = discovery._status((), "supervisor nobody is not a registered agent")
        self.assertIs(status, TeamStatus.BLOCKED)
        self.assertIn("nobody", reason)

    def test_the_hierarchy_has_no_dangling_supervisor(self) -> None:
        self.assertEqual(discovery.hierarchy_findings(), ())

    def test_every_agent_reports_to_a_registered_supervisor(self) -> None:
        for agent_id, policy in POLICIES.items():
            if policy.supervisor is None or policy.supervisor == "mother_brain":
                continue
            self.assertIn(policy.supervisor, POLICIES, agent_id)

    def test_an_absent_department_is_reported_as_a_finding(self) -> None:
        report = discovery.inspect()
        codes = {finding.code for finding in report.findings}
        self.assertIn("department_absent", codes)
        self.assertTrue(teams.ABSENT_DEPARTMENTS)

    def test_an_unknown_team_is_not_found(self) -> None:
        self.assertIsNone(discovery.team_report("does.not.exist"))

    def test_a_probe_that_raises_is_a_failure_not_a_skip(self) -> None:
        original = probes.PROBES["buddy.routes_differ"]
        probes.PROBES["buddy.routes_differ"] = lambda: 1 / 0  # type: ignore[assignment]
        try:
            results = discovery._run_probes("ux.buddy", ("buddy.routes_differ",))
        finally:
            probes.PROBES["buddy.routes_differ"] = original
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0].passed)
        self.assertIn("ZeroDivisionError", results[0].detail)

    def test_the_report_carries_counts_and_a_scope_note(self) -> None:
        payload = discovery.inspect().as_dict()
        self.assertEqual(sum(payload["counts"].values()), len(teams.TEAMS))
        self.assertIn("only the declared scope", str(payload["note"]))

    def test_a_team_declaration_is_immutable(self) -> None:
        team = teams.TEAMS[0]
        with self.assertRaises(dataclasses.FrozenInstanceError):
            replace(team, team_id="changed").purpose = "mutated"  # type: ignore[misc]


if __name__ == "__main__":
    unittest.main()
