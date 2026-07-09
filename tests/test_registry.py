"""Tests for the agent registry."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from gatehouse.policy import AutonomyTier
from gatehouse.registry import AgentSpec, Registry


def make_agent(agent_id: str = "trip-planner", **overrides: object) -> AgentSpec:
    fields: dict[str, object] = {
        "id": agent_id,
        "owner": "ops@example.test",
        "tier": AutonomyTier.GOVERNED,
    }
    fields.update(overrides)
    return AgentSpec.model_validate(fields)


class TestAgentSpec:
    def test_no_tools_are_granted_by_default(self) -> None:
        assert not make_agent().permits("search_flights")

    def test_explicit_grant_permits_only_listed_tools(self) -> None:
        agent = make_agent(allowed_tools=["search_flights"])
        assert agent.permits("search_flights")
        assert not agent.permits("book_flight")

    def test_wildcard_grants_every_tool(self) -> None:
        agent = make_agent(allowed_tools=["*"])
        assert agent.permits("anything_at_all")

    def test_owner_and_tier_are_required(self) -> None:
        with pytest.raises(ValidationError):
            AgentSpec.model_validate({"id": "orphan", "tier": "governed"})
        with pytest.raises(ValidationError):
            AgentSpec.model_validate({"id": "untiered", "owner": "ops@example.test"})

    def test_unknown_tier_rejected(self) -> None:
        with pytest.raises(ValidationError):
            make_agent(tier="autonomous")

    def test_unknown_keys_rejected(self) -> None:
        with pytest.raises(ValidationError):
            make_agent(api_key="sk-secret")


class TestRegistry:
    def test_get_returns_registered_agent(self) -> None:
        registry = Registry(agents=[make_agent("trip-planner")])
        agent = registry.get("trip-planner")
        assert agent is not None
        assert agent.id == "trip-planner"

    def test_get_returns_none_for_unregistered_agent(self) -> None:
        registry = Registry(agents=[make_agent("trip-planner")])
        assert registry.get("rogue-agent") is None

    def test_duplicate_agent_ids_rejected(self) -> None:
        with pytest.raises(ValidationError, match="duplicate agent id"):
            Registry(agents=[make_agent("dup"), make_agent("dup")])

    def test_from_file_parses_declarations(self, tmp_path: Path) -> None:
        path = tmp_path / "agents.yaml"
        path.write_text(
            """\
agents:
  - id: trip-planner
    owner: ops@example.test
    tier: supervised
    allowed_tools: [search_flights, book_flight]
    credentials: TRAVEL_API_KEY
"""
        )
        registry = Registry.from_file(path)
        agent = registry.get("trip-planner")
        assert agent is not None
        assert agent.tier is AutonomyTier.SUPERVISED
        assert agent.permits("book_flight")
        assert not agent.permits("cancel_booking")
        assert agent.credentials == "TRAVEL_API_KEY"
