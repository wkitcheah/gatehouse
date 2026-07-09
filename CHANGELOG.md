# Changelog

All notable changes to Gatehouse are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow
[Semantic Versioning](https://semver.org/).

## [0.1.0] — 2026-07-09

First release: the complete local gate.

### Added

- **Policy engine** — declarative YAML rules resolving every proposed
  action to one binding disposition (`allow`, `deny`, `require_approval`,
  `allow_with_flag`); agent/tool matching with wildcards; parameter
  constraints (bounds, allowlists, patterns); `where` selection predicates
  distinct from enforced `params`; recurring time windows; rate limits and
  cumulative budgets scoped per session or per rolling clock window.
  Deny by default; most restrictive candidate wins; a constraint that
  cannot be checked counts as breached.
- **Agent registry** — declared agents with a human owner, autonomy tier
  (`read_only` / `supervised` / `governed` / `human_only`), explicit tool
  grant, and credentials reference. Unregistered agents are denied before
  policy is consulted; tiers cap what any rule may grant.
- **Audit log** — append-only JSONL with disposition, reason, matched
  rules, policy version and SHA-256 digest, latency, and a parameters
  digest (never verbatim arguments). Usage counters are rebuilt from the
  log on startup.
- **Approval queue** — held actions with TTL; expiry fails closed;
  resolutions (who, why, time-to-decision) are appended audit records.
- **Policy test harness** — `*.test.yaml` scenarios with expected
  dispositions; ordered scenarios share usage state so limit behaviour is
  testable.
- **CLI** — `check` (advisory, records nothing; exit codes 0/2/1),
  `test`, `audit tail|stats`, `approvals`, `approve`, `deny`, `ui`, `run`.
- **Web dashboard** — live disposition feed over WebSocket, approval cards
  with countdowns, agent registry view with activity sparklines, read-only
  policy view with test results. Localhost only, no auth.
- **MCP proxy** (`gatehouse run`, `mcp` extra) — gates any MCP server
  transparently; one session id per connection.
- **`@gated` decorator** — direct Python integration; refusals raise
  `ActionDeniedError` carrying the full evaluation.
- **Travel-agent demo** — a scripted agent walking all four dispositions
  through mock MCP tools, with policy tests.

[0.1.0]: https://github.com/wkitcheah/gatehouse/releases/tag/v0.1.0
