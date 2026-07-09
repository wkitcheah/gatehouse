"""Gatehouse: a runtime policy gate for AI agents.

Every action an agent proposes is evaluated against declarative policy before
it executes, resolving to one binding disposition: allow, deny,
require_approval, or allow_with_flag.
"""

from gatehouse.approvals import (
    ApprovalQueue,
    ApprovalRequest,
    ApprovalStatus,
)
from gatehouse.audit import AuditLog, AuditRecord, AuditStats, digest_params
from gatehouse.dispositions import Disposition, Evaluation, most_restrictive
from gatehouse.gate import Gate
from gatehouse.policy import (
    AutonomyTier,
    Limit,
    LimitScope,
    ParamConstraint,
    Policy,
    PolicyEngine,
    Rule,
    TimeWindow,
    ToolSpec,
)
from gatehouse.registry import AgentSpec, Registry
from gatehouse.usage import UsageEvent, UsageTracker

__version__ = "0.1.0.dev0"

__all__ = [
    "AgentSpec",
    "ApprovalQueue",
    "ApprovalRequest",
    "ApprovalStatus",
    "AuditLog",
    "AuditRecord",
    "AuditStats",
    "AutonomyTier",
    "Disposition",
    "Evaluation",
    "Gate",
    "Limit",
    "LimitScope",
    "ParamConstraint",
    "Policy",
    "PolicyEngine",
    "Registry",
    "Rule",
    "TimeWindow",
    "ToolSpec",
    "UsageEvent",
    "UsageTracker",
    "digest_params",
    "most_restrictive",
]
