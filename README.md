# Gatehouse

[![CI](https://github.com/waikit/gatehouse/actions/workflows/ci.yml/badge.svg)](https://github.com/waikit/gatehouse/actions/workflows/ci.yml)

**A runtime policy gate for AI agents.**

Gatehouse sits between an AI agent and its tools. Every action the agent
proposes — a tool call, an API invocation — is intercepted and evaluated
against declarative policy *before* it executes. Every evaluation resolves to
one binding disposition:

| Disposition | Meaning |
| --- | --- |
| `allow` | The action proceeds. |
| `deny` | The action is blocked, with a reason. |
| `require_approval` | The action is held until a human approves it. |
| `allow_with_flag` | The action proceeds, but is marked for monitoring. |

Every evaluation is written to a structured audit log. The default posture is
**deny by default, explicit allow, every disposition explainable**.

> **Status:** under active development toward v0.1.0. The core gate, CLI, and
> dashboard below work today; the MCP proxy adapter and the demo agent are in
> progress. Interfaces may change without notice until v0.1.0.

## What exists today

- **Policy engine** — declarative YAML rules with agent/tool matching,
  parameter constraints (bounds, allowlists, regex), selection predicates
  (`where` selects, `params` enforces), time windows, and rate/cumulative
  limits with per-session or rolling clock scopes. Deny by default; when
  rules disagree, the most restrictive disposition wins.
- **Agent registry** — agents are declared with a human owner, an autonomy
  tier (`read_only` / `supervised` / `governed` / `human_only`), an explicit
  tool grant, and a credentials *reference*, never a value. Unregistered
  agents are denied before policy is consulted. Tiers are ceilings: no rule
  can grant past them.
- **Audit log** — append-only JSONL, one record per evaluation: disposition,
  reason, matched rules, policy version and digest, latency. Parameters are
  stored as a digest, not verbatim. Usage counters (budgets, rate limits) are
  rebuilt from the log on restart, so restarting the gate never resets them.
- **Approval queue** — `require_approval` actions are held with a TTL and
  resolved from another process; expiry fails closed. Every resolution is an
  appended audit record naming who decided and why.
- **Policy test harness** — scenario files declare action → expected
  disposition; scenarios share usage state so limit behaviour is testable.
  Policies without tests are policies waiting to be bypassed.
- **CLI** — `gatehouse check` (one-shot advisory evaluation, records
  nothing), `gatehouse test`, `gatehouse audit tail|stats`,
  `gatehouse approvals` / `approve` / `deny`, `gatehouse ui`.
- **Web dashboard** — live disposition feed over WebSocket, approval cards
  with TTL countdowns, the agent registry with activity sparklines, and a
  read-only policy view with test results. Localhost only, no auth in v0.1.

## Quickstart

```bash
pip install -e ".[ui]"      # from a checkout; PyPI release comes with v0.1.0
```

Declare an agent and a policy:

```yaml
# agents.yaml
agents:
  - id: trip-planner
    owner: you@example.test
    tier: governed
    allowed_tools: [search_flights, book_flight]
```

```yaml
# policy.yaml
version: 1
tools:
  search_flights: {mutating: false}
  book_flight: {mutating: true}
rules:
  - id: allow-search
    agents: [trip-planner]
    tools: [search_flights]
    disposition: allow
  - id: book-within-budget
    agents: [trip-planner]
    tools: [book_flight]
    disposition: allow
    params:
      price: {max: 500}
    limits:
      - {cumulative: price, max: 2000, per: session}
```

Ask the gate what would happen:

```bash
$ gatehouse check trip-planner book_flight -p policy.yaml -r agents.yaml --param price=812
deny  trip-planner → book_flight
  reason: rule 'book-within-budget': parameter 'price' = 812 exceeds the maximum 500.0
```

Gate real calls from Python (the MCP proxy will make this transparent):

```python
from gatehouse import ApprovalQueue, AuditLog, Gate, PolicyEngine, Registry

gate = Gate(
    Registry.from_file("agents.yaml"),
    PolicyEngine.from_file("policy.yaml"),
    AuditLog("gatehouse-audit.jsonl"),
    approvals=ApprovalQueue("gatehouse-approvals"),
)
evaluation = gate.evaluate("trip-planner", "book_flight", {"price": 450}, session_id="journey-1")
if evaluation.disposition == "require_approval":
    resolved = gate.await_approval(evaluation)   # blocks until a human decides
```

Watch it live:

```bash
gatehouse ui -p policy.yaml -r agents.yaml    # http://127.0.0.1:8422
```

## Design notes

Every decision that shapes the policy semantics — why tiers are ceilings, why
a constraint that can't be checked counts as breached, why the audit log
stores digests, what a "session" is — is recorded with its rationale in
[`docs/decisions.md`](docs/decisions.md).

## Development

```bash
pip install -e ".[dev]"
pytest && ruff check . && mypy gatehouse tests
```

The frontend source lives in `ui/`; built assets are committed under
`gatehouse/ui/` so installed users never need npm. Rebuild with
`cd ui && npm install && npm run build`.

## License

MIT
