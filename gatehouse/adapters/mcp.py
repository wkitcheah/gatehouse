"""MCP proxy: put the gate in front of any MCP server, transparently.

The agent connects to Gatehouse as if it were the tool server; Gatehouse
connects to the real server and re-exposes its tools unchanged. Every
``tools/call`` is evaluated first:

- ``allow`` / ``allow_with_flag`` — forwarded downstream; the flag is
  already in the audit log.
- ``deny`` — never forwarded; the agent receives an error result carrying
  the gate's reason.
- ``require_approval`` — held on the approval queue; the call blocks until
  a human resolves it (or the TTL expires, which is a no), then forwards
  or refuses accordingly.

Session identity follows the recorded decision — the connection is the
session: each proxy run mints one session id, so per-session limits scope
to one agent run without the agent knowing sessions exist.

Requires the ``mcp`` extra (``pip install gatehouse-ai[mcp]``).
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

import mcp.types as types
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.server import Server
from mcp.server.stdio import stdio_server

from gatehouse.approvals import ApprovalRequest, ApprovalStatus
from gatehouse.dispositions import Disposition, Evaluation
from gatehouse.gate import Gate


class GateRefusedError(Exception):
    """Raised inside the tool handler; the SDK turns it into an error result."""


def build_proxy_server(
    gate: Gate, agent_id: str, downstream: ClientSession, *, session_id: str
) -> Server[Any, Any]:
    """An MCP server whose tools are the downstream's, behind the gate."""
    server: Server[Any, Any] = Server("gatehouse")

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        result = await downstream.list_tools()
        return result.tools

    # Input validation is the downstream server's job; the gate judges
    # authority, not schemas.
    @server.call_tool(validate_input=False)
    async def call_tool(name: str, arguments: dict[str, Any]) -> types.CallToolResult:
        evaluation = gate.evaluate(agent_id, name, arguments, session_id=session_id)

        if evaluation.disposition is Disposition.DENY:
            raise GateRefusedError(f"gatehouse denied '{name}': {evaluation.reason}")

        if evaluation.disposition is Disposition.REQUIRE_APPROVAL:
            request = await _await_approval(gate, evaluation)
            if not request.approved:
                raise GateRefusedError(
                    f"gatehouse did not approve '{name}': {evaluation.reason} "
                    f"(approval outcome: {request.status.value})"
                )

        return await downstream.call_tool(name, arguments)

    return server


async def _await_approval(
    gate: Gate, evaluation: Evaluation, poll_interval: float = 0.2
) -> ApprovalRequest:
    """Async twin of ``Gate.await_approval``: poll without blocking the loop."""
    if gate.approvals is None or evaluation.approval_request_id is None:
        # No queue to wait on: fail closed rather than let the call through.
        raise GateRefusedError(
            f"gatehouse cannot hold '{evaluation.tool}' for approval "
            f"(no approval queue attached): {evaluation.reason}"
        )
    while True:
        request = gate.approvals.get(evaluation.approval_request_id)
        if request.status is not ApprovalStatus.PENDING:
            return request
        await asyncio.sleep(poll_interval)


async def run_proxy(
    gate: Gate,
    agent_id: str,
    downstream_params: StdioServerParameters,
    *,
    session_id: str | None = None,
) -> None:
    """Spawn the downstream server and serve the gated proxy on stdio."""
    session_id = session_id or f"mcp-{uuid4().hex[:12]}"
    async with (
        stdio_client(downstream_params) as (downstream_read, downstream_write),
        ClientSession(downstream_read, downstream_write) as downstream,
    ):
        await downstream.initialize()
        server = build_proxy_server(gate, agent_id, downstream, session_id=session_id)
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())
