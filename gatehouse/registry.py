"""Agent registry: identity for non-human actors.

An agent that is not registered does not exist to Gatehouse — every action it
proposes is denied before policy is even consulted. Registration declares
what governance needs to know about an actor: a human owner who answers for
it, an autonomy tier, and the tools it may touch at all. Credentials are
referenced by name only; the registry never stores secret values.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from gatehouse.policy import WILDCARD, AutonomyTier


class AgentSpec(BaseModel):
    """One registered agent: who it is, who answers for it, what it may touch."""

    model_config = ConfigDict(extra="forbid")

    id: str
    owner: str = Field(description="The human accountable for this agent's actions.")
    tier: AutonomyTier
    allowed_tools: list[str] = Field(
        default_factory=list,
        description=(
            "Tools the agent may use at all; '*' grants every tool. "
            "Defaults to none: grants are explicit."
        ),
    )
    credentials: str | None = Field(
        default=None,
        description="Name of the credential the agent runs under — a reference, never a value.",
    )
    description: str | None = None

    def permits(self, tool: str) -> bool:
        """Whether the registry grants this agent access to ``tool`` at all."""
        return WILDCARD in self.allowed_tools or tool in self.allowed_tools


class Registry(BaseModel):
    """The set of agents Gatehouse recognizes."""

    model_config = ConfigDict(extra="forbid")

    agents: list[AgentSpec] = Field(default_factory=list)

    @model_validator(mode="after")
    def _agent_ids_must_be_unique(self) -> Registry:
        seen: set[str] = set()
        for agent in self.agents:
            if agent.id in seen:
                raise ValueError(f"duplicate agent id '{agent.id}'")
            seen.add(agent.id)
        return self

    @classmethod
    def from_file(cls, path: str | Path) -> Registry:
        """Load a registry YAML file (an ``agents:`` list of declarations)."""
        data = yaml.safe_load(Path(path).read_bytes())
        return cls.model_validate(data)

    def get(self, agent_id: str) -> AgentSpec | None:
        """Look up an agent by id; None means the agent does not exist here."""
        return next((agent for agent in self.agents if agent.id == agent_id), None)
