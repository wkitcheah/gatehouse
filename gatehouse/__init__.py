"""Gatehouse: a runtime policy gate for AI agents.

Every action an agent proposes is evaluated against declarative policy before
it executes, resolving to one binding disposition: allow, deny,
require_approval, or allow_with_flag.
"""

from gatehouse.dispositions import Disposition, Evaluation, most_restrictive
from gatehouse.policy import (
    AutonomyTier,
    ParamConstraint,
    Policy,
    PolicyEngine,
    Rule,
    TimeWindow,
    ToolSpec,
)
from gatehouse.registry import AgentSpec, Registry

__version__ = "0.1.0.dev0"

__all__ = [
    "AgentSpec",
    "AutonomyTier",
    "Disposition",
    "Evaluation",
    "ParamConstraint",
    "Policy",
    "PolicyEngine",
    "Registry",
    "Rule",
    "TimeWindow",
    "ToolSpec",
    "most_restrictive",
]
