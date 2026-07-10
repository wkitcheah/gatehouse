"""Command-line interface.

``gatehouse check`` — one-shot advisory evaluation. It decides but records
nothing: no audit write, no budget consumed. Exit code 0 when the action
may proceed (allow / allow_with_flag), 2 when it needs approval, 1 when
denied, so shell scripts can gate on it.

``gatehouse test`` — run policy scenario files (see ``gatehouse.testing``).

``gatehouse audit tail|stats`` — inspect the audit log.

``gatehouse approvals`` / ``gatehouse approve|deny <id>`` — the human side
of containment: list held actions and resolve them; the waiting agent
proceeds (or doesn't) the moment the decision lands.
"""

from __future__ import annotations

import getpass
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import click
import yaml
from pydantic import ValidationError

import gatehouse
from gatehouse.approvals import ApprovalError, ApprovalQueue, ApprovalRequest
from gatehouse.audit import AuditLog, AuditRecord
from gatehouse.dispositions import Disposition, Evaluation
from gatehouse.gate import Gate, decide
from gatehouse.policy import PolicyEngine
from gatehouse.registry import Registry
from gatehouse.testing import SCENARIO_GLOB, discover, run_file
from gatehouse.usage import UsageTracker

_DISPOSITION_COLORS = {
    Disposition.ALLOW: "green",
    Disposition.ALLOW_WITH_FLAG: "blue",
    Disposition.REQUIRE_APPROVAL: "yellow",
    Disposition.DENY: "red",
}

_CHECK_EXIT_CODES = {
    Disposition.ALLOW: 0,
    Disposition.ALLOW_WITH_FLAG: 0,
    Disposition.REQUIRE_APPROVAL: 2,
    Disposition.DENY: 1,
}


def _styled(disposition: Disposition) -> str:
    return click.style(disposition.value, fg=_DISPOSITION_COLORS[disposition], bold=True)


@click.group()
@click.version_option(version=gatehouse.__version__, prog_name="gatehouse")
def main() -> None:
    """Gatehouse: a runtime policy gate for AI agents."""


@main.command()
@click.argument("agent_id")
@click.argument("tool")
@click.option(
    "--policy",
    "-p",
    "policy_path",
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Policy YAML to evaluate against.",
)
@click.option(
    "--registry",
    "-r",
    "registry_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Registry YAML; without it, identity checks are skipped and no tier applies.",
)
@click.option(
    "--param",
    "param_pairs",
    multiple=True,
    metavar="KEY=VALUE",
    help="Call parameter; VALUE is parsed as YAML (price=450 is a number). Repeatable.",
)
@click.option("--session", "session_id", help="Session id for session-scoped limits.")
@click.option(
    "--audit-log",
    "audit_log_path",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Read prior usage from this audit log so limits bind; never written to.",
)
@click.option("--json", "as_json", is_flag=True, help="Print the full evaluation as JSON.")
def check(
    agent_id: str,
    tool: str,
    policy_path: Path,
    registry_path: Path | None,
    param_pairs: tuple[str, ...],
    session_id: str | None,
    audit_log_path: Path | None,
    as_json: bool,
) -> None:
    """Evaluate one proposed action without recording anything.

    Exit code: 0 the action may proceed, 2 it needs approval, 1 it is denied.
    """
    engine = PolicyEngine.from_file(policy_path)
    registry = Registry.from_file(registry_path) if registry_path else None
    usage = UsageTracker.replay(AuditLog(audit_log_path)) if audit_log_path else None
    params = _parse_params(param_pairs)

    evaluation = decide(
        registry, engine, agent_id, tool, params, session_id=session_id, usage=usage
    )

    if as_json:
        click.echo(evaluation.model_dump_json(indent=2))
    else:
        _print_evaluation(evaluation, engine)
    raise SystemExit(_CHECK_EXIT_CODES[evaluation.disposition])


def _print_evaluation(evaluation: Evaluation, engine: PolicyEngine) -> None:
    click.echo(f"{_styled(evaluation.disposition)}  {evaluation.agent_id} → {evaluation.tool}")
    click.echo(f"  reason: {evaluation.reason}")
    if evaluation.matched_rules:
        click.echo(f"  matched rules: {', '.join(evaluation.matched_rules)}")
    if evaluation.tier:
        click.echo(f"  tier: {evaluation.tier}")
    name = engine.policy.name or "policy"
    digest = f" (digest {evaluation.policy_digest[:12]})" if evaluation.policy_digest else ""
    click.echo(f"  policy: {name} v{evaluation.policy_version}{digest}")


def _parse_params(pairs: tuple[str, ...]) -> dict[str, Any]:
    params: dict[str, Any] = {}
    for pair in pairs:
        key, separator, raw = pair.partition("=")
        if not separator or not key:
            raise click.BadParameter(f"expected KEY=VALUE, got {pair!r}", param_hint="--param")
        params[key] = yaml.safe_load(raw) if raw else ""
    return params


