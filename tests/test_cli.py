"""Tests for the command-line interface."""

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from gatehouse.audit import AuditLog
from gatehouse.cli import main
from gatehouse.gate import Gate
from gatehouse.policy import PolicyEngine
from gatehouse.registry import Registry

POLICY = """\
version: 1
name: travel-demo
tools:
  search_flights: {mutating: false}
  book_flight: {mutating: true}
rules:
  - id: allow-search
    tools: [search_flights]
    disposition: allow
  - id: book-within-budget
    tools: [book_flight]
    disposition: allow
    params:
      price: {max: 500}
    limits:
      - {cumulative: price, max: 1000, per: session}
"""

REGISTRY = """\
agents:
  - id: trip-planner
    owner: ops@example.test
    tier: governed
    allowed_tools: ["*"]
  - id: junior-bot
    owner: ops@example.test
    tier: supervised
    allowed_tools: ["*"]
"""


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def files(tmp_path: Path) -> dict[str, Path]:
    policy = tmp_path / "policy.yaml"
    policy.write_text(POLICY)
    registry = tmp_path / "agents.yaml"
    registry.write_text(REGISTRY)
    return {"policy": policy, "registry": registry, "dir": tmp_path}


class TestCheck:
    def test_allowed_action_exits_zero(self, runner: CliRunner, files: dict[str, Path]) -> None:
        result = runner.invoke(
            main, ["check", "anyone", "search_flights", "--policy", str(files["policy"])]
        )
        assert result.exit_code == 0
        assert "allow" in result.output
        assert "rule 'allow-search' matched" in result.output

    def test_denied_action_exits_one_with_reason(
        self, runner: CliRunner, files: dict[str, Path]
    ) -> None:
        result = runner.invoke(
            main,
            [
                "check",
                "anyone",
                "book_flight",
                "--policy",
                str(files["policy"]),
                "--param",
                "price=812",
            ],
        )
        assert result.exit_code == 1
        assert "exceeds the maximum 500" in result.output

    def test_param_values_are_parsed_as_yaml_types(
        self, runner: CliRunner, files: dict[str, Path]
    ) -> None:
        # price=450 must arrive as a number, not the string "450".
        result = runner.invoke(
            main,
            [
                "check",
                "anyone",
                "book_flight",
                "--policy",
                str(files["policy"]),
                "--param",
                "price=450",
            ],
        )
        assert result.exit_code == 0

    def test_malformed_param_is_rejected(self, runner: CliRunner, files: dict[str, Path]) -> None:
        result = runner.invoke(
            main,
            [
                "check",
                "anyone",
                "search_flights",
                "--policy",
                str(files["policy"]),
                "--param",
                "priceonly",
            ],
        )
        assert result.exit_code == 2
        assert "KEY=VALUE" in result.output

    def test_registry_denies_unregistered_agents(
        self, runner: CliRunner, files: dict[str, Path]
    ) -> None:
        result = runner.invoke(
            main,
            [
                "check",
                "rogue-agent",
                "search_flights",
                "--policy",
                str(files["policy"]),
                "--registry",
                str(files["registry"]),
            ],
        )
        assert result.exit_code == 1
        assert "not registered" in result.output

    def test_approval_required_exits_two(self, runner: CliRunner, files: dict[str, Path]) -> None:
        result = runner.invoke(
            main,
            [
                "check",
                "junior-bot",
                "book_flight",
                "--policy",
                str(files["policy"]),
                "--registry",
                str(files["registry"]),
                "--param",
                "price=100",
            ],
        )
        assert result.exit_code == 2
        assert "require_approval" in result.output

    def test_json_output_is_the_full_evaluation(
        self, runner: CliRunner, files: dict[str, Path]
    ) -> None:
        result = runner.invoke(
            main,
            ["check", "anyone", "search_flights", "--policy", str(files["policy"]), "--json"],
        )
        evaluation = json.loads(result.output)
        assert evaluation["disposition"] == "allow"
        assert evaluation["matched_rules"] == ["allow-search"]

    def test_check_reads_usage_but_never_writes(
        self, runner: CliRunner, files: dict[str, Path]
    ) -> None:
        audit_path = files["dir"] / "audit.jsonl"
        gate = Gate(
            Registry.from_file(files["registry"]),
            PolicyEngine.from_file(files["policy"]),
            AuditLog(audit_path),
        )
        for _ in range(2):
            gate.evaluate("trip-planner", "book_flight", {"price": 450}, session_id="s1")
        lines_before = len(audit_path.read_text().splitlines())

        result = runner.invoke(
            main,
            [
                "check",
                "trip-planner",
                "book_flight",
                "--policy",
                str(files["policy"]),
                "--registry",
                str(files["registry"]),
                "--param",
                "price=450",
                "--session",
                "s1",
                "--audit-log",
                str(audit_path),
            ],
        )
        assert result.exit_code == 1
        assert "cumulative limit exceeded" in result.output
        assert len(audit_path.read_text().splitlines()) == lines_before


