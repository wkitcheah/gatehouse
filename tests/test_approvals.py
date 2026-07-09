"""Tests for the approval queue: TTL, resolution, audit, and gate integration."""

import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from gatehouse.approvals import (
    AlreadyResolvedError,
    AmbiguousApprovalError,
    ApprovalQueue,
    ApprovalStatus,
    UnknownApprovalError,
)
from gatehouse.audit import AuditLog
from gatehouse.dispositions import Disposition, Evaluation
from gatehouse.gate import Gate
from gatehouse.policy import AutonomyTier, Limit, LimitScope, Policy, PolicyEngine, Rule, ToolSpec
from gatehouse.registry import AgentSpec, Registry
from gatehouse.usage import UsageTracker

T0 = datetime(2026, 7, 6, 12, 0, tzinfo=UTC)


def held_evaluation() -> Evaluation:
    return Evaluation(
        disposition=Disposition.REQUIRE_APPROVAL,
        reason="tier 'supervised' requires approval for mutating tool 'cancel_booking'",
        agent_id="trip-planner",
        tool="cancel_booking",
        tier="supervised",
        session_id="s1",
        policy_version="1",
        evaluated_at=T0,
    )


@pytest.fixture
def queue(tmp_path: Path) -> ApprovalQueue:
    return ApprovalQueue(tmp_path / "approvals", audit_log=AuditLog(tmp_path / "audit.jsonl"))


class TestQueueLifecycle:
    def test_created_requests_are_pending(self, queue: ApprovalQueue) -> None:
        request = queue.create(held_evaluation(), {"booking_id": "BK-1"}, now=T0)
        assert request.status is ApprovalStatus.PENDING
        assert [pending.id for pending in queue.pending(now=T0)] == [request.id]

    def test_requests_survive_a_new_queue_instance(
        self, queue: ApprovalQueue, tmp_path: Path
    ) -> None:
        request = queue.create(held_evaluation(), {"booking_id": "BK-1"}, now=T0)
        reopened = ApprovalQueue(tmp_path / "approvals")
        found = reopened.get(request.id, now=T0)
        assert found.params == {"booking_id": "BK-1"}
        assert found.evaluation.reason == held_evaluation().reason

    def test_lookup_accepts_unambiguous_prefix(self, queue: ApprovalQueue) -> None:
        request = queue.create(held_evaluation(), {}, now=T0)
        assert queue.get(request.id[:8], now=T0).id == request.id

    def test_unknown_id_raises(self, queue: ApprovalQueue) -> None:
        with pytest.raises(UnknownApprovalError):
            queue.get("no-such-id")

    def test_ambiguous_prefix_raises(self, queue: ApprovalQueue) -> None:
        queue.create(held_evaluation(), {}, now=T0)
        queue.create(held_evaluation(), {}, now=T0)
        with pytest.raises(AmbiguousApprovalError):
            queue.get("", now=T0)


class TestResolution:
    def test_approve_resolves_and_audits(self, queue: ApprovalQueue) -> None:
        request = queue.create(held_evaluation(), {"booking_id": "BK-1"}, now=T0)
        resolved = queue.approve(
            request.id, by="alice", note="customer confirmed", now=T0 + timedelta(seconds=30)
        )
        assert resolved.approved
        assert resolved.resolved_by == "alice"

        assert queue.audit_log is not None
        (record,) = queue.audit_log.records()
        assert record.approval_outcome == "approved"
        assert record.approval_request_id == request.id
        assert record.reason == "approved by alice: customer confirmed"
        assert record.latency_ms == pytest.approx(30_000)

    def test_deny_resolves_with_outcome(self, queue: ApprovalQueue) -> None:
        request = queue.create(held_evaluation(), {}, now=T0)
        resolved = queue.deny(request.id, by="alice", now=T0 + timedelta(seconds=5))
        assert resolved.status is ApprovalStatus.DENIED
        assert not resolved.approved

    def test_double_resolution_raises(self, queue: ApprovalQueue) -> None:
        request = queue.create(held_evaluation(), {}, now=T0)
        queue.approve(request.id, by="alice", now=T0)
        with pytest.raises(AlreadyResolvedError, match="already approved"):
            queue.deny(request.id, by="bob", now=T0)


class TestExpiry:
    def test_overdue_requests_expire_and_fail_closed(self, queue: ApprovalQueue) -> None:
        request = queue.create(held_evaluation(), {}, ttl=timedelta(minutes=10), now=T0)
        assert queue.pending(now=T0 + timedelta(minutes=11)) == []
        expired = queue.get(request.id, now=T0 + timedelta(minutes=11))
        assert expired.status is ApprovalStatus.EXPIRED
        assert not expired.approved

    def test_expiry_is_audited(self, queue: ApprovalQueue) -> None:
        request = queue.create(held_evaluation(), {}, ttl=timedelta(minutes=10), now=T0)
        queue.get(request.id, now=T0 + timedelta(minutes=11))
        assert queue.audit_log is not None
        (record,) = queue.audit_log.records()
        assert record.approval_outcome == "expired"
        assert "expired unresolved" in record.reason

    def test_approving_an_expired_request_raises(self, queue: ApprovalQueue) -> None:
        request = queue.create(held_evaluation(), {}, ttl=timedelta(minutes=10), now=T0)
        with pytest.raises(AlreadyResolvedError, match="already expired"):
            queue.approve(request.id, by="alice", now=T0 + timedelta(minutes=11))


