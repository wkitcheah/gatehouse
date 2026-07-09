# Gatehouse and the Minimum Viable Control Plane

Gatehouse is a working answer to the five questions of the Minimum Viable
Control Plane (MVCP), the smallest set of controls an organization needs
before letting agents act: **Identity, Authority, Visibility, Containment,
Recovery** (introduced in "From the Control Gap to the Agency Gap", building
on the Agentic Control Plane from "From Prevention to Control"). This
document maps each question to the feature that answers it — and is honest
about where v0.1's answer is partial.

The architecture is one choke point:

```
agent  ──proposed action──▶  Gatehouse  ──disposition──▶  tool / blocked / held
                               │
              ┌────────────────┼────────────────┐
        agent registry    policy engine     audit log
        (identity)        (authority)       (visibility/recovery)
                               │
                        approval queue
                        (containment)
```

## Identity — *who is acting?*

**Answered by the agent registry** (`gatehouse/registry.py`).

Agents are declared, not discovered: an entry names a human **owner** who
answers for the agent, an **autonomy tier**, an explicit **tool grant**
(empty by default — reach is declared, not inherited), and a **credentials
reference** — a name, never a secret value. An agent that is not registered
does not exist: the gate denies it before policy is even consulted, and so
it denies a registered agent calling a tool outside its grant. Identity
precedes authority by construction — no policy rule, however broad, can
grant anything to an actor identity has not admitted.

Every audit record carries the agent id and the tier it acted under, so
attribution survives into the evidence.

## Authority — *what may it do, under what conditions?*

**Answered by the policy engine** (`gatehouse/policy.py`).

Declarative YAML rules resolve every proposed action to one of four binding
dispositions: `allow`, `deny`, `require_approval`, `allow_with_flag`. The
posture is deny by default, explicit allow; when several rules match, the
most restrictive candidate wins, so rule order never matters and a broad
allow cannot silently override a narrow deny.

Authority is conditional, not binary: parameter constraints (bounds,
allowlists, patterns), selection predicates (`where` selects, `params`
enforces — a constraint that cannot be checked counts as breached), time
windows, and **aggregate limits** — rate caps against runaway loops and
cumulative budgets against salami slicing, scoped per session or per
rolling clock window. Autonomy tiers cap what any rule may grant:
`read_only` agents cannot mutate, `supervised` agents need a human for
every mutation, `human_only` agents need one for everything.

Policies are code, so they have tests: scenario files declare action →
expected disposition, and `gatehouse test` runs them like unit tests. The
dashboard shows which policies have passing tests and which have none.

## Visibility — *can we see what happened?*

**Answered by the audit log** (`gatehouse/audit.py`) **and the dashboard**
(`gatehouse/server.py`, `gatehouse ui`).

Every evaluation — allowed, denied, held, or flagged — is appended to a
JSONL log: timestamp, agent, tool, disposition, the matched rules, the
human-readable reason, latency, and the **exact policy version and digest
in force**, so every decision is traceable to the policy text that made
it. Parameters are stored as a canonical digest rather than verbatim; the
values policy actually examined appear in the reason string, which keeps
the trail correlatable without turning it into a store of sensitive
arguments. Reads are strict: a corrupt line fails loudly rather than being
silently skipped.

`gatehouse audit tail|stats` serve the terminal; the dashboard streams
dispositions live over WebSocket, with each entry expandable to its full
context.

## Containment — *can we stop or bound it?*

**Answered by the approval queue** (`gatehouse/approvals.py`) **and the
aggregate limits**.

`require_approval` is not advisory: the action is written to the queue and
the agent's call blocks until a human resolves it — from the dashboard's
Approvals view or `gatehouse approve|deny`. Every request carries a TTL and
**expiry fails closed**: silence is a no. The approver sees the full call
parameters, because nobody can judge what they cannot see; the resolution
(who, why, how long it took) becomes part of the audit trail.

Blast radius is bounded even for allowed actions: per-action caps, session
budgets, and rate limits mean a thousand individually-innocent calls cannot
aggregate into an incident, and a missing session id tightens limits rather
than loosening them.

## Recovery — *can we reconstruct and resume safely?*

**Answered by the audit log as durable state — partially.**

v0.1's recovery story is evidence and state survival, not undo. The audit
trail is sufficient to reconstruct any decision after the fact: which
policy text was in force (by digest), which rules matched, what the reason
was, who approved what and when. Usage counters — budgets, rate limits —
are **rebuilt from the log on startup**, so restarting the gate never
resets an agent's spend; a crash cannot be used to refill a wallet.
`gatehouse check` replays a hypothetical action against current policy and
real usage without recording anything, which supports post-incident
"what would happen now" analysis.

What v0.1 does **not** do: reverse tool effects (the tools are outside the
gate's authority), or coordinate recovery across multiple gates. Those are
explicitly out of scope for a single-machine v0.1 and are the honest edge
of this implementation.

## Vocabulary note

The four dispositions deliberately echo the four outcomes in MAS's SAFR
white paper (July 2026) — independent validation that a small, closed set
of binding outcomes is the right interface between agent intent and
organizational control. See the attribution in the README.
