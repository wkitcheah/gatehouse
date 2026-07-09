"""Tests for the gate: registry check, policy evaluation, mandatory audit."""

from pathlib import Path

import pytest

from gatehouse.audit import AuditLog, digest_params
from gatehouse.dispositions import Disposition
from gatehouse.gate import Gate
from gatehouse.policy import (
    AutonomyTier,
    ParamConstraint,
    Policy,
    PolicyEngine,
    Rule,
    ToolSpec,
)
from gatehouse.registry import AgentSpec, Registry


@pytest.fixture
def gate(tmp_path: Path) -> Gate:
    registry = Registry(
        agents=[
            AgentSpec(
                id="trip-planner",
                owner="ops@example.test",
                tier=AutonomyTier.GOVERNED,
                allowed_tools=["search_flights", "book_flight"],
            ),
            AgentSpec(
                id="junior-bot",
                owner="ops@example.test",
                tier=AutonomyTier.SUPERVISED,
                allowed_tools=["*"],
            ),
        ]
    )
    policy = Policy(
        version="1",
        tools={
            "search_flights": ToolSpec(mutating=False),
            "book_flight": ToolSpec(mutating=True),
        },
        rules=[
            Rule(
                id="allow-search",
                tools=["search_flights"],
                disposition=Disposition.ALLOW,
            ),
            Rule(
                id="book-within-budget",
                tools=["book_flight"],
                disposition=Disposition.ALLOW,
                params={"price": ParamConstraint(max=500)},
            ),
        ],
    )
    return Gate(registry, PolicyEngine(policy), AuditLog(tmp_path / "audit.jsonl"))


class TestIdentity:
    def test_unregistered_agent_is_denied_before_policy(self, gate: Gate) -> None:
        evaluation = gate.evaluate("rogue-agent", "search_flights")
        assert evaluation.disposition is Disposition.DENY
        assert "not registered" in evaluation.reason
        assert evaluation.matched_rules == []

    def test_ungranted_tool_is_denied_by_the_registry(self, gate: Gate) -> None:
        evaluation = gate.evaluate("trip-planner", "cancel_booking")
        assert evaluation.disposition is Disposition.DENY
        assert "does not grant" in evaluation.reason

    def test_registry_denials_still_carry_policy_provenance(self, gate: Gate) -> None:
        evaluation = gate.evaluate("rogue-agent", "search_flights")
        assert evaluation.policy_version == "1"


class TestAuthority:
    def test_registered_agent_flows_through_policy(self, gate: Gate) -> None:
        evaluation = gate.evaluate("trip-planner", "book_flight", {"price": 450})
        assert evaluation.disposition is Disposition.ALLOW
        assert evaluation.matched_rules == ["book-within-budget"]

    def test_policy_breach_is_denied_with_reason(self, gate: Gate) -> None:
        evaluation = gate.evaluate("trip-planner", "book_flight", {"price": 812})
        assert evaluation.disposition is Disposition.DENY
        assert "exceeds the maximum" in evaluation.reason

    def test_tier_comes_from_the_registry(self, gate: Gate) -> None:
        evaluation = gate.evaluate("junior-bot", "book_flight", {"price": 450})
        assert evaluation.disposition is Disposition.REQUIRE_APPROVAL
        assert evaluation.tier == "supervised"


class TestVisibility:
    def test_every_evaluation_is_audited(self, gate: Gate) -> None:
        gate.evaluate("trip-planner", "search_flights")
        gate.evaluate("rogue-agent", "search_flights")
        gate.evaluate("trip-planner", "book_flight", {"price": 812})
        records = list(gate.audit_log.records())
        assert [record.disposition for record in records] == [
            Disposition.ALLOW,
            Disposition.DENY,
            Disposition.DENY,
        ]

    def test_audit_record_matches_the_call(self, gate: Gate) -> None:
        params = {"price": 450, "destination": "SIN"}
        gate.evaluate("trip-planner", "book_flight", params)
        (record,) = gate.audit_log.records()
        assert record.agent_id == "trip-planner"
        assert record.tool == "book_flight"
        assert record.params_digest == digest_params(params)
        assert record.latency_ms >= 0
        assert record.policy_version == "1"
