"""Tests for the @gated decorator adapter."""

import threading
from pathlib import Path

import pytest

from gatehouse.adapters import ActionDeniedError, gated
from gatehouse.approvals import ApprovalQueue
from gatehouse.audit import AuditLog, digest_params
from gatehouse.dispositions import Disposition
from gatehouse.gate import Gate
from gatehouse.policy import (
    AutonomyTier,
    ParamConstraint,
    Policy,
    PolicyEngine,
    Rule,
    ToolSpec,
)
from gatehouse.registry import AgentSpec, Registry


@pytest.fixture
def gate(tmp_path: Path) -> Gate:
    registry = Registry(
        agents=[
            AgentSpec(
                id="trip-planner",
                owner="ops@example.test",
                tier=AutonomyTier.GOVERNED,
                allowed_tools=["*"],
            ),
            AgentSpec(
                id="junior-bot",
                owner="ops@example.test",
                tier=AutonomyTier.SUPERVISED,
                allowed_tools=["*"],
            ),
        ]
    )
    policy = Policy(
        version="1",
        tools={"book_flight": ToolSpec(mutating=True)},
        rules=[
            Rule(
                id="book-within-budget",
                tools=["book_flight"],
                disposition=Disposition.ALLOW,
                params={"price": ParamConstraint(max=500)},
            )
        ],
    )
    return Gate(
        registry,
        PolicyEngine(policy),
        AuditLog(tmp_path / "audit.jsonl"),
        approvals=ApprovalQueue(tmp_path / "approvals"),
    )


class TestGated:
    def test_allowed_call_runs_and_returns(self, gate: Gate) -> None:
        @gated(gate, agent="trip-planner")
        def book_flight(price: float, destination: str = "SIN") -> str:
            return f"booked to {destination} at {price}"

        assert book_flight(450) == "booked to SIN at 450"

    def test_denied_call_never_runs(self, gate: Gate) -> None:
        ran = False

        @gated(gate, agent="trip-planner")
        def book_flight(price: float) -> None:
            nonlocal ran
            ran = True

        with pytest.raises(ActionDeniedError, match="exceeds the maximum 500"):
            book_flight(812)
        assert not ran

    def test_bound_arguments_reach_policy_including_defaults(self, gate: Gate) -> None:
        @gated(gate, agent="trip-planner")
        def book_flight(price: float = 900) -> None:
            pass

        # The default is a real argument: policy must see price=900 and deny.
        with pytest.raises(ActionDeniedError):
            book_flight()

        (record,) = gate.audit_log.records()
        assert record.params_digest == digest_params({"price": 900})

    def test_tool_name_defaults_to_function_name(self, gate: Gate) -> None:
        @gated(gate, agent="trip-planner")
        def unlisted_tool() -> None:
            pass

        # No rule covers 'unlisted_tool'; governed tier denies by default.
        with pytest.raises(ActionDeniedError, match=r"deny by default|no rule grants"):
            unlisted_tool()

    def test_explicit_tool_name_overrides(self, gate: Gate) -> None:
        @gated(gate, agent="trip-planner", tool="book_flight")
        def helper(price: float) -> str:
            return "ok"

        assert helper(100) == "ok"

    def test_approval_flow_runs_after_a_human_approves(self, gate: Gate) -> None:
        @gated(gate, agent="junior-bot", session_id="s1")
        def book_flight(price: float) -> str:
            return "booked"

        assert gate.approvals is not None
        approvals = gate.approvals

        def approve_soon() -> None:
            for _ in range(100):
                pending = approvals.pending()
                if pending:
                    approvals.approve(pending[0].id, by="alice")
                    return
                threading.Event().wait(0.02)

        approver = threading.Thread(target=approve_soon)
        approver.start()
        try:
            assert book_flight(100) == "booked"
        finally:
            approver.join()

    def test_denied_approval_raises_with_outcome(self, gate: Gate) -> None:
        @gated(gate, agent="junior-bot")
        def book_flight(price: float) -> str:
            return "booked"

        assert gate.approvals is not None
        approvals = gate.approvals

        def deny_soon() -> None:
            for _ in range(100):
                pending = approvals.pending()
                if pending:
                    approvals.deny(pending[0].id, by="alice")
                    return
                threading.Event().wait(0.02)

        denier = threading.Thread(target=deny_soon)
        denier.start()
        try:
            with pytest.raises(ActionDeniedError, match="approval outcome: denied"):
                book_flight(100)
        finally:
            denier.join()

    def test_wait_disabled_raises_immediately(self, gate: Gate) -> None:
        @gated(gate, agent="junior-bot", wait_for_approval=False)
        def book_flight(price: float) -> str:
            return "booked"

        with pytest.raises(ActionDeniedError, match="require_approval"):
            book_flight(100)
