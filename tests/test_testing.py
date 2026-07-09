"""Tests for the policy test harness."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from gatehouse.testing import Scenario, ScenarioFile, discover, run_file

POLICY = """\
version: 1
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


def write_files(tmp_path: Path, scenarios_yaml: str) -> Path:
    (tmp_path / "policy.yaml").write_text(POLICY)
    (tmp_path / "agents.yaml").write_text(REGISTRY)
    scenario_path = tmp_path / "travel.test.yaml"
    scenario_path.write_text(scenarios_yaml)
    return scenario_path


class TestRunFile:
    def test_correct_expectations_pass(self, tmp_path: Path) -> None:
        path = write_files(
            tmp_path,
            """\
policy: policy.yaml
scenarios:
  - name: search is allowed
    agent: anyone
    tool: search_flights
    expect: allow
  - name: over-cap booking is denied
    agent: anyone
    tool: book_flight
    params: {price: 812}
    expect: deny
    reason_contains: exceeds the maximum
""",
        )
        results = run_file(path)
        assert [result.passed for result in results] == [True, True]

    def test_wrong_disposition_fails_with_both_sides(self, tmp_path: Path) -> None:
        path = write_files(
            tmp_path,
            """\
policy: policy.yaml
scenarios:
  - name: wrongly expects a deny
    agent: anyone
    tool: search_flights
    expect: deny
""",
        )
        (result,) = run_file(path)
        assert not result.passed
        assert result.failure is not None
        assert "expected 'deny', got 'allow'" in result.failure

    def test_reason_contains_mismatch_fails(self, tmp_path: Path) -> None:
        path = write_files(
            tmp_path,
            """\
policy: policy.yaml
scenarios:
  - name: right disposition, wrong reason
    agent: anyone
    tool: book_flight
    params: {price: 812}
    expect: deny
    reason_contains: some other wording
""",
        )
        (result,) = run_file(path)
        assert not result.passed
        assert result.failure is not None
        assert "reason does not contain" in result.failure

    def test_scenarios_share_usage_state_in_order(self, tmp_path: Path) -> None:
        path = write_files(
            tmp_path,
            """\
policy: policy.yaml
scenarios:
  - name: first booking fits the session budget
    agent: anyone
    tool: book_flight
    params: {price: 450}
    session: s1
    expect: allow
  - name: second booking fits the session budget
    agent: anyone
    tool: book_flight
    params: {price: 450}
    session: s1
    expect: allow
  - name: third booking exceeds the session budget
    agent: anyone
    tool: book_flight
    params: {price: 450}
    session: s1
    expect: deny
    reason_contains: cumulative limit exceeded
""",
        )
        results = run_file(path)
        assert all(result.passed for result in results)

    def test_registry_brings_identity_and_tiers_into_scenarios(self, tmp_path: Path) -> None:
        path = write_files(
            tmp_path,
            """\
policy: policy.yaml
registry: agents.yaml
scenarios:
  - name: unregistered agents are denied
    agent: rogue-agent
    tool: search_flights
    expect: deny
    reason_contains: not registered
  - name: supervised agents need approval to book
    agent: junior-bot
    tool: book_flight
    params: {price: 100}
    expect: require_approval
""",
        )
        results = run_file(path)
        assert all(result.passed for result in results)

    def test_unknown_scenario_keys_are_rejected(self, tmp_path: Path) -> None:
        path = write_files(
            tmp_path,
            """\
policy: policy.yaml
scenarios:
  - name: has a typo
    agent: anyone
    tool: search_flights
    expects: allow
""",
        )
        with pytest.raises(ValidationError):
            run_file(path)


class TestScenarioModel:
    def test_naive_pinned_time_is_read_as_utc(self) -> None:
        scenario = Scenario.model_validate(
            {
                "name": "pinned",
                "agent": "a",
                "tool": "t",
                "at": datetime(2026, 7, 6, 12, 0),
                "expect": "allow",
            }
        )
        assert scenario.at is not None
        assert scenario.at.tzinfo is UTC

    def test_a_file_needs_at_least_one_scenario(self) -> None:
        with pytest.raises(ValidationError):
            ScenarioFile(policy="policy.yaml", scenarios=[])


class TestDiscover:
    def test_directories_are_searched_for_test_yaml(self, tmp_path: Path) -> None:
        (tmp_path / "nested").mkdir()
        wanted = tmp_path / "nested" / "travel.test.yaml"
        wanted.touch()
        (tmp_path / "policy.yaml").touch()
        assert discover([tmp_path]) == [wanted]

    def test_explicit_files_are_taken_as_given(self, tmp_path: Path) -> None:
        odd_name = tmp_path / "scenarios.yaml"
        odd_name.touch()
        assert discover([odd_name]) == [odd_name]
