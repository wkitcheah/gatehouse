"""Structured audit log: visibility as evidence.

Every evaluation the gate performs is appended to a JSONL file — one JSON
object per line, ordinary text, greppable with standard tools. The log
stores a SHA-256 digest of the call parameters rather than the parameters
themselves: enough to correlate and compare calls without turning the audit
trail into a store of whatever sensitive content the agent put in its
arguments. The human-readable context lives in the reason string, which
quotes only the values policy actually examined.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from gatehouse.dispositions import Disposition, Evaluation


def digest_params(params: dict[str, Any]) -> str:
    """SHA-256 over a canonical JSON rendering of the call parameters.

    Canonical means sorted keys and no incidental whitespace, so the same
    parameters always produce the same digest regardless of insertion order.
    """
    canonical = json.dumps(params, sort_keys=True, separators=(",", ":"), default=repr)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class AuditRecord(BaseModel):
    """One line of the audit log: a single evaluation, fully attributed."""

    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(default_factory=lambda: uuid4().hex)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    agent_id: str
    tool: str
    params_digest: str
    disposition: Disposition
    reason: str
    matched_rules: list[str] = Field(default_factory=list)
    tier: str | None = None
    session_id: str | None = None
    limit_contributions: dict[str, float] = Field(
        default_factory=dict,
        description="Numeric parameter values counted by cumulative limits — the only "
        "parameter values the log stores, because policy examined them.",
    )
    policy_version: str | None = None
    policy_digest: str | None = None
    latency_ms: float
    approval_outcome: str | None = Field(
        default=None,
        description="Set on resolution records only: how the held action was resolved.",
    )
    approval_request_id: str | None = Field(
        default=None,
        description="Correlates the evaluation record and its resolution record.",
    )

    @classmethod
    def from_evaluation(
        cls, evaluation: Evaluation, *, params: dict[str, Any], latency_ms: float
    ) -> AuditRecord:
        """Flatten an evaluation into a loggable record."""
        return cls(
            timestamp=evaluation.evaluated_at,
            agent_id=evaluation.agent_id,
            tool=evaluation.tool,
            params_digest=digest_params(params),
            disposition=evaluation.disposition,
            reason=evaluation.reason,
            matched_rules=evaluation.matched_rules,
            tier=evaluation.tier,
            session_id=evaluation.session_id,
            limit_contributions=evaluation.limit_contributions,
            approval_request_id=evaluation.approval_request_id,
            policy_version=evaluation.policy_version,
            policy_digest=evaluation.policy_digest,
            latency_ms=latency_ms,
        )


class AuditStats(BaseModel):
    """Aggregate counts over an audit log."""

    total: int
    by_disposition: dict[str, int]
    by_agent: dict[str, int]
    by_tool: dict[str, int]


class AuditLog:
    """Append-only JSONL audit log on the local filesystem.

    Each write opens, appends one line, and closes: no long-lived handles,
    no partial lines on crash beyond the one being written. Reads parse the
    file strictly — a corrupt line raises rather than being skipped, because
    an audit trail that silently drops records is worse than one that fails
    loudly.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def write(self, record: AuditRecord) -> None:
        """Append one record as a single JSON line."""
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(record.model_dump_json() + "\n")

    def records(self) -> Iterator[AuditRecord]:
        """Yield every record in the log, oldest first."""
        if not self.path.exists():
            return
        with self.path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    yield AuditRecord.model_validate_json(line)
                except ValidationError as exc:
                    raise ValueError(f"corrupt audit record at {self.path}:{line_number}") from exc

    def tail(self, count: int = 20) -> list[AuditRecord]:
        """The most recent ``count`` records, oldest first."""
        return list(self.records())[-count:]

    def stats(self) -> AuditStats:
        """Aggregate counts by disposition, agent, and tool."""
        by_disposition: Counter[str] = Counter()
        by_agent: Counter[str] = Counter()
        by_tool: Counter[str] = Counter()
        total = 0
        for record in self.records():
            total += 1
            by_disposition[record.disposition.value] += 1
            by_agent[record.agent_id] += 1
            by_tool[record.tool] += 1
        return AuditStats(
            total=total,
            by_disposition=dict(by_disposition),
            by_agent=dict(by_agent),
            by_tool=dict(by_tool),
        )