class TestWait:
    def test_wait_returns_when_a_human_resolves(self, queue: ApprovalQueue) -> None:
        request = queue.create(held_evaluation(), {})
        timer = threading.Timer(0.05, lambda: queue.approve(request.id, by="alice"))
        timer.start()
        try:
            resolved = queue.wait(request.id, poll_interval=0.01)
        finally:
            timer.cancel()
        assert resolved.approved

    def test_wait_on_a_resolved_request_returns_immediately(self, queue: ApprovalQueue) -> None:
        request = queue.create(held_evaluation(), {})
        queue.deny(request.id, by="alice")
        assert queue.wait(request.id, poll_interval=0.01).status is ApprovalStatus.DENIED


class TestGateIntegration:
    def make_gate(self, tmp_path: Path) -> Gate:
        registry = Registry(
            agents=[
                AgentSpec(
                    id="trip-planner",
                    owner="ops@example.test",
                    tier=AutonomyTier.SUPERVISED,
                    allowed_tools=["*"],
                )
            ]
        )
        policy = Policy(
            version="1",
            tools={
                "cancel_booking": ToolSpec(mutating=True),
                "search_flights": ToolSpec(mutating=False),
            },
            rules=[
                Rule(
                    id="allow-cancel",
                    tools=["cancel_booking"],
                    disposition=Disposition.ALLOW,
                    limits=[Limit(max_calls=5, per=LimitScope.DAY)],
                )
            ],
        )
        audit_log = AuditLog(tmp_path / "audit.jsonl")
        return Gate(
            registry,
            PolicyEngine(policy),
            audit_log,
            approvals=ApprovalQueue(tmp_path / "approvals"),
        )

    def test_require_approval_is_held_automatically(self, tmp_path: Path) -> None:
        gate = self.make_gate(tmp_path)
        evaluation = gate.evaluate("trip-planner", "cancel_booking", {"booking_id": "BK-1"})
        assert evaluation.disposition is Disposition.REQUIRE_APPROVAL
        assert evaluation.approval_request_id is not None
        assert gate.approvals is not None
        held = gate.approvals.get(evaluation.approval_request_id)
        assert held.params == {"booking_id": "BK-1"}

        (record,) = gate.audit_log.records()
        assert record.approval_request_id == evaluation.approval_request_id
        assert record.approval_outcome is None

    def test_allowed_actions_are_not_held(self, tmp_path: Path) -> None:
        gate = self.make_gate(tmp_path)
        evaluation = gate.evaluate("trip-planner", "search_flights", {})
        assert evaluation.approval_request_id is None

    def test_queue_inherits_the_gates_audit_log(self, tmp_path: Path) -> None:
        gate = self.make_gate(tmp_path)
        assert gate.approvals is not None
        assert gate.approvals.audit_log is gate.audit_log

    def test_await_approval_unblocks_on_resolution(self, tmp_path: Path) -> None:
        gate = self.make_gate(tmp_path)
        evaluation = gate.evaluate("trip-planner", "cancel_booking", {"booking_id": "BK-1"})
        approvals = gate.approvals
        assert approvals is not None
        assert evaluation.approval_request_id is not None
        request_id = evaluation.approval_request_id
        timer = threading.Timer(0.05, lambda: approvals.approve(request_id, by="alice"))
        timer.start()
        try:
            resolved = gate.await_approval(evaluation, poll_interval=0.01)
        finally:
            timer.cancel()
        assert resolved.approved

    def test_await_approval_without_a_held_evaluation_raises(self, tmp_path: Path) -> None:
        gate = self.make_gate(tmp_path)
        evaluation = gate.evaluate("trip-planner", "search_flights", {})
        with pytest.raises(ValueError, match="not held"):
            gate.await_approval(evaluation)

    def test_replay_does_not_double_count_resolved_approvals(self, tmp_path: Path) -> None:
        gate = self.make_gate(tmp_path)
        evaluation = gate.evaluate("trip-planner", "cancel_booking", {"booking_id": "BK-1"})
        assert gate.approvals is not None
        assert evaluation.approval_request_id is not None
        gate.approvals.approve(evaluation.approval_request_id, by="alice")

        replayed = UsageTracker.replay(gate.audit_log)
        count = replayed.calls(
            "trip-planner", "allow-cancel", LimitScope.DAY, None, datetime.now(UTC)
        )
        assert count == 1