class TestTestCommand:
    def test_passing_scenarios_exit_zero(self, runner: CliRunner, files: dict[str, Path]) -> None:
        scenario = files["dir"] / "travel.test.yaml"
        scenario.write_text(
            """\
policy: policy.yaml
scenarios:
  - name: search is allowed
    agent: anyone
    tool: search_flights
    expect: allow
"""
        )
        result = runner.invoke(main, ["test", str(files["dir"])])
        assert result.exit_code == 0
        assert "search is allowed" in result.output
        assert "1 passed, 0 failed" in result.output

    def test_failing_scenarios_exit_one_with_detail(
        self, runner: CliRunner, files: dict[str, Path]
    ) -> None:
        scenario = files["dir"] / "travel.test.yaml"
        scenario.write_text(
            """\
policy: policy.yaml
scenarios:
  - name: wrongly expects a deny
    agent: anyone
    tool: search_flights
    expect: deny
"""
        )
        result = runner.invoke(main, ["test", str(files["dir"])])
        assert result.exit_code == 1
        assert "expected 'deny', got 'allow'" in result.output

    def test_unreadable_scenario_file_exits_one(
        self, runner: CliRunner, files: dict[str, Path]
    ) -> None:
        scenario = files["dir"] / "broken.test.yaml"
        scenario.write_text("policy: policy.yaml\nscenarios: []\n")
        result = runner.invoke(main, ["test", str(files["dir"])])
        assert result.exit_code == 1
        assert "could not run" in result.output

    def test_nothing_found_exits_two(self, runner: CliRunner, tmp_path: Path) -> None:
        empty = tmp_path / "empty"
        empty.mkdir()
        result = runner.invoke(main, ["test", str(empty)])
        assert result.exit_code == 2
        assert "no scenario files found" in result.output


class TestAuditCommands:
    def populate(self, files: dict[str, Path]) -> Path:
        audit_path = files["dir"] / "audit.jsonl"
        gate = Gate(
            Registry.from_file(files["registry"]),
            PolicyEngine.from_file(files["policy"]),
            AuditLog(audit_path),
        )
        gate.evaluate("trip-planner", "search_flights", {})
        gate.evaluate("trip-planner", "book_flight", {"price": 812})
        gate.evaluate("rogue-agent", "search_flights", {})
        return audit_path

    def test_tail_shows_recent_records(self, runner: CliRunner, files: dict[str, Path]) -> None:
        audit_path = self.populate(files)
        result = runner.invoke(main, ["audit", "tail", "--log", str(audit_path), "-n", "2"])
        assert result.exit_code == 0
        lines = result.output.strip().splitlines()
        assert len(lines) == 2
        assert "rogue-agent" in lines[-1]

    def test_tail_json_emits_one_record_per_line(
        self, runner: CliRunner, files: dict[str, Path]
    ) -> None:
        audit_path = self.populate(files)
        result = runner.invoke(main, ["audit", "tail", "--log", str(audit_path), "--json"])
        records = [json.loads(line) for line in result.output.strip().splitlines()]
        assert len(records) == 3
        assert records[0]["disposition"] == "allow"

    def test_stats_aggregates_the_log(self, runner: CliRunner, files: dict[str, Path]) -> None:
        audit_path = self.populate(files)
        result = runner.invoke(main, ["audit", "stats", "--log", str(audit_path)])
        assert result.exit_code == 0
        assert "total evaluations: 3" in result.output
        assert "deny" in result.output

    def test_stats_json(self, runner: CliRunner, files: dict[str, Path]) -> None:
        audit_path = self.populate(files)
        result = runner.invoke(main, ["audit", "stats", "--log", str(audit_path), "--json"])
        aggregates = json.loads(result.output)
        assert aggregates["total"] == 3
        assert aggregates["by_disposition"]["deny"] == 2

    def test_empty_log_is_reported_plainly(self, runner: CliRunner, tmp_path: Path) -> None:
        missing = tmp_path / "absent.jsonl"
        for command in (["audit", "tail"], ["audit", "stats"]):
            result = runner.invoke(main, [*command, "--log", str(missing)])
            assert result.exit_code == 0
            assert "no audit records" in result.output


