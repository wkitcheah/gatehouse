"""Tests for the dashboard server: REST, resolution, and WebSocket push."""

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from gatehouse.approvals import ApprovalQueue
from gatehouse.audit import AuditLog
from gatehouse.gate import Gate
from gatehouse.policy import PolicyEngine
from gatehouse.registry import Registry
from gatehouse.server import ServerConfig, create_app

POLICY = """\
version: 1
name: travel-demo
tools:
  search_flights: {mutating: false}
  book_flight: {mutating: true}
rules:
  - id: allow-search
    tools: [search_flights]
    disposition: allow
  - id: book-within-budget
    tools: [book_flight]
    disposition: allow
    params:
      price: {max: 500}
"""

REGISTRY = """\
agents:
  - id: trip-planner
    owner: ops@example.test
    tier: governed
    allowed_tools: ["*"]
  - id: junior-bot
    owner: ops@example.test
    tier: supervised
    allowed_tools: ["*"]
"""

TESTS = """\
policy: policy.yaml
scenarios:
  - name: search is allowed
    agent: anyone
    tool: search_flights
    expect: allow
  - name: wrongly expects a deny
    agent: anyone
    tool: search_flights
    expect: deny
"""


@pytest.fixture
def setup(tmp_path: Path) -> dict[str, Any]:
    (tmp_path / "policy.yaml").write_text(POLICY)
    (tmp_path / "agents.yaml").write_text(REGISTRY)
    (tmp_path / "travel.test.yaml").write_text(TESTS)
    config = ServerConfig(
        policy_path=tmp_path / "policy.yaml",
        registry_path=tmp_path / "agents.yaml",
        audit_log_path=tmp_path / "audit.jsonl",
        approvals_path=tmp_path / "approvals",
        tests_path=tmp_path,
        poll_interval=0.02,
    )
    gate = Gate(
        Registry.from_file(config.registry_path),
        PolicyEngine.from_file(config.policy_path),
        AuditLog(config.audit_log_path),
        approvals=ApprovalQueue(config.approvals_path),
    )
    return {"config": config, "gate": gate}


def receive_until(websocket: Any, wanted_type: str, attempts: int = 10) -> dict[str, Any]:
    for _ in range(attempts):
        message: dict[str, Any] = websocket.receive_json()
        if message["type"] == wanted_type:
            return message
    raise AssertionError(f"no '{wanted_type}' message in {attempts} messages")


class TestRest:
    def test_health(self, setup: dict[str, Any]) -> None:
        with TestClient(create_app(setup["config"])) as client:
            body = client.get("/api/health").json()
            assert body["status"] == "ok"

    def test_registry_and_policy_views(self, setup: dict[str, Any]) -> None:
        with TestClient(create_app(setup["config"])) as client:
            agents = client.get("/api/registry").json()["agents"]
            assert {agent["id"] for agent in agents} == {"trip-planner", "junior-bot"}

            policy = client.get("/api/policy").json()
            assert policy["name"] == "travel-demo"
            assert len(policy["digest"]) == 64
            assert [rule["id"] for rule in policy["rules"]] == [
                "allow-search",
                "book-within-budget",
            ]

    def test_audit_records_and_stats(self, setup: dict[str, Any]) -> None:
        gate = setup["gate"]
        gate.evaluate("trip-planner", "search_flights", {})
        gate.evaluate("trip-planner", "book_flight", {"price": 812})
        with TestClient(create_app(setup["config"])) as client:
            records = client.get("/api/audit/records").json()
            assert [record["disposition"] for record in records] == ["allow", "deny"]
            stats = client.get("/api/audit/stats").json()
            assert stats["total"] == 2

    def test_test_harness_results_are_served(self, setup: dict[str, Any]) -> None:
        with TestClient(create_app(setup["config"])) as client:
            (report,) = client.get("/api/tests").json()
            assert report["error"] is None
            outcomes = {s["name"]: s["passed"] for s in report["scenarios"]}
            assert outcomes == {"search is allowed": True, "wrongly expects a deny": False}


class TestApprovalResolution:
    def hold_one(self, setup: dict[str, Any]) -> str:
        evaluation = setup["gate"].evaluate("junior-bot", "book_flight", {"price": 100})
        assert evaluation.approval_request_id is not None
        return str(evaluation.approval_request_id)

    def test_pending_listed_and_approved(self, setup: dict[str, Any]) -> None:
        request_id = self.hold_one(setup)
        with TestClient(create_app(setup["config"])) as client:
            (pending,) = client.get("/api/approvals").json()
            assert pending["id"] == request_id

            response = client.post(
                f"/api/approvals/{request_id}/approve",
                json={"by": "alice", "note": "fine"},
            )
            assert response.status_code == 200
            assert response.json()["status"] == "approved"
            assert client.get("/api/approvals").json() == []

    def test_unknown_request_is_404(self, setup: dict[str, Any]) -> None:
        with TestClient(create_app(setup["config"])) as client:
            response = client.post("/api/approvals/ffffffff/deny", json={"by": "alice"})
            assert response.status_code == 404

    def test_double_resolution_is_409(self, setup: dict[str, Any]) -> None:
        request_id = self.hold_one(setup)
        with TestClient(create_app(setup["config"])) as client:
            assert (
                client.post(
                    f"/api/approvals/{request_id}/approve", json={"by": "alice"}
                ).status_code
                == 200
            )
            response = client.post(f"/api/approvals/{request_id}/deny", json={"by": "bob"})
            assert response.status_code == 409

    def test_resolution_via_api_is_audited(self, setup: dict[str, Any]) -> None:
        request_id = self.hold_one(setup)
        with TestClient(create_app(setup["config"])) as client:
            client.post(f"/api/approvals/{request_id}/approve", json={"by": "alice"})
        records = list(AuditLog(setup["config"].audit_log_path).records())
        assert records[-1].approval_outcome == "approved"
        assert records[-1].approval_request_id == request_id


class TestWebSocket:
    def test_new_audit_records_are_pushed(self, setup: dict[str, Any]) -> None:
        with (
            TestClient(create_app(setup["config"])) as client,
            client.websocket_connect("/ws") as websocket,
        ):
            setup["gate"].evaluate("trip-planner", "search_flights", {})
            message = receive_until(websocket, "audit_record")
            assert message["record"]["agent_id"] == "trip-planner"
            assert message["record"]["disposition"] == "allow"

    def test_approval_queue_changes_are_pushed(self, setup: dict[str, Any]) -> None:
        with (
            TestClient(create_app(setup["config"])) as client,
            client.websocket_connect("/ws") as websocket,
        ):
            evaluation = setup["gate"].evaluate("junior-bot", "book_flight", {"price": 99})
            for _ in range(10):
                message = receive_until(websocket, "approvals")
                if message["pending"]:
                    break
            assert message["pending"][0]["id"] == evaluation.approval_request_id
