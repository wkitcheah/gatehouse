"""The gate: the single choke point where identity, authority and visibility meet.

``Gate.evaluate`` is the one entry path for every proposed action:

1. **Identity** — the agent must be registered; an unregistered agent is
   denied without consulting policy.
2. **Authority** — the registry's tool grant is checked first, then the
   policy engine evaluates the call under the agent's autonomy tier.
3. **Visibility** — the evaluation is appended to the audit log whatever
   the outcome. The audit log is a required collaborator, not an option:
   a gate that can be run without evidence will be.

The decision itself is a pure function, :func:`decide`, so advisory tools
(``gatehouse check``, the policy test harness) can ask "what would happen?"
without recording anything. Only the gate records.

When an approval queue is attached, a ``require_approval`` evaluation is
held there automatically and the returned evaluation carries the request
id; :meth:`Gate.await_approval` blocks until a human resolves it or the
TTL expires. Without a queue the gate still returns the binding
disposition and the caller enforces it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from time import perf_counter
from typing import Any

from gatehouse.approvals import ApprovalQueue, ApprovalRequest
from gatehouse.audit import AuditLog, AuditRecord
from gatehouse.dispositions import Disposition, Evaluation
from gatehouse.policy import PolicyEngine, UsageView
from gatehouse.registry import Registry
from gatehouse.usage import UsageTracker


def decide(
    registry: Registry | None,
    engine: PolicyEngine,
    agent_id: str,
    tool: str,
    params: dict[str, Any] | None = None,
    *,
    session_id: str | None = None,
    usage: UsageView | None = None,
    now: datetime | None = None,
) -> Evaluation:
    """Decide one proposed action without recording anything.

    This is the decision path shared by the :class:`Gate` — which goes on to
    record usage and write the audit log — and by advisory tools, which must
    not: a what-if that consumed budgets or wrote audit records would corrupt
    the very state it is asking about.

    When ``registry`` is None the identity checks are skipped and policy is
    evaluated without a tier; the gate always supplies a registry.
    """
    params = params or {}
    now = now or datetime.now(UTC)

    if registry is not None:
        agent = registry.get(agent_id)
        if agent is None:
            return _registry_deny(
                engine,
                agent_id,
                tool,
                reason=f"agent '{agent_id}' is not registered (unregistered agents are denied)",
                session_id=session_id,
                now=now,
            )
        if not agent.permits(tool):
            return _registry_deny(
                engine,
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
        tier = agent.tier
    else:
        tier = None

    return engine.evaluate(
        agent_id,
        tool,
        params,
        tier=tier,
        session_id=session_id,
        usage=usage,
        now=now,
    )


def _registry_deny(
    engine: PolicyEngine,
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
        policy_version=engine.policy.version,
        policy_digest=engine.digest,
        evaluated_at=now,
    )


class Gate:
    """Evaluates proposed actions for registered agents and audits every one.

    The gate is the stateful shell around the stateless engine: it keeps the
    usage counters behind rate and cumulative limits, rebuilt from the audit
    log on startup so a restart never resets an agent's budget.
    """

    def __init__(
        self,
        registry: Registry,
        engine: PolicyEngine,
        audit_log: AuditLog,
        approvals: ApprovalQueue | None = None,
    ) -> None:
        self.registry = registry
        self.engine = engine
        self.audit_log = audit_log
        self.approvals = approvals
        if approvals is not None and approvals.audit_log is None:
            # Approval resolutions are evidence; a queue attached to a gate
            # inherits the gate's log rather than resolving silently.
            approvals.audit_log = audit_log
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
        started = perf_counter()
        evaluation = decide(
            self.registry,
            self.engine,
            agent_id,
            tool,
            params,
            session_id=session_id,
            usage=self.usage,
            now=now,
        )
        if evaluation.disposition is Disposition.REQUIRE_APPROVAL and self.approvals is not None:
            request = self.approvals.create(evaluation, params)
            evaluation = evaluation.model_copy(update={"approval_request_id": request.id})
        self.usage.record_evaluation(evaluation)
        latency_ms = (perf_counter() - started) * 1000
        self.audit_log.write(
            AuditRecord.from_evaluation(evaluation, params=params, latency_ms=latency_ms)
        )
        return evaluation

    def await_approval(
        self, evaluation: Evaluation, *, poll_interval: float = 0.2
    ) -> ApprovalRequest:
        """Block until the held action is resolved or its TTL expires.

        Returns the resolved request; ``request.approved`` is the only
        outcome that lets the action proceed.
        """
        if self.approvals is None:
            raise ValueError("this gate has no approval queue attached")
        if evaluation.approval_request_id is None:
            raise ValueError("this evaluation was not held for approval")
        return self.approvals.wait(evaluation.approval_request_id, poll_interval=poll_interval)
