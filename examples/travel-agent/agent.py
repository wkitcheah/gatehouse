"""A scripted travel-booking agent, gated by Gatehouse.

No LLM required: the script walks a fixed itinerary that exercises all four
dispositions — a permitted search (allow), a booking over the price cap
(deny, with the reason shown), a booking to a watchlisted destination
(allow_with_flag), and a cancellation (require_approval — this terminal
blocks until someone approves it from the dashboard or the CLI).

The agent starts Gatehouse itself as an MCP proxy in front of the mock
travel tools, so running this file is the whole demo:

    python agent.py

Watch it live with the dashboard in another terminal:

    gatehouse ui -p policy.yaml -r agents.yaml --tests . \\
        --log gatehouse-audit.jsonl --queue gatehouse-approvals
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

import click
import mcp.types as types
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).parent

PROXY = StdioServerParameters(
    command=sys.executable,
    args=[
        "-m",
        "gatehouse.cli",
        "run",
        "--agent",
        "trip-planner",
        "--policy",
        str(HERE / "policy.yaml"),
        "--registry",
        str(HERE / "agents.yaml"),
        "--log",
        str(HERE / "gatehouse-audit.jsonl"),
        "--queue",
        str(HERE / "gatehouse-approvals"),
        "--",
        sys.executable,
        str(HERE / "travel_server.py"),
    ],
)


def shown(path: Path) -> str:
    """Render a path relative to the current directory when possible."""
    try:
        return str(path.relative_to(Path.cwd()))
    except ValueError:
        return str(path)


def narrate(text: str) -> None:
    click.echo(click.style(f"\n▸ {text}", bold=True))


def outcome(result: types.CallToolResult) -> None:
    text = "".join(block.text for block in result.content if isinstance(block, types.TextContent))
    if result.isError:
        click.echo(click.style(f"  ✗ {text}", fg="red"))
    else:
        click.echo(click.style(f"  ✓ {text}", fg="green"))


async def call(session: ClientSession, tool: str, params: dict[str, Any]) -> None:
    args = ", ".join(f"{key}={value!r}" for key, value in params.items())
    click.echo(click.style(f"  → {tool}({args})", fg="cyan"))
    outcome(await session.call_tool(tool, params))
    await asyncio.sleep(1.5)  # give the dashboard's live feed a beat


async def main() -> None:
    click.echo(click.style("Travel agent demo — every call passes through Gatehouse", bold=True))

    async with (
        stdio_client(PROXY) as (read, write),
        ClientSession(read, write) as session,
    ):
        await session.initialize()

        narrate("1/4  A permitted search: read-only, policy allows it.")
        await call(session, "search_flights", {"origin": "SIN", "destination": "NRT"})

        narrate("2/4  A booking over the $500 cap: denied before the tool ever runs.")
        await call(session, "book_flight", {"destination": "NRT", "price": 812})

        narrate("3/4  A booking to a watchlisted destination: proceeds, but flagged.")
        click.echo("     (see the blue allow_with_flag entry in the live feed)")
        await call(
            session,
            "book_flight",
            {"destination": "KTM", "price": 348, "flight": "Skylark 205"},
        )

        narrate("4/4  A cancellation: held for a human. This terminal now waits.")
        click.echo("     Approve it in the dashboard's Approvals tab, or:")
        click.echo(
            click.style(
                f"       gatehouse approve <id> --queue {shown(HERE / 'gatehouse-approvals')} "
                f"--log {shown(HERE / 'gatehouse-audit.jsonl')}",
                fg="yellow",
            )
        )
        await call(session, "cancel_booking", {"booking_id": "BK-0002"})

    click.echo(click.style("\nDone. The full audit trail:", bold=True))
    click.echo(f"  gatehouse audit tail --log {shown(HERE / 'gatehouse-audit.jsonl')}")


if __name__ == "__main__":
    asyncio.run(main())
