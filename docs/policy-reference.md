# Policy reference

Complete reference for Gatehouse's declarative files: the policy document,
the agent registry, and policy scenario tests. For a guided introduction,
read [Writing policies](writing-policies.md) first.

Parsing is strict everywhere: unknown keys are rejected at load time, so a
typo cannot silently weaken a policy.

## The policy document

```yaml
version: 3                # required; an opaque label, recorded on every decision
name: travel-demo         # optional display name

tools:                    # what the gate knows about each tool
  search_flights: {mutating: false}
  book_flight:    {mutating: true, description: Books a fictional flight}

rules:                    # the authority grants; evaluated as a set, not in order
  - id: allow-search
    ...
```

| Field | Required | Meaning |
| --- | --- | --- |
| `version` | yes | Opaque version label. Every evaluation records it, alongside a SHA-256 digest of the policy file, so decisions are traceable to exact policy text. |
| `name` | no | Display name for the CLI and dashboard. |
| `tools` | no | Per-tool metadata. `mutating` (default **true**) drives autonomy-tier behaviour. **An undeclared tool is treated as mutating** — the safe guess is the only acceptable guess. |
| `rules` | no | The rule list. No rules means everything is denied. |

## Rules

```yaml
- id: book-within-budget            # required, unique
  description: Bookings within the caps.
  agents: [trip-planner]            # default ["*"]
  tools: [book_flight, book_hotel]  # default ["*"]
  disposition: allow                # required: allow | allow_with_flag | require_approval | deny
  where:                            # selects which calls the rule covers
    destination: {allowed: [KTM, TIA]}
  params:                           # enforced once the rule applies
    price: {max: 500}
  limits:                           # aggregate bounds
    - {max_calls: 5, per: minute}
    - {cumulative: price, max: 2000, per: session}
  when:                             # recurring time window
    days: [mon, tue, wed, thu, fri]
    start: "09:00"
    end: "17:30"
    timezone: Asia/Singapore
  on_breach: deny                   # default deny; what a breached constraint produces
  reason: bookings are capped       # custom reason string when this rule decides
```

### `agents` and `tools`

Exact names or the wildcard `"*"`. A rule matches when the acting agent and
the called tool both match (and `where`/`when` hold).

### `where` selects, `params` enforces

Both take a mapping of parameter name → constraint, but they answer
different questions:

- **`where`** decides whether the rule covers the call at all. A failed —
  or missing — predicate means the rule stays silent: no breach, no
  disposition, the call falls through to whatever else applies.
- **`params`** is enforced once the rule applies. A failed constraint —
  **including a missing parameter or one of the wrong type** — triggers
  `on_breach`. This asymmetry is deliberate: if omitting `price` bypassed a
  price cap, it would not be a cap. Limits therefore always go in `params`
  (or `limits`); `where` only narrows scope.

### Constraints

| Key | Applies to | Meaning |
| --- | --- | --- |
| `min` / `max` | numbers | Inclusive bounds. Booleans and non-numbers are breaches. |
| `allowed` | any scalar | Exhaustive allowlist of permitted values. |
| `pattern` | strings | Regular expression; the **full** string must match. Invalid patterns are rejected at load time. |

A single constraint may combine keys; every present key must hold.

### `limits`

Bounds on aggregate behaviour, where per-action rules are blind. Exactly
one kind per limit:

```yaml
- {max_calls: 5, per: minute}                    # rate: the runaway loop
- {cumulative: price, max: 2000, per: session}   # budget: the salami slicer
```

| Key | Meaning |
| --- | --- |
| `max_calls` | Maximum calls matching this rule within the scope. |
| `cumulative` + `max` | Sum of the named numeric parameter within the scope may not exceed `max`. A missing or non-numeric counted parameter is a breach. |
| `per` | `minute`, `hour`, `day` — rolling windows measured back from the moment of evaluation, counting across sessions — or `session`. |

What consumes a limit: any evaluation that was **not denied** (a denied
attempt changed nothing, so it costs nothing; `require_approval` and
`allow_with_flag` count, conservatively). Exceeding a limit triggers the
rule's `on_breach`. Counters live in the gate and are rebuilt from the
audit log on startup, so a restart never resets a budget.

