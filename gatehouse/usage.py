"""Usage tracking: the memory behind rate and cumulative limits.

The policy engine is stateless, so something else has to remember how often
an agent has acted and how much it has spent. That is this tracker. It keeps
usage events in memory for fast checks, and because every event it needs is
also an audit record, it can rebuild itself from the audit log on startup —
without that, restarting the gate would reset every budget, and an agent
that can cause a restart could refill its own wallet.

Only actions that could proceed (anything but a deny) consume limits: a
denied attempt changed nothing in the world, so it costs nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from gatehouse.audit import AuditLog
from gatehouse.dispositions import Disposition, Evaluation
from gatehouse.policy import LimitScope


@dataclass(frozen=True)
class UsageEvent:
    """One countable action: when, who, under which session and rules."""

    timestamp: datetime
    agent_id: str
    session_id: str | None
    rule_ids: frozenset[str]
    values: dict[str, float] = field(default_factory=dict)


class UsageTracker:
    """In-memory usage store satisfying the engine's ``UsageView`` protocol."""

    def __init__(self) -> None:
        self._events: list[UsageEvent] = []

    @classmethod
    def replay(cls, log: AuditLog) -> UsageTracker:
        """Rebuild usage from the audit log, so restarts don't reset budgets."""
        tracker = cls()
        for record in log.records():
            # Resolution records (approval_outcome set) re-describe an action
            # the original evaluation record already counted; replaying them
            # too would double-charge every approved action.
            if record.disposition is Disposition.DENY or record.approval_outcome is not None:
                continue
            tracker.record(
                UsageEvent(
                    timestamp=record.timestamp,
                    agent_id=record.agent_id,
                    session_id=record.session_id,
                    rule_ids=frozenset(record.matched_rules),
                    values=dict(record.limit_contributions),
                )
            )
        return tracker

    def record(self, event: UsageEvent) -> None:
        self._events.append(event)

    def record_evaluation(self, evaluation: Evaluation) -> None:
        """Count an evaluation toward future limit checks, unless it was denied."""
        if evaluation.disposition is Disposition.DENY:
            return
        self.record(
            UsageEvent(
                timestamp=evaluation.evaluated_at,
                agent_id=evaluation.agent_id,
                session_id=evaluation.session_id,
                rule_ids=frozenset(evaluation.matched_rules),
                values=dict(evaluation.limit_contributions),
            )
        )

    def calls(
        self,
        agent_id: str,
        rule_id: str,
        scope: LimitScope,
        session_id: str | None,
        now: datetime,
    ) -> int:
        """How many prior calls matched this rule within the scope."""
        return sum(1 for _ in self._matching(agent_id, rule_id, scope, session_id, now))

    def total(
        self,
        param: str,
        agent_id: str,
        rule_id: str,
        scope: LimitScope,
        session_id: str | None,
        now: datetime,
    ) -> float:
        """The sum of ``param`` over prior calls matching this rule within the scope."""
        return sum(
            event.values.get(param, 0.0)
            for event in self._matching(agent_id, rule_id, scope, session_id, now)
        )

    def _matching(
        self,
        agent_id: str,
        rule_id: str,
        scope: LimitScope,
        session_id: str | None,
        now: datetime,
    ) -> list[UsageEvent]:
        # Clock scopes are rolling windows ending at `now` and count across
        # sessions; session scope matches the id exactly and never expires.
        # No session id is itself a bucket: all unscoped calls accumulate
        # together, forever — missing plumbing tightens limits, never loosens.
        window = scope.window
        selected = []
        for event in self._events:
            if event.agent_id != agent_id or rule_id not in event.rule_ids:
                continue
            if window is not None:
                if not (now - window < event.timestamp <= now):
                    continue
            elif event.session_id != session_id:
                continue
            selected.append(event)
        return selected
