# Design decisions

A running log of choices that shape Gatehouse's policy semantics. Each entry
records what was decided and why, so the behaviour of the gate is never
folklore.

## 2026-07-09 — Deny by default

An action that no rule covers is denied. There is no "default allow" mode and
none is planned: a governance gate that waves through unrecognized actions is
a logging tool, not a control. When an agent has an autonomy tier, the tier
supplies the default instead (see below) — but the tier itself is an explicit
grant made at registration, so the posture is still "nothing without a
grant".

## 2026-07-09 — Most restrictive candidate wins

When several rules match one action, their dispositions can disagree. The
binding disposition is the most restrictive candidate, on the fixed order:

`allow` < `allow_with_flag` < `require_approval` < `deny`

This makes rule order irrelevant to the outcome, which keeps policy files
mergeable and reviewable: adding a broad allow rule can never silently
override someone else's narrow deny. The reported reason is taken from the
rule that supplied the winning disposition.

## 2026-07-09 — Autonomy tiers are ceilings, not suggestions

An agent's tier caps what any rule may grant it:

- `read_only`: mutating tools are denied, even if a rule allows them.
- `supervised`: mutating tools require approval, even if a rule allows them.
- `governed`: rules apply as written.
- `human_only`: everything requires approval; an explicit deny still denies.

The alternative — letting a specific rule override the tier — would make an
agent's effective authority the union of scattered rule grants, which is
exactly the ambiguity tiers exist to remove. If a supervised agent needs to
book without approval, the honest fix is promoting the agent to `governed`,
which is a visible, reviewable registry change rather than a buried rule.

Tiers also supply the default when no rule matches: `read_only` and
`supervised` allow non-mutating tools outright, `supervised` escalates
mutating ones, `governed` denies (rules are its whole grant), and
`human_only` escalates everything.

## 2026-07-09 — Unknown tools are assumed to be mutating

Tool mutability is declared in the policy's `tools:` section. A tool that is
not declared is treated as mutating. Guessing "harmless" about a tool nobody
described is how read-only agents end up sending emails.

## 2026-07-09 — A constraint that cannot be checked is breached

If a rule constrains a parameter (say `price: {max: 500}`) and the proposed
call omits that parameter — or supplies a value of the wrong type — the
constraint counts as breached and the rule's `on_breach` disposition applies
(deny, unless the rule escalates instead). Treating an unverifiable
constraint as satisfied would let an agent bypass a price cap by simply not
mentioning the price.

## 2026-07-09 — `where` selects, `params` enforces

Parameter clauses on a rule do two different jobs, and conflating them
produces wrong dispositions. Enforcing a price cap means "this rule covers
the call, and the call must obey the limit" — a violation is a breach.
Flagging a watchlist destination means "this rule covers *only* calls to
those destinations" — a booking elsewhere is not a breach, it is simply none
of this rule's business.

The first draft of the engine had only enforcement (`params`), which made the
watchlist rule deny every ordinary booking: the destination allowlist was
read as a constraint and "not on the watchlist" counted as a breach. Rules
now carry both clauses. `where` decides whether the rule applies (a failed or
uncheckable predicate means the rule stays silent); `params` is enforced once
it does (a failed or uncheckable constraint triggers `on_breach`).

The asymmetry around missing parameters is deliberate. In `params`, a missing
parameter is a breach — otherwise omitting the price would bypass the price
cap. In `where`, a missing parameter means "not selected", which is safe
precisely because `where` never grants relief from anything: whatever the
call falls through to (another rule, the tier default, deny-by-default) still
applies. Limits therefore always go in `params`; `where` only narrows scope.

## 2026-07-09 — Identity precedes authority

The gate checks the registry before the policy engine, and a registry
failure short-circuits: an unregistered agent is denied without policy ever
being consulted, and so is a registered agent calling a tool outside its
`allowed_tools` grant. The registry answers "who are you and what may you
touch at all"; policy answers "under what conditions". Keeping the two
checks in that order means no policy rule — however broad — can grant
anything to an actor identity hasn't admitted. Registry grants default to
*no tools*: an agent's reach is declared at registration, not inherited.

Registry denials still record the policy version and digest in force at the
time. They carry no matched rules and their reason names the registry, so
the audit trail distinguishes "identity refused you" from "policy refused
you" while staying fully attributable either way.

## 2026-07-09 — The audit log stores a parameter digest, not parameters

Call parameters can contain anything an agent chooses to put in them —
personal data, tokens, entire documents. Logging them verbatim would make
the audit trail the most sensitive file on the machine. Each record instead
stores a SHA-256 digest of the canonical JSON rendering of the parameters:
identical calls are correlatable and a disputed call can be verified against
claimed parameters, but the log itself discloses nothing. The human-readable
context lives in the reason string, which quotes only the specific values
policy examined (a breached price, a rejected destination).

## 2026-07-09 — How the gate learns where an action stream begins and ends

Rate and cumulative limits need a boundary to reset against and a memory of
what happened inside it. The gate only sees a stream of proposed tool calls;
it cannot know by itself that this `search_flights` call begins a new user
journey and that the `book_flight` three minutes later belongs to the same
one. Alternatives considered for learning that boundary:

- **Declared by the caller** — an opaque `session_id` passed on every call.
  Precise, zero intelligence in the gate, requires plumbing in every
  integration. **Chosen** as the core mechanism: the session is whatever the
  integration says it is, and Gatehouse scopes limits to it without
  pretending to understand it.
- **Carried by the protocol** — the MCP proxy sees connections, so it can
  mint a session per connection and retire it on disconnect; trace ids
  (W3C/OpenTelemetry) or framework run ids can serve the same role. Chosen
  as the default *source* of the id inside adapters, so integrations get
  correct sessions with no plumbing. The core API stays id-in, meaning-out.
