"""Command-line interface.

``gatehouse check`` — one-shot advisory evaluation. It decides but records
nothing: no audit write, no budget consumed. Exit code 0 when the action
may proceed (allow / allow_with_flag), 2 when it needs approval, 1 when
denied, so shell scripts can gate on it.

``gatehouse test`` — run policy scenario files (see ``gatehouse.testing``).

``gatehouse audit tail|stats`` — inspect the audit log.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import click
import yaml
from pydantic import ValidationError

import gatehouse
from gatehouse.audit import AuditLog, AuditRecord
from gatehouse.dispositions import Disposition, Evaluation
from gatehouse.gate import decide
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


if __name__ == "__main__":
    main()