@main.command("test")
@click.argument("paths", nargs=-1, required=True, type=click.Path(exists=True, path_type=Path))
def test_policies(paths: tuple[Path, ...]) -> None:
    """Run policy scenario files (*.test.yaml under directories, files as given).

    Exit code: 0 all scenarios pass, 1 any fail, 2 nothing found or unreadable.
    """
    files = discover(list(paths))
    if not files:
        click.echo(f"no scenario files found (looked for {SCENARIO_GLOB})")
        raise SystemExit(2)

    passed = failed = errored = 0
    for file in files:
        click.echo(click.style(str(file), bold=True))
        try:
            results = run_file(file)
        except (ValidationError, ValueError, OSError, yaml.YAMLError) as exc:
            click.echo(click.style(f"  ! could not run: {exc}", fg="red"))
            errored += 1
            continue
        for result in results:
            if result.passed:
                passed += 1
                click.echo(click.style("  ✓ ", fg="green") + result.scenario.name)
            else:
                failed += 1
                click.echo(click.style("  ✗ ", fg="red") + result.scenario.name)
                click.echo(click.style(f"      {result.failure}", fg="red"))

    summary = f"{passed} passed, {failed} failed in {len(files)} file(s)"
    if errored:
        summary += f", {errored} file(s) unreadable"
    click.echo(summary)
    raise SystemExit(0 if failed == 0 and errored == 0 else 1)


@main.group()
def audit() -> None:
    """Inspect the audit log."""


_LOG_OPTION = click.option(
    "--log",
    "log_path",
    default="gatehouse-audit.jsonl",
    show_default=True,
    type=click.Path(dir_okay=False, path_type=Path),
    help="Path to the JSONL audit log.",
)


@audit.command()
@_LOG_OPTION
@click.option("-n", "--count", default=20, show_default=True, help="Records to show.")
@click.option("--json", "as_json", is_flag=True, help="One JSON record per line.")
def tail(log_path: Path, count: int, as_json: bool) -> None:
    """Show the most recent audit records, oldest first."""
    records = AuditLog(log_path).tail(count)
    if not records:
        click.echo(f"no audit records at {log_path}")
        return
    for record in records:
        if as_json:
            click.echo(record.model_dump_json())
        else:
            click.echo(_tail_line(record))


def _tail_line(record: AuditRecord) -> str:
    timestamp = record.timestamp.strftime("%Y-%m-%d %H:%M:%S")
    disposition = _styled(record.disposition)
    padding = " " * max(0, 17 - len(record.disposition.value))
    return (
        f"{timestamp}  {disposition}{padding} {record.agent_id:<16} "
        f"{record.tool:<20} {record.reason}"
    )


@audit.command()
@_LOG_OPTION
@click.option("--json", "as_json", is_flag=True, help="Print the aggregates as JSON.")
def stats(log_path: Path, as_json: bool) -> None:
    """Aggregate counts by disposition, agent, and tool."""
    aggregates = AuditLog(log_path).stats()
    if as_json:
        click.echo(aggregates.model_dump_json(indent=2))
        return
    if aggregates.total == 0:
        click.echo(f"no audit records at {log_path}")
        return
    click.echo(f"total evaluations: {aggregates.total}")
    for heading, counts in (
        ("by disposition", aggregates.by_disposition),
        ("by agent", aggregates.by_agent),
        ("by tool", aggregates.by_tool),
    ):
        click.echo(f"{heading}:")
        for name, count in sorted(counts.items(), key=lambda item: -item[1]):
            click.echo(f"  {name:<24} {count:>6}")


_QUEUE_OPTION = click.option(
    "--queue",
    "queue_path",
    default="gatehouse-approvals",
    show_default=True,
    type=click.Path(file_okay=False, path_type=Path),
    help="Directory holding approval requests.",
)


@main.command()
@_QUEUE_OPTION
@_LOG_OPTION
@click.option("--json", "as_json", is_flag=True, help="One JSON request per line.")
def approvals(queue_path: Path, log_path: Path, as_json: bool) -> None:
    """List actions held for approval, oldest first.

    Overdue requests encountered on the way are expired (fail closed) and
    that expiry is written to the audit log.
    """
    queue = ApprovalQueue(queue_path, audit_log=AuditLog(log_path))
    pending = queue.pending()
    if not pending:
        click.echo(f"no pending approvals in {queue_path}")
        return
    now = datetime.now(UTC)
    for request in pending:
        if as_json:
            click.echo(request.model_dump_json())
        else:
            _print_request(request, now)


def _print_request(request: ApprovalRequest, now: datetime) -> None:
    remaining = max(0, int((request.expires_at - now).total_seconds()))
    countdown = f"{remaining // 60}m{remaining % 60:02d}s"
    evaluation = request.evaluation
    click.echo(
        f"{click.style(request.id[:12], bold=True)}  expires in {countdown}  "
        f"{evaluation.agent_id} → {evaluation.tool}"
    )
    click.echo(f"    params: {json.dumps(request.params, sort_keys=True)}")
    click.echo(f"    reason: {evaluation.reason}")


