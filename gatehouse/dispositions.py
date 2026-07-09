"""Evaluation result types.

Every action a registered agent proposes is resolved to exactly one
:class:`Disposition`. The context of that decision — which rules matched,
which policy version was in force, and a human-readable reason — travels with
the result as an :class:`Evaluation`, so a disposition is never separated
from its explanation.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class Disposition(StrEnum):
    """The four binding outcomes of a policy evaluation.

    Listed from least to most restrictive; ``severity`` exposes that order so
    conflicting candidates can be resolved safely (see
    :func:`most_restrictive`).
    """

    ALLOW = "allow"
    ALLOW_WITH_FLAG = "allow_with_flag"
    REQUIRE_APPROVAL = "require_approval"
    DENY = "deny"

    @property
    def severity(self) -> int:
        """Position in the restrictiveness order; higher is more restrictive."""
        return _SEVERITY[self]


_SEVERITY: dict[Disposition, int] = {
    Disposition.ALLOW: 0,
    Disposition.ALLOW_WITH_FLAG: 1,
    Disposition.REQUIRE_APPROVAL: 2,
    Disposition.DENY: 3,
}


def most_restrictive(dispositions: Iterable[Disposition]) -> Disposition:
    """Resolve several candidate dispositions to the single binding one.

    When multiple rules match the same action they may disagree. The safe
    resolution is the most restrictive candidate: an explicit deny is never
    softened by a coincidental allow.

    Raises:
        ValueError: if ``dispositions`` is empty. An empty candidate set means
            the caller skipped the deny-by-default step, which is a bug worth
            surfacing loudly.
    """
    items = list(dispositions)
    if not items:
        raise ValueError("cannot resolve an empty set of dispositions")
    return max(items, key=lambda d: d.severity)


class Evaluation(BaseModel):
    """The complete, explainable record of one policy decision.

    A disposition alone answers "what happened"; the rest of the fields answer
    "why", which is what an audit needs. ``policy_digest`` and
    ``policy_version`` pin the decision to the exact policy text in force at
    evaluation time.
    """

    disposition: Disposition
    reason: str
    agent_id: str
    tool: str
    matched_rules: list[str] = Field(default_factory=list)
    tier: str | None = None
    session_id: str | None = None
    limit_contributions: dict[str, float] = Field(
        default_factory=dict,
        description="Numeric parameter values counted by cumulative limits, for usage accounting.",
    )
    approval_request_id: str | None = Field(
        default=None,
        description="Set when the gate held this action in the approval queue.",
    )
    policy_version: str | None = None
    policy_digest: str | None = None
    evaluated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