**Sessions.** The session id is supplied by the caller
(`gate.evaluate(..., session_id=...)`); the MCP proxy mints one per
connection automatically. Calls without a session id share a single
unending per-agent bucket — missing plumbing tightens limits, never
loosens them.

### `when`

A recurring window during which the rule applies at all (outside it, the
rule stays silent — pair a windowed allow with default-deny to restrict
actions to business hours).

| Key | Default | Meaning |
| --- | --- | --- |
| `days` | every day | Weekday names `mon`..`sun`, checked in the window's timezone. |
| `start` / `end` | `00:00` / `23:59:59` | Inclusive times. `end` before `start` wraps past midnight. |
| `timezone` | `UTC` | Any IANA timezone name. |

### `on_breach`

The disposition produced when the rule applies but a `params` constraint or
a limit fails. Defaults to `deny`; set `require_approval` to escalate to a
human instead of refusing outright.

## Evaluation semantics

For one proposed action `(agent, tool, params)`:

1. **Identity first.** An unregistered agent, or a tool outside the agent's
   registry grant, is denied before policy is consulted.
2. **Match.** Collect every rule covering the call (`agents`, `tools`,
   `where`, `when`).
3. **Judge each matched rule.** Constraints and limits intact → the rule's
   `disposition`; breached → its `on_breach`.
4. **Most restrictive wins.** Candidates combine on the fixed order
   `allow < allow_with_flag < require_approval < deny`. Rule order never
   affects the outcome.
5. **No match → the tier default**, and with no tier, **deny by default**.
6. **The tier is a ceiling.** The result can never be more permissive than
   the acting agent's tier allows (table below).

Every evaluation returns the disposition, a human-readable reason, the
matched rule ids, and the policy version and digest — and is written to
the audit log.

### Autonomy tiers

Declared per agent in the registry. Two effects: the *default* when no
rule matches, and the *ceiling* on what any rule may grant.

| Tier | Non-mutating tools | Mutating tools | Ceiling |
| --- | --- | --- | --- |
| `read_only` | allowed by default | denied — **even if a rule allows** | deny on mutation |
| `supervised` | allowed by default | require approval — even if a rule allows | approval on mutation |
| `governed` | deny unless a rule grants | deny unless a rule grants | none — rules as written |
| `human_only` | require approval | require approval | approval on everything (an explicit deny still denies) |

Tiers never *relax* a rule outcome. If a supervised agent needs to act
without approval, the fix is promoting the agent — a visible registry
change — not a buried rule.

## The registry document

```yaml
agents:
  - id: trip-planner                 # required, unique
    owner: ops@example.test          # required: the human who answers for it
    tier: governed                   # required: read_only | supervised | governed | human_only
    allowed_tools: [search_flights, book_flight]   # default []: nothing; "*" grants all
    credentials: TRAVEL_API_KEY      # optional: a reference by name, never a value
    description: Books trips.        # optional
```

`allowed_tools` is the coarse grant checked before policy; it defaults to
*no tools*. An agent's reach is declared at registration, not inherited
from whatever rules happen to exist.

## Scenario test files (`*.test.yaml`)

```yaml
policy: policy.yaml        # resolved relative to this file
registry: agents.yaml      # optional; brings identity checks and tiers in

scenarios:
  - name: booking over the cap is denied
    agent: trip-planner
    tool: book_flight
    params: {price: 812}
    session: journey-1               # optional
    at: 2026-07-06T12:00:00Z         # optional pinned clock (naive = UTC)
    expect: deny
    reason_contains: exceeds the maximum   # optional substring check
```

Run with `gatehouse test <dir-or-file>`; directories are searched
recursively for `*.test.yaml`. Scenarios in one file run **in order and
share usage state**, so limit behaviour is testable ("two bookings pass,
the third is denied"). The harness records nothing outside its own run.

## Design rationale

Every semantic choice above — why most-restrictive wins, why tiers are
ceilings, why an uncheckable constraint is a breach, what a session is —
is recorded with its reasoning in [docs/decisions.md](decisions.md).
