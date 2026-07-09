"""The gate: the single choke point where identity, authority and visibility meet.

``Gate.evaluate`` is the one entry path for every proposed action:

1. **Identity** — the agent must be registered; an unregistered agent is
   denied without consulting policy.
2. **Authority** — the registry's tool grant is checked first, then the
   policy engine evaluates the call under the agent's autonomy tier.
3. **Visibility** — the evaluation is appended to the audit log whatever
   the outcome. The audit log is a required collaborator, not an option:
   a gate that can be run without evidence will be.

Holding a ``require_approval`` action until a human resolves it arrives with
the approval queue; until then the gate returns the binding disposition and
the caller enforces it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from time import perf_counter
from typing import Any

from gatehouse.audit import AuditLog, AuditRecord
from gatehouse.dispositions import Disposition, Evaluation
from gatehouse.policy import PolicyEngine
from gatehouse.registry import Registry
from gatehouse.usage import UsageTracker


class Gate:
    """Evaluates proposed actions for registered agents and audits every one.

    The gate is the stateful shell around the stateless engine: it keeps the
    usage counters behind rate and cumulative limits, rebuilt from the audit
    log on startup so a restart never resets an agent's budget.
    """

    def __init__(self, registry: Registry, engine: PolicyEngine, audit_log: AuditLog) -> None:
        self.registry = registry
        self.engine = engine
        self.audit_log = audit_log
        self.usage = UsageTracker.replay(audit_log)

    def evaluate(
        self,
        agent_id: str,
        tool: str,
        params: dict[str, Any] | None = None,
        *,
        session_id: str | None = None,
        now: datetime | None = None,
    ) -> Evaluation:
        """Evaluate one proposed action; the result is always audited.

        ``session_id`` is the caller's correlation id for one job or user
        journey; session-scoped limits accumulate within it. Calls without
        one all share a single unending bucket per agent — missing plumbing
        tightens limits, never loosens them.
        """
        params = params or {}
        now = now or datetime.now(UTC)
        started = perf_counter()

        agent = self.registry.get(agent_id)
        if agent is None:
            evaluation = self._registry_deny(
                agent_id,
                tool,
                reason=f"agent '{agent_id}' is not registered (unregistered agents are denied)",
                session_id=session_id,
                now=now,
            )
        elif not agent.permits(tool):
            evaluation = self._registry_deny(
                agent_id,
                tool,
                reason=(
                    f"the registry does not grant agent '{agent_id}' the tool '{tool}' "
                    f"(granted: {agent.allowed_tools or 'none'})"
                ),
                tier=agent.tier.value,
                session_id=session_id,
                now=now,
            )
        else:
            evaluation = self.engine.evaluate(
                agent_id,
                tool,
                params,
                tier=agent.tier,
                session_id=session_id,
                usage=self.usage,
                now=now,
            )

        self.usage.record_evaluation(evaluation)
        latency_ms = (perf_counter() - started) * 1000
        self.audit_log.write(
            AuditRecord.from_evaluation(evaluation, params=params, latency_ms=latency_ms)
        )
        return evaluation

    def _registry_deny(
        self,
        agent_id: str,
        tool: str,
        *,
        reason: str,
        session_id: str | None,
        now: datetime,
        tier: str | None = None,
    ) -> Evaluation:
        # Registry denials never reach the policy engine, but the policy in
        # force is still recorded so the audit trail stays fully attributable.
        return Evaluation(
            disposition=Disposition.DENY,
            reason=reason,
            agent_id=agent_id,
            tool=tool,
            tier=tier,
            session_id=session_id,
            policy_version=self.engine.policy.version,
            policy_digest=self.engine.digest,
            evaluated_at=now,
        )