def _resolve_from_cli(
    action: str, request_id: str, queue_path: Path, log_path: Path, by: str, note: str | None
) -> None:
    queue = ApprovalQueue(queue_path, audit_log=AuditLog(log_path))
    try:
        if action == "approve":
            request = queue.approve(request_id, by=by, note=note)
        else:
            request = queue.deny(request_id, by=by, note=note)
    except ApprovalError as exc:
        raise click.ClickException(str(exc)) from exc
    evaluation = request.evaluation
    click.echo(
        f"{request.status.value} {request.id[:12]}: "
        f"{evaluation.agent_id} → {evaluation.tool} (by {by})"
    )


@main.command()
@click.argument("request_id")
@_QUEUE_OPTION
@_LOG_OPTION
@click.option("--by", default=getpass.getuser, help="Who is deciding.  [default: current user]")
@click.option("--note", help="Why — recorded in the audit log.")
def approve(request_id: str, queue_path: Path, log_path: Path, by: str, note: str | None) -> None:
    """Approve a held action; the waiting agent proceeds."""
    _resolve_from_cli("approve", request_id, queue_path, log_path, by, note)


@main.command()
@click.argument("request_id")
@_QUEUE_OPTION
@_LOG_OPTION
@click.option("--by", default=getpass.getuser, help="Who is deciding.  [default: current user]")
@click.option("--note", help="Why — recorded in the audit log.")
def deny(request_id: str, queue_path: Path, log_path: Path, by: str, note: str | None) -> None:
    """Refuse a held action; the waiting agent is blocked."""
    _resolve_from_cli("deny", request_id, queue_path, log_path, by, note)


@main.command()
@click.option(
    "--policy",
    "-p",
    "policy_path",
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Policy YAML the dashboard displays.",
)
@click.option(
    "--registry",
    "-r",
    "registry_path",
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Registry YAML for the agents view.",
)
@_LOG_OPTION
@_QUEUE_OPTION
@click.option(
    "--tests",
    "tests_path",
    type=click.Path(exists=True, path_type=Path),
    help="Directory of *.test.yaml scenario files for the policies view.",
)
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", default=8422, show_default=True)
def ui(
    policy_path: Path,
    registry_path: Path,
    log_path: Path,
    queue_path: Path,
    tests_path: Path | None,
    host: str,
    port: int,
) -> None:
    """Launch the local web dashboard (requires the ui extra)."""
    try:
        import uvicorn

        from gatehouse.server import ServerConfig, create_app
    except ImportError as exc:
        raise click.ClickException(
            "the dashboard needs the ui extra: pip install 'gatehouse-ai[ui]'"
        ) from exc
    app = create_app(
        ServerConfig(
            policy_path=policy_path,
            registry_path=registry_path,
            audit_log_path=log_path,
            approvals_path=queue_path,
            tests_path=tests_path,
        )
    )
    click.echo(f"Gatehouse dashboard: http://{host}:{port}  (no auth — keep it on localhost)")
    uvicorn.run(app, host=host, port=port, log_level="warning")


@main.command(context_settings={"ignore_unknown_options": True})
@click.option("--agent", "agent_id", required=True, help="Registered agent this proxy acts for.")
@click.option(
    "--policy",
    "-p",
    "policy_path",
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
)
@click.option(
    "--registry",
    "-r",
    "registry_path",
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
)
@_LOG_OPTION
@_QUEUE_OPTION
@click.option(
    "--session",
    "session_id",
    help="Session id for session-scoped limits. Default: one fresh id per proxy run.",
)
@click.argument("command", nargs=-1, required=True, type=click.UNPROCESSED)
def run(
    agent_id: str,
    policy_path: Path,
    registry_path: Path,
    log_path: Path,
    queue_path: Path,
    session_id: str | None,
    command: tuple[str, ...],
) -> None:
    """Serve a gated MCP proxy over stdio.

    COMMAND (everything after --) launches the real MCP server; the agent
    connects to gatehouse instead and every tool call is gated:

        gatehouse run --agent trip-planner -p policy.yaml -r agents.yaml -- python tools.py
    """
    try:
        from mcp import StdioServerParameters

        from gatehouse.adapters.mcp import run_proxy
    except ImportError as exc:
        raise click.ClickException(
            "the MCP proxy needs the mcp extra: pip install 'gatehouse-ai[mcp]'"
        ) from exc

    import asyncio

    gate = Gate(
        Registry.from_file(registry_path),
        PolicyEngine.from_file(policy_path),
        AuditLog(log_path),
        approvals=ApprovalQueue(queue_path),
    )
    downstream = StdioServerParameters(command=command[0], args=list(command[1:]))
    # stdout is the MCP transport; status goes to stderr. Show basenames
    # only: full paths belong to the machine, not the operator's screen.
    shown = " ".join(Path(part).name if "/" in part else part for part in command)
    click.echo(f"gatehouse: gating '{agent_id}' over {shown}", err=True)
    asyncio.run(run_proxy(gate, agent_id, downstream, session_id=session_id))


if __name__ == "__main__":
    main()
