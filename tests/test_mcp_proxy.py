"""End-to-end tests for the MCP proxy: real stdio subprocesses, gated calls."""

import asyncio
import sys
from pathlib import Path
from typing import Any

import mcp.types as types
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from gatehouse.approvals import ApprovalQueue
from gatehouse.audit import AuditLog

DOWNSTREAM = """\
from mcp.server.fastmcp import FastMCP

server = FastMCP("mock-travel")


@server.tool()
def search_flights(origin: str, destination: str) -> str:
    return f"2 flights from {origin} to {destination}"


@server.tool()
def book_flight(price: float, destination: str) -> str:
    return f"booked flight to {destination} at {price}"


@server.tool()
def cancel_booking(booking_id: str) -> str:
    return f"cancelled {booking_id}"


server.run()
"""

POLICY = """\
version: 1
name: proxy-test
tools:
  search_flights: {mutating: false}
  book_flight: {mutating: true}
  cancel_booking: {mutating: true}
rules:
  - id: allow-search
    tools: [search_flights]
    disposition: allow
  - id: book-within-budget
    tools: [book_flight]
    disposition: allow
    params:
      price: {max: 500}
  - id: flag-watchlist
    tools: [book_flight]
    disposition: allow_with_flag
    where:
      destination: {allowed: [KTM]}
  - id: cancel-needs-human
    tools: [cancel_booking]
    disposition: require_approval
"""

REGISTRY = """\
agents:
  - id: trip-planner
    owner: ops@example.test
    tier: governed
    allowed_tools: [search_flights, book_flight, cancel_booking]
"""


@pytest.fixture
def paths(tmp_path: Path) -> dict[str, Path]:
    (tmp_path / "downstream.py").write_text(DOWNSTREAM)
    (tmp_path / "policy.yaml").write_text(POLICY)
    (tmp_path / "agents.yaml").write_text(REGISTRY)
    return {
        "downstream": tmp_path / "downstream.py",
        "policy": tmp_path / "policy.yaml",
        "registry": tmp_path / "agents.yaml",
        "audit": tmp_path / "audit.jsonl",
        "queue": tmp_path / "approvals",
    }


def proxy_params(paths: dict[str, Path]) -> StdioServerParameters:
    return StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "gatehouse.cli",
            "run",
            "--agent",
            "trip-planner",
            "--policy",
            str(paths["policy"]),
            "--registry",
            str(paths["registry"]),
            "--log",
            str(paths["audit"]),
            "--queue",
            str(paths["queue"]),
            "--",
            sys.executable,
            str(paths["downstream"]),
        ],
    )


def result_text(result: types.CallToolResult) -> str:
    return "".join(block.text for block in result.content if isinstance(block, types.TextContent))


async def with_proxy_session(paths: dict[str, Path], scenario: Any) -> None:
    async with asyncio.timeout(30):
        async with (
            stdio_client(proxy_params(paths)) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            await scenario(session)


class TestProxy:
    def test_tools_pass_through_unchanged(self, paths: dict[str, Path]) -> None:
        async def scenario(session: ClientSession) -> None:
            listed = await session.list_tools()
            assert {tool.name for tool in listed.tools} == {
                "search_flights",
                "book_flight",
                "cancel_booking",
            }

        asyncio.run(with_proxy_session(paths, scenario))

    def test_allowed_call_forwards_and_returns(self, paths: dict[str, Path]) -> None:
        async def scenario(session: ClientSession) -> None:
            result = await session.call_tool(
                "search_flights", {"origin": "SIN", "destination": "NRT"}
            )
            assert not result.isError
            assert "2 flights from SIN to NRT" in result_text(result)

        asyncio.run(with_proxy_session(paths, scenario))

    def test_denied_call_returns_error_with_reason_and_never_forwards(
        self, paths: dict[str, Path]
    ) -> None:
        async def scenario(session: ClientSession) -> None:
            result = await session.call_tool("book_flight", {"price": 812, "destination": "NRT"})
            assert result.isError
            assert "gatehouse denied 'book_flight'" in result_text(result)
            assert "exceeds the maximum 500" in result_text(result)
            # The downstream never saw it: nothing was booked.
            assert "booked" not in result_text(result)

        asyncio.run(with_proxy_session(paths, scenario))

    def test_flagged_call_proceeds(self, paths: dict[str, Path]) -> None:
        async def scenario(session: ClientSession) -> None:
            result = await session.call_tool("book_flight", {"price": 200, "destination": "KTM"})
            assert not result.isError
            assert "booked flight to KTM" in result_text(result)

        asyncio.run(with_proxy_session(paths, scenario))
        records = list(AuditLog(paths["audit"]).records())
        assert records[-1].disposition.value == "allow_with_flag"

    def test_approval_blocks_then_forwards_when_approved(self, paths: dict[str, Path]) -> None:
        async def scenario(session: ClientSession) -> None:
            call = asyncio.create_task(session.call_tool("cancel_booking", {"booking_id": "BK-1"}))
            queue = ApprovalQueue(paths["queue"])
            while not queue.pending():
                assert not call.done(), "call finished before any approval"
                await asyncio.sleep(0.05)
            queue.approve(queue.pending()[0].id, by="alice", note="verified")

            result = await call
            assert not result.isError
            assert "cancelled BK-1" in result_text(result)

        asyncio.run(with_proxy_session(paths, scenario))

    def test_approval_denied_by_human_refuses_the_call(self, paths: dict[str, Path]) -> None:
        async def scenario(session: ClientSession) -> None:
            call = asyncio.create_task(session.call_tool("cancel_booking", {"booking_id": "BK-2"}))
            queue = ApprovalQueue(paths["queue"])
            while not queue.pending():
                await asyncio.sleep(0.05)
            queue.deny(queue.pending()[0].id, by="alice")

            result = await call
            assert result.isError
            assert "did not approve 'cancel_booking'" in result_text(result)
            assert "approval outcome: denied" in result_text(result)

        asyncio.run(with_proxy_session(paths, scenario))

    def test_every_call_is_audited_under_one_connection_session(
        self, paths: dict[str, Path]
    ) -> None:
        async def scenario(session: ClientSession) -> None:
            await session.call_tool("search_flights", {"origin": "SIN", "destination": "NRT"})
            await session.call_tool("book_flight", {"price": 100, "destination": "NRT"})

        asyncio.run(with_proxy_session(paths, scenario))
        records = list(AuditLog(paths["audit"]).records())
        sessions = {record.session_id for record in records}
        assert len(records) == 2
        assert len(sessions) == 1
        session_id = sessions.pop()
        assert session_id is not None and session_id.startswith("mcp-")