- **Inferred by the gate** (idle timeouts, semantic boundaries such as "the
  destination changed"). Rejected. Idle timeouts are fail-open — a patient
  agent resets its own budget by waiting out the gap. Semantic inference
  bakes domain logic into the gate and destroys explainability: "denied,
  because a heuristic guessed a new session had started" is not a reason
  string anyone can defend in an audit review. Everything else in Gatehouse
  gives exact, deterministic reasons; no probabilistic component gets to
  decide dispositions.
- **Sessions as first-class gated objects** — `begin_session` with a
  declared budget and TTL, itself subject to policy; mutating actions
  outside an open session are denied. The conceptually strongest form of
  containment (a session becomes a lease on authority) and fail-closed by
  construction. Deferred to a future release: it expands the API surface
  and touches the approval queue design. Recorded here so v0.2 starts from
  this analysis rather than from scratch.
- **Clock scopes instead of sessions** (per minute/hour/day). Not an
  alternative but a complement: they need no boundary at all and act as the
  backstop when session plumbing is missing or adversarial. Included.

On memory: the policy engine stays stateless — it receives a read-only view
of prior usage and answers as a pure function of policy, call, clock, and
that view. State lives in the gate. In-memory counters alone would be
fail-open through the back door (restart the gate, reset your budget), so
counters are rebuilt from the audit log on startup: the log is already the
durable record of every evaluation, which makes it the natural memory.
Observability as evidence, evidence as state. External stores are out of
scope — core makes no network calls.

One accepted risk, documented rather than hidden: the session id comes from
the harness, so a malicious *caller* could mint a fresh session per call to
reset session-scoped budgets. The id is trusted integration code, not agent
output, and clock-scoped limits still bound the total regardless.

## 2026-07-09 — Stateful conditions deferred

Rate limits and cumulative per-session limits are part of the policy design
but need shared state between evaluations; they land together with the audit
log rather than being bolted onto the stateless engine. Time windows are
stateless and are already in. *(Landed later the same day — see below.)*

## 2026-07-09 — Approvals: full context in the queue, expiry fails closed

The approval queue is a directory of JSON files, one per held action,
shared between the agent's process and the approver's; resolution is a file
rewrite the waiting side picks up by polling. No daemon, no locks beyond
atomic replace — v0.1 is a local, single-machine tool and pretending
otherwise would buy complexity, not safety.

Three semantics worth defending:

- **The queue stores full call parameters; the audit log keeps digests.**
  An approver cannot make a containment decision without seeing what they
  are approving — "book_flight, price 120, destination SIN" — so the
  request file carries it all. The queue is short-lived operational state;
  the log is the permanent record. Different lifetimes, different rules.
- **Expiry fails closed.** A request nobody resolves inside its TTL
  becomes `expired`, and expired does not run. Silence is a no. The first
  process to observe an overdue request marks and audits the expiry, so
  the pending view never shows a request that can no longer be honoured.
- **Resolutions are appended, never rewritten.** The evaluation record
  stays as written; the resolution (approved/denied/expired) is a second
  audit record carrying `approval_outcome`, the request id for
  correlation, and time-to-decision as its latency. Usage replay skips
  resolution records — the original evaluation already counted, and an
  approved action must not be charged twice.

## 2026-07-09 — Advisory evaluation never records

`gatehouse check` and the policy test harness answer "what would happen?".
They share the gate's exact decision path (`decide()`, a pure function) but
record nothing: no audit line, no budget consumed. A what-if that consumed
budgets would corrupt the state it asks about — run `check` three times and
the real agent's fourth call gets denied for bookings that never happened.
Only the gate records, because only the gate stands in front of an action
that may actually execute. `check --audit-log` reads prior usage so limits
bind realistically, but the log is opened read-only in spirit and in fact.

Corollary for the harness: scenarios in one file run in order against a
shared in-memory usage tracker, so limit behaviour is testable ("two
bookings pass, the third is denied") without touching any real state.

## 2026-07-09 — Limit semantics: what counts, when it resets, what breach means

Limits attach to rules (`limits:` alongside `params:`) and come in two
kinds: `max_calls` (rate — the runaway loop) and `cumulative` over a named
numeric parameter (budget — the salami slicer whose every action passes the
per-action cap). Each limit declares its own scope: `minute`/`hour`/`day`
are rolling windows measured back from the moment of evaluation — not
calendar buckets, so a burst cannot slip through a boundary — and `session`
scopes to the caller-supplied id and never expires. Clock scopes count
across sessions; they are the backstop that binds even when session
plumbing is wrong.

What consumes a limit: any evaluation that was not denied. A denied attempt
changed nothing in the world, so it costs nothing — an agent cannot exhaust
its own budget with rejected calls. `require_approval` and
`allow_with_flag` do count: at evaluation time they may proceed, and
counting them is the conservative direction. Exceeding a limit triggers the
rule's `on_breach`, the same escape used by parameter constraints, and a
missing or non-numeric counted parameter is a breach for the same reason as
ever: a limit you cannot check is not a limit.

Calls without a session id all land in one unending per-agent bucket.
Missing plumbing therefore tightens session limits — the budget accumulates
forever and never resets — rather than loosening them.

The gate rebuilds its counters from the audit log on startup. To make that
possible, each audit record carries the numeric values that cumulative
limits examined (`limit_contributions`) — the only parameter values the log
stores, consistent with the digest decision: policy examined them, so the
reason they appear is the same reason a breached price appears in a reason
string. One nuance accepted: replay counts past events toward current rule
ids, so usage recorded under an older policy version still binds rules
that kept their id. That is the desired behaviour — renaming a rule to
reset its budget should not work quietly, and the audit trail shows the
policy digest either way.
