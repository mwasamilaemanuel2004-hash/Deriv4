"""The capability view: seventeen fields per team, each labelled with its source."""

import unittest

import support  # noqa: F401  (must be imported before app modules)

from app.hmaca import capability, discovery, teams
from app.hmaca.capability import FIELD_NAMES, FieldSource, TeamCapability
from app.workers.handlers import default_registry


class CapabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.report = discovery.inspect()
        cls.view = capability.build(cls.report)

    def test_the_directive_lists_seventeen_fields(self) -> None:
        self.assertEqual(len(FIELD_NAMES), 17)
        self.assertEqual(len(set(FIELD_NAMES)), 17)

    def test_every_team_fills_every_field(self) -> None:
        self.assertEqual(len(self.view.teams), len(teams.TEAMS))
        for team in self.view.teams:
            self.assertEqual(team.missing, (), f"{team.team_id} is missing {team.missing}")
            self.assertEqual(len(team.fields), 17)

    def test_the_counts_cover_every_field_of_every_team(self) -> None:
        counts = self.view.counts
        total = counts["measured"] + counts["declared"] + counts["not_tracked"]
        self.assertEqual(total, counts["teams"] * counts["fields_per_team"])
        self.assertEqual(counts["teams_with_no_missing_field"], counts["teams"])
        self.assertGreater(counts["measured"], 0)
        self.assertGreater(counts["declared"], 0)

    def test_measured_fields_come_from_the_live_system(self) -> None:
        for team in self.view.teams:
            for name in (
                "supervisor",
                "agents",
                "tools",
                "permissions",
                "task_lifecycle",
                "health",
                "performance",
                "test_coverage",
                "last_verified_at",
            ):
                self.assertIs(team.get(name).source, FieldSource.MEASURED, f"{team.team_id}.{name}")

    def test_declared_fields_say_they_are_declared(self) -> None:
        for team in self.view.teams:
            for name in ("purpose", "input_contracts", "output_contracts", "improvement_history"):
                field = team.get(name)
                self.assertIs(field.source, FieldSource.DECLARED, f"{team.team_id}.{name}")
                self.assertIn("declared", field.detail, f"{team.team_id}.{name}")

    def test_health_matches_the_registry(self) -> None:
        for view_team, report_team in zip(self.view.teams, self.report.teams, strict=True):
            health = view_team.get("health").value
            self.assertEqual(health["status"], report_team.status.value)
            self.assertEqual(health["probes_total"], len(report_team.probes))

    def test_performance_reports_the_probe_time_of_the_supplied_report(self) -> None:
        for view_team, report_team in zip(self.view.teams, self.report.teams, strict=True):
            performance = view_team.get("performance").value
            self.assertAlmostEqual(performance["probe_ms"], round(report_team.elapsed_ms, 3))

    def test_every_declared_job_kind_is_registered(self) -> None:
        kinds = set(default_registry().kinds())
        for team, view in zip(teams.TEAMS, self.view.teams, strict=True):
            lifecycle = view.get("task_lifecycle")
            self.assertEqual(lifecycle.value["unknown_kinds"], [], team.team_id)
            for kind in team.job_kinds:
                self.assertIn(kind, kinds, f"{team.team_id} names {kind}")

    def test_test_coverage_finds_the_declared_modules_and_some_files(self) -> None:
        by_id = {team.team_id: team for team in self.view.teams}
        for team in teams.TEAMS:
            coverage = by_id[team.team_id].get("test_coverage").value
            self.assertEqual(coverage["declared_missing"], [], team.team_id)
            self.assertEqual(coverage["declared"], list(team.test_modules))
        trading = by_id["trading.intelligence"].get("test_coverage").value
        self.assertGreater(trading["files_referencing_team"], 0)

    def test_agents_and_tools_come_from_the_policy_table(self) -> None:
        by_id = {team.team_id: team for team in self.view.teams}
        agents = by_id["agent.intelligence"].get("agents").value
        self.assertTrue(agents)
        for row in agents:
            self.assertTrue(row["registered"], row["agent_id"])
        tools = by_id["agent.intelligence"].get("tools").value
        self.assertIn("buddy", tools)
        self.assertNotIn("propose_order", tools["buddy"])

    def test_a_team_without_agents_says_so_instead_of_leaving_it_empty(self) -> None:
        by_id = {team.team_id: team for team in self.view.teams}
        agents = by_id["risk.guardian"].get("agents")
        self.assertEqual(agents.value, [])
        self.assertIn("no agent is declared", agents.detail)

    def test_an_unknown_dependency_would_be_reported(self) -> None:
        declared = {team.team_id for team in teams.TEAMS}
        for team in self.view.teams:
            value = team.get("dependencies").value
            for name in value["declared"]:
                self.assertIn(name, declared, team.team_id)
            self.assertEqual(value["unknown"], [])

    def test_an_unknown_team_has_no_capability_record(self) -> None:
        self.assertIsNone(capability.team_capability("does.not.exist", self.report))

    def test_the_report_says_which_fields_are_claims(self) -> None:
        self.assertIn("MEASURED", self.view.note)
        self.assertIn("DECLARED", self.view.note)

    def test_the_capability_record_is_read_only(self) -> None:
        record = self.view.teams[0]
        self.assertIsInstance(record, TeamCapability)
        with self.assertRaises(AttributeError):
            record.status = "VERIFIED"  # type: ignore[misc]


if __name__ == "__main__":
    unittest.main()