class TestApprovalCommands:
    def hold_one(self, files: dict[str, Path]) -> tuple[Path, Path, str]:
        from gatehouse.approvals import ApprovalQueue

        audit_path = files["dir"] / "audit.jsonl"
        queue_path = files["dir"] / "approvals"
        gate = Gate(
            Registry.from_file(files["registry"]),
            PolicyEngine.from_file(files["policy"]),
            AuditLog(audit_path),
            approvals=ApprovalQueue(queue_path),
        )
        evaluation = gate.evaluate("junior-bot", "book_flight", {"price": 120})
        assert evaluation.approval_request_id is not None
        return queue_path, audit_path, evaluation.approval_request_id

    def test_approvals_lists_held_actions(self, runner: CliRunner, files: dict[str, Path]) -> None:
        queue_path, audit_path, request_id = self.hold_one(files)
        result = runner.invoke(
            main, ["approvals", "--queue", str(queue_path), "--log", str(audit_path)]
        )
        assert result.exit_code == 0
        assert request_id[:12] in result.output
        assert "junior-bot" in result.output
        assert '"price": 120' in result.output

    def test_approve_resolves_by_prefix_and_audits(
        self, runner: CliRunner, files: dict[str, Path]
    ) -> None:
        queue_path, audit_path, request_id = self.hold_one(files)
        result = runner.invoke(
            main,
            [
                "approve",
                request_id[:8],
                "--queue",
                str(queue_path),
                "--log",
                str(audit_path),
                "--by",
                "alice",
                "--note",
                "within budget",
            ],
        )
        assert result.exit_code == 0
        assert "approved" in result.output

        records = list(AuditLog(audit_path).records())
        assert records[-1].approval_outcome == "approved"
        assert records[-1].approval_request_id == request_id
        assert "within budget" in records[-1].reason

        listing = runner.invoke(
            main, ["approvals", "--queue", str(queue_path), "--log", str(audit_path)]
        )
        assert "no pending approvals" in listing.output

    def test_deny_resolves(self, runner: CliRunner, files: dict[str, Path]) -> None:
        queue_path, audit_path, request_id = self.hold_one(files)
        result = runner.invoke(
            main,
            [
                "deny",
                request_id,
                "--queue",
                str(queue_path),
                "--log",
                str(audit_path),
                "--by",
                "alice",
            ],
        )
        assert result.exit_code == 0
        assert "denied" in result.output

    def test_resolving_unknown_id_fails_cleanly(
        self, runner: CliRunner, files: dict[str, Path]
    ) -> None:
        queue_path, audit_path, _ = self.hold_one(files)
        result = runner.invoke(
            main,
            ["approve", "ffffffff", "--queue", str(queue_path), "--log", str(audit_path)],
        )
        assert result.exit_code == 1
        assert "no approval request matches" in result.output

    def test_double_resolution_fails_cleanly(
        self, runner: CliRunner, files: dict[str, Path]
    ) -> None:
        queue_path, audit_path, request_id = self.hold_one(files)
        args = ["--queue", str(queue_path), "--log", str(audit_path), "--by", "alice"]
        assert runner.invoke(main, ["approve", request_id, *args]).exit_code == 0
        result = runner.invoke(main, ["deny", request_id, *args])
        assert result.exit_code == 1
        assert "already approved" in result.output
